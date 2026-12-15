"""Install and verify the final ODS with a manifest and an immutable build ledger."""

import argparse
from functools import partial
import hashlib
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter

import mysql.connector

from .history import CORE, install_history
from .release_state import digest, install_ledger, save_or_verify, step

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "koha_lite_final"
VERSION = "2.1.0"
PREVIOUS = "2.0.0"
PREVIOUS_SHA = "3f77d96b3fa338ec993767c6ff73447584669d1d"
BOOTSTRAP = "2.1.0-bootstrap"
ACCOUNTS = {
    "donor": ("koha_final_donor", 5), "director": ("koha_final_director", 3),
    "patron": ("koha_final_patron", 1), "auditor": ("koha_final_auditor", None),
    "etl": ("koha_final_etl", None),
}
DEFINER = "koha_final_definer"
DEFAULT_ROLES = [f"koha_final_{name}_role" for name in ACCOUNTS]
APP_VIEWS = ("final_session", "final_donation_scope", "final_donation_audit", "final_loan_scope", "final_visit_scope", "final_checkouts", "final_returns",
             "final_managed_library", "DonationTransition", "TransitionField", "Indicator", "IndicatorValue", "vw_AvailableCatalog")


def connect(login, password, database=SCHEMA):
    return mysql.connector.connect(host=os.environ.get("KOHA_DB_HOST", "127.0.0.1"),
                                   port=int(os.environ.get("KOHA_DB_PORT", "3306")), user=login,
                                   password=password, database=database, autocommit=True, time_zone="+00:00",
                                   connection_timeout=5, use_pure=True)


def run_sql(cursor, path, replace=False):
    # The connector supports SQL DELIMITER blocks and drains the result sets.
    sql = path.read_text(encoding="utf-8")
    if path.name in {"010_views.sql", "020_functions.sql", "030_procedures.sql", "040_triggers.sql"}:
        sql = re.sub(r"(?m)^CREATE (VIEW|PROCEDURE|FUNCTION|TRIGGER) ",
                     r"CREATE DEFINER='koha_final_definer'@'localhost' \1 ", sql)
    if replace:
        sql = re.sub(r"(?m)^CREATE (DEFINER=.* VIEW )", r"CREATE OR REPLACE \1", sql)
        for kind, routine in re.findall(r"(?m)^CREATE DEFINER=.* (PROCEDURE|FUNCTION) (\w+)", sql):
            cursor.execute(f"DROP {kind} IF EXISTS {routine}")
    started = perf_counter()
    cursor.execute(sql)
    while True:
        if cursor.with_rows:
            cursor.fetchall()
        if not cursor.nextset():
            break
    logging.info("SQL verified %s elapsed_ms=%d", path.relative_to(ROOT), (perf_counter() - started) * 1000)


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
    if not entries:
        raise ValueError("The build manifest is empty.")
    fingerprint = hashlib.sha256()
    for path in [*entries, ROOT / "final_project/history.py", ROOT / "final_project/build.py",
                 ROOT / "final_project/release_state.py", ROOT / "final_project/sql/50_hardening.sql"]:
        fingerprint.update(path.relative_to(ROOT).as_posix().encode() + b"\0" + path.read_text(encoding="utf-8").encode() + b"\0")
    return entries, fingerprint.hexdigest()


def demo_password(kind):
    return os.environ[f"KOHA_{kind.upper()}_PASSWORD"]


def credentials():
    passwords = {kind: demo_password(kind) for kind in ACCOUNTS}
    if any(len(secret) < 12 for secret in passwords.values()) or len(set(passwords.values())) != len(passwords):
        raise ValueError("Set five distinct KOHA_<ROLE>_PASSWORD values, each at least 12 characters.")
    return passwords


