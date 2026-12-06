# Implementation Plan: Typed storage for property values

**Branch**: `266-typed-storage` | **Date**: 2026-12-06 | **Spec**: [spec.md](spec.md)
**Input**: `specs/266-typed-storage/spec.md`; research in [research.md](research.md)

## Summary

Every property value reads back as the type it was written with. The type sits beside the stored value in two
globals (`^IVG.PropType` for node properties, `^IVG.QualType` for relationship leaves), keyed by each row's natural
key and killed by `AFTER UPDATE` and `AFTER DELETE` triggers, so a write by an older IVG leaves the value unmarked.
Markers are sparse: only a value whose type differs from what 4.8.0 reads from its bytes gets one, so existing data
needs no marker and reads as it did. Relationship writers store native JSON leaves. The ledger carries types in its
record flags, so 4.8.0 chains keep their bytes and both versions verify each other's revisions. All typed behaviour
lives behind new SQL and ObjectScript names; the old names keep 4.8.0's behaviour.

## Technical Context

**Language/Version**: Python 3.10+ (`.venv` 3.11, 3.13 verified); ObjectScript on IRIS 2024.1+ (test image
`irishealth:2026.3.0AI.113.0`)
**Primary Dependencies**: `intersystems-irispython` (DB-API and Native API), both driver versions 5.4.0 and 5.4.1; no
new dependency
**Storage**: IRIS. Unchanged tables `Graph_KG.rdf_props`, `Graph_KG.rdf_edges`; new globals `^IVG.PropType`,
`^IVG.QualType`, `^IVG.Typed` (namespace state and class fingerprint); new triggers on `rdf_props` and `rdf_edges`;
`^KG("edgeprop")` values typed the same way
**Testing**: pytest unit, e2e on `ivg-iris-enterprise` (Studio, IVG470T\* scratch namespaces), TCK full suite on both
drivers, integration tests at the SQL layer, ObjectScript runs through `IVG.CypherEngine.Execute`
**Target Platform**: IRIS 2026.1 and 2026.3, enterprise and community
**Project Type**: library (single project)
**Performance Goals**: bulk writes and reads within 5% of 4.9.0 without the feature (SC-004, SC-005); upgrade of 10
million values under 1 minute (SC-006)
**Constraints**: AGENTS.md hard rules 1, 2 and 4 (types out of IRIS SQL, no `Language=python` over the native bridge,
correct from ObjectScript first); FR-017 (4.8.0 keeps working on an upgraded namespace); FR-026 (new names only)
**Scale/Scope**: 25 node writers, 29 relationship writers, about 40 readers (research R7); 7 KNOWN_ISSUES entries

## Constitution Check

| Principle               | Status | How                                                                                                                                                                                                                                                                                     |
| ----------------------- | ------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| I. Library-first        | Pass   | All inside `iris_vector_graph` and `iris_src`.                                                                                                                                                                                                                                          |
| II. Compatibility-first | Pass   | Old names unchanged (FR-026); 4.8.0 keeps working (FR-017). Behaviour changes are documented: a stored string reads as a string, `= true` stops matching `'1'`/`'True'` (FR-012), `'inf'` text is no infinity (FR-009). Tom approved the typed-storage change (2026-11-11, 2026-12-06). |
| III. Test-first         | Pass   | Every phase opens with failing tests; the matrices (SC-001, SC-002, SC-008) are written before the readers change.                                                                                                                                                                      |
| IV. IRIS e2e            | Pass   | `ivg-iris-enterprise`, ports from `tests/conftest.py`; integration tests at the SQL layer for each new function.                                                                                                                                                                        |
| V. Simplicity           | Pass   | One marker mechanism for both stores; sparse markers; no migration pass.                                                                                                                                                                                                                |
| VI. Grounding           | Pass   | Paths and line numbers checked at 357c8c06 (research R1-R8).                                                                                                                                                                                                                            |
| VII. Cypher conformance | Gate   | Translator and `CY_*` changes: direction-symmetry e2e test, full TCK on 5.4.0 and 5.4.1 with 0 regressions.                                                                                                                                                                             |
| VIII. Spec hygiene      | Pass   | No suppressed gates; new e2e files use the fixtures, never hard-code ports.                                                                                                                                                                                                             |

No violations; Complexity Tracking is empty. Re-checked after Phase 1 design: unchanged.

## Project Structure

### Documentation (this feature)

```text
specs/266-typed-storage/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── storage.md        # globals, triggers, marker kinds, new SQL and ObjectScript names
│   ├── python-api.md     # status(), retype_legacy_booleans(), Changeset typed values
│   └── ledger-format.md  # wire op, record flags, export version 3
├── checklists/requirements.md
└── tasks.md              # /speckit.tasks
```

### Source Code (repository root)

