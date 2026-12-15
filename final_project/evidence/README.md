# Verification evidence

These captures use synthetic data from local MySQL 8.0.42 and DuckDB 1.4.3 on December 13, 2026. Files with a `-2.1` suffix are from the hardening release. The older captures are retained for comparison.

| Test | 2.1 verification |
|---|---|
| T01 | `integration-2.1.txt` covers full and partial acceptance, a receipt and copy invariant, concurrent decisions, and an idempotent resubmission. |
| T02 | `integration-2.1.txt` covers temporal authorization and a fault injected at receipt creation after the other business writes began. |
| T03 | `integration-2.1.txt` and `browser-2.1.txt` cover scoped reads, denied writes, a disabled auditor and the auditor grid. |
| T04 | `browser-2.1.txt` and `integration-2.1.txt` demonstrate metadata edits changing both the generated form and database validation. |
| T05 | `browser-2.1.txt` and `integration-2.1.txt` show scoped counts, bounded pages, actual checkout and return, and duplicate rejection. |
| T06 | `integration-2.1.txt` and `quarterly-report-2.1.csv` cover exact ODS reconciliation, source identity, interrupted fact write, report refresh replay, and a separate reporting pull. |
| T07 | `integration-2.1.txt` covers malformed JSON, stale requests, and simulated and real connection failures. |
| T08 | `upgrade-2.1.txt` covers a populated upgrade, interruption, original data and facts, checksum mismatch and definition drift. |
| T09 | `scaled-plans-2.1.json` gives SQL plans, service timings, storage, and warehouse timings at 100,000+ loans. |

The 2.1 benchmark loaded 100,000 new synthetic loans for 100,004 total, across 364 loaned copies, 182 borrowers, and three libraries. The initial sweep loaded 200,144 changes in 5.244 seconds. A later sweep loaded 12 in 0.441 seconds. All 12 concurrent submissions completed, with three retries across four workers. These are local measurements, not performance guarantees.

For this course release, checkout and return use the patron GUI. Visit, reconciliation and library administration remain database-side. Public operation credentials are separated, and the locked definer has database reads and scoped writes. The workflow supports adding actions made out of existing effects. A genuinely new effect requires code. The MySQL upgrade is verified from the original tagged 2.0 release and assumes a deployment window with the app and loader paused. The upper-bound benchmark is a single-machine synthetic test. The live presentation remains to be performed.

- `integration.txt` contains the live MySQL, app API, and warehouse integration results. The 503 test injects a simulated connection failure into the application.
- `browser.txt` records the checks from a real Edge session over the Flask app. The browser generated a partial-acceptance form, saved the decision, loaded its audit trail, and requested a separate second page.
- `scaled-plans.json` records five timings each and `EXPLAIN ANALYZE` output with 3 loans before scaling and 100,003 afterward. The scaled run measured a median of 1.7 ms for the 12-row checkout grid, including database client time. The expanded scope plan uses `ix_checkout_daily` for a date range and reads 24 qualifying rows before returning page two. The warehouse is measured separately.
- `quarterly-report.csv` is a query against the distinct reporting database after an intraday sweep loaded 200,020 committed changes. It aggregates circulation and donation activity by quarter and region. It does not contain financial fields because the participating libraries do not charge for their books.
