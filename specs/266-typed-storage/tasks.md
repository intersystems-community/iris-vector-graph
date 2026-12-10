# Tasks: Typed storage for property values (spec 266)

**Input**: [spec.md](spec.md), [plan.md](plan.md), [research.md](research.md), [data-model.md](data-model.md),
[contracts/](contracts/), [quickstart.md](quickstart.md), [inventory.md](inventory.md)

**Tests**: mandatory and first in every phase. An e2e file is each phase's gate. Expected values come from openCypher
(Neo4j or the TCK), never from IVG's own output. Assert database state after the call (the stored bytes and the
marker globals), not the SQL sent.

**Route ids**: `N1`-`N25` are the node writers in inventory 1a, `E1`-`E24` and `i1`-`i5` the relationship writers in
1b, and the readers are the rows of 1c. Every writer and every reader gets its own test case, named by its id.

**Where to run**: unit tests locally; e2e and benchmarks on `ivg-iris-enterprise` on the Studio, in IVG470T\*
namespaces, under `nice`, 8 cores, one heavy run at a time. Ports come from `tests/conftest.py`.

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

- [x] T001 Rebase `266-typed-storage` onto release-4.9.0 after item 11's bulk and trigger branch merges, and confirm
      the `rdf_edges` BEFORE trigger and the `%NOTRIGGER` loader insert are in `iris_vector_graph/bulk_loader.py` and
      `iris_src/src/Graph/KG/Adjacency.cls`
- [x] T002 [P] Add the value-kind fixture (every kind in the spec's Edge Cases: `'true'`, `'false'`, `'[1, 2]'`,
      `'{"a": 1}'`, `"\u0000"`, `''`, `'0.95'`, `'.95'`, `'inf'`, `'P1D'`, `'1'`, `'True'`, a string starting
      `$Char(1)`, a 40-character string, `1.0`, `1e20`, `-0.0`, NaN, both infinities, `[]`, `{}`, nested lists and
      maps, `True`, `None`) in `tests/fixtures/typed_values.py`, with openCypher's answer for each recorded from Neo4j or
      the TCK in `tests/fixtures/typed_values_oracle.json`
- [x] T003 [P] Add a legacy-namespace builder that installs the released 4.8.0 wheel into its own venv (never `/tmp`;
      under `~/.cache/ivg-bench/spec-266/venv480`) and writes the T002 fixture through 4.8.0's writers, in
      `tests/e2e/helpers/legacy_480.py`
- [x] T004 [P] Add a helper that reads `^IVG.PropType`, `^IVG.QualType` and `^IVG.EdgePropType` for a row through
      the Native API, in `tests/e2e/helpers/typed_markers.py`

## Phase 2: Foundation (blocks every user story)

### Tests first