```text
iris_src/src/Graph/KG/
├── PropWrite.cls            # unchanged (4.8.0 bodies)
├── TypedStore.cls           # new: marker set/get/kill, stage, fingerprint check, triggers' bodies
├── TypedPropWrite.cls       # new: Prop_SetT, SetValT
├── Cypher/TypedProps.cls    # new: GetT
├── TypedLedgerApply.cls     # new: typed apply, (kind, value) no-op skip, native qualifier leaves
├── Ledger.cls               # record flags pt=/nt=/rv=2
├── GraphVerify.cls          # drift kinds: marker over contradicting text, marker without row
└── TemporalIndex.cls        # typed edgeprop values
iris_vector_graph/
├── schema.py                # new UDFs (CY_TYPED_T, CY_PROPS_MAP_T, CY_RPROP_T, typed sort key, JSON setter), triggers DDL
├── prop_values.py           # one decode rule; drops the Python guess for relationships
├── cypher/translator.py     # RETURN / properties / collect / ORDER BY / filters / writes through the typed names
├── _engine/nodes_edges.py   # create_node/edge, bulk writers: markers; weight= native
├── _engine/schema.py        # initialize_schema: triggers, ^IVG.Typed, fingerprint; status()
├── _engine/snapshot.py      # snapshot/restore and NDJSON carry types
├── _engine/query.py         # get_node(s) typed
├── bulk_loader.py           # markers for ambiguous strings after insert
├── bolt_server.py, api/     # read the decoded values (no change expected; covered by tests)
└── ledger/{changeset,client,export,replay,diff_report,state_root}.py
tests/unit/, tests/e2e/, tests/integration/
```

**Structure Decision**: single library; no new package.

## Phases

**Phase 1, setup.** Branch from release-4.9.0 after item 11 merges (its `rdf_edges` trigger and `%NOTRIGGER` loader
must be in). Fixture builder for legacy namespaces (frozen 4.8.0 DDL and 4.8.0 writers) holding every value kind and
legacy spelling.

**Phase 2, foundation and spike gate (blocks every story).**

1. Tests first: the writer x reader x kind matrix (SC-001) and the filter matrix (SC-002) as strict xfails, with
   Neo4j/TCK answers as the oracle; FR-017 tests that run 4.8.0's released wheel against an upgraded namespace.
2. `TypedStore.cls`, the two globals, the triggers (natural-key kill), `^IVG.Typed` and the fingerprint check.
3. Live checks: the `rdf_edges` triggers fire on every route the `rdf_props` ones did and coexist with the spec 252
   functional-index callbacks and item 11's BEFORE trigger; a staged marker never outlives a failed or rolled-back
   statement; natural-key kills (`{col*O}`) match the rowid kills measured in research; and research R4 (IRIS keeps `1.0`? float text inside lists? any 4.8.0 direct global write to
   `rdf_edges`?).
4. Read-path spike: the ambiguity-guarded `CY_TYPED_T`, the marker read inside `CY_PROPS_MAP_T` and `Props.Get`, the
   typed sort key. Re-run the R2 benchmark with interleaved A/B runs: every shape within 5% (SC-005). Over budget:
   stop and report to the lead; fallback is the per-key flag (research R2).

**Phase 3, US1 (P1): strings stay strings; Phase 4, US2 (P1): relationship types survive Cypher.** Writers set sparse
markers and native JSON; readers go through the typed names; Bolt/REST/GraphQL cases. Gate: the SC-001 matrix rows for these
kinds pass; direction-symmetry e2e; TCK both drivers.

**Phase 5, US3 (P2): filters, sorts, arithmetic.** Typed comparison, `ORDER BY` key, `+`/`size()`/`toString()`; drop
the boolean legacy match and the `'inf'` rule. Gate: SC-002 matrix; TCK.

**Phase 6, US4 (P2): ledger.** Typed wire ops, record flags, (kind, value) skip, typed replay/diff, export version 3;
the pinned-bytes tests unchanged; mixed 4.8.0/4.9.0 chain verify both ways. Gate: SC-007.

**Phase 7, US5 (P2): upgrade and downgrade.** `initialize_schema()` steps (triggers, state, fingerprint), dry run with
whole-namespace snapshot, `status()`, `retype_legacy_booleans()`, `verify()` drift kinds, snapshot/NDJSON round trips
from 4.8.0 and 4.9.0 files, legacy installs from frozen DDL. Gate: US5 scenarios, SC-006.

**Phase 8, US6 (P3): ObjectScript.** The SC-001 matrix through `IVG.CypherEngine.Execute`. Gate: SC-008.

**Phase 9, polish.** SC-004/SC-005 measured on the final branch (interleaved A/B, at least 10 runs); KNOWN_ISSUES,
USER_GUIDE, API_REFERENCE (regenerated), UPGRADE notes, CHANGELOG; installed-wheel test; ci-parity; full e2e gate.

## Risks

- **Read budget.** Measured +6% to +15% for a naive reader (R2). The Phase 2 spike gates the whole feature.
- **Translator reach.** Every RETURN, collect, map and sort path that reads a stored value must use the typed names;
  a missed path is a silent wrong answer. The SC-001 matrix and the full TCK are the guard.
- **Rolling upgrades.** 4.8.0's `initialize_schema()` swaps classes back (R6); the fingerprint check turns that into a
  loud error or a redeploy, never untyped writes believed typed.
- **Scope.** 54 writers and about 40 readers. The work is wide; Tom's release-convergence rule applies: new findings
  outside this spec wait for the release after 4.9.0.

## Complexity Tracking

None.
