"""Test a v2.0.0 to v2.1.0 upgrade on a disposable ODS and warehouse."""

import argparse
import os
from pathlib import Path
import subprocess
import sys

import duckdb

from .app import query
from .build import connect
from .warehouse import sweep


def run(older, artifacts):
    artifacts.mkdir(parents=True, exist_ok=True)
    data = artifacts / "warehouse"
    log = artifacts / "upgrade-build.log"
    results = []
    old_env = dict(os.environ, KOHA_DEMO_PASSWORD=os.environ["KOHA_ETL_PASSWORD"])

    def command(repo, *args, env=None, expected=0):
        output = subprocess.run([sys.executable, "-m", *args], cwd=repo, env=env, capture_output=True, text=True)
        if output.returncode != expected:
            raise AssertionError(output.stdout + output.stderr)
        return output.stdout + output.stderr

    here = Path(__file__).resolve().parents[1]
    old_sha = "3f77d96b3fa338ec993767c6ff73447584669d1d"
    current = ("final_project.build", "--dev", "--log", str(log.resolve()))
    command(older, "final_project.build", "--tag", "v2.0.0", "--commit", old_sha, "--log", str(log.resolve()), env=old_env)
    with connect("koha_final_donor", os.environ["KOHA_ETL_PASSWORD"]) as donor:
        donation = query(donor, "CALL final_donation(NULL,'SUBMIT','{\"library\":1,\"title\":5,\"quantity\":3}')")[0]["DonationID"]
    with connect("koha_final_director", os.environ["KOHA_ETL_PASSWORD"]) as director:
        query(director, "CALL final_donation(%s,'ACCEPT_PARTIAL','{\"quantity\":2,\"reason\":\"SPACE\"}')", (donation,))
    command(older, "final_project.warehouse", "sweep", "--data-dir", str(data.resolve()), env=old_env)

    watched = ("Donation", "DonationItem", "DonationReceipt", "DonationHistory", "BookCopy")
    with connect(os.environ.get("KOHA_ADMIN_USER", "root"), os.environ.get("KOHA_ADMIN_PASSWORD", "")) as admin:
        def snapshot():
            return {table: query(admin, f"SELECT * FROM {table}") for table in watched}
        before = snapshot()
        old_outbox = query(admin, "SELECT * FROM WarehouseChange ORDER BY ChangeID")
        command(here, *current, expected=1)
        # Stop the upgrade late, after DDL has committed. This validates replay and guard behavior.
        query(admin, "CREATE USER 'koha_final_auditor'@'192.0.2.1' ACCOUNT LOCK")
        try:
            text = command(here, *current, "--upgrade", expected=1)
            assert "Conflicting nonlocal account" in text
            state = query(admin, "SELECT Status FROM MigrationJournal WHERE StepName='210-access'")[0]["Status"]
            assert state == "RUNNING"
        finally:
            query(admin, "DROP USER 'koha_final_auditor'@'192.0.2.1'")
        command(here, *current, "--upgrade")
        assert snapshot() == before
        assert query(admin, "SELECT * FROM WarehouseChange ORDER BY ChangeID")[:len(old_outbox)] == old_outbox
        command(here, *current)
        assert snapshot() == before
        results.append("PASS T08 interrupted upgrade resumed; repeat verification preserved populated ODS, receipts and temporal history.")
        changed = "UPDATE MigrationJournal SET StepSHA=%s WHERE StepName='210-access'"
        original = query(admin, "SELECT StepSHA FROM MigrationJournal WHERE StepName='210-access'")[0]["StepSHA"]
        try:
            query(admin, changed, ("0" * 64,))
            assert "Migration checksum or completion mismatch" in command(here, *current, expected=1)
        finally:
            query(admin, changed, (original,))
        try:
            query(admin, "CREATE INDEX verify_drift ON Library(City)")
            assert "drifted" in command(here, *current, expected=1)
        finally:
            query(admin, "DROP INDEX verify_drift ON Library")
        command(here, *current)
        results.append("PASS T08 deployment refused a changed migration checksum and an unmanifested index.")
    changes, watermark = sweep(data)
    with duckdb.connect(str(data / "koha_warehouse.duckdb"), read_only=True) as warehouse:
        assert changes == 1 and warehouse.execute("SELECT COUNT(*) FROM fact_activity").fetchone()[0] == watermark
    assert sweep(data) == (0, watermark)
    results.append("PASS T06 original warehouse facts survived migration; the missing legacy seed quantity loaded once as a correction.")
    output = "\n".join(results) + "\n"
    (artifacts / "upgrade.txt").write_text(output, encoding="utf-8")
    print(output, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("older", type=Path, help="Clean checkout of the v2.0.0 tag.")
    parser.add_argument("--artifacts", type=Path, default=Path(".build-work/upgrade"))
    options = parser.parse_args()
    run(options.older.resolve(), options.artifacts)