- [x] T005 [P] Unit tests for the marker rule of data-model.md ("a marker only when the kind differs from 4.8.0's
      reading of the bytes"), one case per fixture value, node and relationship; and that the generated read guard is true for every marked
      case and false for every other, in
      `tests/unit/test_266_marker_rule.py`
- [x] T006 [P] E2E tests for `Graph.KG.TypedStore` set/get/kill by natural key, default and named graph, in
      `tests/e2e/test_266_typedstore_e2e.py`
- [x] T007 [P] E2E trigger tests on `rdf_props` and `rdf_edges`: the marker is killed by every older-style UPDATE
      (identical text, same text other kind, `%NOCHECK`, `%NOINDEX`, `%NOLOCK`, `%NOJOURN`, object save), by DELETE,
      and kept by `%NOTRIGGER`; rows of the default graph (NULL or `''` `graph_id`) and with a NULL `ekey` (no
      `<SUBSCRIPT>`, and a 4.8.0 write still succeeds); on `rdf_edges` with the spec 252 functional index declared and not, beside item 11's
      BEFORE trigger, in `tests/e2e/test_266_triggers_e2e.py`
- [x] T008 [P] E2E test that a staged marker of a typed UPDATE lands after the statement and is gone after a failed or
      rolled-back statement, in `tests/e2e/test_266_staging_e2e.py`
- [x] T009 [P] E2E test of the fingerprint check: after the 4.8.0 wheel's `initialize_schema()` (T003), a 4.9.0 typed
      write raises `ivg_typed_classes_not_deployed`, and 4.9.0's `initialize_schema()` redeploys, in
      `tests/e2e/test_266_fingerprint_e2e.py`
- [x] T010 [P] Write the SC-001 matrix (every N/E/i writer x every 1c reader x every T002 kind, default and named
      graph) as strict xfails in `tests/e2e/test_266_matrix_e2e.py`, and the SC-002 filter matrix (`=`, `<>`, `IN`,
      `<`, `<=`, `>`, `>=`, inline map, `$param`, `WITH` column, `ORDER BY`, `DISTINCT`) in
      `tests/e2e/test_266_filter_matrix_e2e.py`
- [x] T011 [P] Integration tests at the SQL layer for each new function in contracts/storage.md (`CY_TYPED_T`,
      `CY_PROPS_MAP_T`, `CY_RPROP_T`, `CY_RPROPS_MAP_T`, `CY_SORT_T`, `CY_JCMP_T`, `CY_QSET_T`), called from SQL and
      from ObjectScript, in `tests/integration/test_266_typed_udfs.py`
- [x] T012 [P] Unit test that every pre-existing `CY_*` function and `Graph.KG.*` method name keeps its 4.8.0 body
      (FR-026; compare against the 4.8.0 source tree) in `tests/unit/test_266_old_names_unchanged.py`

### Implementation

- [x] T012b [P] Static test (contracts/storage.md "Every reader has a twin or an exemption"): translate the TCK
      scenarios and the T010 matrix for a typed namespace and assert no old-name reader is applied to a stored property
      or qualifier leaf; and that no IVG delete statement uses `%NOTRIGGER`; in `tests/unit/test_266_no_old_readers.py`
- [x] T012c [P] E2E tests: the `val_key` backfill (N22) keeps every marker; a `TRUNCATE`, a graph drop and a test
      reset kill the markers in scope; a `BulkLoader` insert at a key holding a stale marker leaves it unmarked; the
      engine raises `ivg_typed_classes_not_deployed` at connect after a 4.8.0 redeploy, before any read; in
      `tests/e2e/test_266_marker_hygiene_e2e.py`
- [x] T013 Create `iris_src/src/Graph/KG/TypedStore.cls`, `TypedPropWrite.cls`, `Cypher/TypedProps.cls` and
      `TypedLedgerApply.cls` (new classes, contracts/storage.md); `TypedStore` holds (`SetProp`, `GetProp`, `KillProp`, `SetQual`, `GetQual`,
      `KillQual`, `Stage`, `Flush`, `CheckDeployed`), pure ObjectScript (AGENTS.md hard rule 2); run the
      objectscript-guardrails and objectscript-review checklists first
- [x] T014 Add the four triggers of contracts/storage.md to the table setup in `iris_vector_graph/schema.py` and the
      idempotent install step to `initialize_schema()` in `iris_vector_graph/_engine/schema.py`, with `^IVG.Typed("on")`
      and the fingerprint
- [x] T015 Add the new UDFs (`CY_TYPED_T`, `CY_PROPS_MAP_T`, `CY_RPROP_T`, `CY_RPROPS_MAP_T`, `CY_SORT_T`,
      `CY_JCMP_T`, `CY_QSET_T`) to `iris_vector_graph/schema.py`; add `Prop_SetT`/`SetValT` to
      `iris_src/src/Graph/KG/TypedPropWrite.cls` and `GetT` to `iris_src/src/Graph/KG/Cypher/TypedProps.cls`
- [x] T016 Live checks from plan Phase 2 step 3 (does IRIS keep `1.0` and `1e+20` in `%Set(..., "number")`; float
      text inside a list; any 4.8.0 direct global write to `rdf_edges`), recorded with numbers in research.md R4
- [x] T017 Typed reads in `iris_vector_graph/cypher/translator.py`: `RETURN x.p` and `ORDER BY x.p` through the row
      readers `CY_TYPED_ID` / `CY_SORT_ID`, `properties(x)` through `CY_PROPS_MAP_T`, `RETURN r.p` through `CY_RPROP_T`
      behind the leaf guard, behind a module flag so the reads can be measured on and off
- [ ] T018 **Gate SC-005.** Benchmark script `scripts/bench/typed_read_spike.py`: 100,000 nodes, shapes `RETURN n.a,
n.b, n.c`, `properties(n)`, `ORDER BY n.p`, a filter, a relationship `RETURN r.p`; at least 10 interleaved A/B
      runs each on the Studio, medians and spread. Every shape within 5% of typed reads off. If any shape is over, stop
      and report to the lead. No user story starts before this
      passes. **Deferred to the next release (Tom, 2026-12-10).**
- [x] T019 Phase gate: T005-T012 pass (T010 stays strict xfail), T018 passes. Passes with the listed known failures; the rest are deferred to the next release (Tom, 2026-12-10).

## Phase 3: User Story 1 - A string reads back as a string (P1)

**Goal**: every writer stores a marker for a string that spells another kind; every reader answers the string.
**Independent test**: the node and relationship rows of the T010 matrix for string kinds pass.

### Tests first

- [x] T020 [P] [US1] Unit tests for `prop_values.decode_typed_text` with the new "S" meaning and the marker kinds in
      `tests/unit/test_266_decode.py`
- [x] T021 [P] [US1] E2E tests, one per node writer `N1`-`N24` (N25 is read-only: assert it writes nothing), that the
      string kinds of T002 are stored with the expected marker and unchanged bytes, and that a write of the same text
      as another kind (30 over `'30'`, `true` over `'true'`) writes (FR-003), in
      `tests/e2e/test_266_us1_node_writers_e2e.py`
- [x] T022 [P] [US1] E2E tests, one per reader in inventory 1c, that a stored `'true'`, `'[1, 2]'`, `'{"a": 1}'`,
      `"\u0000"` reads back as the string, and the boolean, list, map and `''` as themselves, including REST, Bolt
      (packed type) and GraphQL, in `tests/e2e/test_266_us1_readers_e2e.py`
- [x] T023 [P] [US1] E2E test of spec US1 scenario 1 and quickstart "A string stays a string" verbatim in
      `tests/e2e/test_266_us1_quickstart_e2e.py`

### Implementation

- [x] T024 [US1] Python node writers set markers: `create_node`, `store_node`, `bulk_create_nodes` (both paths),
      endpoint `id` rows, `reify_edge`, `load_networkx`, `import_rdf` in `iris_vector_graph/_engine/nodes_edges.py`,
      `iris_vector_graph/_engine/schema.py`, `iris_vector_graph/_engine/snapshot.py`
- [x] T025 [US1] `BulkLoader.load_nodes` sets markers for ambiguous strings after its insert in
      `iris_vector_graph/bulk_loader.py`; `IRISSqlStore` bulk nodes in `iris_vector_graph/stores/iris_sql_store.py`
- [x] T026 [US1] ObjectScript writers: `Graph.KG.EdgeScan` (`BulkIngestNodesSQL`, `RegisterDefaultNode`),
      `Graph.KG.FHIRGraph` property writes, through `TypedStore` in `iris_src/src/Graph/KG/EdgeScan.cls` and
      `iris_src/src/Graph/KG/FHIRGraph.cls`
- [x] T027 [US1] Cypher node writes (`CREATE`, `SET`, `+=`, `= map`, `MERGE ON CREATE/ON MATCH`, `FOREACH ... SET`)
      call the typed names and stage markers in `iris_vector_graph/cypher/translator.py`
- [x] T028 [US1] Readers: `RETURN x.p`, `properties(x)`, whole node, `collect(n)`, `WITH` columns, list and map
      elements, path elements, `CALL` yields read through `CY_TYPED_T` / `CY_PROPS_MAP_T` in
      `iris_vector_graph/cypher/translator.py`; `get_node`/`get_nodes` and property scans in
      `iris_vector_graph/_engine/nodes_edges.py` and `iris_vector_graph/_engine/query.py`; `IRISSqlStore` reads
- [x] T029 [US1] `Graph.KG.Cypher.TypedProps.GetT` used by the native plans (`Graph/KG/Cypher/Gen.cls`, `Exec.cls`) so
      native and SQL routes agree
- [x] T030 [US1] Direction-symmetry e2e for every translator change (constitution VII) in
      `tests/integration/test_266_direction_symmetry.py`
- [x] T031 [US1] Phase gate: T020-T023 and T030 pass; the US1 rows of T010 flip from xfail to pass; full TCK
      (`scripts/tck/run_sharded.sh`) on drivers 5.4.0 and 5.4.1 with 0 regressions against `results.tsv`. Passes with the listed known failures; the rest are deferred to the next release (Tom, 2026-12-10).

## Phase 4: User Story 2 - Relationship property types survive a Cypher write (P1)

**Goal**: relationship writers store native JSON leaves and row markers; filters and reads use them.
**Independent test**: the relationship rows of T010 and the relationship cells of the filter matrix pass.

### Tests first

- [x] T032 [P] [US2] E2E tests, one per relationship writer `E1`-`E24` and `i1`-`i5`, of the stored qualifiers bytes
      (native leaves) and the row marker, and the same-text-other-kind write (FR-003); a 4.9.0 single-leaf `SET r.k`, `REMOVE r.k` and ledger `set_qual` on
      a row whose other leaves carry markers keep those markers, in `tests/e2e/test_266_us2_edge_writers_e2e.py`
- [x] T033 [P] [US2] E2E tests of spec US2 scenarios 1-4 and quickstart "A relationship number survives a Cypher
      write" in `tests/e2e/test_266_us2_e2e.py`
- [x] T034 [P] [US2] E2E test that an older write to one leaf unmarks the whole row and the others read by 4.8.0's
      rule (documented granularity, research R4) in `tests/e2e/test_266_us2_row_granularity_e2e.py`

### Implementation

- [x] T035 [US2] Native JSON leaves in Cypher `CREATE`/`MERGE` (`_rel_literal_props`, keyed multigraph creates,
      `_dyn_json_leaf`) and `SET r.k` (`CY_QSET_T` replacing `IVGJSONSET` on the 4.9.0 path; floats keep their point)
      in `iris_vector_graph/cypher/translator.py`
- [x] T036 [US2] `create_edge(weight=)` writes a JSON number; `set_edge_weight`, `bulk_create_edges`, `store_edge`,
      `BulkLoader.load_edges`, temporal adoption rows set row markers, in `iris_vector_graph/_engine/nodes_edges.py`
      and `iris_vector_graph/bulk_loader.py`
- [x] T037 [US2] Typed temporal edge attributes (FR-002; Tom, 2026-12-09, in place): `Graph.KG.TemporalIndex`
      writes and reads `^KG("edgeprop")` values with their kinds, starting from the draft diff in the 4.9.0 bench
      notes; the i5 cells flip from strict xfail to pass
- [x] T038 [US2] Relationship readers (`CY_REL_PROP` sites, `CY_RETYPE_MAP`, `RETURN r`, `properties(r)`) through
      `CY_RPROP_T` / `CY_RPROPS_MAP_T`; remove `parse_rel_prop_text`'s Python guess (AGENTS.md hard rule 1) in
      `iris_vector_graph/cypher/translator.py`, `iris_vector_graph/prop_values.py`, `iris_vector_graph/_engine/query.py`
- [x] T038b [US2] Direction-symmetry e2e for the relationship translator changes in
      `tests/integration/test_266_us2_direction_symmetry.py`
- [x] T039 [US2] Phase gate: T032-T034 pass; the US2 rows of T010 pass; direction-symmetry; full TCK on both drivers. Passes with the listed known failures; the rest are deferred to the next release (Tom, 2026-12-10).

## Phase 5: User Story 3 - Filters, sorts and arithmetic read the stored type (P2)

**Goal**: comparison, ordering and arithmetic by kind; the boolean legacy match and the `'inf'` rule removed.
**Independent test**: the T010 filter matrix passes.

### Tests first

- [ ] T040 [P] [US3] E2E tests of spec US3 scenarios 1-5 and quickstart "Sorting reads the type; arithmetic reads
      the text" in `tests/e2e/typed266_filters.py` (the SC-002 filter matrix: scenarios 1, 3, 4) and
      `tests/e2e/test_266_known_issues_examples_e2e.py` (scenarios 2, 5 and the quickstart)
- [ ] T041 [P] [US3] E2E tests that `= true` matches only a boolean and that stored `'inf'`, `'Infinity'` never match a
      number filter, for every equality shape listed in KNOWN_ISSUES "A boolean in an equality also matches", in
      `tests/e2e/typed266_filters.py` (literal, `$param`, inline map, `IN`, `WITH`) and
      `tests/e2e/test_266_known_issues_examples_e2e.py` (the `UNWIND` element and parameter list)
- [x] T042 [P] [US3] Unit tests that `number_spellings` and the boolean-spelling expansion are no longer emitted for
      typed namespaces in `tests/unit/test_266_filter_sql.py`

### Implementation

- [x] T043 [US3] Typed comparisons (`CY_JCMP_T`, equality, `IN`, ordering comparisons, inline maps, `$param`, `WITH`
      columns) and `ORDER BY` through `CY_SORT_T` in `iris_vector_graph/cypher/translator.py`
- [x] T044 [US3] `+`, `size()`, `toString()`, `toInteger()`, `toFloat()`, `toBoolean()`, list predicates over stored
      values read the kind in `iris_vector_graph/schema.py` (`CY_ARITH`, `CY_STR_SIZE`, `CY_TOSTRING` typed twins) and
      the translator
- [x] T045 [US3] Remove the boolean legacy-spelling match and the `'inf'` text rule from typed namespaces in
      `iris_vector_graph/prop_values.py` and `iris_vector_graph/cypher/translator.py`
- [x] T045b [US3] Direction-symmetry e2e for the filter and sort changes in
      `tests/integration/test_266_us3_direction_symmetry.py`
- [x] T046 [US3] Phase gate: T040-T042 pass; the T010 filter matrix passes; direction-symmetry; full TCK on both
      drivers. Passes with the listed known failures; the rest are deferred to the next release (Tom, 2026-12-10).

## Phase 6: User Story 4 - The ledger records and writes typed values (P2)

**Goal**: typed changesets, typed records in flags, (kind, value) no-op skip, typed replay, diff and export.
**Independent test**: spec US4 scenarios; every pinned-bytes test unchanged.

### Tests first

- [x] T047 [P] [US4] Run the pinned-bytes tests of research R5 before any ledger change and keep them unchanged:
      `tests/unit/test_480_state_root_oracle.py`, `tests/unit/test_480_ledger_chain.py`,
      `tests/unit/test_480_ledger_chain_source.py`, `tests/unit/test_480_unreadable_export.py`,
      `tests/unit/test_263_ledger_export_stable.py`, and the e2e files listed in R5; record the run
- [x] T048 [P] [US4] Unit tests for the wire op `type`, canonical value text and the fingerprint rule (a string spelling another kind
      keeps `type` in the fingerprint)
      (contracts/ledger-format.md); change `tests/unit/test_ledger_changeset.py::test_values_are_strings` on purpose to
      the typed contract in `tests/unit/test_266_changeset_types.py`
- [x] T049 [P] [US4] Unit tests for record flags `pt=`, `nt=`, `rv=2` order and the version 1 canonical bytes in
      `tests/unit/test_266_record_flags.py`
- [x] T050 [P] [US4] E2E tests of spec US4 scenarios 1-5 and quickstart "The ledger keeps types", the (kind, value) no-op skip (FR-021), and chains
      committed by the 4.8.0 and 4.7.2 wheels (T003) then by 4.9.0, verified by both versions, in `tests/e2e/test_266_us4_e2e.py`
- [x] T051 [P] [US4] E2E test that `post_commit_properties` stores `True` as a boolean (route N14) and the as-of
      scratch namespace (N15, E24) keeps kinds, in `tests/e2e/test_266_us4_routes_e2e.py`
- [x] T052 [P] [US4] E2E tests for spec 265 diff, diff report and its inverse (the revert), reconstruct and as-of
      carrying kinds (FR-022), including a type-only change (30 over `'30'`), which diff, merge and revert treat as a
      change though the state root is unchanged, in
      `tests/e2e/test_266_us4_version_control_e2e.py`

### Implementation

- [x] T053 [US4] Typed values in `Changeset` (`set_property`, `create_node`, `upsert_node`, qualifier ops) and
      `RevisionRecord.new_kind`/`prior_kind` in `iris_vector_graph/ledger/changeset.py` and
      `iris_vector_graph/ledger/client.py` (fix `post_commit_properties`)
- [x] T054 [US4] Typed apply in `iris_src/src/Graph/KG/TypedLedgerApply.cls`, a new class (`SetProp`, `MergeQuals`, `PersistQuals`,
      `OpCreateRel`, `OpQual` typed twins; native qualifier leaves; (kind, value) skip) and record flags in
      `iris_src/src/Graph/KG/Ledger.cls`
- [x] T055 [US4] Typed replay, diff and export version 3 in `iris_vector_graph/ledger/replay.py`,
      `iris_vector_graph/ledger/diff_report.py`, `iris_vector_graph/ledger/export.py`,
      `iris_vector_graph/ledger/asof_scratch.py`; state root unchanged in `iris_vector_graph/ledger/state_root.py`
- [x] T055b [US4] Typed genesis (FR-019; found 2026-12-09): `ledger.enable()` on a namespace holding typed values
      records each value's kind in the genesis revision, and adoption keeps it. New class
      `iris_src/src/Graph/KG/TypedLedgerGenesis.cls` (typed `Capture` and `Adopt`) and a `TypedLedger.Enable` that
      calls it; `import_graph_ndjson` reads ledger export version 3 (a typed `{type, value}` goes through the typed
      writers). Tests first: as-of and reconstruct of a genesis revision answer a typed string `"2"` as a string, and
      the spec 263 export, import, export round trip is byte-stable on a typed namespace (the fifth repinned case stays
      a strict xfail until this lands)
- [x] T056 [US4] Phase gate: T047 unchanged and green; T048-T052 pass. Passes with the listed known failures; the rest are deferred to the next release (Tom, 2026-12-10).

## Phase 7: User Story 5 - Upgrade, status, and what an older IVG sees (P2)

**Goal**: `initialize_schema()` turns typed storage on with no marker pass; `status()`, `verify()`,
`retype_legacy_booleans()`, exports and snapshots; 4.8.0 keeps working.
**Independent test**: spec US5 scenarios on legacy namespaces built from frozen DDL and from the 4.8.0 wheel.

### Tests first

- [x] T057 [P] [US5] E2E upgrade tests from 4.8.0, 4.7.x, 3.x and 2.x namespaces (frozen DDL, the
      `tests/e2e/test_upgrade_dry_run_2x.py` pattern) holding the T002 fixture: every value reads as 4.8.0 read it
      (FR-011), pre-4.1.0 spellings read as strings (FR-012), in `tests/e2e/test_266_us5_upgrade_e2e.py`
- [x] T058 [P] [US5] E2E dry-run test proven read-only by a whole-namespace before/after snapshot, and an interrupted
      upgrade resumed, in `tests/e2e/test_266_us5_dry_run_e2e.py`
- [ ] ~~T059~~ [US5] Dropped (Tom, 2026-12-09; spec FR-017): an older IVG on an upgraded namespace is unsupported, so
      no test runs the 4.8.0 wheel against one. The upgrade tests (T057) hold that values written before the upgrade
      read as before.
- [x] T060 [P] [US5] E2E tests for `status()["typed_storage"]` and the three `verify()` drift kinds with their
      repairs, in `tests/e2e/test_266_us5_status_verify_e2e.py`
- [x] T061 [P] [US5] E2E tests for `retype_legacy_booleans(properties, graph=, dry_run=)`: dry run read-only by
      snapshot, counts, the write, a named graph, in `tests/e2e/test_266_us5_retype_e2e.py`
- [x] T062 [P] [US5] E2E round trips: NDJSON export and import (4.8.0 file into 4.9.0, 4.9.0 file into an empty
      namespace, the `$ivg_type` map escape), snapshot and restore (4.8.0 archive, 4.9.0 archive), spec 263 export
      byte-stable twice, in `tests/e2e/test_266_us5_export_e2e.py` (the export twice of a typed revision is
      `tests/e2e/test_266_us4_history_e2e.py`'s)
- [x] T063 [P] [US5] E2E tests that a re-key, the legacy rescue and a graph move carry or kill markers (research R8),
      and a case per existing delete path for the new dimension (AGENTS.md), in `tests/e2e/test_266_us5_rebuilds_e2e.py`

### Implementation

- [x] T064 [US5] `initialize_schema()` typed-storage step and its dry-run report; `status()["typed_storage"]` in
      `iris_vector_graph/_engine/schema.py`
- [x] T065 [US5] `retype_legacy_booleans()` and its repair twin `prune_type_markers()` in
      `iris_vector_graph/_engine/typed_admin.py` (`TypedAdminMixin`, a base of the engine in `iris_vector_graph/engine.py`)
- [x] T066 [US5] Drift kinds `marker_contradicts_value`, `marker_without_row`, `classes_not_typed` in
      `iris_src/src/Graph/KG/GraphVerify.cls` and the Python `verify()` wrapper
- [x] T067 [US5] Typed NDJSON export/import and snapshot globals in `iris_vector_graph/_engine/snapshot.py`
- [x] T068 [US5] Re-key, legacy rescue and graph-move steps kill markers: the update and delete triggers kill the
      marker of each row they touch, and `initialize_schema()`'s typed-storage step calls
      `Graph.KG.TypedAdmin.PruneOrphans` for the markers at keys no row holds (data-model.md "Lifecycle")
- [x] T069 [US5] Phase gate: T057-T063 pass (drivers 5.4.0 and 5.4.1)

## Phase 8: User Story 6 - ObjectScript callers get the same types (P3)

**Goal**: `IVG.CypherEngine.Execute` and `Graph.KG.*` answer the same kinds as Python.
**Independent test**: the T010 matrix run from ObjectScript agrees with the Python run.
**Status**: deferred to the next release (Tom, 2026-12-10). The T070 tests are written, unmerged.

- [ ] T070 [P] [US6] E2E test that runs the T010 matrix through `##class(IVG.CypherEngine).Execute(...)` and compares
      each value and kind with the Python answer (SC-008) in `tests/e2e/test_266_us6_objectscript_e2e.py`. **Deferred to the next release (Tom, 2026-12-10).**
- [ ] T071 [US6] Document and implement the rule an ObjectScript caller uses to tell kinds apart in a result (the
      marked text of `prop_values.py` clause 1) in `iris_src/src/IVG/CypherEngine.cls` and `docs/USER_GUIDE.md`. **Deferred to the next release (Tom, 2026-12-10).**
- [ ] T072 [US6] Phase gate: T070 passes. **Deferred to the next release (Tom, 2026-12-10).**

## Phase 9: Polish

- [x] T072b SC-003: run every KNOWN_ISSUES example of the spec's Background table as written and assert openCypher's
      answer, in `tests/e2e/test_266_known_issues_examples_e2e.py`. On 266-typed-storage 25952005 (2026-12-10): 74
      pass and 32 are strict xfails for the next release, each answering as 4.8.0 does: arithmetic and `size()` of a
      stored string (new KNOWN_ISSUES entry, US3 scenarios 2 and 5, the quickstart's `c.code + 1`) and the sort of a
      string the query builds.
- [ ] T073 Flip every remaining strict xfail in T010 to pass; no xfail may remain for a route in the inventory. **Deferred to the next release (Tom, 2026-12-10).**
- [ ] T074 SC-004 on the final branch: `bulk_create_nodes`, `bulk_create_edges`, `bulk_ingest_edges`, `BulkLoader`,
      at least 10 interleaved A/B runs against release-4.9.0 without the feature, within 5%; the
      `BulkIngestEdgesSQL` floor holds (`tests/e2e/test_stress_ingest.py`). **Deferred: perf accepted for 4.9.0 (Tom, 2026-12-10).**
- [ ] T075 SC-005 rerun on the final branch with `scripts/bench/typed_read_spike.py` (spike on and off replaced by
      release-4.9.0 against this branch). **Deferred to the next release (Tom, 2026-12-10).**
- [ ] T076 SC-006: upgrade of a 10-million-value namespace under 1 minute, timed on the Studio
- [ ] T077 [P] Docs: remove or narrow the KNOWN_ISSUES entries in the spec's Background table and every typed-storage
      "planned for 4.8.0" sentence in `docs/KNOWN_ISSUES.md`; USER_GUIDE typed values and the ObjectScript rule;
      regenerate `docs/API_REFERENCE.md` with `scripts/dev/gen_api_reference.py`; UPGRADE notes (what the upgrade
      does, its time per million values, FR-017, row-level relationship markers, the no-statement exception,
      `retype_legacy_booleans()`, `= true` no longer matching `'1'`/`'True'`, `'inf'` text, idempotency keys for typed
      changesets); CHANGELOG entries; run markdownlint and prettier on each file. KNOWN_ISSUES gains: the
      one-character string NUL inside a list or map a query builds (`collect(n.p)`, `{v: n.p}`, `properties(n)`,
      `[n.p][0]`) reads as `''`, because IRIS's JSON functions spell SQL's `''` as `"\u0000"` (4.6.0 R274); a property
      holding NUL reads as NUL (strict xfails in `tests/e2e/test_266_us1_readers_e2e.py`)
- [x] T078 Full TCK on drivers 5.4.0 and 5.4.1, 0 regressions, 0 scenarios missing
- [ ] T079 Installed-wheel test and a fresh-namespace deploy (AGENTS.md testing rules)
- [ ] T080 `scripts/ci-parity.sh` and the parallel e2e gate (`env -u IVG_NAMESPACE IVG_GATE=1`)
- [ ] T081 Coverage of the changed lines in the background at low priority against the committed baseline (never
      blocking)

## Dependencies

- Phase 1 → Phase 2 → (Phase 3, Phase 4 in either order; both P1) → Phase 5 → Phase 6, Phase 7 (independent of each
  other) → Phase 8 → Phase 9.
- Phase 5 needs Phases 3 and 4 (filters read the same markers). Phase 7's export work (T067) needs Phase 6's export
  version 3 (T055).
- T018 blocks every story.

## Parallel examples

- Phase 2 tests: T005-T012 are separate files and run in parallel.
- US1: T020-T023 in parallel; T024-T026 (Python and ObjectScript writers) in parallel once T020-T023 exist.
- US4: T047-T052 in parallel.
- US5: T057-T063 in parallel.

## Implementation strategy

MVP is Phase 2 plus US1 and US2 (the two silent wrong answers). Each later phase ships only with its gate green.
Workers: at most 3 at a time, each in its own worktree and IVG470T\* namespaces; the lead merges and runs the gates.
