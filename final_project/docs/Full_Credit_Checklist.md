# KOHA-Lite full-credit checklist

Baseline: the submitted `v2.0.0` tag at `3f77d96`. This review uses the professor's final assignment, individual feedback, and ten-dimension scorecard. It distinguishes explicit requirements from evidence and reasonable hardening. No point weights were supplied, so the checklist is a readiness standard rather than a grade prediction.

Release 2.1 implementation status and residual limits are in the [verification evidence index](../evidence/README.md). The items below describe the original 2.0 review. The live rehearsal checklist still applies.

## Fix first

| Priority | Work | Evidence that closes it |
|---|---|---|
| 1 | Finish the temporal audit coverage and establish one supported donation write path. | A published core-table inventory, generated histories for the full declared set, a mid-transaction failure test, and a rejected donation and failed attempt visible in the audit screen. |
| 2 | Show metadata driving both the UI and the database. Close the gaps in row-level entitlements and normal business error handling. | A metadata-only change visible in the browser and enforced in the ODS. A role matrix with positive and negative results. Checkout and return can be exercised as real operations, with recoverable errors distinguished from failures. |
| 3 | Prove the warehouse load and reporting totals against the ODS. | Captured first, incremental, and no-change sweeps. Independently calculated regional totals match the reporting database. An interrupted sweep can resume. |
| 4 | Prove the build survives reruns, detects drift, and can upgrade real data. | Fresh install, repeat verification, guarded recovery from failed installation, and an upgrade from a populated `v2.0.0` instance. Version and object checksum records match the release. |
| 5 | Make the diagrams, traceability, scaled performance, and live demo independently reproducible. | Updated editable diagrams and exports, a requirement-by-requirement results matrix, a checked-in browser test, and a clean-clone rehearsal using the submitted tag. |

## 1. Audit table process

- [ ] Publish an explicit ODS table inventory in the TDD. Classify each table as core operational, immutable event, reference, identity/access, or infrastructure. The generator currently covers `Donation`, `DonationItem`, `DonationReceipt`, `BookCopy`, and `Loan`. Add `Library` and `Visit` at minimum. Decide how `InventoryAdjustment` satisfies the history rule: generate an insert-only temporal history, or demonstrate that the existing immutable adjustment record supplies equivalent history and document the exception. Address `BookTitle`, `UserAccount`, `UserRole`, and `DirectorLibrary` explicitly because changes affect catalog data or access. Keep sensitive account data out of the operator grid and explain any exclusions.
- [ ] Use verified actor context consistently. Some generated histories fall back to a field on the business row, which can attribute a maintenance change to the user who originally registered the copy or recorded the loan. Capture actual connection identity. Tag seed or migration activity as its own actor, and record a person only when the trusted context identifies one.
- [ ] Filter the denormalized audit grid to meaningful attribute changes and show readable before/after values. Today it can emit a donation-state row for an update that did not change the displayed state. Show event time, actor, operation, reason, and valid-through time where applicable. Retain full snapshots in the protected histories.
- [ ] Demonstrate the difference between a legitimate `REJECTED` decision and a failed operation. Test a controlled fault after the business writes have begun and verify that there are no partial copy, receipt, history, or outbox writes. Confirm that the rejected-attempt record remains after rollback. Today's invalid-quantity test stops before those writes.
- [ ] Add an authorized way to inspect attempts that have no valid donation ID, or specify where those attempts are reviewed. Keep raw payloads and sensitive values out of ordinary user views. Make the rejection-audit failure case explicit and preserve enough error context for diagnosis.
- [ ] Check that an authorized auditor can reconstruct the before/after sequence from the grid. Check that a donor cannot see a different donor's audit rows and a director cannot see rows from an unassigned library. Test both privilege denial and history-trigger protection. The course requires one working audit-query entity. A second audit screen is optional.

## 2. Build idempotency and logging

- [ ] Extend same-version verification to cover tables, indexes, constraints, routines, views, triggers, object definitions, default roles, grant scopes, version records, and essential metadata. The current rerun checks a subset of object names and insert triggers, so it can miss drift.
- [ ] Give an interrupted install a documented, guarded recovery path. Build into a disposable target where practical, or stop with a precise recovery command and require explicit approval before replacement. Test interruption and recovery without touching an existing known-good ODS.
- [ ] Make build output self-contained. Log the release, schema, server and tool versions, per-step status and duration, failing file or object, verification results, and exit status. Exclude credentials. Add a verification command that runs from a clean clone without relying on old local files.
- [ ] Publish a repeat-build test with before/after row counts and unchanged business history. Demonstrate that a deliberate drift or malformed manifest is refused. Reject an empty manifest explicitly.

