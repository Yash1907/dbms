# KOHA-Lite Final · Testing Plan

Run on a disposable MySQL 8.0 server. Install the final release with the five account passwords specified in the README. `python -m final_project.verify` performs real donations, circulations and administrative test changes. `python -m final_project.scale` adds synthetic history. Use a separate pair of warehouse and reporting files for each ODS instance.

| Test | Steps | Expected result |
|---|---|---|
| T01 · Donation and receipt | Submit 3, race two director calls to accept 2, then inspect donation item, copy and receipt. | One committed decision, two linked copies, one receipt and one stale warning. |
| T02 · Audit and rollback | Submit then reject a separate donation with a reason. Send an invalid partial quantity on another donation. Inspect versions and attempts. Try deleting a version. | Rejection includes the reason and no copies. Invalid action retains submitted state and leaves a failed attempt. Trigger prevents deletion. |
| T03 · Entitlements | Connect as a patron. Compare own and another known loan. Try a base table update or legacy procedure. Try an unassigned director action if using a separately provisioned account. | Scoped rows are visible. Direct write, impersonation route and unauthorized decision fail. |
| T04 · Metadata and audit UI | Sign in as donor, open a new workflow, then change roles and inspect a pending donation. Inspect bounds and selectors. Search its ID in Audit Trail. | Forms and constraints match metadata. A selected donation shows state and related events. |
| T05 · Dashboard paging | Pick the fixture date, open a populated metric, then select Next. Compare network page offsets and record IDs. | Metrics match drill-down. Bounded pages return successive rows. |
| T06 · Intraday and reporting | Sweep once, submit a new offer, sweep again, then sweep without changes. Query the read-only reporting file. | Watermark advances once for the new offer. Replay loads zero. Quarterly regional metrics are grouped correctly. |
| T07 · Warning and critical | Retry a terminal action, send malformed JSON, and request the dashboard against an unavailable local port. | Stale action returns a 409 warning, malformed JSON returns a 400 warning, and unavailability returns a 503 critical response. |
| T08 · Reproducible build | Install from the tag twice, try a wrong SHA and run the populated upgrade with interruption, checksum mismatch and index drift. | Repeat verification preserves rows, upgrade resumes, and mismatches and drift are refused. |
| T09 · Scale | Capture the seed baseline, load 100,000 synthetic loans, update statistics and rerun three queries with `EXPLAIN ANALYZE`. | Captured plans and measurements identify index use, remaining scans and their row counts. |

See `../evidence/` for captured integration, browser, upgrade and scale results. The integration suite reconciles exact report totals against operational tables and injects failures before fact commit and report refresh. Browser checks use the checked-in browser module. The live presentation remains a manual check. Performance timings describe one local MySQL instance.
