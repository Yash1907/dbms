"""Run the final-project integration checks against a disposable installed ODS."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from socket import socket
import tempfile
from unittest.mock import patch
from uuid import uuid4

import duckdb
from mysql.connector import Error

from .app import ZONE, app, query
from .build import connect, demo_password
from .warehouse import REPORT_SQL, sweep


def verify():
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

    with (connect("koha_final_donor", demo_password("donor")) as donor,
          connect("koha_final_director", demo_password("director")) as director,
          connect("koha_final_patron", demo_password("patron")) as patron,
          connect("koha_final_auditor", demo_password("auditor")) as auditor,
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
        require(not query(director, "SELECT EventID FROM final_donation_audit WHERE DonationID=%s", (other_library,)),
                "T03 director audit view omits unassigned libraries")
        query(admin, "INSERT INTO Donation (DonorUserID,ReceivingLibraryID) VALUES (1,1)")
        other_donor_id = query(admin, "SELECT LAST_INSERT_ID() AS id")[0]["id"]
        query(admin, "INSERT INTO DonationItem (DonationID,BookTitleID,OfferedQuantity) VALUES (%s,5,1)", (other_donor_id,))
        require(not query(donor, "SELECT EventID FROM final_donation_audit WHERE DonationID=%s", (other_donor_id,))
                and bool(query(director, "SELECT EventID FROM final_donation_audit WHERE DonationID=%s", (other_donor_id,))),
                "T03 visible donation audit is scoped to its owner and assigned director")
        fail(director, "SELECT Email FROM UserAccount", (), 1142)
        fail(auditor, "SELECT RequestedData FROM RejectedOperation", (), 1142)
        fail(auditor, "SELECT Email FROM UserAccountHistory", (), 1142)
        fail(donor, "CALL final_donation(40000000,'ACCEPT',%s)", ('{"reason":"SPACE"}',), 31001)
        require(bool(query(auditor, "SELECT AttemptID FROM final_rejected_attempts WHERE DonationID=40000000")),
                "T03 auditor can review unlinked failures without seeing raw payloads or contact fields")
        require({row["RoleCode"] for row in query(auditor, "SELECT * FROM final_session")} == {"AUDITOR"},
                "T03 separate auditor session is provisioned")
        auditor_id = query(auditor, "SELECT PersonID FROM final_session")[0]["PersonID"]
        try:
            query(admin, "UPDATE UserAccount SET IsActive=FALSE WHERE UserID=%s", (auditor_id,))
            require(not query(auditor, "SELECT * FROM final_rejected_attempts"),
                    "T03 inactive auditor cannot read attempts through direct SQL")
            snapshot = query(admin, "SELECT ActorPersonID,ActorSystemID FROM UserAccountHistory WHERE UserID=%s ORDER BY VersionID DESC LIMIT 1", (auditor_id,))
            require(snapshot == [{"ActorPersonID": None, "ActorSystemID": "maintenance"}],
                    "T02 maintenance edits are attributed to the maintenance session")
        finally:
            query(admin, "UPDATE UserAccount SET IsActive=TRUE WHERE UserID=%s", (auditor_id,))
        require(not query(admin, "SELECT DonationID FROM final_donation_violations"),
                "T01 installed donation rows satisfy quantity, receipt and inventory invariants")
        query(admin, "CALL sp_RecordVisit(1,1,1,NULL,@verified_visit)")
        require(bool(query(admin, "SELECT VersionID FROM VisitHistory WHERE VisitID=@verified_visit")),
                "T02 database-side visit creates a matching immutable history record")
        old_role = query(admin, "SELECT UserID FROM UserRole WHERE UserID=6 AND RoleCode='PATRON'")
        if old_role:
            query(admin, "DELETE FROM UserRole WHERE UserID=6 AND RoleCode='PATRON'")
            try:
                latest = query(admin, "SELECT Operation FROM UserRoleHistory WHERE UserID=6 AND RoleCode='PATRON' ORDER BY VersionID DESC LIMIT 1")
                require(latest == [{"Operation": "DELETE"}], "T02 revocation preserves a temporal deletion record")
            finally:
                query(admin, "INSERT INTO UserRole (UserID,RoleCode) VALUES (6,'PATRON')")

        keyed = json.dumps({"library": 1, "title": 5, "quantity": 3, "_requestKey": str(uuid4())})
        first = query(donor, "CALL final_donation(NULL,'SUBMIT',%s)", (keyed,))[0]["DonationID"]
        require(query(donor, "CALL final_donation(NULL,'SUBMIT',%s)", (keyed,))[0]["DonationID"] == first,
                "T01 a retried offer returns the existing donation")
        require(not query(admin, "SELECT DonationID FROM DonationReceipt WHERE DonationID=%s", (first,)),
                "T01 submitted donations have no receipt")
        query(director, "CALL final_donation(%s,'ACCEPT',%s)", (first, '{"reason":"COLLECTION"}'))
        require(query(admin, "SELECT AcceptedQuantity FROM DonationItem WHERE DonationID=%s", (first,))[0]["AcceptedQuantity"] == 3,
                "T01 accepting all records all three copies")

        injected = submit(donor)
        tracked = ("BookCopy", "DonationReceipt", "DonationHistory", "DonationItemHistory", "BookCopyHistory", "WarehouseChange")
        def counts():
            return [query(admin, f"SELECT COUNT(*) AS n FROM {table}")[0]["n"] for table in tracked]
        before = counts()
        query(admin, "CREATE TRIGGER verify_force_receipt_failure BEFORE INSERT ON DonationReceipt FOR EACH ROW "
                     "SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=31999, MESSAGE_TEXT='Verification: simulated receipt write failure'")
        try:
            fail(director, "CALL final_donation(%s,'ACCEPT',%s)", (injected, '{"reason":"SPACE"}'), 31999)
        finally:
            query(admin, "DROP TRIGGER verify_force_receipt_failure")
        require(counts() == before and query(admin, "SELECT DonationStatus FROM Donation WHERE DonationID=%s", (injected,))[0]["DonationStatus"] == "SUBMITTED"
                and bool(query(auditor, "SELECT AttemptID FROM final_rejected_attempts WHERE DonationID=%s AND ErrorNumber=31999", (injected,))),
                "T02 late receipt failure rolls back inventory, histories and outbox while retaining the rejection")

        partial = submit(donor)
        fail(director, "CALL final_donation(%s,'ACCEPT_PARTIAL',%s)", (partial, '{"reason":"SPACE","quantity":3}'), 31002)
        unchanged = query(admin, "SELECT DonationStatus FROM Donation WHERE DonationID=%s", (partial,))[0]["DonationStatus"]
        attempt = query(admin, "SELECT Reason,PersonID FROM RejectedOperation WHERE DonationID=%s", (partial,))
        require(unchanged == "SUBMITTED" and attempt[0]["PersonID"] == 3, "T02 invalid action rolls back and its warning persists")
        def decide():
            with connect("koha_final_director", demo_password("director")) as parallel:
                for attempt in range(3):
                    try:
                        query(parallel, "CALL final_donation(%s,'ACCEPT_PARTIAL',%s)", (partial, '{"reason":"SPACE","quantity":2}'))
                        return "saved"
                    except Error as error:
                        if error.errno == 31003:
                            return "stale"
                        if error.errno not in (1205, 1213) or attempt == 2:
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
            encoded = base64.b64encode(f"{login}:{demo_password(login.rsplit('_', 1)[1])}".encode()).decode()
            return {"Authorization": f"Basic {encoded}", "X-Koha-Request": "web"}

        director_headers = headers("koha_final_director")
        with app.test_client() as client:
            response = client.get("/api/workflow", headers=headers("koha_final_donor"))
            require(response.status_code == 200 and response.json["actions"][0]["fields"][2]["MaxInteger"] == 100,
                    "T04 workflow API emits fields and numeric limits from metadata")
            donor_headers = headers("koha_final_donor")
            query(admin, "UPDATE Indicator SET MaxInteger=2 WHERE IndicatorCode='quantity'")
            try:
                response = client.get("/api/workflow", headers=donor_headers)
                denied = client.post("/api/workflow", headers=donor_headers,
                                     json={"action": "SUBMIT", "fields": {"library": 1, "title": 5, "quantity": 3}})
                require(response.json["actions"][0]["fields"][2]["MaxInteger"] == 2 and denied.status_code == 400,
                        "T04 one metadata update changes the generated form and enforces the limit in MySQL")
            finally:
                query(admin, "UPDATE Indicator SET MaxInteger=100 WHERE IndicatorCode='quantity'")
            response = client.get(f"/api/audit?id={rejected}&limit=1", headers=director_headers)
            require(response.status_code == 200 and len(response.json["rows"]) == 1 and response.json["hasNext"], "T04 audit API paginates")
            today = datetime.now(ZONE).date()
            response = client.get(f"/api/dashboard?day={today}", headers=director_headers)
            require(response.status_code == 200 and next(item for item in response.json["metrics"] if item["key"] == "decisions")["count"] >= 2,
                    "T05 dashboard counts actual ODS decisions by Eastern day")
            page1 = client.get(f"/api/decisions?day={today}&limit=1", headers=director_headers).json
            page2 = client.get(f"/api/decisions?day={today}&limit=1&offset=1", headers=director_headers).json
            require(page1["hasNext"] and page1["rows"][0]["DonationID"] != page2["rows"][0]["DonationID"], "T05 SQL pages of one row differ")
            counts = client.get(f"/api/dashboard?day={today}", headers=director_headers).json["metrics"]
            for item in counts:
                total = 0
                while True:
                    listing = client.get(f"/api/{item['key']}?day={today}&limit=25&offset={total}", headers=director_headers).json
                    total += len(listing["rows"])
                    if not listing["hasNext"]:
                        break
                require(total == item["count"], f"T05 {item['key']} count reconciles to all its scoped pages")
            empty = client.get("/api/checkouts?day=1900-01-01&limit=1", headers=director_headers).json
            invalid = client.get("/api/checkouts?offset=-1", headers=director_headers)
            require(empty["rows"] == [] and not empty["hasNext"] and invalid.status_code == 400,
                    "T05 empty and invalid pages return appropriate results")
            response = client.post("/api/workflow", headers=director_headers, json={"id": partial, "action": "REJECT", "fields": {"reason": "SPACE"}})
            require(response.status_code == 409 and response.json["level"] == "warning", "T07 stale workflow returns a retry warning")
            malformed = client.post("/api/workflow", headers=director_headers, content_type="application/json", data="{")
            require(malformed.status_code == 400 and malformed.json["code"] == "invalid_json", "T07 malformed JSON returns a structured warning")
            patron_headers = headers("koha_final_patron")
            origin = query(admin, "SELECT CurrentLibraryID FROM BookCopy WHERE BookCopyID=4")[0]["CurrentLibraryID"]
            destination = 2 if origin == 1 else 1
            checkout = client.post("/api/checkout", headers=patron_headers, json={"copy": 4, "library": origin})
            require(checkout.status_code == 200, "T05 patron checks out an available copy through the API")
            loan = checkout.json["LoanID"]
            returned = client.post("/api/return", headers=patron_headers, json={"loan": loan, "library": destination})
            repeat = client.post("/api/return", headers=patron_headers, json={"loan": loan, "library": destination})
            require(returned.status_code == 200 and repeat.status_code == 409 and repeat.json["code"] == "retry"
                    and query(admin, "SELECT CurrentLibraryID FROM BookCopy WHERE BookCopyID=4")[0]["CurrentLibraryID"] == destination,
                    "T05 cross-library return updates the ODS and a duplicate is a retry warning")
            with patch("final_project.app.connect", side_effect=Error(msg="Database unavailable", errno=2003)):
                response = client.get("/api/dashboard", headers=director_headers)
            require(response.status_code == 503 and response.json["level"] == "critical", "T07 simulated database outage returns a critical response")

        directory = Path(folder)
        def fail_at(stage):
            def intercept(actual):
                if stage == actual:
                    raise RuntimeError(stage)
            return intercept
        def failed_sweep(stage):
            try:
                sweep(directory, checkpoint_hook=fail_at(stage))
            except RuntimeError as error:
                if str(error) == stage:
                    return
                raise
            raise AssertionError(f"Expected a simulated interruption at {stage}")
        failed_sweep("before_batch_commit")
        with duckdb.connect(str(directory / "koha_warehouse.duckdb"), read_only=True) as facts:
            require(facts.execute("SELECT last_id FROM load_checkpoint").fetchone()[0] == 0
                    and facts.execute("SELECT COUNT(*) FROM fact_activity").fetchone()[0] == 0,
                    "T06 interrupted fact write rolls back rows and watermark together")
        first, cursor1 = sweep(directory)
        submit(donor)
        second, cursor2 = sweep(directory)
        third, cursor3 = sweep(directory)
        require(first > 0 and second == 1 and third == 0 and cursor3 == cursor2 == cursor1 + 1, "T06 warehouse sweep is incremental and replay-safe")
        submit(donor)
        failed_sweep("before_report")
        delta, cursor4 = sweep(directory)
        require(delta == 0 and cursor4 == cursor3 + 1, "T06 report refresh resumes after the fact commit without replay")
        source = query(admin, "SELECT SourceID FROM SourceIdentity WHERE SingletonID=1")[0]["SourceID"]
        try:
            query(admin, "UPDATE SourceIdentity SET SourceID=%s WHERE SingletonID=1", (str(uuid4()),))
            try:
                sweep(directory)
            except RuntimeError as error:
                require("different ODS" in str(error), "T06 warehouse refuses a different source with an overlapping watermark")
            else:
                raise AssertionError("A warehouse accepted a different source")
        finally:
            query(admin, "UPDATE SourceIdentity SET SourceID=%s WHERE SingletonID=1", (source,))
        with duckdb.connect(str(directory / "koha_reporting.duckdb"), read_only=True) as report:
            require(report.execute(REPORT_SQL).fetchall() == expected_report(admin),
                    "T06 independent operational records reconcile exactly to the regional quarterly report")
        require(not query(admin, "SELECT DonationID FROM final_donation_violations"),
                "T01 final invariant check passes for all decisions and failures")
        with app.test_client() as client:
            # A bound socket with no MySQL listener gives a real local connection failure.
            with socket() as probe:
                probe.bind(("127.0.0.1", 0))
                with patch.dict(os.environ, {"KOHA_DB_PORT": str(probe.getsockname()[1])}):
                    result = client.get("/api/dashboard", headers=director_headers)
                require(result.status_code == 503 and result.json["code"] == "service_failure",
                        "T07 unavailable local MySQL socket produces a critical response")
    return checks


def expected_report(admin):
    records = query(admin, """SELECT City,EventAt,Metric,Quantity FROM (
        SELECT CheckoutLibraryID LibraryID,CheckoutAt EventAt,0 Metric,1 Quantity FROM Loan
        UNION ALL SELECT ReturnLibraryID,ReturnedAt,1,1 FROM Loan WHERE ReturnedAt IS NOT NULL
        UNION ALL SELECT LibraryID,VisitedAt,2,1 FROM Visit
        UNION ALL SELECT ReceivingLibraryID,SubmittedAt,3,1 FROM Donation
        UNION ALL SELECT ReceivingLibraryID,DecidedAt,4,AcceptedQuantity
            FROM Donation JOIN DonationItem USING (DonationID) WHERE DecidedAt IS NOT NULL
        ) event JOIN Library USING (LibraryID)""")
    totals = {}
    for row in records:
        local = row["EventAt"].replace(tzinfo=timezone.utc).astimezone(ZONE)
        quarter = local.date().replace(month=((local.month - 1) // 3) * 3 + 1, day=1)
        values = totals.setdefault((quarter, row["City"]), [0] * 6)
        values[row["Metric"]] += 1
        if row["Metric"] == 4:
            values[5] += row["Quantity"]
    return [(*key, *totals[key]) for key in sorted(totals)]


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
