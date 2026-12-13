"""Load 100,000 labeled synthetic loans and record measured query plans."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
import json
import os
from pathlib import Path
from statistics import median
import tempfile
from time import perf_counter, sleep
from zoneinfo import ZoneInfo
from uuid import uuid4
from mysql.connector import Error

from .app import app, query
from .build import connect, demo_password
from .warehouse import sweep

COUNT = 100_000
BATCH = 2_000
LOAN_ID_BASE = 10_000_000
FIXTURE_BASE = 20_000


def fixture(cursor, origin):
    cursor.executemany("INSERT IGNORE INTO UserAccount (UserID,DisplayName,Email) VALUES (%s,%s,%s)",
                       [(FIXTURE_BASE+i, f"Scale patron {i}", f"scale-patron-{i}@example.test") for i in range(180)])
    cursor.executemany("INSERT IGNORE INTO BookTitle (BookTitleID,Title,AuthorName,CategoryID) VALUES (%s,%s,'Scale fixture',%s)",
                       [(FIXTURE_BASE+i, f"Scale title {i}", 1+i%5) for i in range(60)])
    cursor.executemany("INSERT IGNORE INTO BookCopy (BookCopyID,BookTitleID,CurrentLibraryID,RegistrationSource,RegisteredByUserID) "
                       "VALUES (%s,%s,%s,'DIRECT',3)",
                       [(FIXTURE_BASE+i, FIXTURE_BASE+i%60, 1+i%3) for i in range(360)])
    for index in range(120):
        donation = FIXTURE_BASE + index
        cursor.execute("SELECT DonationID FROM Donation WHERE DonationID=%s", (donation,))
        if cursor.fetchone():
            continue
        cursor.execute("START TRANSACTION")
        try:
            cursor.execute("INSERT INTO Donation (DonationID,DonorUserID,ReceivingLibraryID,SubmittedAt) VALUES (%s,%s,%s,%s)",
                           (donation, FIXTURE_BASE+index, 1+index%3, origin - timedelta(days=index%30)))
            cursor.execute("INSERT INTO DonationItem (DonationID,BookTitleID,OfferedQuantity) VALUES (%s,%s,%s)",
                           (donation, FIXTURE_BASE+index%60, 1+index%7))
            cursor.execute("COMMIT")
        except Exception:
            cursor.execute("ROLLBACK")
            raise


def seed(cursor, day):
    cursor.execute("SELECT COUNT(*) FROM Loan WHERE LoanID BETWEEN %s AND %s", (LOAN_ID_BASE, LOAN_ID_BASE + COUNT - 1))
    previous = cursor.fetchone()[0]
    if previous == COUNT:
        return 0
    origin = datetime.combine(day, time(15), timezone.utc).replace(tzinfo=None)
    fixture(cursor, origin)
    for start in range(0, COUNT, BATCH):
        cursor.execute("""INSERT INTO Loan (LoanID,BookCopyID,PatronUserID,CheckoutLibraryID,CheckoutRecordedByUserID,
                CheckoutAt,ReturnLibraryID,ReturnRecordedByUserID,ReturnedAt,LoanStatus)
            WITH digit AS (SELECT 0 AS d UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3
                           UNION ALL SELECT 4 UNION ALL SELECT 5 UNION ALL SELECT 6 UNION ALL SELECT 7
                           UNION ALL SELECT 8 UNION ALL SELECT 9)
            SELECT %s+n,%s+copy_offset,%s+MOD(n+FLOOR(n/360),180),1+MOD(copy_offset,3),3,
                stamp,1+MOD(copy_offset+FLOOR(n/1000),3),3,TIMESTAMPADD(MINUTE,30,stamp),'RETURNED'
            FROM (SELECT n, MOD(n+FLOOR(n/360),360) AS copy_offset,
                  TIMESTAMPADD(SECOND,MOD(n*37,21600),TIMESTAMPADD(DAY,-MOD(n,360),%s)) AS stamp
                  FROM (SELECT %s+a.d+10*b.d+100*c.d+1000*d.d AS n
                        FROM digit a CROSS JOIN digit b CROSS JOIN digit c CROSS JOIN digit d
                        WHERE d.d<2) sequence) fixture
            WHERE NOT EXISTS (SELECT 1 FROM Loan existing WHERE existing.LoanID=%s+n)""",
                       (LOAN_ID_BASE, FIXTURE_BASE, FIXTURE_BASE, origin, start, LOAN_ID_BASE))
    return COUNT - previous


def measure(admin, director, day):
    start, end = (datetime.combine(day + timedelta(days=delta), time.min, ZoneInfo("America/New_York"))
                  .astimezone(timezone.utc).replace(tzinfo=None) for delta in (0, 1))
    queries = {
        "available_catalog": ("SELECT * FROM vw_AvailableCatalog WHERE LibraryID=1 ORDER BY Title", ()),
        "daily_drilldown_12_rows_offset_12": ("SELECT LoanID,Title,CheckoutLibraryID,CheckoutAt,LoanStatus FROM final_checkouts "
                                             "WHERE CheckoutAt>=%s AND CheckoutAt<%s "
                                             "ORDER BY CheckoutAt DESC,LoanID DESC LIMIT 12 OFFSET 12", (start, end)),
        "title_demand": ("SELECT cp.BookTitleID,COUNT(DISTINCT l.PatronUserID) patrons,COUNT(*) checkouts "
                         "FROM Loan l JOIN BookCopy cp USING (BookCopyID) WHERE CheckoutLibraryID=1 "
                         "AND CheckoutAt>=%s AND CheckoutAt<%s GROUP BY cp.BookTitleID ORDER BY patrons DESC",
                         (start - timedelta(days=30), end)),
    }
    evidence = {}
    for name, (sql, params) in queries.items():
        cursor = director if name.startswith("daily_drilldown") else admin
        timings = []
        for _ in range(5):
            before = perf_counter()
            cursor.execute(sql, params)
            rows = cursor.fetchall()
            timings.append(round((perf_counter() - before) * 1000, 3))
        explain_sql = sql
        if cursor is director:
            # MySQL denies EXPLAIN on a definer view to users without underlying table privileges.
            # Expand the checkout side for the fixed workshop director (libraries 1 and 2).
            explain_sql = ("SELECT l.LoanID,t.Title,l.CheckoutLibraryID,l.CheckoutAt,l.LoanStatus FROM Loan l "
                           "JOIN BookCopy c ON c.BookCopyID=l.BookCopyID JOIN BookTitle t ON t.BookTitleID=c.BookTitleID "
                           "WHERE l.CheckoutLibraryID IN (1,2) AND l.CheckoutAt>=%s AND l.CheckoutAt<%s "
                           "ORDER BY l.CheckoutAt DESC,l.LoanID DESC LIMIT 12 OFFSET 12")
        admin.execute(f"EXPLAIN ANALYZE {explain_sql}", params)
        evidence[name] = {"rows_returned": len(rows), "median_client_ms": median(timings), "samples_ms": timings,
                          "plan_scope": "expanded demo director checkout scope" if cursor is director else "direct query",
                          "plan": admin.fetchone()[0].strip()}
    return evidence


def service_metrics(day):
    login = f"koha_final_director:{demo_password('director')}"
    headers = {"Authorization": "Basic " + base64.b64encode(login.encode()).decode()}
    data = {}
    with app.test_client() as client:
        for name, path in {"dashboard": f"dashboard?day={day}", "first_page": f"checkouts?day={day}&limit=12",
                           "deep_page": f"checkouts?day={day}&limit=12&offset=100", "audit": "audit?id=1&limit=12"}.items():
            times = []
            for _ in range(5):
                started = perf_counter()
                response = client.get(f"/api/{path}", headers=headers)
                if response.status_code != 200:
                    raise RuntimeError(f"Benchmark {name} returned HTTP {response.status_code}.")
                times.append(round((perf_counter() - started) * 1000, 3))
            data[name] = {"samples_ms": times, "median_ms": median(times)}
    return data


def concurrent_offers():
    def submit(index):
        with connect("koha_final_donor", demo_password("donor")) as donor:
            payload = json.dumps({"library": 1, "title": 5, "quantity": 1, "_requestKey": str(uuid4())})
            start = perf_counter()
            for attempt in range(6):
                try:
                    query(donor, "CALL final_donation(NULL,'SUBMIT',%s)", (payload,))
                    return round((perf_counter() - start) * 1000, 3), attempt
                except Error as error:
                    if error.errno not in (1205, 1213) or attempt == 5:
                        raise
                    sleep(.025 * (attempt + 1) + .008 * index)
    with ThreadPoolExecutor(max_workers=4) as pool:
        runs = list(pool.map(submit, range(12)))
    samples, retries = zip(*runs)
    return {"workers": 4, "operations": len(samples), "retries": sum(retries),
            "median_ms": median(samples), "max_ms": max(samples), "samples_ms": samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, default=datetime.now(ZoneInfo("America/New_York")).date())
    parser.add_argument("--output", type=Path, default=Path(".build-work/scaled-plans.json"))
    parser.add_argument("--baseline-evidence", type=Path, help="Retain the pre-seed measurements when repeating on the same fixture.")
    args = parser.parse_args()
    with (connect(os.environ.get("KOHA_ADMIN_USER", "root"), os.environ.get("KOHA_ADMIN_PASSWORD", "")) as db,
          connect("koha_final_director", demo_password("director")) as director):
        with db.cursor(buffered=True) as cursor, director.cursor(buffered=True) as director_cursor:
            cursor.execute("SELECT VERSION(),COUNT(*) FROM Loan")
            version, before = cursor.fetchone()
            baseline = measure(cursor, director_cursor, args.day) if before < COUNT else None
            counts_before = before
            if baseline is None and args.baseline_evidence:
                prior = json.loads(args.baseline_evidence.read_text(encoding="utf-8"))
                if prior["day_et"] != args.day.isoformat() or prior["mysql"] != version:
                    raise ValueError("The baseline evidence refers to a different server version or fixture date.")
                baseline = prior["baseline"]
                counts_before = prior["loan_rows_before"]
            started = perf_counter()
            loaded = seed(cursor, args.day)
            seconds = round(perf_counter() - started, 3)
            cursor.execute("ANALYZE TABLE Loan, BookCopy")
            cursor.fetchall()
            cursor.execute("SELECT COUNT(*) FROM Loan")
            after = cursor.fetchone()[0]
            results = {"mysql": version, "day_et": args.day.isoformat(), "loan_rows_before": before,
                       "synthetic_rows_loaded": loaded, "seed_seconds": seconds, "loan_rows_after": after,
                       "baseline": baseline, "scaled": measure(cursor, director_cursor, args.day)}
            results["baseline_loan_rows"] = counts_before
            cursor.execute("SELECT COUNT(DISTINCT BookCopyID),COUNT(DISTINCT PatronUserID),COUNT(DISTINCT CheckoutLibraryID) FROM Loan")
            copies, users, libraries = cursor.fetchone()
            results["distribution"] = {"loan_copies": copies, "loan_patrons": users, "checkout_libraries": libraries}
            cursor.execute("SELECT table_name,data_length,index_length FROM information_schema.tables WHERE table_schema=DATABASE() "
                           "AND LOWER(table_name) IN ('loan','loanhistory','warehousechange') ORDER BY table_name")
            results["allocated_bytes"] = cursor.fetchall()
    results["service"] = service_metrics(args.day)
    with tempfile.TemporaryDirectory() as directory:
        for label in ("initial", "no_change"):
            started = perf_counter()
            count, watermark = sweep(Path(directory))
            results[f"warehouse_{label}"] = {"changes": count, "watermark": watermark, "seconds": round(perf_counter() - started, 3)}
        results["concurrent_donation_writes"] = concurrent_offers()
        started = perf_counter()
        count, watermark = sweep(Path(directory))
        results["warehouse_incremental"] = {"changes": count, "watermark": watermark, "seconds": round(perf_counter() - started, 3)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(f"Measured {after:,} loans. Evidence saved to {args.output}.")


if __name__ == "__main__":
    main()
