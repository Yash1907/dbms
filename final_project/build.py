"""Install and verify the final ODS with a manifest and an immutable build ledger."""

import argparse
import hashlib
import logging
import os
from pathlib import Path
import re
import subprocess

import mysql.connector

from .history import ENTITIES, install_history

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "koha_lite_final"
VERSION = "2.0.0"
DEMO_LOGINS = {"koha_final_donor": 5, "koha_final_director": 3, "koha_final_patron": 1, "koha_final_etl": None}
DEFAULT_ROLES = ["koha_final_donor_role", "koha_final_director_role", "koha_final_patron_role", "koha_final_etl_role"]
APP_VIEWS = ("final_session", "final_donation_scope", "final_donation_audit", "final_loan_scope", "final_visit_scope", "final_checkouts", "final_returns",
             "final_managed_library", "DonationTransition", "TransitionField", "Indicator", "IndicatorValue", "vw_AvailableCatalog")


def connect(login, password, database=SCHEMA):
    return mysql.connector.connect(host=os.environ.get("KOHA_DB_HOST", "127.0.0.1"),
                                   port=int(os.environ.get("KOHA_DB_PORT", "3306")), user=login,
                                   password=password, database=database, autocommit=True, time_zone="+00:00",
                                   connection_timeout=5, use_pure=True)


def run_sql(cursor, path):
    # The connector supports SQL DELIMITER blocks and drains the result sets.
    sql = path.read_text(encoding="utf-8")
    if path.name in {"010_views.sql", "020_functions.sql", "030_procedures.sql", "040_triggers.sql"}:
        sql = re.sub(r"(?m)^CREATE (VIEW|PROCEDURE|FUNCTION|TRIGGER) ",
                     r"CREATE DEFINER='koha_final_definer'@'localhost' \1 ", sql)
    cursor.execute(sql)
    while True:
        if cursor.with_rows:
            cursor.fetchall()
        if not cursor.nextset():
            break


