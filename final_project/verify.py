"""Run the final-project integration checks against a disposable installed ODS."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

import duckdb
from mysql.connector import Error

from .app import ZONE, app, query
from .build import connect
from .warehouse import REPORT_SQL, sweep


def verify():
    password = os.environ["KOHA_DEMO_PASSWORD"]
    checks = []

    def require(condition, check):
        if not condition:
            raise AssertionError(check)
        checks.append(check)

    def submit(donor, library=1):
        return query(donor, "CALL final_donation(NULL,'SUBMIT',%s)", (json.dumps({"library": library, "title": 5, "quantity": 3}),))[0]["DonationID"]

    def fail(db, sql, args, code):
        try:
            query(db, sql, args)
        except Error as error:
            if error.errno == code:
                return
            raise
        raise AssertionError(f"Expected database error {code}")

    with (connect("koha_final_donor", password) as donor,
          connect("koha_final_director", password) as director,
          connect("koha_final_patron", password) as patron,
          connect(os.environ.get("KOHA_ADMIN_USER", "root"), os.environ.get("KOHA_ADMIN_PASSWORD", "")) as admin,
          tempfile.TemporaryDirectory(dir=Path(".build-work").resolve()) as folder):
        require(query(patron, "SELECT PersonID FROM final_session")[0]["PersonID"] == 1, "T03 session identity binds to the patron")
        require(not query(patron, "SELECT LoanID FROM final_loan_scope WHERE LoanID=2"), "T03 patron cannot see another patron’s known loan")
        fail(patron, "UPDATE BookCopy SET CopyStatus='LOST' WHERE BookCopyID=1", (), 1142)
        fail(patron, "CALL sp_CheckoutCopy(3,2,1,2,NULL,@id)", (), 1370)
        require(True, "T03 direct DML and legacy self-asserted procedures denied")
        other_library = submit(donor, 3)
        fail(director, "CALL final_donation(%s,'REJECT',%s)", (other_library, '{"reason":"SPACE"}'), 31001)
        require(not query(director, "SELECT DonationID FROM final_donation_scope WHERE DonationID=%s", (other_library,)),
                "T03 director cannot read or decide an unassigned library's donation")

        partial = submit(donor)
        fail(director, "CALL final_donation(%s,'ACCEPT_PARTIAL',%s)", (partial, '{"reason":"SPACE","quantity":3}'), 31002)
        unchanged = query(admin, "SELECT DonationStatus FROM Donation WHERE DonationID=%s", (partial,))[0]["DonationStatus"]
        attempt = query(admin, "SELECT Reason,PersonID FROM RejectedOperation WHERE DonationID=%s", (partial,))
        require(unchanged == "SUBMITTED" and attempt[0]["PersonID"] == 3, "T02 invalid action rolls back and its warning persists")
        def decide():
            with connect("koha_final_director", password) as parallel:
                try:
                    query(parallel, "CALL final_donation(%s,'ACCEPT_PARTIAL',%s)", (partial, '{"reason":"SPACE","quantity":2}'))
                    return "saved"
                except Error as error:
                    if error.errno == 31003:
                        return "stale"
                    raise
        with ThreadPoolExecutor(max_workers=2) as threads:
            results = list(threads.map(lambda _: decide(), range(2)))
        row = query(admin, "SELECT AcceptedQuantity,COUNT(BookCopyID) AS copies FROM DonationItem LEFT JOIN BookCopy USING(DonationItemID) "
                           "WHERE DonationID=%s GROUP BY AcceptedQuantity", (partial,))[0]
        require(sorted(results) == ["saved", "stale"] and row == {"AcceptedQuantity": 2, "copies": 2}, "T01 concurrent decisions commit two copies once")
        require(len(query(admin, "SELECT * FROM DonationReceipt WHERE DonationID=%s", (partial,))) == 1, "T01 decision has exactly one owner-keyed receipt")

        rejected = submit(donor)
        query(director, "CALL final_donation(%s,'REJECT',%s)", (rejected, '{"reason":"CONDITION","note":"Water damage"}'))
        versions = query(admin, "SELECT DonationStatus,DecisionNote,ValidTo FROM DonationVersions WHERE DonationID=%s ORDER BY VersionID", (rejected,))
        require([r["DonationStatus"] for r in versions] == ["SUBMITTED", "REJECTED"] and versions[0]["ValidTo"] is not None
                and "Water damage" in versions[1]["DecisionNote"], "T02 temporal history captures business rejection and reason")
        require(not query(admin, "SELECT BookCopyID FROM BookCopy JOIN DonationItem USING (DonationItemID) WHERE DonationID=%s", (rejected,)),
                "T02 a rejected offer creates zero copies")
        fail(admin, "DELETE FROM DonationHistory WHERE DonationID=%s", (rejected,), 31001)
        require(True, "T02 temporal versions are append-only")

        def headers(login):
            encoded = base64.b64encode(f"{login}:{password}".encode()).decode()
            return {"Authorization": f"Basic {encoded}", "X-Koha-Request": "web"}

        director_headers = headers("koha_final_director")
        with app.test_client() as client:
            response = client.get("/api/workflow", headers=headers("koha_final_donor"))
            require(response.status_code == 200 and response.json["actions"][0]["fields"][2]["MaxInteger"] == 100,
                    "T04 workflow API emits fields and numeric limits from metadata")
            response = client.get(f"/api/audit?id={rejected}&limit=1", headers=director_headers)
            require(response.status_code == 200 and len(response.json["rows"]) == 1 and response.json["hasNext"], "T04 audit API paginates")
            today = datetime.now(ZONE).date()
            response = client.get(f"/api/dashboard?day={today}", headers=director_headers)
            require(response.status_code == 200 and next(item for item in response.json["metrics"] if item["key"] == "decisions")["count"] >= 2,
                    "T05 dashboard counts actual ODS decisions by Eastern day")
            page1 = client.get(f"/api/decisions?day={today}&limit=1", headers=director_headers).json
            page2 = client.get(f"/api/decisions?day={today}&limit=1&offset=1", headers=director_headers).json
            require(page1["hasNext"] and page1["rows"][0]["DonationID"] != page2["rows"][0]["DonationID"], "T05 SQL pages of one row differ")
            response = client.post("/api/workflow", headers=director_headers, json={"id": partial, "action": "REJECT", "fields": {"reason": "SPACE"}})
            require(response.status_code == 409 and response.json["level"] == "warning", "T07 stale workflow returns a retry warning")
            with patch("final_project.app.connect", side_effect=Error(msg="Database unavailable", errno=2003)):
                response = client.get("/api/dashboard", headers=director_headers)
            require(response.status_code == 503 and response.json["level"] == "critical", "T07 simulated database outage returns a critical response")

        directory = Path(folder)
        first, cursor1 = sweep(directory, batch_size=17 if os.environ.get("KOHA_TEST_SMALL_BATCHES") else 5000)
        submit(donor)
        second, cursor2 = sweep(directory)
        third, cursor3 = sweep(directory)
        require(first > 0 and second == 1 and third == 0 and cursor3 == cursor2 == cursor1 + 1, "T06 warehouse sweep is incremental and replay-safe")
        with duckdb.connect(str(directory / "koha_reporting.duckdb"), read_only=True) as report:
            require(bool(report.execute(REPORT_SQL).fetchall()), "T06 reporting file independently serves a quarterly regional pull")
    return checks


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    Path(".build-work").mkdir(exist_ok=True)
    results = verify()
    output = "\n".join(f"PASS {result}" for result in results) + "\n"
    print(output, end="")
    if options.output:
        options.output.parent.mkdir(parents=True, exist_ok=True)
        options.output.write_text(output, encoding="utf-8")
