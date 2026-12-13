# KOHA-Lite Final · Technical Design

## Data flow

The browser uses a local Flask service. The service connects using the operator’s provisioned MySQL account and reads scoped ODS views. The ETL account separately reads committed activity and library dimensions. A scheduled Python sweep appends activity to a persistent DuckDB warehouse and refreshes a quarterly table in a second DuckDB file. Reporting clients connect directly to the second file.

## Donation rule and cardinalities

`NEW → SUBMITTED` records one title and an offered count. A director assigned to the receiving library can choose `ACCEPTED` for all copies, `PARTIALLY_ACCEPTED` for 1 through offered minus 1, or `REJECTED` for zero. Each decision requires an Indicator Value reason and can include a note. `DonationItem.AcceptedQuantity` is null until a decision. The same transaction locks the donation, records accepted quantity and status, creates exactly that many `BookCopy` rows, issues its receipt, and stores corresponding histories. A competing decision waits and then sees a terminal state. Any failure rolls back the unit.

`DonationReceipt` is a strict weak entity. Its primary key is also a foreign key to `Donation.DonationID`. Its identity is “the decision receipt for this donation” and has no independent meaning. `Donation` to `DonationReceipt` is 1 to 0..1 overall and 1 to exactly 1 at a terminal workflow state. The foreign key and PK enforce the upper bound and ownership. The decision transaction supplies the terminal-state lower bound. The ODS also constrains one title item per donation in this release. `DonationItem` retains its own surrogate key and is not a strict weak entity. One title has many copies, and directors and libraries form a many-to-many relationship via `DirectorLibrary`.

## Workflow and Indicator Value

`DonationTransition` maps current state and action to the next state, required role and quantity rule. `TransitionField` gives the field code, label, type, display order, requirement and indicator. `Indicator` stores limits and a regular expression. `IndicatorValue` provides selectable reason codes. The service returns the applicable metadata, and the browser constructs the forms and constraints. MySQL independently checks fields, choices, eligibility, bounds and inventory rules. Existing quantity rule types can be reused by new metadata. A genuinely new inventory effect or incompatible status requires code and a schema version.

## Session identity and entitlements

`SessionIdentity` maps a unique provisioned login name from `USER()` to a system ID and, for human activity, an active `UserAccount`. The ETL identity has no person. The grant list provisions default roles, scoped reads and limited routine execution. No web account can call the original actor-accepting procedures. The checkout and return entry points pass the person derived from the session. Patron reads are filtered by ownership. Director reads are filtered by assigned library. Views used by the app exclude user contact information. Routines, protected views and triggers use the locked `koha_final_definer` account. Deployment reserves the provisioned usernames for their single `localhost` accounts. Demo HTTP binds to loopback and keeps the password in page memory for the sign-in session. A hosted deployment would need HTTPS and separate credential lifecycle management.

## Temporal audit and failed attempts

The build reads each audited table’s columns from `information_schema` and generates same-column snapshots for `Donation`, `DonationItem`, `DonationReceipt`, `BookCopy` and `Loan`. Triggers append a row on inserts and mutable-table updates. Each snapshot captures the timestamp, session login, system and person. Version views expose `[ValidFrom, ValidTo)` by finding the next version. For rapid updates with identical timestamps, `VersionID` orders the versions. Operational deletion is blocked for these entities. History and rejection rows also reject UPDATE and DELETE.

The `final_donation_audit` view combines state, quantity, receipt and failed-attempt events and exposes the values relevant to the grid. A director’s decision to reject is a successful transition to `REJECTED` with a mandatory reason. A failing call entering `final_donation` instead rolls back, starts a separate transaction to record the attempted action, reason, identities and available prior state, commits the failure record, and returns an error. Login refusals, errors before the routine starts, killed sessions and an unavailable server cannot write through this handler. Treat those as service or database log concerns. The earlier generic audit remains for legacy circulation code, while the final donation screen reads the temporal views.

## Paging, reporting and recovery

The dashboard filters with half-open Eastern days converted to UTC. The API fetches `limit + 1` rows with stable time/ID ordering and returns at most `limit`. The extra row determines whether “Next” is available. Separate checkout and return views expose indexed timestamps directly and resolve the session identity by joining the login mapping. This lets daily filters reach the base-table indexes without evaluating a role function and timestamp expression for every loan. The demand index begins with checkout library and timestamp. The benchmark measures the scoped query as the demo director. MySQL reserves plan inspection of protected views for privileged users, so the captured drill-down plan expands the equivalent checkout scope for the director's assigned libraries. Offset paging can be affected by concurrent inserts.

ODS triggers allocate outbox IDs using a transaction-locked sequence, so a sweep cannot advance past a smaller uncommitted ID. The sequence is a deliberate write serialization point. The loader fixes the upper watermark per sweep and reads bounded pages, committing each fact batch with its checkpoint. A crash before a batch commits replays that batch. A gap, ODS restore or partial deployment requires operator investigation. At the end of each sweep the reporting aggregate is atomically replaced in its own database file. A report refresh failure can be retried even when no additional events arrived. The library dimension is current-state and quarterly aggregates use the event timestamps, including late arrivals. The supplied watch loop defaults to five minutes.

## Build and error handling

The installation verifies `v2.0.0` against an externally supplied SHA and the current checkout, validates the ordered manifest, and records the Git SHA, version, digest and status in `BuildRelease`. `warehouse_version` records the warehouse schema release. Application SQL objects are versioned with the release and manifest rather than separately numbered copies of routine names. Successful reruns verify the installed object set and create no additional seed rows. MySQL DDL commits independently. A partially installed schema is detected and requires recovery on an isolated instance before retry. The build and analytical evidence include real results in `evidence/`.

| Class | Examples | Caller action |
|---|---|---|
| Warning · input or access | `31002` invalid fields, `31001` forbidden | Correct inputs or sign in with the entitled account. |
| Warning · retry | `31003` stale state, MySQL lock timeout or deadlock | Refresh state and retry if the action is still valid. |
| Critical | Unexpected SQL faults, lost database connection | Stop that operation and check service/database logs. |

## Traceability

| Requirement | Implementation | Test and evidence |
|---|---|---|
| FR-F01 | `app.py` metrics + scoped views | T05, integration |
| FR-F02 | `app.py` limit/offset + `app.js` page controls | T04, T05, integration |
| FR-F03 | `final_donation` lock, quantity rules and copy writes | T01, T02, integration |
| FR-F04 | `DonationTransition`, `TransitionField`, `IndicatorValue`, metadata endpoint | T04, integration and browser |
| FR-F05 | `DonationReceipt` owner PK/FK + decision transaction | T01, integration |
| FR-F06 | generated histories, version views and audit union | T02, T04, integration |
| FR-F07 | rollback and separately committed attempt record | T02, integration |
| FR-F08 | `SessionIdentity`, `final_person`, grants and scoped views | T03, integration |
| FR-F09 | `WarehouseChange`, DuckDB facts/checkpoint and reporting snapshot | T06, integration |
| FR-F10 | routine error codes and service classification | T07, integration and manual outage check |
| FR-F11 | `build.py`, manifest and `BuildRelease` | T08, release build verification |
| FR-F12 | `scale.py` and `EXPLAIN ANALYZE` | T09, scaled plans |
