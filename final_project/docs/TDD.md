# KOHA-Lite Final · Technical Design

## Data flow

The browser uses a local Flask service. It connects using the operator's provisioned MySQL account and reads scoped ODS views. Patron checkout and return resolve the person from that session. The ETL account separately reads committed activity and library dimensions. A scheduled Python sweep appends activity to a persistent DuckDB warehouse and refreshes a quarterly table in a second DuckDB file. Reporting clients connect directly to the second file.

## Donation rule and cardinalities

`NEW → SUBMITTED` records one title and an offered count. A director assigned to the receiving library can choose `ACCEPTED` for all copies, `PARTIALLY_ACCEPTED` for 1 through offered minus 1, or `REJECTED` for zero. Each decision requires an Indicator Value reason and can include a note. `DonationItem.AcceptedQuantity` is null until a decision. The same transaction locks the donation, records accepted quantity and status, creates exactly that many `BookCopy` rows, issues its receipt, and stores corresponding histories. A competing decision waits and then sees a terminal state. Any failure rolls back the unit.

`DonationReceipt` is a strict weak entity. Its primary key is also a foreign key to `Donation.DonationID`. Its identity is “the decision receipt for this donation” and has no independent meaning. `Donation` to `DonationReceipt` is 1 to 0..1 overall and 1 to exactly 1 at a terminal workflow state. The foreign key and PK enforce the upper bound and ownership. The decision transaction supplies the terminal-state lower bound. The ODS also constrains one title item per donation in this release. `DonationItem` retains its own surrogate key and is not a strict weak entity. One title has many copies, and directors and libraries form a many-to-many relationship via `DirectorLibrary`.

## Workflow and Indicator Value

`DonationTransition` maps current state and action to the next state, required role and quantity rule. `TransitionField` gives the field code, label, type, display order, requirement and indicator. `Indicator` stores limits and a regular expression. `IndicatorValue` provides selectable reason codes. The service returns the applicable metadata, and the browser constructs the forms and constraints. MySQL independently checks fields, choices, eligibility, bounds and inventory rules. Existing quantity rule types can be reused by new metadata. A genuinely new inventory effect or incompatible status requires code and a schema version.

## Session identity and entitlements

`SessionIdentity` maps a unique provisioned login name from `USER()` to a system ID and, for human activity, an active `UserAccount`. The ETL identity has no person. The grant list provisions default roles, scoped reads and limited routine execution. No web account can call the original actor-accepting procedures. The checkout and return entry points pass the person derived from the session. Patron reads are filtered by ownership. Director reads are filtered by assigned library. Views used by the app exclude user contact information. Routines, protected views and triggers use the locked `koha_final_definer` account. Deployment reserves the provisioned usernames for their single `localhost` accounts. Demo HTTP binds to loopback and keeps the password in page memory for the sign-in session. A hosted deployment would need HTTPS and separate credential lifecycle management.

## Temporal audit and failed attempts

The history generator reads the audited tables' definitions from `information_schema`. Triggers append same-column versions with a timestamp, session login, system and person. Version views derive the end of a version from the next record. VersionID orders records with identical timestamps. History and rejection rows reject UPDATE and DELETE. The complete table inventory appears below.

The `final_donation_audit` view combines state, quantity, receipt and failed-attempt events and exposes the values relevant to the grid. A director’s decision to reject is a successful transition to `REJECTED` with a mandatory reason. A failing call entering `final_donation` instead rolls back, starts a separate transaction to record the attempted action, reason, identities and available prior state, commits the failure record, and returns an error. Login refusals, errors before the routine starts, killed sessions and an unavailable server cannot write through this handler. Treat those as service or database log concerns. The earlier generic audit remains for legacy circulation code, while the final donation screen reads the temporal views.

## Paging, reporting and recovery

The dashboard filters with half-open Eastern days converted to UTC. The API fetches `limit + 1` rows with stable time/ID ordering and returns at most `limit`. The extra row determines whether “Next” is available. Separate checkout and return views expose indexed timestamps directly and resolve the session identity by joining the login mapping. This lets daily filters reach the base-table indexes without evaluating a role function and timestamp expression for every loan. The demand index begins with checkout library and timestamp. The benchmark measures the scoped query as the demo director. MySQL reserves plan inspection of protected views for privileged users, so the captured drill-down plan expands the equivalent checkout scope for the director's assigned libraries. Offset paging can be affected by concurrent inserts.

