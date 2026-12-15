"""Checksum the installed definitions and journal replayable release steps."""

import hashlib
import json
import logging
import re
from time import perf_counter


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def install_ledger(cursor):
    cursor.execute("""CREATE TABLE IF NOT EXISTS MigrationJournal (
        StepName VARCHAR(80) PRIMARY KEY, StepSHA CHAR(64) NOT NULL,
        Status ENUM('RUNNING','APPLIED') NOT NULL, ElapsedMs INT NULL,
        AppliedAt DATETIME(6) NULL
    )""")
    cursor.execute("""CREATE TABLE IF NOT EXISTS ObjectVersion (
        ReleaseVersion VARCHAR(20) NOT NULL, ObjectKey VARCHAR(250) NOT NULL,
        DefinitionSHA CHAR(64) NOT NULL, PRIMARY KEY (ReleaseVersion,ObjectKey)
    )""")


def step(cursor, name, checksum, operation):
    cursor.execute("SELECT StepSHA,Status FROM MigrationJournal WHERE StepName=%s", (name,))
    current = cursor.fetchone()
    if current and current[0] != checksum:
        raise RuntimeError(f"Migration checksum mismatch for {name}.")
    if current and current[1] == "APPLIED":
        return
    cursor.execute("INSERT IGNORE INTO MigrationJournal (StepName,StepSHA,Status) VALUES (%s,%s,'RUNNING')", (name, checksum))
    started = perf_counter()
    logging.info("Migration start %s", name)
    operation()
    elapsed = round((perf_counter() - started) * 1000)
    cursor.execute("UPDATE MigrationJournal SET Status='APPLIED',AppliedAt=UTC_TIMESTAMP(6),ElapsedMs=%s "
                   "WHERE StepName=%s", (elapsed, name))
    logging.info("Migration applied %s elapsed_ms=%s", name, elapsed)


def installed_objects(cursor, accounts, roles):
    cursor.execute("SELECT TABLE_NAME,TABLE_TYPE FROM information_schema.tables WHERE TABLE_SCHEMA=DATABASE()")
    objects = [("VIEW" if kind == "VIEW" else "TABLE", name, 1) for name, kind in cursor.fetchall()]
    cursor.execute("SELECT ROUTINE_NAME,ROUTINE_TYPE FROM information_schema.routines WHERE ROUTINE_SCHEMA=DATABASE()")
    objects += [(kind, name, 2) for name, kind in cursor.fetchall()]
    cursor.execute("SELECT TRIGGER_NAME FROM information_schema.triggers WHERE TRIGGER_SCHEMA=DATABASE()")
    objects += [("TRIGGER", name, 2) for (name,) in cursor.fetchall()]
    fingerprints = {}
    for kind, name, position in objects:
        identifier = name.replace("`", "``")
        cursor.execute(f"SHOW CREATE {kind} `{identifier}`")
        definition = cursor.fetchone()[position]
        if kind == "TABLE":
            definition = re.sub(r" AUTO_INCREMENT=\d+\b", "", definition)
        fingerprints[f"{kind}:{name}"] = digest(definition)
    for name, host in [(account, "localhost") for account in accounts] + [(role, "%") for role in roles]:
        cursor.execute("SHOW GRANTS FOR %s@%s", (name, host))
        fingerprints[f"GRANTS:{name}@{host}"] = digest(sorted(row[0] for row in cursor.fetchall()))
        cursor.execute("SELECT DEFAULT_ROLE_USER,DEFAULT_ROLE_HOST FROM mysql.default_roles WHERE USER=%s AND HOST=%s "
                       "ORDER BY DEFAULT_ROLE_USER,DEFAULT_ROLE_HOST", (name, host))
        fingerprints[f"DEFAULT_ROLES:{name}@{host}"] = digest(cursor.fetchall())
        cursor.execute("SELECT account_locked,plugin FROM mysql.user WHERE User=%s AND Host=%s", (name, host))
        fingerprints[f"ACCOUNT:{name}@{host}"] = digest(cursor.fetchall())
    for table in ("BusinessRole", "BookCategory", "DonationTransition", "TransitionField", "Indicator", "IndicatorValue"):
        cursor.execute(f"SELECT * FROM {table}")
        fingerprints[f"METADATA:{table}"] = digest(sorted(cursor.fetchall(), key=str))
    return fingerprints


def save_or_verify(cursor, version, accounts, roles, save=False):
    actual = installed_objects(cursor, accounts, roles)
    if save:
        cursor.executemany("INSERT INTO ObjectVersion VALUES (%s,%s,%s) ON DUPLICATE KEY UPDATE "
                           "DefinitionSHA=VALUES(DefinitionSHA)", [(version, name, sha) for name, sha in actual.items()])
    cursor.execute("SELECT ObjectKey,DefinitionSHA FROM ObjectVersion WHERE ReleaseVersion=%s", (version,))
    expected = dict(cursor.fetchall())
    differences = sorted(key for key in actual.keys() | expected.keys() if actual.get(key) != expected.get(key))
    if differences:
        raise RuntimeError(f"Installed definitions or grants drifted: {', '.join(differences)}")
    logging.info("Verified object, grant and reference-data fingerprints count=%s", len(actual))
