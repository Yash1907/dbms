"""Run an intraday sweep, or query the separate reporting database."""

import argparse
import csv
from datetime import datetime
import json
import hashlib
import logging
import os
from pathlib import Path
import sys
import time

import duckdb
from mysql.connector import Error as MySQLError

from .build import VERSION, connect

REPORT_SQL = """SELECT quarter_start, region, SUM(checkouts)::BIGINT AS checkouts,
    SUM(returns)::BIGINT AS returns, SUM(visits)::BIGINT AS visits,
    SUM(donations_offered)::BIGINT AS donations_offered,
    SUM(donations_decided)::BIGINT AS donations_decided,
    SUM(accepted_copies)::BIGINT AS accepted_copies
    FROM quarterly_library_activity GROUP BY quarter_start,region ORDER BY quarter_start,region"""


def version_db(db, version_table, definitions, prefix=""):
    fingerprint = hashlib.sha256(definitions.encode()).hexdigest()
    db.execute(f"CREATE TABLE IF NOT EXISTS {prefix}{version_table} (version VARCHAR PRIMARY KEY, definition_sha VARCHAR)")
    db.execute(f"ALTER TABLE {prefix}{version_table} ADD COLUMN IF NOT EXISTS definition_sha VARCHAR")
    recorded = db.execute(f"SELECT definition_sha FROM {prefix}{version_table} WHERE version=?", [VERSION]).fetchone()
    if recorded and recorded[0] != fingerprint:
        raise RuntimeError(f"{version_table} definition checksum differs from release {VERSION}.")
    db.execute(f"INSERT OR IGNORE INTO {prefix}{version_table} VALUES (?,?)", [VERSION, fingerprint])


def source_checkpoint(source, warehouse):
    with source.cursor(buffered=True) as cursor:
        cursor.execute("SELECT SourceID FROM SourceIdentity WHERE SingletonID=1")
        source_id = cursor.fetchone()[0]
        cursor.execute("SELECT COALESCE(MAX(ChangeID),0) FROM WarehouseChange")
        upper = cursor.fetchone()[0]
        watermark, previous_source = warehouse.execute("SELECT last_id,source_id FROM load_checkpoint").fetchone()
        if previous_source and previous_source != source_id:
            raise RuntimeError("This warehouse belongs to a different ODS. Select the original database or a new warehouse directory.")
        if not previous_source and watermark:
            # Verify every legacy fact before binding an unlabelled v2.0.0 warehouse.
            local = warehouse.cursor()
            for lower in range(0, watermark, 5000):
                end = min(lower + 5000, watermark)
                cursor.execute("SELECT ChangeID,EventAt,LibraryID,EventType,EntityID,Quantity FROM WarehouseChange "
                               "WHERE ChangeID>%s AND ChangeID<=%s ORDER BY ChangeID", (lower, end))
                if local.execute("SELECT * FROM fact_activity WHERE change_id>? AND change_id<=? ORDER BY change_id",
                                 [lower, end]).fetchall() != cursor.fetchall():
                    raise RuntimeError("Existing warehouse facts do not match the ODS. Use a separate warehouse directory.")
        if watermark > upper:
            raise RuntimeError("The ODS is behind the warehouse checkpoint.")
        if not previous_source:
            warehouse.execute("UPDATE load_checkpoint SET source_id=? WHERE singleton", [source_id])
    return watermark, upper


