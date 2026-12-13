# Verification evidence

These captures use synthetic data from local MySQL 8.0.42 and DuckDB 1.4.3 on December 13, 2026.

- `integration.txt` contains the live MySQL, app API, and warehouse integration results. The 503 test injects a simulated connection failure into the application.
- `browser.txt` records the checks from a real Edge session over the Flask app. The browser generated a partial-acceptance form, saved the decision, loaded its audit trail, and requested a separate second page.
- `scaled-plans.json` records five timings each and `EXPLAIN ANALYZE` output with 3 loans before scaling and 100,003 afterward. The scaled run measured a median of 1.7 ms for the 12-row checkout grid, including database client time. The expanded scope plan uses `ix_checkout_daily` for a date range and reads 24 qualifying rows before returning page two. The warehouse is measured separately.
- `quarterly-report.csv` is a query against the distinct reporting database after an intraday sweep loaded 200,020 committed changes. It aggregates circulation and donation activity by quarter and region. It does not contain financial fields because the participating libraries do not charge for their books.
