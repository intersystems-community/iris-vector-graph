<!-- markdownlint-disable MD013 MD024 -->

# Tasks: Canonical and JSON-sourced links in the FHIR graph

**Input**: `specs/232-fhir-canonical-links/` (plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md)
**Tests**: mandatory and test-first. Each phase writes its tests and sees them fail before writing the code. The phase's E2E file is its gate.

**Environment for every IRIS task**: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972`, namespace `IVGFHIR`. Deploy ObjectScript over TCP (memory: enterprise container dual-DB split). Never use `ivg-iris` (21972).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (a different file, no open dependency).
- **[Story]**: US1, US2 or US3 from spec.md.

---

## Phase 1: Setup

- [X] T001 Confirm `ivg-iris-enterprise` is up and IVGFHIR has `HSFHIR.X0001` (`scripts/enterprise-container.sh up`; `bash .specify/scripts/bash/check-container.sh`), and record the baseline: run `tests/e2e/test_231_fhir_graph_build_e2e.py`, `tests/e2e/test_231_fhir_graph_sync_e2e.py`, `tests/e2e/test_fhir_demo_e2e.py` and `tests/unit/test_231_*` on the pristine tree
- [X] T002 [P] Create the shared grammar case table `tests/fixtures/fhir_json_links_cases.json`: rows `{"input": [...], "ok": bool, "error_contains": str|null}` covering valid `Type.element`, valid `extension:` http/https/urn, lowercase type, dotted element, empty element, whitespace, relative url, `extension:` with no url, a non-string member, a non-array, duplicates, a predicate collision, and `[]`
- [X] T003 [P] Build the knowledge fixture `tests/e2e/fixtures/fhir/knowledge/` per quickstart.md: `stage1/*.json` (Library l1, l2, b, m; PlanDefinition pd1, pd2, pd3; ActivityDefinition ad1; CarePlan cp1 with a Patient), `stage2/m2.json`, `stage3/m.json` (url U2), and `stage4.json` naming the delete of `Library/l2`; urls under `http://ex.org/ivg232/`
- [X] T004 [P] Vendor a pinned CPG example bundle into `tests/e2e/fixtures/fhir/cpg/` with a `SOURCE.md` naming its origin, version and license

---

## Phase 2: Foundational (blocks every story)

### Tests first

- [X] T005 [P] Extend `tests/unit/test_231_fhir_graph_schema.py`: `fhir_graphs.json_links VARCHAR(8000)`, `fhir_unresolved.reason VARCHAR(32)`, `fhir_definitions` and `fhir_canonical_refs` DDL with `%EXACT` url/version columns, PKs and the indexes `idx_fhir_def_url`, `idx_fhir_cref_source`, `idx_fhir_cref_url`
- [X] T006 [P] Write `tests/unit/test_232_fhir_links.py`: drive `fhir_links.parse_json_links` from `tests/fixtures/fhir_json_links_cases.json`; `link_predicate` for both forms; `DEFAULT_EXTENSIONS`
- [X] T007 Write `tests/e2e/test_232_fhir_link_rules_e2e.py` (TCP, table-driven): `ParseJsonLinks` over the same case table; `Resolve` (0 candidates, exact version 1/0/2, versionless 1/2, NULL version candidates); `SplitCanonical` (no `|`, one `|`, two `|` splits on the first, `#local` skipped, 221+ character url and version cut to 220); `SplitKeep` (lib only, ra only, both, neither, 220 truncation on the JSON side); `ExtractLinks` (top-level string, array, non-string ignored, nested extension in `action[].action[]`, `modifierExtension`, `valueReference`, depth 65 error, 10,001 matches error)
- [X] T008 Add `test_erase_clears_canonical_bookkeeping` next to `test_erase_keeps_registration_and_resets_watermarks` in `tests/e2e/test_231_fhir_graph_sync_e2e.py`: after a sync with canonical rows, `erase_graph` leaves no `fhir_definitions` or `fhir_canonical_refs` row for the graph and keeps registration

### Implementation

- [X] T009 DDL in `iris_vector_graph/schema.py`: add `json_links`, widen `reason`, add both tables and indexes (data-model.md); make T005 pass
- [X] T010 [P] Create `iris_vector_graph/fhir_links.py` (`DEFAULT_EXTENSIONS`, `parse_json_links`, `link_predicate`); make T006 pass
- [X] T011 Before editing `.cls`, load the objectscript-guardrails and objectscript-review skills. In `iris_src/src/Graph/KG/FHIRGraph.cls` add the pure methods `ParseJsonLinks`, `Resolve` (public JSON wrapper over a private local-array implementation), `SplitCanonical`, `SplitKeep`, `ExtractLinks` per contracts/objectscript.md; deploy over TCP; make T007 pass
- [X] T012 In `iris_src/src/Graph/KG/Eraser.cls` add both tables to `EraseFHIRGraphRows` with the SQLCODE -30 tolerance; deploy; make T008 pass
- [X] T013 Gate: rerun the T001 baseline suites unchanged, plus T005–T008. All pass before Phase 3

---

## Phase 3: User Story 1 — canonical edges (P1) 🎯 MVP

**Goal**: canonical search columns become edges by the R7 rule, and definition changes re-resolve referrers in the same sync.
**Independent test**: load stage 1, sync, and check every quickstart stage-1 row except the `library` split and `cqf-library` (those are US2); then stages 3 and 4 for the U2/`ad1` and `l2` rows.

### Tests first

- [X] T014 [US1] Write `tests/e2e/test_232_fhir_canonical_e2e.py`, registering with `json_links=[]` so only index canonicals apply: stage 1 outcomes for `pd2` (resolved, `version-not-found`, `ambiguous`, `no-definition`), `ad1`, `cp1`; edges carry `{"searchParam": ...}`; `fhir_unresolved` rows carry the new reasons and target `url|version`; stage 3 (`ad1` resolves to `m` in one sync); stage 4 (`L` resolves to `l1`, `L|2.0.0` becomes `version-not-found`, in one sync); an edge never changes `o_id` (compare edge ids across stages); the denylist variant; a `beforecommit` fault rolls back definitions and refs; `Rebuild` gives the same edges and rows as the incremental sync; deleting a source removes its refs, edges and unresolved rows
- [X] T015 [P] [US1] Extend `tests/unit/test_231_fhir_graph_engine.py` (or its 231 equivalent) only if the engine surface changes for US1; otherwise note "no engine change" in the task — no engine change: US1 is all in `FHIRGraph.cls`

### Implementation (`iris_src/src/Graph/KG/FHIRGraph.cls`)

- [X] T016 [US1] `LoadColumns`: admit `DataType IN ('REFERENCE','CANONICAL')`, read `FHIRPath`, store data type (piece 5) and split flag (piece 6); `Open` loads `..DefTypes` from `url` SearchColumns
- [X] T017 [US1] `RunBatch`: pass 1 over definitional keys (read `url`/`version_Value` from the type's search table, upsert or delete `fhir_definitions`, collect `affected`); pass 2 resyncs the batch plus `fhir_canonical_refs` sources with `url IN affected`, skipping `..Done`
- [X] T018 [US1] `ResyncKey`: canonical out-query per canonical column (multi-value child table and single-value main table shapes), resolve over `fhir_definitions`, apply the denylist, write edges with `searchParam` qualifiers, replace the key's `fhir_canonical_refs` rows and all its `fhir_unresolved` rows; exclude canonical reasons from the 231 target-key follow
- [X] T019 [US1] `DropNode`: delete the source's refs and the key's definition row; leave incoming canonical edges to pass 2
- [X] T020 [US1] `Rebuild`: clear both tables for the graph, run pass 1 over every live key, then pass 2; `Status` adds the three reasons and `canonical`
- [X] T021 [US1] Deploy over TCP. Gate: T014, T007, and the T001 baseline suites (FR-023, SC-003) all pass

---

## Phase 4: User Story 2 — body links and the `library` split (P2)

**Goal**: `library` becomes its own edge set, `cqf-library` and owner-added links become edges, and the link list is set at Register.
**Independent test**: default registration, stage 1 and 2 of the fixture, and the Register error and rebuild paths.

### Tests first

- [X] T022 [P] [US2] Write `tests/unit/test_232_fhir_link_engine.py`: `fhir_graph_register(json_links=...)` validates before the round trip (bad entry raises `ValueError` naming it, no `classMethodValue` call); `None` passes `""`; `[]` passes `"[]"`; a list passes its JSON; the reply's `rebuilt` passes through
- [X] T023 [P] [US2] Write the register part of `tests/unit/test_232_cli_fhir_links.py`: `--link` repeatable, `--no-links` passes `[]`, both together is a usage error, neither passes `None`
- [X] T024 [US2] Write `tests/e2e/test_232_fhir_json_links_e2e.py`, default registration: `pd1` has a `library` edge to `l1` and a `depends-on` edge to `b` and no `depends-on` edge to `l1`; `pd3` has both edges to `b`; `pd1` `cqf-library` edge to `m` with `{"jsonLink": ...}`; stage 2 makes it `ambiguous`; stage 3 resolves it to `m2`; an owner link (`ActivityDefinition.profile` or an extra extension) resolves by the US1 rule; a bad entry fails Register naming it and changes nothing; a predicate collision fails; changing the list rebuilds (`rebuilt: true`); a busy rebuild stores the list and sets `last_error`; `Status.json_links` lists every entry, including 0; removing `PlanDefinition.library` restores merged `depends-on`; restore the default list at teardown

### Implementation

- [X] T025 [US2] `FHIRGraph.cls` `Register`: `pJsonLinksJson` parameter, default list from split columns plus `DEFAULT_EXTENSIONS`, store `json_links`, compare and rebuild, busy/error handling per contracts/objectscript.md; `Open` parses `..Links`, `..LinkByType`, `..HasExt`
- [X] T026 [US2] `FHIRGraph.cls` `ResyncKey`: parse the JSON only when needed (R6), apply `SplitKeep` to split columns while `<Type>.library` is configured, add `ExtractLinks` results (canonical via `Resolve`, reference via `Classify`, `kind` column), `jsonLink` qualifiers, index qualifier wins on a shared `(p, target)`; `Status.json_links` counts from `fhir_canonical_refs`
- [X] T027 [P] [US2] `iris_vector_graph/_engine/fhir_graph.py`: `fhir_graph_register(..., json_links=None)` per contracts/python.md; make T022 pass
- [X] T028 [P] [US2] `iris_vector_graph/cli.py`: `register --link/--no-links`; make T023 pass
- [X] T029 [US2] Deploy over TCP. Gate: T024, T014, T007 and the T001 baseline suites pass

---

## Phase 5: User Story 3 — the link report (P3)

**Goal**: every canonical and body link, with its outcome and totals, from the engine and the CLI.
**Independent test**: after stage 1, the report for the graph and for `PlanDefinition/pd1` matches the quickstart table.

### Tests first

- [X] T030 [P] [US3] Extend `tests/unit/test_232_fhir_link_engine.py`: `fhir_link_report` calls `LinkReport(graph, source or "")`, rejects an empty or malformed `source`, raises on an error reply
- [X] T031 [P] [US3] Extend `tests/unit/test_232_cli_fhir_links.py`: `ivg fhir links GRAPH` table output (columns `SOURCE PARAM URL VERSION ORIGIN STATUS`, `-` for null version, param and link totals blocks), `--format json` prints the dict, `--source`, exit 1 on error
- [X] T032 [US3] Write `tests/e2e/test_232_fhir_link_report_e2e.py`: whole-graph rows equal the quickstart stage-1 table (after the US2 default registration); `source=PlanDefinition/pd1` returns only its rows; `totals.by_param` and `totals.by_link` (every entry, 0 included); an unregistered graph errors; the CLI JSON equals the engine dict

### Implementation

- [X] T033 [US3] `FHIRGraph.cls` `LinkReport(pGraph, pSource)`: read-only, status recomputed with `Resolve` and `Classify` (research R9)
- [X] T034 [P] [US3] `_engine/fhir_graph.py` `fhir_link_report`; make T030 pass
- [X] T035 [P] [US3] `cli.py` `fhir links`; make T031 pass
- [X] T036 [US3] Deploy over TCP. Gate: T032 plus every earlier gate

---

## Phase 6: Polish

- [X] T037 [P] Write `tests/e2e/test_232_fhir_cpg_smoke_e2e.py` (`@pytest.mark.slow`, non-gating): load the vendored CPG bundle through DispatchRequest into a scratch set of keys, sync, print report totals per param, assert every canonical row has a status (SC-005); clean up the loaded keys
- [X] T038 [P] Document in `docs/FHIR_GRAPH.md`: canonical edges, the resolution rule and its contrast with the server's search, the 220-character limit, json links grammar and default, the report and CLI
- [X] T039 [P] `CHANGELOG.md` 4.1.0 section for 232
- [X] T040 Run `ruff check .`, the full unit suite, and every 231/232 E2E file plus `tests/e2e/test_fhir_demo_e2e.py`; lint every changed `.md` with `markdownlint-cli2 --fix` and `prettier --write`

---

## Dependencies

- Phase 1 → Phase 2 → US1 → US2 → US3 → Polish.
- US2 depends on US1: body links resolve through the US1 path in `ResyncKey`.
- US3 depends on the refs table and the `kind` column, so it follows US2. Its engine and CLI unit tests (T030, T031) can be written during US2.

## Parallel examples

- Phase 1: T002, T003, T004.
- Phase 2: T005, T006 together; T009 and T010 together.
- US2: T022 and T023; then T027 and T028 while T025–T026 are in the `.cls`.
- US3: T030, T031; then T034, T035.

## Implementation strategy

MVP is US1: canonical index edges with the resolution rule and same-sync re-resolution. US2 and US3 each add one increment behind its own gate. All three ship together in 4.1.0 as one commit on top of 231.