def git_output(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def release(args):
    sha = git_output("rev-parse", "HEAD")
    if not args.dev:
        if args.tag != f"v{VERSION}" or not args.commit:
            raise ValueError(f"Provide --tag v{VERSION} and --commit with the full expected Git SHA.")
        if git_output("rev-parse", f"refs/tags/{args.tag}^{{commit}}") != sha or args.commit.lower() != sha:
            raise ValueError("The checked-out commit does not match the expected release tag and SHA.")
        if git_output("status", "--porcelain", "--untracked-files=no"):
            raise ValueError("The release checkout has tracked changes.")
    return sha


def manifest():
    entries = []
    for entry in (ROOT / "final_project/manifest.txt").read_text(encoding="utf-8").splitlines():
        entry = entry.strip()
        if not entry or entry.startswith("#"):
            continue
        path = (ROOT / entry).resolve()
        if not path.is_relative_to(ROOT) or not path.is_file() or path.suffix != ".sql" or path in entries:
            raise ValueError(f"Invalid manifest entry: {entry}")
        entries.append(path)
    fingerprint = hashlib.sha256()
    for path in [*entries, ROOT / "final_project/history.py", ROOT / "final_project/build.py"]:
        fingerprint.update(path.relative_to(ROOT).as_posix().encode() + b"\0" + path.read_text(encoding="utf-8").encode() + b"\0")
    return entries, fingerprint.hexdigest()


def provision(cursor, password):
    for role in DEFAULT_ROLES:
        cursor.execute(f"CREATE ROLE IF NOT EXISTS '{role}'")
    cursor.execute("CREATE USER IF NOT EXISTS 'koha_final_definer'@'localhost' ACCOUNT LOCK")
    cursor.execute("ALTER USER 'koha_final_definer'@'localhost' ACCOUNT LOCK")
    # The internal account cannot log in. Required read, insert, update and runtime object privileges
    # are scoped to this ODS. Callers get only the entry points below.
    cursor.execute(f"GRANT SELECT,INSERT,UPDATE,EXECUTE,TRIGGER ON {SCHEMA}.* TO 'koha_final_definer'@'localhost'")
    for (login, person), role in zip(DEMO_LOGINS.items(), DEFAULT_ROLES):
        user = f"'{login}'@'localhost'"
        cursor.execute(f"CREATE USER IF NOT EXISTS {user} IDENTIFIED BY %s", (password,))
        cursor.execute(f"GRANT '{role}' TO {user}")
        cursor.execute(f"SET DEFAULT ROLE '{role}' TO {user}")
        cursor.execute("INSERT INTO SessionIdentity VALUES (%s,%s,%s)", (login, "warehouse" if person is None else "web-app", person))
        if person is None:
            for table in ("WarehouseChange", "Library"):
                cursor.execute(f"GRANT SELECT ON {SCHEMA}.{table} TO '{role}'")
            continue
        for obj in APP_VIEWS:
            cursor.execute(f"GRANT SELECT ON {SCHEMA}.{obj} TO '{role}'")
        cursor.execute(f"GRANT EXECUTE ON FUNCTION {SCHEMA}.final_person TO '{role}'")
        entry_points = ("final_checkout", "final_return") if login.endswith("patron") else ("final_donation",)
        for obj in entry_points:
            cursor.execute(f"GRANT EXECUTE ON PROCEDURE {SCHEMA}.{obj} TO '{role}'")


def verify(cursor):
    cursor.execute("SELECT TABLE_NAME FROM information_schema.tables WHERE TABLE_SCHEMA=DATABASE()")
    existing = {row[0].lower() for row in cursor.fetchall()}
    expected = {*APP_VIEWS, "DonationReceipt", "RejectedOperation", "WarehouseChange", *(f"{table}History" for table in ENTITIES)}
    if missing := {name for name in expected if name.lower() not in existing}:
        raise RuntimeError(f"Missing installed objects: {sorted(missing)}")
    cursor.execute("SELECT TRIGGER_NAME FROM information_schema.triggers WHERE TRIGGER_SCHEMA=DATABASE()")
    triggers = {row[0].lower() for row in cursor.fetchall()}
    if not all(f"final_{name}_INSERT".lower() in triggers for name in ENTITIES):
        raise RuntimeError("Missing core history triggers.")


def build(args):
    sha = release(args)
    files, checksum = manifest()
    secret = os.environ["KOHA_DEMO_PASSWORD"]
    if len(secret) < 12:
        raise ValueError("KOHA_DEMO_PASSWORD must contain at least 12 characters.")
    with connect(os.environ.get("KOHA_ADMIN_USER", "root"), os.environ.get("KOHA_ADMIN_PASSWORD", ""), None) as db:
        with db.cursor(buffered=True) as cursor:
            cursor.execute("SELECT GET_LOCK('koha_lite_final_build',10)")
            if cursor.fetchone()[0] != 1:
                raise RuntimeError("Another build owns the ODS build lock.")
            cursor.execute("SELECT COUNT(*) FROM information_schema.schemata WHERE schema_name=%s", (SCHEMA,))
            if cursor.fetchone()[0]:
                db.database = SCHEMA
                cursor.execute("SELECT Version, ManifestSHA, Status, GitSHA FROM BuildRelease WHERE Version=%s", (VERSION,))
                row = cursor.fetchone()
                if not row or row[:3] != (VERSION, checksum, "INSTALLED") or (not args.dev and row[3] != sha):
                    raise RuntimeError("This ODS contains a different or incomplete release. Use an empty MySQL instance.")
                verify(cursor)
                logging.info("Verified installed ODS %s %s", VERSION, checksum)
                return
            cursor.execute(f"CREATE DATABASE {SCHEMA} CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
            db.database = SCHEMA
            cursor.execute("CREATE TABLE BuildRelease (Version VARCHAR(20) PRIMARY KEY, GitSHA CHAR(40) NOT NULL, "
                           "ManifestSHA CHAR(64) NOT NULL, Status ENUM('INSTALLING','INSTALLED') NOT NULL, "
                           "RecordedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
            cursor.execute("INSERT INTO BuildRelease (Version,GitSHA,ManifestSHA,Status) VALUES (%s,%s,%s,'INSTALLING')",
                           (VERSION, sha, checksum))
            cursor.execute("CREATE USER IF NOT EXISTS 'koha_final_definer'@'localhost' ACCOUNT LOCK")
            cursor.execute(f"GRANT SELECT,INSERT,UPDATE,EXECUTE,TRIGGER ON {SCHEMA}.* TO 'koha_final_definer'@'localhost'")
            for path in files:
                logging.info("Install %s", path.relative_to(ROOT))
                run_sql(cursor, path)
                if path.name == "30_operations.sql":
                    install_history(cursor)
            cursor.execute("INSERT INTO DonationReceipt (DonationID,IssuedAt) SELECT DonationID,DecidedAt FROM Donation WHERE DecidedAt IS NOT NULL")
            provision(cursor, secret)
            verify(cursor)
            cursor.execute("UPDATE BuildRelease SET Status='INSTALLED' WHERE Version=%s", (VERSION,))
            logging.info("Installed ODS %s commit=%s manifest=%s", VERSION, sha, checksum)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag")
    parser.add_argument("--commit")
    parser.add_argument("--dev", action="store_true")
    parser.add_argument("--log", type=Path, default=Path("koha-final-build.log"))
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(arguments.log, encoding="utf-8")])
    try:
        build(arguments)
    except (ValueError, RuntimeError, OSError, KeyError, mysql.connector.Error) as error:
        logging.error("Build stopped: %s", error)
        raise SystemExit(1) from error
