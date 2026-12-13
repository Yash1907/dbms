"""Run an intraday sweep, or query the separate reporting database."""

import argparse
import csv
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import time

import duckdb

from .build import connect

REPORT_SQL = """SELECT quarter_start, region, SUM(checkouts)::BIGINT AS checkouts,
    SUM(returns)::BIGINT AS returns, SUM(visits)::BIGINT AS visits,
    SUM(donations_offered)::BIGINT AS donations_offered,
    SUM(donations_decided)::BIGINT AS donations_decided,
    SUM(accepted_copies)::BIGINT AS accepted_copies
    FROM quarterly_library_activity GROUP BY quarter_start,region ORDER BY quarter_start,region"""


def sweep(directory, batch_size=5000):
    directory.mkdir(parents=True, exist_ok=True)
    warehouse_path = directory / "koha_warehouse.duckdb"
    report_path = directory / "koha_reporting.duckdb"
    total = 0
    with (connect("koha_final_etl", os.environ["KOHA_ETL_PASSWORD"]) as source,
          duckdb.connect(str(warehouse_path), config={"threads": 4}) as warehouse):
        warehouse.execute("""CREATE TABLE IF NOT EXISTS warehouse_version (version VARCHAR PRIMARY KEY);
            INSERT OR IGNORE INTO warehouse_version VALUES ('2.0.0');
            CREATE TABLE IF NOT EXISTS fact_activity (change_id BIGINT PRIMARY KEY, event_at TIMESTAMP NOT NULL,
                library_id BIGINT NOT NULL, event_type VARCHAR NOT NULL, entity_id BIGINT NOT NULL, quantity INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS dim_library (library_id BIGINT PRIMARY KEY, library_name VARCHAR, region VARCHAR);
            CREATE TABLE IF NOT EXISTS load_checkpoint (singleton BOOLEAN PRIMARY KEY CHECK(singleton), last_id BIGINT);
            INSERT OR IGNORE INTO load_checkpoint VALUES (TRUE,0);""")
        with source.cursor(buffered=True) as cursor:
            cursor.execute("SELECT LibraryID,LibraryName,City FROM Library ORDER BY LibraryID")
            dimensions = cursor.fetchall()
            # Snapshot the upper bound once so this sweep terminates under continuous traffic.
            cursor.execute("SELECT COALESCE(MAX(ChangeID),0) FROM WarehouseChange")
            upper = cursor.fetchone()[0]
            watermark = warehouse.execute("SELECT last_id FROM load_checkpoint").fetchone()[0]
            if watermark > upper:
                raise RuntimeError("Warehouse checkpoint exceeds the source. Use a separate data directory for a rebuilt ODS.")
            if dimensions:
                warehouse.executemany("INSERT OR REPLACE INTO dim_library VALUES (?,?,?)", dimensions)
            while watermark < upper:
                cursor.execute("SELECT ChangeID,EventAt,LibraryID,EventType,EntityID,Quantity FROM WarehouseChange "
                               "WHERE ChangeID>%s AND ChangeID<=%s ORDER BY ChangeID LIMIT %s", (watermark, upper, batch_size))
                rows = cursor.fetchall()
                if not rows:
                    raise RuntimeError("The source activity sequence has a gap.")
                warehouse.begin()
                try:
                    # Load each bounded MySQL page as one columnar batch, rather than one DuckDB statement per row.
                    batch = json.dumps(rows, default=datetime.isoformat, separators=(",", ":"))
                    warehouse.execute("""INSERT OR IGNORE INTO fact_activity
                        SELECT (value->>0)::BIGINT,(value->>1)::TIMESTAMP,(value->>2)::BIGINT,
                               value->>3,(value->>4)::BIGINT,(value->>5)::INTEGER
                        FROM json_each(?::JSON)""", [batch])
                    watermark = rows[-1][0]
                    warehouse.execute("UPDATE load_checkpoint SET last_id=? WHERE singleton", [watermark])
                    warehouse.commit()
                except Exception:
                    warehouse.rollback()
                    raise
                total += len(rows)
        # The reporting file is independently readable and uses its own atomic refresh.
        escaped = str(report_path.resolve()).replace("'", "''")
        warehouse.execute(f"ATTACH '{escaped}' AS reporting")
        warehouse.execute("""CREATE OR REPLACE TABLE reporting.main.quarterly_library_activity AS
            SELECT DATE_TRUNC('quarter', timezone('America/New_York',timezone('UTC',f.event_at)))::DATE AS quarter_start,
                f.library_id, d.library_name, d.region,
                COUNT(*) FILTER (WHERE event_type='CHECKOUT') AS checkouts,
                COUNT(*) FILTER (WHERE event_type='RETURN') AS returns,
                COUNT(*) FILTER (WHERE event_type='VISIT') AS visits,
                COUNT(*) FILTER (WHERE event_type='DONATION_OFFERED') AS donations_offered,
                COUNT(*) FILTER (WHERE event_type='DONATION_DECIDED') AS donations_decided,
                COALESCE(SUM(quantity) FILTER (WHERE event_type='DONATION_DECIDED'),0)::BIGINT AS accepted_copies
            FROM fact_activity f JOIN dim_library d USING (library_id)
            GROUP BY ALL""")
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
        total, watermark = sweep(args.data_dir)
        print(f"Loaded {total} changes through {watermark}. Reporting database refreshed.", flush=True)
        if args.mode == "sweep":
            return
        time.sleep(args.seconds)


if __name__ == "__main__":
    main()
