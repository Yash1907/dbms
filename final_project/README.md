# KOHA-Lite final release

MySQL is the operational data store. The local Flask application serves the daily dashboard, donation desk and audit trail. Separate DuckDB databases store warehouse facts and quarterly reporting aggregates. The final database is `koha_lite_final`.

## Final deliverables

| Deliverable | PDF | Editable file |
| --- | --- | --- |
| Functional Requirements Document | [FRD PDF](../output/pdf/KOHA-Lite_Final_FRD.pdf) | [FRD Word file](../output/docx/KOHA-Lite_Final_FRD.docx) |
| Technical Design Document, including requirement traceability | [TDD PDF](../output/pdf/KOHA-Lite_Final_TDD.pdf) | [TDD Word file](../output/docx/KOHA-Lite_Final_TDD.docx) |
| Testing Plan | [Testing Plan PDF](../output/pdf/KOHA-Lite_Final_Testing_Plan.pdf) | [Testing Plan Word file](../output/docx/KOHA-Lite_Final_Testing_Plan.docx) |
| Entity-Relationship Diagram | [ERD PDF](../output/pdf/KOHA-Lite_Final_ERD.pdf) | [Draw.io source](docs/KOHA-Lite_Final_ERD.drawio) |

The final schema is in [the base database scripts](../database/) and [the final SQL scripts](sql/). The [build module](build.py) installs the tagged release. Test output is in [the evidence folder](evidence/).

## Install the exact release

Use MySQL Server 8.0.42 or a compatible MySQL 8.0 release, Python 3.11 or newer, and Git. The MySQL administrator must be able to create the schema, accounts, roles and definer objects. Use a disposable local server for the verification and scale commands.

```powershell
git clone --branch v2.1.0 --single-branch https://github.com/Yash1907/dbms.git koha-final
Set-Location koha-final
git rev-parse 'v2.1.0^{commit}'
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r final_project/requirements.txt

$env:KOHA_ADMIN_USER = 'root'
$env:KOHA_ADMIN_PASSWORD = 'YOUR_LOCAL_MYSQL_ADMIN_PASSWORD'
$env:KOHA_DB_HOST = '127.0.0.1'
$env:KOHA_DB_PORT = '3306'
foreach ($role in 'DONOR','DIRECTOR','PATRON','AUDITOR','ETL') {
  [Environment]::SetEnvironmentVariable("KOHA_${role}_PASSWORD", [guid]::NewGuid().ToString('N'))
}

.\.venv\Scripts\python.exe -m final_project.build --tag v2.1.0 --commit FULL_RELEASE_COMMIT_SHA
```

Use the expected full commit SHA recorded in the annotation for [v2.1.0 on GitHub](https://github.com/Yash1907/dbms/tags) and compare it to the printed local SHA. The ZIP is for submission and inspection. The verified installer runs from a Git clone with the tag. Build output is saved to `koha-final-build.log`. A second run checks the installed objects and grants without reseeding. Save the generated passwords securely and carry them into shells that run a grader or warehouse command. Use `$env:KOHA_DONOR_PASSWORD` to retrieve the donor password within your private shell before demonstrating.

For an existing tagged v2.0.0 installation, stop the application and warehouse writers and back up MySQL and both DuckDB files. Use the same final install command with `--upgrade`. The release creates separate credentials for all five accounts. Resume the same command after resolving a migration failure. If a fresh bootstrap failed before the migration journal existed, rebuild on a new disposable server or restore the pre-build backup. The installer never drops an existing schema.

## Present the two flows

1. Start the operational service with `.\.venv\Scripts\python.exe -m final_project.app`. Visit `http://127.0.0.1:8080/`.
2. Sign in as `koha_final_donor` using `KOHA_DONOR_PASSWORD`. Open Donation desk, leave Donation ID blank, open the workflow and offer 3 copies of title `5` at library `1`. Note the displayed donation ID.
3. Sign out. Sign in as `koha_final_director` using `KOHA_DIRECTOR_PASSWORD`. Select **Donations offered** in Daily activity and find the new record. In Donation desk, open its ID and choose **Accept some**. Enter `2` and select a reason. Search that ID in Audit trail. Repeat with a separate offer to show a rejection reason. Sign in as `koha_final_patron` for the Circulation screen or `koha_final_auditor` to review failed attempts.
4. To demonstrate multiple pages on the dashboard, run the scale command below. Select the current Eastern date and open Checkouts as the director. Use Next to fetch the next 12 rows.
5. Run the warehouse sweep below. Submit another donation from the donor account and run the sweep again. Show the newly loaded event count and the updated query output from the separate reporting database. Use `watch --seconds 300` for repeated intraday loads. Set the connection variables in every new shell or start the process from the installer’s shell.

```powershell
.\.venv\Scripts\python.exe -m final_project.warehouse sweep
.\.venv\Scripts\python.exe -m final_project.warehouse report
```

The default warehouse path is `.build-work/final-data/`. Use one writer per directory. The report can be queried between sweeps. An existing v2.0 warehouse is verified against the source before its checkpoint is adopted. For a shared deployment, run the web service behind HTTPS.

## Test and submit

```powershell
.\.venv\Scripts\python.exe -m final_project.verify
.\.venv\Scripts\python.exe -m final_project.scale
.\.venv\Scripts\python.exe -m pip install -r final_project/requirements-test.txt
.\.venv\Scripts\python.exe -m final_project.browser_verify --channel msedge
```

After installing the test dependencies, `python -m final_project.acceptance --browser-channel msedge` runs the integration, scale and browser checks together on a disposable ODS.

The scale script deliberately creates 100,000 labeled synthetic historical loans in the final schema. The benchmark exercises query shape and storage volume. Those rows do not represent realistic individual lending histories. Integration results and real measured plans are saved in `final_project/evidence/`. The FRD, TDD with traceability, testing plan and Draw.io ERD are in `final_project/docs/`, with final PDFs under `output/pdf/`.

To rerun the upgrade evidence on a different empty test server, clone `v2.0.0` separately and pass its checkout path to `python -m final_project.upgrade_verify`. This command deliberately interrupts an upgrade on the test server, creates and removes a test index, and checks the original records and warehouse facts.
