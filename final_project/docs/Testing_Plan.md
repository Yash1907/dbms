# KOHA-Lite Final · Testing Plan

Run on a disposable MySQL 8.0 server. Install the final release and set `KOHA_DEMO_PASSWORD` and `KOHA_ETL_PASSWORD` in the shell. `python -m final_project.verify` creates test donations in the ODS and a temporary warehouse/report pair. `python -m final_project.scale` adds synthetic history for repeatable scale tests. Use separate reporting files when switching ODS instances.

| Test | Steps | Expected result |
|---|---|---|
| T01 · Donation and receipt | Submit 3, race two director calls to accept 2, then inspect donation item, copy and receipt. | One committed decision, two linked copies, one receipt and one stale warning. |
| T02 · Audit and rollback | Submit then reject a separate donation with a reason. Send an invalid partial quantity on another donation. Inspect versions and attempts. Try deleting a version. | Rejection includes the reason and no copies. Invalid action retains submitted state and leaves a failed attempt. Trigger prevents deletion. |
| T03 · Entitlements | Connect as a patron. Compare own and another known loan. Try a base table update or legacy procedure. Try an unassigned director action if using a separately provisioned account. | Scoped rows are visible. Direct write, impersonation route and unauthorized decision fail. |
| T04 · Metadata and audit UI | Sign in as donor, open a new workflow, then change roles and inspect a pending donation. Inspect bounds and selectors. Search its ID in Audit Trail. | Forms and constraints match metadata. A selected donation shows state and related events. |
| T05 · Dashboard paging | Pick the fixture date, open a populated metric, then select Next. Compare network page offsets and record IDs. | Metrics match drill-down. Bounded pages return successive rows. |
| T06 · Intraday and reporting | Sweep once, submit a new offer, sweep again, then sweep without changes. Query the read-only reporting file. | Watermark advances once for the new offer. Replay loads zero. Quarterly regional metrics are grouped correctly. |
| T07 · Warning and critical | Retry a terminal action. Then start the web service with an unavailable test port and request the dashboard. | Stale action returns a 409 warning. Database unavailability returns a 503 critical response. |
| T08 · Reproducible build | Fetch release tag and verify expected SHA, install twice, and try verifying with a mismatched SHA. | First run installs, second verifies without duplication, and the mismatch is refused. |
| T09 · Scale | Capture the seed baseline, load 100,000 synthetic loans, update statistics and rerun three queries with `EXPLAIN ANALYZE`. | Captured plans and measurements identify index use, remaining scans and their row counts. |

See `../evidence/` for captured integration checks and query plans. Manual steps without a corresponding capture remain presentation checks. A passing small-data test establishes correctness for that fixture, while timings from one local MySQL instance are illustrative.