def provision(cursor, passwords):
    for role in DEFAULT_ROLES:
        cursor.execute(f"CREATE ROLE IF NOT EXISTS '{role}'")
    cursor.execute("INSERT IGNORE INTO UserAccount (DisplayName,Email) VALUES ('Library Auditor','koha-final-auditor@example.test')")
    cursor.execute("SELECT UserID FROM UserAccount WHERE Email='koha-final-auditor@example.test'")
    auditor = cursor.fetchone()[0]
    cursor.execute("INSERT IGNORE INTO BusinessRole (RoleCode,RoleName,RoleDescription) VALUES ('AUDITOR','Auditor','Review operational audit events.')")
    cursor.execute("INSERT IGNORE INTO UserRole (UserID,RoleCode) VALUES (%s,'AUDITOR')", (auditor,))
    for (kind, (login, person)), role in zip(ACCOUNTS.items(), DEFAULT_ROLES):
        if kind == "auditor":
            person = auditor
        user = f"'{login}'@'localhost'"
        cursor.execute("SELECT Host FROM mysql.user WHERE User=%s AND Host<>'localhost'", (login,))
        if cursor.fetchall():
            raise RuntimeError(f"Conflicting nonlocal account for {login}.")
        cursor.execute(f"CREATE USER IF NOT EXISTS {user} IDENTIFIED BY %s", (passwords[kind],))
        cursor.execute(f"ALTER USER {user} IDENTIFIED BY %s", (passwords[kind],))
        cursor.execute(f"GRANT '{role}' TO {user}")
        cursor.execute(f"SET DEFAULT ROLE '{role}' TO {user}")
        cursor.execute("INSERT IGNORE INTO SessionIdentity VALUES (%s,%s,%s)", (login, "warehouse" if person is None else "web-app", person))
        cursor.execute("SELECT SystemID,PersonID FROM SessionIdentity WHERE LoginName=%s", (login,))
        if cursor.fetchone() != ("warehouse" if person is None else "web-app", person):
            raise RuntimeError(f"Identity mapping for {login} does not match the provisioned account.")
        if kind == "etl":
            for table in ("WarehouseChange", "SourceIdentity"):
                cursor.execute(f"GRANT SELECT ON {SCHEMA}.{table} TO '{role}'")
            cursor.execute(f"REVOKE IF EXISTS SELECT ON {SCHEMA}.Library FROM '{role}'")
            cursor.execute(f"GRANT SELECT (LibraryID,LibraryName,City) ON {SCHEMA}.Library TO '{role}'")
            continue
        if kind == "auditor":
            for view in ("final_session", "final_rejected_attempts", "final_donation_audit"):
                cursor.execute(f"GRANT SELECT ON {SCHEMA}.{view} TO '{role}'")
            cursor.execute(f"GRANT EXECUTE ON FUNCTION {SCHEMA}.final_person TO '{role}'")
            continue
        for obj in APP_VIEWS:
            cursor.execute(f"GRANT SELECT ON {SCHEMA}.{obj} TO '{role}'")
        cursor.execute(f"GRANT EXECUTE ON FUNCTION {SCHEMA}.final_person TO '{role}'")
        if kind == "patron":
            for view in ("final_active_loans", "final_loanable_copies", "final_active_libraries"):
                cursor.execute(f"GRANT SELECT ON {SCHEMA}.{view} TO '{role}'")
        entry_points = ("final_checkout", "final_return") if kind == "patron" else ("final_donation",)
        for obj in entry_points:
            cursor.execute(f"GRANT EXECUTE ON PROCEDURE {SCHEMA}.{obj} TO '{role}'")


def runtime_privileges(cursor):
    account = f"'{DEFINER}'@'localhost'"
    groups = {
        "INSERT": {"Loan", "Donation", "DonationItem", "DonationReceipt", "DonationRequest", "BookCopy", "Visit", "InventoryAdjustment",
                   "RejectedOperation", "AuditEvent", "WarehouseChange", *(f"{table}History" for table in CORE)},
        "UPDATE": {"Loan", "BookCopy", "Donation", "DonationItem", "DonationRequest", "ChangeSequence"},
    }
    for privilege, tables in groups.items():
        for name in sorted(tables):
            cursor.execute(f"GRANT {privilege} ON {SCHEMA}.{name} TO {account}")
    # The earlier checkout routine requests an exclusive lock on its joined library.
    cursor.execute(f"GRANT UPDATE (LibraryStatus) ON {SCHEMA}.Library TO {account}")
    cursor.execute("SELECT DISTINCT EVENT_OBJECT_TABLE FROM information_schema.triggers WHERE TRIGGER_SCHEMA=DATABASE()")
    for (name,) in cursor.fetchall():
        cursor.execute(f"GRANT TRIGGER ON {SCHEMA}.`{name}` TO {account}")
        cursor.execute(f"GRANT SELECT ON {SCHEMA}.`{name}` TO {account}")
    for kind, routines in {"FUNCTION": ("final_person", "fn_HasRole", "fn_DirectorManagesLibrary"),
                           "PROCEDURE": ("final_donation", "final_checkout", "final_return", "sp_CheckoutCopy", "sp_ReturnCopy",
                                         "sp_RecordVisit", "sp_AdjustInventory", "sp_RegisterBookCopy", "sp_SetLibraryStatus")}.items():
        for name in routines:
            cursor.execute(f"GRANT EXECUTE ON {kind} {SCHEMA}.{name} TO {account}")
    # MySQL 8.0.42 on Windows rejected definer views after replacing schema SELECT
    # with per-table grants. Keep schema reads on the locked account and scope writes.
    cursor.execute(f"GRANT SELECT ON {SCHEMA}.* TO {account}")
    cursor.execute(f"REVOKE IF EXISTS INSERT,UPDATE,EXECUTE,TRIGGER ON {SCHEMA}.* FROM {account}")