def sweep(directory, batch_size=5000, checkpoint_hook=None):
    if batch_size < 1:
        raise ValueError("Warehouse batch size must be positive.")
    directory.mkdir(parents=True, exist_ok=True)
    warehouse_path = directory / "koha_warehouse.duckdb"
    report_path = directory / "koha_reporting.duckdb"
    total = 0
    with (connect("koha_final_etl", os.environ["KOHA_ETL_PASSWORD"]) as source,
          duckdb.connect(str(warehouse_path), config={"threads": 4}) as warehouse):
        definition = """CREATE TABLE IF NOT EXISTS fact_activity (change_id BIGINT PRIMARY KEY, event_at TIMESTAMP NOT NULL,
                library_id BIGINT NOT NULL, event_type VARCHAR NOT NULL, entity_id BIGINT NOT NULL, quantity INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS dim_library (library_id BIGINT PRIMARY KEY, library_name VARCHAR, region VARCHAR);
            CREATE TABLE IF NOT EXISTS load_checkpoint (singleton BOOLEAN PRIMARY KEY CHECK(singleton), last_id BIGINT);
            ALTER TABLE load_checkpoint ADD COLUMN IF NOT EXISTS source_id VARCHAR;
            INSERT OR IGNORE INTO load_checkpoint (singleton,last_id) VALUES (TRUE,0);"""
        warehouse.execute(definition)
        version_db(warehouse, "warehouse_version", definition)
        watermark, upper = source_checkpoint(source, warehouse)
        with source.cursor(buffered=True) as cursor:
            cursor.execute("SELECT LibraryID,LibraryName,City FROM Library ORDER BY LibraryID")
            dimensions = cursor.fetchall()
            if dimensions:
                warehouse.executemany("INSERT OR REPLACE INTO dim_library VALUES (?,?,?)", dimensions)
            while watermark < upper:
                cursor.execute("SELECT ChangeID,EventAt,LibraryID,EventType,EntityID,Quantity FROM WarehouseChange "
                               "WHERE ChangeID>%s AND ChangeID<=%s ORDER BY ChangeID LIMIT %s", (watermark, upper, batch_size))
                rows = cursor.fetchall()
                if not rows or any(row[0] != watermark + index for index, row in enumerate(rows, 1)):
                    raise RuntimeError("The source activity sequence has a gap. The current batch was not loaded.")
                warehouse.begin()
                try:
                    # Load each bounded MySQL page as one columnar batch, rather than one DuckDB statement per row.
                    batch = json.dumps(rows, default=datetime.isoformat, separators=(",", ":"))
                    warehouse.execute("""INSERT INTO fact_activity
                        SELECT (value->>0)::BIGINT,(value->>1)::TIMESTAMP,(value->>2)::BIGINT,
                               value->>3,(value->>4)::BIGINT,(value->>5)::INTEGER
                        FROM json_each(?::JSON)""", [batch])
                    watermark = rows[-1][0]
                    warehouse.execute("UPDATE load_checkpoint SET last_id=? WHERE singleton", [watermark])
                    if checkpoint_hook:
                        checkpoint_hook("before_batch_commit")
                    warehouse.commit()
                except Exception:
                    warehouse.rollback()
                    raise
                total += len(rows)
        if checkpoint_hook:
            checkpoint_hook("before_report")
        # The reporting file is independently readable and uses its own atomic refresh.
        escaped = str(report_path.resolve()).replace("'", "''")
        warehouse.execute(f"ATTACH '{escaped}' AS reporting")
        report_definition = """CREATE OR REPLACE TABLE reporting.main.quarterly_library_activity AS
            SELECT DATE_TRUNC('quarter', timezone('America/New_York',timezone('UTC',f.event_at)))::DATE AS quarter_start,
                f.library_id, d.library_name, d.region,
                COUNT(*) FILTER (WHERE event_type='CHECKOUT') AS checkouts,
                COUNT(*) FILTER (WHERE event_type='RETURN') AS returns,
                COUNT(*) FILTER (WHERE event_type='VISIT') AS visits,
                COUNT(*) FILTER (WHERE event_type='DONATION_OFFERED') AS donations_offered,
                COUNT(*) FILTER (WHERE event_type='DONATION_DECIDED') AS donations_decided,
                COALESCE(SUM(quantity) FILTER (WHERE event_type IN ('DONATION_DECIDED','DONATION_CORRECTION')),0)::BIGINT AS accepted_copies
            FROM fact_activity f JOIN dim_library d USING (library_id)
            GROUP BY ALL"""
        warehouse.execute(report_definition)
        version_db(warehouse, "reporting_version", report_definition, "reporting.main.")
    return total, watermark


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("sweep", "watch", "report"))
    parser.add_argument("--data-dir", type=Path, default=Path(".build-work/final-data"))
    parser.add_argument("--seconds", type=int, default=300)
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("--seconds must be positive")
    if args.mode == "report":
        with duckdb.connect(str(args.data_dir / "koha_reporting.duckdb"), read_only=True) as report:
            result = report.execute(REPORT_SQL)
            writer = csv.writer(sys.stdout, lineterminator="\n")
            writer.writerow([field[0] for field in result.description])
            writer.writerows(result.fetchall())
        return
    while True:
        try:
            total, watermark = sweep(args.data_dir)
            print(f"Loaded {total} changes through {watermark}. Reporting database refreshed.", flush=True)
        except MySQLError as error:
            if args.mode != "watch" or error.errno not in (1205, 1213, 2003, 2006, 2013, 2055):
                logging.error("CRITICAL warehouse source errno=%s", error.errno)
                raise SystemExit(1) from None
            logging.warning("RETRY warehouse source errno=%s, next sweep in %s seconds", error.errno, args.seconds)
        except (RuntimeError, duckdb.Error) as error:
            logging.error("CRITICAL warehouse sweep failed: %s", error)
            raise SystemExit(1) from None
        if args.mode == "sweep":
            return
        time.sleep(args.seconds)


if __name__ == "__main__":
    main()