## 3. Role-based entitlements

- [ ] Produce an access matrix for donor, patron, director, auditor, ETL service, definer, and deployer. Compare intended grants with effective grants and demonstrate representative allow and deny cases. Explicitly test which actors can see contact fields and reject attempts.
- [ ] Give human accounts and ETL independent credentials. Pick either a per-user database login for the local course app or a separately authenticated app identity with a trusted person mapping. Document both system and human identity in the audit design. Replace the hard-coded four-account allowlist with controlled provisioning if account growth is demonstrated. Restrict any direct DB logins to the intended host/account identities and test disabled accounts. If serving beyond localhost, use HTTPS and manage sessions and secrets accordingly.
- [ ] Tighten SQL privileges. The locked definer still has schema-wide read, insert, update, execute, and trigger privileges. Narrow those to the operations each routine or trigger requires. Give ETL only the specific columns or extraction views it consumes. Separate audit browsing from unrestricted history-table access.
- [ ] Isolate original actor-ID routines from the final operational entry points. The tested patron route cannot call them, but legacy routines still install. Replace or confine them, and test that no final-service role can change state by supplying an asserted actor ID.

## 4. Scalable workflow and the operational GUI

- [ ] Enforce a single donation contract across the supported write paths. `SUBMITTED` has no accepted count or receipt. `ACCEPTED` accepts exactly the offer, `PARTIALLY_ACCEPTED` accepts 1 through offer minus 1, and `REJECTED` accepts zero and records a reason. All terminal states have one receipt. The shared PK/FK already enforces ownership and the upper bound. The routine supplies the rest. Retire parallel legacy donation paths from final operation, document the cross-table invariant, and put an invariant query in the test suite.
- [ ] Cover full acceptance, partial acceptance, rejected, invalid and duplicate decisions. Explicitly check zero receipts before a decision, one after each terminal decision, zero registered copies on rejection, and exactly the accepted number of linked copies on the other paths. Test donor retries if submission can be retried after an ambiguous timeout.
- [ ] Demonstrate workflow and Indicator Value metadata changing behavior. Change a reason, label, field requirement, or allowed bound in a disposable instance. Capture the generated form and a server-side refusal of a disallowed value. Currently the evidence checks that metadata is returned, rather than that a metadata edit propagates end to end.
- [ ] Keep metadata extensibility honest. The existing interpreter supports a fixed set of action effects and field types, and donation status is an enum. Show an action or validation change expressible through existing metadata alone. If the course expects completely new states or actions to require only data changes, use reference-backed states and reusable action handlers for that workflow. Code can still define genuinely new business effects.
- [ ] For a fully operational app, expose checkout and return through the GUI using the session-bound routines. Consider Visit and inventory tools where those jobs remain in the final FRD. The current donation GUI already demonstrates a write from browser to ODS. The assignment does not explicitly require a GUI for every legacy procedure.
- [ ] Verify that every visible metric reconciles to its scoped grid. Test filters, empty and last pages, cross-library returns, invalid page inputs, and rapid date/page changes. Keep bounded server-side paging and stable ordering. Exercise a day with enough activity to demonstrate it.

## 5. Scaled performance and warehouse correctness

- [ ] Keep the genuine 100,003-loan evidence. Broaden the fixture across users, libraries, titles, donations, and histories. Three copies account for the main scaled loan fixture. This is sufficient to show row volume but weak evidence of join selectivity, audit growth, and write contention.
- [ ] Capture API and database timings for the scoped dashboard, shallow and deep paging, audit lookup and title demand. Capture concurrent writes, ODS storage/index cost, and initial versus incremental warehouse latency. Record row counts, query plans, workload assumptions, and latency distributions. Where MySQL limits plan inspection for a protected view, label an equivalent privileged plan separately from the actual role's measured latency.
- [ ] Check the report against an independent ODS query, with exact counts and quantities by quarter and city. Present a real intraday change, a second sweep that picks it up, and a no-change sweep. Today's test checks loaded counts and a nonempty report, rather than exact reconciliation.
- [ ] Test interruption and replay across both the fact batch and reporting refresh. Check for sequence gaps inside a nonempty batch and bind the checkpoint to a source-instance identifier. The current upper-watermark check cannot detect a different rebuilt source that has already passed the old watermark. Verify that a retry cannot skip or duplicate a source change.
- [ ] Document the reporting grain and regional definition, and show why the report uses lending activity and accepted copies. The course gives revenue and profit as an example. KOHA-Lite should not invent financial figures. Capture the SQL pull from the distinct reporting database and show a scheduled or repeated intraday sweep.