ODS triggers allocate outbox IDs using a transaction-locked sequence, so a sweep cannot advance past a smaller uncommitted ID. The sequence is a deliberate write serialization point. The loader fixes the upper watermark per sweep and reads bounded pages, committing each fact batch with its checkpoint. A crash before a batch commits replays that batch. A gap, ODS restore or partial deployment requires operator investigation. At the end of each sweep the reporting aggregate is atomically replaced in its own database file. A report refresh failure can be retried even when no additional events arrived. The library dimension is current-state and quarterly aggregates use the event timestamps, including late arrivals. The supplied watch loop defaults to five minutes.

## Build and error handling

The installer verifies the exact tagged release against an externally supplied SHA and the current checkout. The ordered manifest and build ledger record the release, commit, digest and status. Object fingerprints detect changes during repeat verification. MySQL DDL commits independently, so deployment pauses writes during migration. The evidence directory carries captured build, test and performance results.

| Class | Examples | Caller action |
|---|---|---|
| Warning · input or access | `31002` invalid fields, `31001` forbidden | Correct inputs or sign in with the entitled account. |
| Warning · retry | `31003` stale state, MySQL lock timeout or deadlock | Refresh state and retry if the action is still valid. |
| Critical | Unexpected SQL faults, lost database connection | Stop that operation and check service/database logs. |

## Release 2.1 hardening

The generated temporal set covers Donation, DonationItem, DonationReceipt, BookCopy, Loan, Library, Visit, InventoryAdjustment, BookTitle, UserAccount, UserRole, DirectorLibrary, and SessionIdentity. Mutable core rows keep insert and update snapshots. Access revocations also keep delete snapshots. Receipts, visits, and adjustments keep insert snapshots and reject direct edits. A backfilled row is labeled BASELINE and attributed to deployment. Later edits capture the session login, mapped person and system. Changes made before history existed cannot be reconstructed. Account history is restricted to database administrators.

BusinessRole, BookCategory, DonationTransition, TransitionField, Indicator, and IndicatorValue are reference and workflow definitions. The installer fingerprints their data. AuditEvent, RejectedOperation, WarehouseChange, ChangeSequence, SourceIdentity, DonationRequest, BuildRelease, MigrationJournal, and ObjectVersion are infrastructure. Audit events and outbox rows are append-only, while sequence and deployment rows keep their own state.

The donation query shows only substantive changes to state, reason, quantity and title, plus receipts and failed attempts. A dedicated auditor can browse failed attempts with no valid donation ID. New attempt rows retain failure context without raw submitted field values. The migrated release uses the session-bound donation routine as its sole application write path, records retry tokens, and checks one receipt and the expected copy count for every terminal decision.

| Actor | Allowed operations | Boundary |
|---|---|---|
| Donor | Submit offers, see own decisions and history | No unowned history or director decisions |
| Director | Decide and audit within assigned libraries | No contact information or base-table writes |
| Patron | See personal loans, check out and return copies | No asserted actor ID or other patrons' history |
| Auditor | Browse the audit grid and failed attempts | No raw attempts, contact details or business writes |
| ETL | Read outbox, source UUID and selected library columns | No writes or human identity |
| Definer | Schema reads with table-scoped writes and scoped execute and trigger privileges | Login locked |
| Deployer | Install, inspect and migrate the release | Credentials are never used by the web app |

MigrationJournal records each migration checksum and completion status. ObjectVersion fingerprints installed SQL objects, grants, default roles and reference rows. The build checks those fingerprints when repeated. Stop writers during an upgrade. A stopped migration can resume with the same inputs. An incomplete bootstrap must be recovered from a backup or in a new isolated instance.

The warehouse checks every batch ID and binds its checkpoint to the source UUID. When adopting a 2.0 warehouse, it compares existing facts to the ODS first. The old fixture's missing accepted quantity is corrected with an additive outbox event. The existing fact and the migration checkpoint are preserved. Warehouse and reporting record separate definition checksums. The scale harness measures concurrent submissions and counts lock retries. Retries reuse the original request key.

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
| FR-F13 | Circulation screen, scoped reads and session-bound checkout and return routines | T05, browser and integration |
| FR-F14 | Migration journal, object fingerprints, source binding | T08 and T06, populated upgrade |
