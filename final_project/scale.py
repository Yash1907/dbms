"""Load 100,000 labeled synthetic loans and record measured query plans."""

import argparse
from datetime import date, datetime, time, timedelta, timezone
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter
from zoneinfo import ZoneInfo

from .build import connect

COUNT = 100_000
BATCH = 2_000
LOAN_ID_BASE = 10_000_000


def seed(cursor, day):
    cursor.execute("SELECT COUNT(*) FROM Loan WHERE LoanID BETWEEN %s AND %s", (LOAN_ID_BASE, LOAN_ID_BASE + COUNT - 1))
    previous = cursor.fetchone()[0]
    if previous == COUNT:
        return 0
    origin = datetime.combine(day, time(15), timezone.utc).replace(tzinfo=None)
    for start in range(0, COUNT, BATCH):
        cursor.execute("""INSERT INTO Loan (LoanID,BookCopyID,PatronUserID,CheckoutLibraryID,CheckoutRecordedByUserID,
                CheckoutAt,ReturnLibraryID,ReturnRecordedByUserID,ReturnedAt,LoanStatus)
            WITH digit AS (SELECT 0 AS d UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3
                           UNION ALL SELECT 4 UNION ALL SELECT 5 UNION ALL SELECT 6 UNION ALL SELECT 7
                           UNION ALL SELECT 8 UNION ALL SELECT 9)
            SELECT %s+n, IF(MOD(n,3)=0,4,IF(MOD(n,3)=1,5,6)),1+MOD(n,2),1+MOD(n,3),1+MOD(n,2),
                stamp,1+MOD(n,3),1+MOD(n,2),TIMESTAMPADD(MINUTE,30,stamp),'RETURNED'
            FROM (SELECT n, TIMESTAMPADD(SECOND,MOD(n*37,21600),TIMESTAMPADD(DAY,-MOD(n,360),%s)) AS stamp
                  FROM (SELECT %s+a.d+10*b.d+100*c.d+1000*d.d AS n
                        FROM digit a CROSS JOIN digit b CROSS JOIN digit c CROSS JOIN digit d
                        WHERE d.d<2) sequence) fixture
            WHERE NOT EXISTS (SELECT 1 FROM Loan existing WHERE existing.LoanID=%s+n)""", (LOAN_ID_BASE, origin, start, LOAN_ID_BASE))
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, default=datetime.now(ZoneInfo("America/New_York")).date())
    parser.add_argument("--output", type=Path, default=Path(".build-work/scaled-plans.json"))
    args = parser.parse_args()
    with (connect(os.environ.get("KOHA_ADMIN_USER", "root"), os.environ.get("KOHA_ADMIN_PASSWORD", "")) as db,
          connect("koha_final_director", os.environ["KOHA_DEMO_PASSWORD"]) as director):
        with db.cursor(buffered=True) as cursor, director.cursor(buffered=True) as director_cursor:
            cursor.execute("SELECT VERSION(),COUNT(*) FROM Loan")
            version, before = cursor.fetchone()
            baseline = measure(cursor, director_cursor, args.day) if before < COUNT else None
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
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(f"Measured {after:,} loans. Evidence saved to {args.output}.")


if __name__ == "__main__":
    main()