def correct_legacy_outbox(cursor):
    # The original seed decided donations before the item quantity was saved.
    # Preserve existing facts and append the missing quantity as an adjustment.
    cursor.execute("START TRANSACTION")
    try:
        cursor.execute("SELECT LastID FROM ChangeSequence WHERE SingletonID=1 FOR UPDATE")
        last = cursor.fetchone()[0]
        cursor.execute("""SELECT d.DonationID,d.ReceivingLibraryID,d.DecidedAt,
                   i.AcceptedQuantity-SUM(c.Quantity) FROM Donation d
            JOIN DonationItem i USING (DonationID)
            JOIN WarehouseChange c ON c.EntityID=d.DonationID AND c.EventType IN ('DONATION_DECIDED','DONATION_CORRECTION')
            WHERE d.DecidedAt IS NOT NULL
            GROUP BY d.DonationID,d.ReceivingLibraryID,d.DecidedAt,i.AcceptedQuantity
            HAVING i.AcceptedQuantity<>SUM(c.Quantity) ORDER BY d.DonationID""")
        corrections = cursor.fetchall()
        for key, library, timestamp, quantity in corrections:
            last += 1
            cursor.execute("INSERT INTO WarehouseChange VALUES (%s,%s,%s,'DONATION_CORRECTION',%s,%s)",
                           (last, timestamp, library, key, quantity))
        cursor.execute("UPDATE ChangeSequence SET LastID=%s WHERE SingletonID=1", (last,))
        cursor.execute("COMMIT")
        logging.info("Legacy donation outbox adjustments count=%s", len(corrections))
    except Exception:
        cursor.execute("ROLLBACK")
        raise


def migrate(cursor, paths, passwords, verify_only=False):
    hardening = ROOT / "final_project/sql/50_hardening.sql"
    files = {path.name: path for path in paths}
    work = [
        ("210-schema", ("sql/50_hardening.sql",), partial(run_sql, cursor, hardening)),
        ("210-history", ("history.py",), partial(install_history, cursor)),
        ("210-donation", ("sql/30_operations.sql",), partial(run_sql, cursor, files["30_operations.sql"], replace=True)),
        ("210-access", ("sql/40_access.sql", "build.py"), None),
        ("210-outbox", ("build.py",), partial(correct_legacy_outbox, cursor)),
    ]
    for name, inputs, action in work:
        checksum = digest([(item, (ROOT / "final_project" / item).read_text(encoding="utf-8")) for item in inputs])
        if verify_only:
            cursor.execute("SELECT StepSHA,Status FROM MigrationJournal WHERE StepName=%s", (name,))
            if cursor.fetchone() != (checksum, "APPLIED"):
                raise RuntimeError(f"Migration checksum or completion mismatch for {name}.")
            continue
        if action is None:
            def access():
                run_sql(cursor, files["40_access.sql"], replace=True)
                provision(cursor, passwords)
                runtime_privileges(cursor)
            action = access
        step(cursor, name, checksum, action)
    cursor.execute("SELECT DonationID FROM final_donation_violations LIMIT 1")
    if cursor.fetchone():
        raise RuntimeError("Donation inventory or receipt invariants failed.")