## 6. Draw.io ERD

- [ ] Update the editable diagram and PDF together. Show relevant ODS foreign keys with role names and optionality, including donor versus decision actor, checkout versus return library, and the optional donated-copy source. Keep the director/library junction and one-to-many catalog/copy path visible.
- [ ] Label `DonationReceipt` as an identifying relationship. Explain the exact semantics: ownership is a shared PK/FK, receipt optionality applies before a decision, and the decision transaction guarantees one afterward. Explain why `DonationItem` is existence-dependent without being strictly weak in this model.
- [ ] Include the new history and access tables, outbox/checkpoint, warehouse fact and dimension grain, and reporting table grain. Distinguish physical foreign keys from logical joins and data-flow edges. Open the emitted source in Draw.io and verify the exported pages at readable size.

## 7. Exception hierarchy

- [ ] Define stable caller-facing codes for invalid input, forbidden access, stale or retryable state, and critical system failure. Apply and test the same classification across donation, checkout/return, web API, and warehouse jobs. Legacy SQL business conditions can currently reach the service as generic errors if those procedures get an API entry point.
- [ ] Validate malformed HTTP input consistently. Include malformed JSON, missing/negative IDs, bounds, stale actions, inactive or inaccessible users, transient database errors, and a real local connection outage. Retain the simulated outage test too.
- [ ] Ensure relevant logs correlate the user-facing error with the operation, severity, and requested record, without exposing passwords, raw SQL diagnostics, or private data to ordinary users.

## 8. Requirements, implementation, and test results

- [ ] Extend the existing FRD → TDD → test mapping to every final requirement and the professor's additions. Give evidence per case: test ID, scenario, build SHA, result, and artifact location. Distinguish automated, manually witnessed, and pending checks.
- [ ] Commit the reproducible browser test harness. The repository contains browser pass output, but the browser test source used for that output was local. Add scripted load recovery, metadata edit, denial, exact reconciliation, and build drift tests. A single clean-clone verification entry point or CI run would make this evidence easier to grade.
- [ ] Regenerate submission PDFs and the traceability table after implementation. Verify that the ZIP, README, displayed tag, and evidence all refer to the same release. Include the editable source and concise demo steps.

## 9. Release tags

- [ ] Preserve the existing `v2.0.0` tag. Publish fixes under a new annotated tag, record the full verified SHA, and test the exact grader-facing clone/build commands. Provide the expected SHA in the release notes so graders do not derive their independent expected value from the same checkout they are verifying.
- [ ] Verify that the archived source build path is either supported or clearly described. The release build currently expects Git metadata. Make it clear that the ZIP supplies deliverables while a tagged clone is the verified build entry point, unless a verified archive build is added.

## 10. Database-object versioning

- [ ] Add ordered, checksummed migrations and an applied-migration journal. The release ledger is useful, but no upgrade path or per-object version record exists. Track the release and definition of tables, views, functions, procedures, triggers, workflow metadata, warehouse, and reporting schema.
- [ ] Test an upgrade from populated `v2.0.0`, including preservation of existing ODS records, history, receipts, scoped grants, and warehouse watermarks and facts. Test a repeat run and a mismatched migration checksum. Capture how an interrupted upgrade can be recovered.

## Live final demonstration checklist

- [ ] Start with the exact published tag and show the successful build/verification result.
- [ ] In the browser, click a daily metric and advance to the next bounded page of records.
- [ ] Show one example each of a metadata-driven form, a three-to-two decision with receipt, a rejected donation with its reason, and a failed attempt whose business changes rolled back.
- [ ] Search the audit screen by donation ID and show the actor, time, and prior/new values.
- [ ] Sweep, create a new ODS operation, sweep again, then query the separate quarterly reporting database and show the exact change in its totals.
- [ ] Open the final editable ERD and show the weak receipt's identifying relationship. Have the full-scale benchmark and traceability results ready to show.

## Baseline files checked

- `final_project/docs/FRD.md`, `TDD.md`, `Testing_Plan.md`, and `KOHA-Lite_Final_ERD.drawio`
- `final_project/build.py`, `history.py`, `sql/10_final_schema.sql`, `sql/30_operations.sql`, and `sql/40_access.sql`
- `final_project/app.py`, `web/`, `warehouse.py`, `scale.py`, `verify.py`, and `evidence/`
