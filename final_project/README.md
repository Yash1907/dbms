# KOHA-Lite final release

MySQL is the operational data store. The local Flask application serves the daily dashboard, donation desk and audit trail. Separate DuckDB databases store warehouse facts and quarterly reporting aggregates. The final database is `koha_lite_final`.

## Install the exact release

Use MySQL Server 8.0.42 or a compatible MySQL 8.0 release, Python 3.11 or newer, and Git. The MySQL administrator must be able to create the schema, accounts, roles and definer objects. Use a disposable local server for the verification and scale commands.

```powershell
git clone --branch v2.0.0 --single-branch https://github.com/Yash1907/dbms.git koha-final
Set-Location koha-final
git rev-parse 'v2.0.0^{commit}'
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r final_project/requirements.txt

$env:KOHA_ADMIN_USER = 'root'
$env:KOHA_ADMIN_PASSWORD = 'YOUR_LOCAL_MYSQL_ADMIN_PASSWORD'
$env:KOHA_DB_HOST = '127.0.0.1'
$env:KOHA_DB_PORT = '3306'
$env:KOHA_DEMO_PASSWORD = 'CHOOSE_A_LOCAL_DEMO_PASSWORD_12_OR_MORE_CHARACTERS'
$env:KOHA_ETL_PASSWORD = $env:KOHA_DEMO_PASSWORD

.\.venv\Scripts\python.exe -m final_project.build --tag v2.0.0 --commit FULL_RELEASE_COMMIT_SHA
```

Replace `FULL_RELEASE_COMMIT_SHA` with the full commit SHA on the release tag and compare it to the printed local SHA. Build output is saved to `koha-final-build.log` by default. A second successful run verifies the installation. This installer expects a new schema or a complete copy of the same release. During development use `--dev` from a checkout. Keep the demo password stable on reruns, or rotate credentials separately as administrator.

## Present the two flows

1. Start the operational service with `.\.venv\Scripts\python.exe -m final_project.app`. Visit `http://127.0.0.1:8080/`.
2. Sign in as `koha_final_donor` using your demo password. Open Donation desk, leave Donation ID blank, open the workflow and offer 3 copies of title `5` at library `1`. Note the displayed donation ID.
3. Sign out. Sign in as `koha_final_director` with the demo password. Select **Donations offered** in Daily activity and find the new record. In Donation desk, open its ID and choose **Accept some**. Enter `2` and select a reason. Search that ID in Audit trail. Repeat with a separate offer to show a rejection reason.
4. To demonstrate multiple pages on the dashboard, run the scale command below. Select the current Eastern date and open Checkouts as the director. Use Next to fetch the next 12 rows.
5. Run the warehouse sweep below. Submit another donation from the donor account and run the sweep again. Show the newly loaded event count and the updated query output from the separate reporting database. Use `watch --seconds 300` for repeated intraday loads. Set the connection variables in every new shell or start the process from the installer’s shell.

```powershell
.\.venv\Scripts\python.exe -m final_project.warehouse sweep
.\.venv\Scripts\python.exe -m final_project.warehouse report
```

The default warehouse path is `.build-work/final-data/`. Use one writer per warehouse directory. The reporting file can be queried between sweeps. `koha_final_patron` is the third sign-in for checking personal read scope. The installer provisions the demo accounts with the same local password for ease of presentation. Distinct passwords and HTTPS are required for a shared deployment.

## Test and submit

```powershell
.\.venv\Scripts\python.exe -m final_project.verify
.\.venv\Scripts\python.exe -m final_project.scale
```

The scale script deliberately creates 100,000 labeled synthetic historical loans in the final schema. The benchmark exercises query shape and storage volume. Those rows do not represent realistic individual lending histories. Integration results and real measured plans are saved in `final_project/evidence/`. The FRD, TDD with traceability, testing plan and Draw.io ERD are in `final_project/docs/`, with final PDFs under `output/pdf/`.