def build(args):
    sha = release(args)
    files, checksum = manifest()
    passwords = credentials()
    accounts = [DEFINER, *(login for login, _ in ACCOUNTS.values())]
    with connect(os.environ.get("KOHA_ADMIN_USER", "root"), os.environ.get("KOHA_ADMIN_PASSWORD", ""), None) as db:
        with db.cursor(buffered=True) as cursor:
            cursor.execute("SELECT VERSION()")
            logging.info("Build release=%s sha=%s schema=%s mysql=%s python=%s", VERSION, sha, SCHEMA,
                         cursor.fetchone()[0], sys.version.split()[0])
            cursor.execute("SELECT GET_LOCK('koha_lite_final_build',10)")
            if cursor.fetchone()[0] != 1:
                raise RuntimeError("Another build owns the ODS build lock.")
            cursor.execute("SELECT COUNT(*) FROM information_schema.schemata WHERE schema_name=%s", (SCHEMA,))
            exists = bool(cursor.fetchone()[0])
            if exists:
                db.database = SCHEMA
                cursor.execute("SELECT COUNT(*) FROM information_schema.tables WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='BuildRelease'")
                if not cursor.fetchone()[0]:
                    raise RuntimeError("The existing schema has no KOHA-Lite build ledger. Inspect it before attempting recovery.")
                cursor.execute("SELECT Version, ManifestSHA, Status, GitSHA FROM BuildRelease WHERE Version=%s", (VERSION,))
                row = cursor.fetchone()
                if row:
                    if row[1] != checksum or (not args.dev and row[3] != sha):
                        raise RuntimeError("The current release checksum or commit differs from the installation ledger.")
                    if row[2] == "INSTALLED":
                        migrate(cursor, files, passwords, verify_only=True)
                        save_or_verify(cursor, VERSION, accounts, DEFAULT_ROLES)
                        logging.info("BUILD VERIFIED version=%s manifest=%s exit=0", VERSION, checksum)
                        return
                cursor.execute("SELECT Version,Status,GitSHA,ManifestSHA FROM BuildRelease WHERE Version IN (%s,%s)", (PREVIOUS, BOOTSTRAP))
                baselines = {version: (status, commit, digest) for version, status, commit, digest in cursor.fetchall()}
                old = baselines.get(PREVIOUS)
                bootstrap = baselines.get(BOOTSTRAP)
                valid_old = old and old[:2] == ("INSTALLED", PREVIOUS_SHA)
                valid_bootstrap = bootstrap and bootstrap[0] == "INSTALLED" and bootstrap[2] == checksum
                if not (valid_old or valid_bootstrap):
                    raise RuntimeError("Initial schema installation is incomplete. Use a new isolated instance or restore the pre-build backup.")
                if not args.upgrade:
                    raise RuntimeError("An existing installation is ready for upgrade. Stop writers, back it up, and rerun with --upgrade.")
            else:
                cursor.execute(f"CREATE DATABASE {SCHEMA} CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
                db.database = SCHEMA
                cursor.execute("CREATE TABLE BuildRelease (Version VARCHAR(20) PRIMARY KEY, GitSHA CHAR(40) NOT NULL, "
                               "ManifestSHA CHAR(64) NOT NULL, Status ENUM('INSTALLING','INSTALLED') NOT NULL, "
                               "RecordedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
                cursor.execute("INSERT INTO BuildRelease (Version,GitSHA,ManifestSHA,Status) VALUES (%s,%s,%s,'INSTALLING')",
                               (BOOTSTRAP, sha, checksum))
                cursor.execute("CREATE USER IF NOT EXISTS 'koha_final_definer'@'localhost' ACCOUNT LOCK")
                cursor.execute("ALTER USER 'koha_final_definer'@'localhost' ACCOUNT LOCK")
                cursor.execute(f"GRANT SELECT,INSERT,UPDATE,EXECUTE,TRIGGER ON {SCHEMA}.* TO 'koha_final_definer'@'localhost'")
                for path in files:
                    if path.name == "40_access.sql":
                        continue  # This release installs the scoped views after all history tables exist.
                    logging.info("Install %s", path.relative_to(ROOT))
                    run_sql(cursor, path)
                    if path.name == "30_operations.sql":
                        install_history(cursor)
                cursor.execute("INSERT INTO DonationReceipt (DonationID,IssuedAt) SELECT DonationID,DecidedAt FROM Donation WHERE DecidedAt IS NOT NULL")
                cursor.execute("UPDATE BuildRelease SET Status='INSTALLED' WHERE Version=%s", (BOOTSTRAP,))
            cursor.execute("INSERT IGNORE INTO BuildRelease (Version,GitSHA,ManifestSHA,Status) VALUES (%s,%s,%s,'INSTALLING')",
                           (VERSION, sha, checksum))
            install_ledger(cursor)
            migrate(cursor, files, passwords)
            save_or_verify(cursor, VERSION, accounts, DEFAULT_ROLES, save=True)
            cursor.execute("UPDATE BuildRelease SET Status='INSTALLED' WHERE Version=%s", (VERSION,))
            logging.info("BUILD INSTALLED version=%s commit=%s manifest=%s exit=0", VERSION, sha, checksum)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag")
    parser.add_argument("--commit")
    parser.add_argument("--dev", action="store_true")
    parser.add_argument("--upgrade", action="store_true")
    parser.add_argument("--log", type=Path, default=Path("koha-final-build.log"))
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(arguments.log, encoding="utf-8")])
    try:
        build(arguments)
    except (ValueError, RuntimeError, OSError, KeyError, subprocess.CalledProcessError, mysql.connector.Error) as error:
        if isinstance(error, mysql.connector.Error):
            logging.error("Build stopped exit=1 MySQL errno=%s state=%s; see the preceding step.", error.errno, error.sqlstate)
        else:
            logging.error("Build stopped exit=1: %s", error)
        raise SystemExit(1) from None
