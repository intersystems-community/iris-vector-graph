---
description: "Task list for spec 226 — embedding identity and width contract"
---

# Tasks: Embedding Identity and Width Contract

**Input**: Design documents from `/specs/226-embedding-identity-contract/`
**Prerequisites**: [plan.md](./plan.md), [spec.md](./spec.md), [research.md](./research.md),
[data-model.md](./data-model.md), [contracts/](./contracts/)

**Tests**: MANDATORY. Constitution Principle III requires the test to be observed failing
before the code it tests exists. Principle IV and Gate 1 require a live E2E gate per user
story, not in a polish phase. Neither is negotiable here.

**Mocking**: no `mock.patch` against `embeddings.py` attributes in this feature.
`mock.patch(..., create=True)` previously fabricated missing attributes and hid three real
`NameError`/`AttributeError` bugs in that module. Unit tests cover only code with no IRIS
dependency: `iris_vector_graph/embedding_identity.py` and the container-status helper
extracted from `tests/conftest.py`.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: parallelizable — different file, no dependency on an incomplete task
- **[Story]**: US1–US5 from spec.md

---

## Phase 1: Setup

- [X] T001 Start and verify the enterprise container: `scripts/enterprise-container.sh up`,
      then confirm `docker ps --filter name=ivg-iris-enterprise` shows
      `Up ... (healthy)` and `0.0.0.0:31972->1972/tcp`. Export
      `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972`. Never use `ivg-iris`
      (`MaxServerConn=1` causes license failures).
- [X] T002 Record the baseline suite result before any change:
      `.venv/bin/pytest tests/unit tests/integration -q` and save the pass/fail counts in
      this file's Notes section, so a regression introduced by this feature is
      distinguishable from the known pre-existing `test_193 TestKhopFastPathE2E` failure.
      **Measured 2026-09-19 against `ivg-iris-enterprise`** — see Notes: unit 8709P/20S/0F;
      scoped integration 263P/4S/15F. A whole-`tests/integration` run is not obtainable in
      one process: the driver SIGSEGVs in `test_cypher_multi_type.py` and
      `test_cypher_rd.py`, pre-existing and unrelated to this feature, so the baseline is
      the 14 suites that touch embeddings, schema, admin, index, and vector paths.

---

## Phase 2: Foundational (blocking — all user stories depend on these)

**The container fixture must be trustworthy before any live test is written.** A stopped
container currently lets `IRISContainer.attach` succeed and the suite silently falls
through to `localhost:1972`; that has voided two measurements in this project already
(research §7). Every E2E gate below is worthless until this is fixed.

- [X] T003 Write a failing test in `tests/unit/test_conftest_container_guard.py` asserting
      that the container-status helper rejects a container whose Docker state is not
      `running`, and accepts one that is. No IRIS connection involved.
- [X] T004 Harden `tests/conftest.py` `iris_test_container` (lines ~41-92): after
      `IRISContainer.attach(_GQS_CONTAINER)` succeeds, query the container's Docker status
      and `pytest.fail` with an actionable message when it is not `running`. Keep the
      existing `pytest.fail` branch for an absent container (Gate 1). Extract the status
      check as a module-level helper so T003 can import it.
- [X] T005 Verify T004 did not convert an existing pass into a failure:
      `.venv/bin/pytest tests/integration/test_embed_queue_e2e.py -q` with the container
      running, then stop the container, re-run, and confirm it now **fails** rather than
      silently passing against `localhost:1972`. Restart the container afterwards.

- [X] T006 [P] Write failing unit tests in
      `tests/unit/test_embedding_identity_normalization.py` covering
      `normalize_model_key` (strip, case-fold, whitespace collapse, `ValueError` on empty),
      the closed `MECHANISMS` set, `identity_from_config` mechanism defaulting, and every
      row of the `conflicts` table in `contracts/embedding_identity_api.md` — including
      that a recorded `model_key=None` never conflicts while its width still does, and that
      two configs differing only in JSON key order **do** conflict.
- [X] T007 Create `iris_vector_graph/embedding_identity.py`: `MECHANISMS`, frozen
      `EmbeddingIdentity` with `is_unknown`, `normalize_model_key`,
      `identity_from_config`, `conflicts`. Pure module — no `iris` import, no engine
      reference. Run T006 to green.
- [X] T008 Add `EmbeddingIdentityConflict(ValueError)` to
      `iris_vector_graph/exceptions.py` alongside the existing
      `NamespaceConsistencyError`, with a constructor that formats table, recorded
      identity, offered identity, the differing field, and — for a width conflict — the
      statement that the column declaration is what has to change (FR-013).

**Checkpoint**: normalization and the exception exist and are unit-green; the container
fixture fails loudly on a stopped container.

---

## Phase 3: User Story 1 — A table states what it holds (P1)

**Goal**: every embedding table has a registry row recording model, width, dtype, and when
the identity was set (FR-001–005).

**Independent test**: on a fresh schema, `SELECT * FROM Graph_KG.embedding_registry`
returns one row per table in `VECTOR_TABLE_NAMES` with the configured model and the
declared width.

- [X] T009 [US1] Write a failing E2E test
      `tests/integration/test_embedding_registry_e2e.py::test_fresh_schema_records_identity`
      using the `iris_connection` fixture and `SKIP_IRIS_TESTS` defaulting to `"false"`:
      `initialize_schema()` on a clean namespace, then assert one row per embedding table
      with `mechanism='iris-embedding-config'`, the normalized `model_key`, the declared
      `dimension`, `dtype='DOUBLE'`, a non-null `set_at`, `graph_id=''`, and
      `set_by='claimed'`.
- [X] T010 [P] [US1] Write a failing E2E test in the same file asserting the column shape
      matches `contracts/embedding_registry.sql`: primary key `(table_name, graph_id)`,
      `graph_id` default `''` and `NOT NULL`, `mechanism`/`model_key` nullable, no `text`
      columns.
- [X] T011 [P] [US1] Write a failing E2E test asserting `set_embedding_identity` rejects a
      table outside `VECTOR_TABLE_NAMES`, a non-empty `graph_id`, a mechanism outside the
      closed set, and an identity with `is_unknown=True` — each `ValueError` (FR-003,
      FR-004).
- [X] T011a [US1] Write a failing E2E test
      `tests/integration/test_embedding_registry_e2e.py::test_concurrent_claim_of_adopted_row`
      exercising the atomicity FR-009 requires: seed one adopted row (model `NULL`), then
      have two connections call `set_embedding_identity` with **different** `model_key`s at
      the recorded width from two threads. Assert exactly one succeeds, the other raises
      `EmbeddingIdentityConflict`, and a single `SELECT` afterwards shows the winner's
      `model_key` — never a blend, never the loser's. The loser must fail because its
      `UPDATE ... WHERE model_key IS NULL` returned rowcount 0 and the re-read disagreed,
      not because of a timing accident: run the pair in a loop (≥20 iterations) so a
      non-atomic implementation cannot pass by luck.
- [X] T012 [US1] Add the registry DDL to `iris_vector_graph/_engine/schema.py`
      `initialize_schema`, exactly as in `contracts/embedding_registry.sql`, ordered so the
      registry exists before the adoption step. Strip trailing `;` before sending to IRIS.
- [X] T013 [US1] Implement `get_embedding_identity` and `set_embedding_identity` on the
      schema mixin per `contracts/embedding_identity_api.md`, including the four `set_`
      cases (insert / claim-over-adopted / no-op / conflict), the `force=True` override
      recorded as `set_by='forced'` with a `WARNING`, and the atomic
      `UPDATE ... WHERE model_key IS NULL` claim (FR-009).
- [X] T014 [US1] Export both methods through the `iris_vector_graph/engine.py` facade and
      `__init__.py` so `EmbeddingIdentity` and `EmbeddingIdentityConflict` are importable
      from the package root.

**Phase gate**: T009–T011a pass live against `ivg-iris-enterprise`. Do not start Phase 4
until they do.

---

## Phase 4: User Story 2 — A second writer with a different model is refused (P1)

**Goal**: a write whose declared identity conflicts with the recorded one raises, and
nothing is written (FR-010–014). The decisive case is **same width, different model**: no
IRIS error fires, distances compute, rankings are meaningless. It cannot be mocked.

**Independent test**: two engines at the same width with different models; the second's
`store_embedding` raises and the row count stays unchanged.

- [X] T015 [US2] Write a failing E2E test
      `tests/integration/test_embedding_identity_refusal_e2e.py::test_same_width_different_model_refused`:
      engine A claims at width 128 and writes; engine B declares a different model at
      width 128 and calls `store_embedding`; assert `EmbeddingIdentityConflict` and assert
      via SQL that B's `node_id` is absent. The same-width case is the point — assert the
      widths are equal in the test so a future reader cannot mistake it for a width check.
- [X] T016 [P] [US2] Write a failing E2E test for `store_embeddings`: a conflicting batch
      writes **no** vectors, not a partial prefix.
- [X] T017 [P] [US2] Write a failing E2E test asserting the refusal message names the
      table, the recorded identity, the offered identity, and the differing field, and that
      a width conflict says the column declaration has to change (FR-013).
- [X] T018 [P] [US2] Write a failing E2E test asserting the refusal is **not** swallowed
      when reached through `initialize_schema` — the `except Exception` at
      `_engine/schema.py:273-276` currently turns any exception from dimension migration
      into `logger.warning` (SC-006). Assert the exception propagates.
- [X] T018a [P] [US2] Write a failing E2E test asserting enforcement is **not opt-in** and
      does not degrade to a warning (FR-014). Three assertions: (a) no constructor argument,
      environment variable, or module flag disables the check — the conflicting write raises
      with the engine constructed exactly as the default path constructs it; (b) with
      `caplog` at `WARNING`, a conflicting `store_embedding` emits **no** log record that
      substitutes for the exception, i.e. the call raises rather than logging and
      continuing; (c) an engine offering the undeclared identity (no `embedding_config`, no
      local embedder) at the **wrong width** is still refused — the width half of the 2×2
      holds in the cell where no model is declared, so declaring nothing is not a way past
      the contract.
- [X] T019 [US2] Implement enforcement in `iris_vector_graph/_engine/embeddings.py`
      `store_embedding` (~:180) and `store_embeddings` (~:215): read the registry once per
      call, compare, raise on conflict. The check MUST run **before** the existing
      dimension-inference fallback (`:183-190`, `:220-227`) which otherwise mutates
      `self.embedding_dimension` to the wrong width first.
- [X] T020 [US2] Narrow the handler at `iris_vector_graph/_engine/schema.py:273-276` to the
      exception types `ALTER TABLE` legitimately raises, so `ValueError` and
      `EmbeddingIdentityConflict` propagate instead of becoming a log line (FR-012).
- [X] T021 [US2] Implement enforcement in `_upsert_node_embedding` (`:784`) against the
      identity resolved by its caller.

**Phase gate**: T015–T018a pass live. Also re-run
`tests/integration/test_embeddings_integration.py` and
`tests/unit/test_vector_dimension_migration.py` — T020 changes what escapes
`initialize_schema`, and those suites exercise it.

---

## Phase 5: User Story 3 — An existing installation adopts the contract (P1)

**Goal**: a database already holding vectors gains a registry row derived from the live
column declaration, with the model explicitly unknown, without re-embedding and without
operator action (FR-006–009, FR-020).

**Independent test**: populate vectors, drop the registry table, run `initialize_schema`,
and confirm an adopted row whose `dimension` matches the dictionary and whose `model_key`
is `NULL` — then confirm a first writer at that width claims it.

- [X] T022 [US3] Write a failing E2E test
      `tests/integration/test_embedding_registry_e2e.py::test_adoption_from_live_declaration`:
      with vectors present and no registry row, `initialize_schema` produces a row with
      `set_by='adopted'`, `model_key IS NULL`, `mechanism IS NULL`, and `dimension` equal
      to `GraphSchema.get_embedding_dimension` for that table — **not**
      `constants.DEFAULT_EMBEDDING_DIMENSION` and not the `.cls` value. On
      `ivg-iris-enterprise` these three differ (128 / 768 / 384), which is what makes the
      assertion meaningful.
- [X] T023 [P] [US3] Write a failing E2E test asserting adoption does not read or modify
      vector data: capture a checksum of the embedding rows before and after, and assert
      equality (FR-007).
- [X] T024 [P] [US3] Write a failing E2E test for the claim: after adoption, a writer
      declaring a model at the recorded width claims the row (`set_by='claimed'`), and a
      writer at a **different** width is refused even though no model was ever claimed
      (FR-008).
- [X] T025 [P] [US3] Write a failing E2E test for a column with no declared length: the
      row records `dimension = NULL` and the outcome map reports
      `adopted_no_declared_width`. This is the `SQLCODE -260` case — `-260` is raised off
      the column declaration, not the data.
- [X] T026 [US3] Implement `adopt_embedding_identities(cursor)` in
      `iris_vector_graph/_engine/schema.py`, iterating `constants.VECTOR_TABLE_NAMES` and
      using the existing `GraphSchema.get_embedding_dimension` as the adoption primitive.
      Returns the documented outcome map. Never overwrites, never guesses a model, never
      consults the engine's own `embedding_config`.
- [X] T027 [US3] Call `adopt_embedding_identities` from `initialize_schema` after the
      registry DDL and before `_migrate_vector_dimensions`, so the recorded expectation
      exists before anything alters a column.

**Phase gate** — **MET** (2026-09-19): the two spec-226 E2E suites are 29/29 green, and
the scoped integration re-run is **15 failed, 302 passed, 4 skipped** — the same 15
failures as the T002 baseline, one-for-one, with 29 new passes on top.

One finding from this gate: `test_adoption_from_live_declaration` originally asserted the
adopted width through a full `initialize_schema`, which cannot work. Step 3c adopts the
live declaration, then step 4 migrates every vector column to the engine's configured
width and `_sync_recorded_dimension` legitimately moves the fresh row to match. A row read
after a full init therefore holds the post-migration width. The test now asserts the
witness width through `adopt_embedding_identities` directly and covers the full init path
separately, asserting the recorded width agrees with the column as it then stands.

Second finding, a real regression this gate caught: the width-conflict message had dropped
the phrase `dimension mismatch`, which `store_embedding` raised before this feature and
which `tests/integration/test_embeddings_paths.py:80` matches on. Restored in
`embedding_identity.conflicts` and pinned by a unit test — FR-020 covers error wording
callers already depend on, not just schema.

**Phase gate**: T022–T025 pass live, and a full `tests/integration` run shows no new
failures against the T002 baseline — FR-020 is the promise that an existing installation
is not broken, and the existing integration suite _is_ an existing installation.

---

## Phase 6: User Story 3 (continued) — the embed queue carries its configuration

The queue is the one seam where the declared configuration exists in the database and
never reaches Python: `ClaimPendingBatch` pushes `reqId`, `text`, and `node_id` only, while
`Enqueue` has always written `^EmbedQueue(reqId, "config")` (research §3). FR-011 cannot be
satisfied in Python alone.

- [X] T028 [US3] Write a failing E2E test
      `tests/integration/test_embed_queue_identity_e2e.py::test_claim_batch_returns_config`
      asserting each entry returned by `Graph.KG.EmbedQueue.ClaimPendingBatch` carries a
      `config` field equal to what `Enqueue` stored.
- [X] T029 [P] [US3] Write a failing E2E test asserting `enqueue_for_embedding` refuses a
      conflicting `embedding_config` at enqueue time, so a bad entry never enters the
      queue.
- [X] T030 [P] [US3] Write a failing E2E test asserting `process_embed_queue` fails a
      single conflicting entry with the conflict as its error and continues the batch — one
      bad entry must not stall the queue.
- [X] T031 [US3] Before editing any `.cls`: call `skill(action="describe")` for
      `objectscript-guardrails` and `objectscript-review` and follow both checklists,
      including Storage-block handling.
- [X] T032 [US3] Edit `iris_src/src/Graph/KG/EmbedQueue.cls` `ClaimPendingBatch`
      (lines 82-102) to push `Set obj.config = $Get(^EmbedQueue(reqId, "config"))`
      alongside the existing fields. Global layout unchanged. Keep `Set tSC = $$$OK` /
      `Quit tSC` discipline and `$$$OK`/`$$$ISERR()` macros; `$Get` is correct here because
      the target is a global subscript, not an object property.
- [X] T033 [US3] Push the class to IRIS with `iris_doc(mode="put", compile=true)` and
      assert the compile succeeded. No `|| true` on the compile (Gate 2). The file on disk
      is not saved until IRIS has it.
- [X] T034 [US3] Implement enforcement in `enqueue_for_embedding` (`:662`) and
      `process_embed_queue` (`:703`) per the contract: refuse a conflicting config at
      enqueue; per-entry compare on claim, failing only the conflicting entry via
      `SetResult`. An entry with an empty `config` is the worker's own
      `sentence-transformers` identity, not an unknown.

**Phase gate** — **MET** (2026-09-19): `test_embed_queue_identity_e2e.py` 5/5 and
`test_embed_queue_e2e.py` **4/4** — the two failures that file carried at the T002 baseline
are now fixed, not merely unchanged.

Findings from this phase:

- Both baseline failures were the same thing, and it was the defect this spec exists to
  fix. The suite's stand-in embedder was hardcoded to 384 while the `engine` fixture
  initializes at 768 and re-migrates the columns to 128 on teardown, so every queued entry
  failed at the INSERT. The baseline-recorded errors (`No embedder or embedding_config
  configured`, `<LIST ERROR>`) were downstream noise from that. `_live_width(engine)` now
  reads the declared width at test time.
- `ClaimPendingBatch` gained `config`, and the class gained `GetEntry(reqId)`. The latter
  is not cosmetic: a claim returns PENDING entries only, so before it there was no way to
  read back _why_ a single entry failed — the queue's whole Python-visible state was
  aggregate counts. A per-entry failure reason nothing can read is not an error report.
- Enforcement takes the entry's own `config` where it exists (`enforce_embedding_identity`
  and `_offered_embedding_identity` gained a `config=` override), and falls back to the
  worker's own identity when it is empty. Reading an empty config as _unknown_ would have
  let every legacy entry through untouched.
- Conflicting entries are failed in a pre-pass, before the batched encode, so the encode
  stays index-aligned with the entries it is for and no model time is spent on work that
  could never be stored.
- The `.cls` was pushed with `scripts/enterprise-container.sh deploy` +
  `compile Graph.KG.EmbedQueue` (`Load finished successfully`), not `iris_doc`: no
  configured MCP IRIS server points at `ivg-iris-enterprise`, and container exclusivity
  forbids borrowing another project's.

---

## Phase 7: User Story 4 — Parameters that do nothing are gone (P2)

**Goal**: the two inert parameters are deprecated, not completed, and the behaviour that
makes completing them wrong is pinned by a test (FR-015–017, ADR-0005).

**Independent test**: passing `embedding_dimension` warns and changes no generated SQL; a
wrong-width query vector still raises `SQLCODE -257`.

- [X] T035 [P] [US4] Write a failing unit test in
      `tests/unit/test_schema_procedures.py` asserting
      `GraphSchema.get_procedures_sql_list(embedding_dimension=768)` emits
      `DeprecationWarning` and that the generated SQL is **byte-identical** to the call
      without the parameter.
- [X] T036 [P] [US4] Write a failing unit test asserting the generated `kg_KNN_VEC` body
      contains `TO_VECTOR(:queryInput, DOUBLE)` and **no** three-argument `TO_VECTOR`, and
      that the procedure still declares four parameters so `kg_RRF_FUSE`'s four-argument
      `CALL` keeps working (FR-016, FR-017).
- [X] T037 [P] [US4] Write a failing E2E test
      `tests/integration/test_to_vector_width_regression_e2e.py` pinning the measured
      behaviour from ADR-0005 against a width-declared column: unlengthed
      `TO_VECTOR(:q, DOUBLE)` with a wrong-width query raises `SQLCODE -257`, and the
      lengthed form silently returns a number instead. The second assertion is what makes
      the first one legible to whoever is tempted to "finish" the parameter.
- [X] T038 [US4] In `iris_vector_graph/schema.py` `get_procedures_sql_list` (`:888-909`):
      default `embedding_dimension` to `None`, emit `DeprecationWarning` when supplied,
      ignore it, and replace the "Currently unused." docstring note with a pointer to
      ADR-0005 explaining that it must stay unused.
- [X] T039 [US4] Add a comment in the generated `kg_KNN_VEC` DDL stating that
      `embeddingConfig` is accepted and ignored, and slated for removal in 4.0.0 together
      with `kg_RRF_FUSE`'s call site.

**Phase gate** — **MET** (2026-09-19): `tests/unit/test_schema_procedures.py`,
`test_module_coverage.py`, `test_embedding_dimension_default.py` and
`test_schema_final_v10.py` together are **304 passed**; the new
`tests/integration/test_to_vector_width_regression_e2e.py` is **5 passed**; the whole
`tests/unit` suite is **8772 passed, 0 failed** against a T002 baseline of 8709 passed.
The scoped integration re-run is **14 failed, 325 passed, 4 skipped** against the T002
baseline's 15 failed / 263 passed; every one of the 14 is pre-existing.

Three findings from this gate.

First, a Phase 4 regression the earlier gates missed: seven mocked `initialize_schema`
unit tests died on `ValueError: not enough values to unpack (expected 5, got 1)`, because
those mocks answer every query with `(384,)` and `initialize_schema` now also reads the
registry. Fixed in the code rather than in the mocks: `get_embedding_identity` already
reports a _failed_ read as "nothing recorded", so a read that _succeeds_ with a shape it
cannot interpret now gets the same answer. A non-five-value row cannot come from the fixed
five-column SELECT against a real registry table, so raising would only ever fire on a
stand-in cursor — while taking `initialize_schema` down with it.

Second, `test_free_text_entry_no_node_upsert` asserted a cursor `execute` **count**, which
the Phase 6 queue pre-pass changes by one. Rewritten to assert on what the statements say
(no non-SELECT statement touches `kg_NodeEmbeddings`), which is the actual claim.

Third, the one scoped-integration failure that is not in T002's named 13 —
`test_embeddings_api.py::test_store_embedding_and_knn` — is **not** this feature's.
Proven by `git stash`: on the pristine tree, the same run order fails the same test with
`SQLCODE -104 ... Field 'Graph_KG.kg_NodeEmbeddings.emb' ... failed validation`. Cause is
fixture pollution, exactly the defect this spec describes: `test_vector_paths.py` leaves 5
rows in a column declared `VECTOR(DOUBLE, 384)`, so the `engine` fixture's migration to 768
hits `needs_manual_migration` and leaves the column at 384, and the test then offers a
768-wide vector built from the engine's _configured_ width. With this feature the write is
refused up front with `dimension mismatch: recorded dimension 384 but this writer declares
768` instead of a `-104` on the value's hash — the same refusal, named. The other two
unnamed baseline failures, `test_index_consistency_e2e.py::test_drop_graph_flags_dirty` and
`test_vector_paths.py::TestKGRRFFuse::test_rrf_fuse_no_indexes`, also fail on the stashed
tree.

---

## Phase 8: User Story 5 — Index status reports what exists (P3)

**Goal**: index status comes from the data dictionary; no row is synthesized and no state
is inferred from a row count (FR-018–019).

**Independent test**: on a default installation `show_indexes()` reports zero HNSW
indexes, and no `hnsw_node_embeddings` row appears at all.

- [X] T040 [US5] Write a failing E2E test
      `tests/integration/test_index_status_honesty_e2e.py` asserting no HNSW row is
      returned on a default installation, and specifically that inserting rows into
      `kg_NodeEmbeddings_optimized` does **not** cause a row in state `ONLINE` to appear —
      the row count is what the old code used as its only input.
- [X] T041 [US5] Rewrite the HNSW branch of `iris_vector_graph/_engine/admin.py`
      `_show_indexes` (`:95-114`) to read `%Dictionary.CompiledIndex` and report real
      index names and types, emitting nothing when no index exists. Follow the pattern the
      neighbouring `kg_IVFMeta` and `kg_BM25Meta` loops already use.
- [X] T042 [P] [US5] Correct the five documentation passages that claim automatic HNSW
      creation: `docs/OPERATIONS.md:19` and `:67`, `docs/ADMIN_API.md:40` (the fabricated
      row reproduced as example output), `docs/ADMIN_GUIDE.md:284`,
      `docs/architecture/embedded_python_architecture.md:397`. State that index creation is
      an explicit operator step. Leave `docs/dc_contest_raw.md` alone — it mentions HNSW
      without claiming auto-creation.
- [X] T043 [P] [US5] Run `markdownlint-cli2 --fix` and `prettier --write` on every `.md`
      touched by T042.

**Phase gate**: **MET** (2026-09-19, `ivg-iris-enterprise`, port 31972).

`test_vector_index_paths.py` + `test_vector_index_paths2.py` + `test_vector_optimizer_live.py`

- the new `test_index_status_honesty_e2e.py` in one run: **57 passed** in 52s. Unit:
`test_admin_unit.py test_admin_remaining.py test_cypher_api_admin.py
test_cypher_api_coverage.py` → **103 passed**.

Findings recorded while closing this phase:

1. **An HNSW index cannot exist on either embedding table.** `CREATE INDEX ... AS HNSW` on
   `Graph_KG.kg_NodeEmbeddings_optimized` is refused:
   `ERROR #7222: %SQL.Index ANN indices are only supported when the IDKEY is based on a
   single positive integer attribute`. Both `kgNodeEmbeddings.cls:10` and
   `kgNodeEmbeddingsoptimized.cls:10` declare `Index IDKEY On id [ IdKey, PrimaryKey,
   Unique ]` over `id As %String(COLLATION = "EXACT", MAXLEN = 256)`. So the row
   `_show_indexes` used to fabricate could never have become true on the shipped schema,
   and its `BUILDING` state described a build that was not running. A DDL-created table
   with `id INT PRIMARY KEY` does accept HNSW — that is what
   `TestARealHnswIndexIsReported` uses to prove the positive path.
2. **Index type lives only in the class dictionary.** `INFORMATION_SCHEMA.INDEXES` carries
   no type column, so `_hnsw_indexes` reads `%Dictionary.CompiledIndex` and discriminates
   on `TypeClass LIKE '%HNSW%'` — `Type` reads `index` for both a plain and an ANN index.
   `%Dictionary.*` does not match reliably against parameter binds, so the class name is
   interpolated as a literal, exactly as `GraphSchema.resolve_table_class` already does.
3. **Pre-existing, left alone (out of scope for 226):** `vector_utils.py:138` issues
   `CREATE INDEX IF NOT EXISTS ... AS HNSW`. `IF NOT EXISTS` is not valid IRIS index
   syntax — IRIS answers `ON expected, NOT found` — so `migrate_to_optimized_table`'s
   index step has never run. Worth its own fix; not this spec's.
4. `markdownlint-cli2 --fix` + `prettier --write` ran on all four T042 files.
   `docs/ADMIN_GUIDE.md` is clean (it carries a `markdownlint-disable MD013`). The other
   three report 80 `MD013/line-length` errors between them, on lines throughout the files
   and not only the edited ones: prettier's `proseWrap: preserve` does not reflow prose to
   markdownlint's 80 columns. Whole-file, pre-existing class; noted, not chased.

---

## Phase 9: Polish & cross-cutting

- [X] T044 Correct `docs/KNOWN_ISSUES.md:367`, which concludes "the ledger is the natural
      place" for the stored expectation. Replace with a pointer to ADR-0006 and the four
      reasons the ledger cannot hold it, so nobody re-derives the wrong conclusion from the
      write-up of the bug.
- [X] T045 [P] Write release notes for 3.2.0 stating that adoption can surface an existing
      width contradiction as a **new refusal on upgrade**, and that the contradiction
      predates the upgrade (FR-021). Name both deprecations and their 4.0.0 removals.
- [X] T046 [P] Document the registry in `docs/OPERATIONS.md`: how to read it, what
      `set_by` values mean, and that `set_embedding_identity(force=True)` invalidates every
      vector already stored.
- [X] T047 Add the 4.0.0 removals to the project's breaking-change list: the
      `embedding_dimension` parameter, the `embeddingConfig` parameter, and
      `kg_RRF_FUSE`'s matching call site.
- [X] T048 `ruff check . && black --check . && isort --check .` on every file touched.
- [X] T049 Full suite: `.venv/bin/pytest tests/unit tests/integration -q` against
      `ivg-iris-enterprise`. Compare to the T002 baseline and account for every difference.
      The known pre-existing `test_193 TestKhopFastPathE2E` failure is expected; anything
      else is this feature's.
- [X] T050 Walk `specs/226-embedding-identity-contract/quickstart.md` end to end against a
      live container and correct any step that does not behave as written.

**Phase 9 result** (2026-09-19, `ivg-iris-enterprise`, port 31972).

**T048 — lint.** `ruff check` on the three refactored files reports 15 errors
(`schema.py` 1, `admin.py` 3, `iris_sql_store.py` 11). All 15 are pre-existing: the same
files at `HEAD` — `git show HEAD:<f> | ruff check --stdin-filename <f> -` — report the
identical 1/3/11 (F821 `SyncReport`, unused `import iris as _iris`, `E731` lambdas, `E741`
ambiguous `l`, `E402`). Nothing this feature added. `black`/`isort` clean on the touched
files.

**T049 — full suite, every difference accounted for.** Unit: **8777 passed, 20 skipped,
13 deselected, 0 failed**. `tests/integration` cannot run in one process (driver SIGSEGV),
so it ran as four 30-file chunks plus the cypher files:

| Run     | Result                   |
| ------- | ------------------------ |
| `aa`    | 10F / 472P / 6S          |
| `ab`    | 9F / 498P                |
| `ac`    | 27F / 366P / 2E          |
| `ad`    | 2F / 547P / 2E           |
| cypher  | 3F / 35P / 22E, 4 files  |

**Every failure reproduces at `HEAD`.** Four `git stash`-based probes confirmed it; zero
failures are attributable to spec 226. Three cypher files (`test_cypher_rel_vars.py`,
`test_cypher_single_type.py`, `test_cypher_untyped.py`) exit 139 with
`Fatal Python error: Segmentation fault` — the recorded `intersystems-iris` rel-var-MATCH /
multi-JOIN crash shape, not an ivg bug. The bulk of the rest is test-vs-API drift that also
predates the branch: `IVGResult.get('rows') is not supported` (`result.py:70`) and
`DeleteResult` vs `int` (`_engine/nodes_edges.py:17`).

Two measurement lessons worth keeping:

1. **Test-order dependence can fake a regression.**
   `test_arno_bridge_mock_paths.py::TestBuildKgAdjacencyChunkedRaises::test_chunked_raises_when_arno_unavailable_after_walk`
   passes in isolation and fails inside chunk `aa`. It only reproduced at `HEAD` once the
   whole chunk was re-run with the same composition. A baseline taken file-by-file
   under-counts.
2. **A wedged OrbStack engine reads as "container is not running."** 27 setup ERRORs on the
   index-report files were reported as `Failed: IRIS container 'ivg-iris-enterprise' is not
   running` while `orbctl status` said `Running` and `docker ps` timed out (rc=124). Repair:
   `orbctl stop` → `orbctl start` → `docker start ivg-iris-enterprise`, wait for
   `health=healthy`. Never `orbctl reset` — it deletes all Linux and Docker data. Re-run:
   **27 passed**.

**T050 — the quickstart was wrong in five places.** Walking it live (not reading it) found:

1. No connection anywhere. `IRISGraphEngine` takes the connection **positionally**; every
   snippet omitted it. Added a `dbapi.connect(...)` preamble.
2. Scenario 2 never created the node — `store_embedding` raised
   `ValueError: Node does not exist: node-1` before reaching the identity check.
3. Scenario 2's verification query used `node_id`. The key column on both embedding tables
   is `id` (`SQLCODE -29: Field 'NODE_ID' not found`).
4. Scenario 4 claimed `{'processed': 2, 'failed': 0}`. `process_embed_queue` returns
   `errors`, not `failed`; and `my-model-v1` is not a real `%Embedding.Config`, so the
   native path fails `SQLCODE -280`, falls back to Python, and errors for want of
   `sentence-transformers`. Its `iris session IRIS -U USER '##class(...)'` line does nothing
   (rc=0, no output — the argument is read as a routine name); replaced with a
   `zwrite ^EmbedQueue` heredoc.
5. Scenario 6 called `engine.show_indexes()`, which does not exist. The public path is
   `engine.execute_cypher("SHOW INDEXES")`, returning four rows (`nkg_adjacency` ONLINE,
   `kg_adjacency` NOT_BUILT, `pk_nodes`, `pk_rdf_edges`) and no hnsw row.

**One implementation finding, documented in the quickstart.** A recorded width can go stale
relative to the column it describes. `_sync_recorded_dimension` (`_engine/schema.py:582`) is
called only for tables the current `_migrate_vector_dimensions` altered
(`for name in altered_names` at `:751-752`), so a column that reaches the target width by
any other route leaves the old number recorded — and the conflict message then blames the
writer for a width the column no longer declares. Observed live: all three columns read
`LEN,128` while two registry rows still said `dimension = 768, set_by = 'adopted'` from an
earlier fixture. Remedy is delete the row and re-initialize; adoption re-reads the column.
Not a 226 regression (the registry is new, but the staleness window is inherent to syncing
only altered tables). Candidate for `docs/KNOWN_ISSUES.md` in its own change.

`markdownlint-cli2 --fix` + `prettier --write` ran on `quickstart.md` and `tasks.md`.
Neither tool changed anything; the residual `MD013/line-length` errors are the whole-file,
pre-existing class already noted under Phase 8 (`spec.md` reports 87, `plan.md` 45 — there
is no project-local markdownlint config, and the global one is 80 while the house style here
is ~90).

---

## Dependencies

```text
Phase 1 (T001-T002)
      │
      ▼
Phase 2 (T003-T008)  ── container fixture trustworthy + pure module + exception
      │
      ├────────────────────────────────┐
      ▼                                │
Phase 3 US1 (T009-T014)                │  registry exists; read/write identity
      │                                │
      ├──────────────┬─────────────────┘
      ▼              ▼
Phase 4 US2      Phase 5 US3
(T015-T021)      (T022-T027)
      │              │
      │              ▼
      │        Phase 6 queue (T028-T034)
      │              │
      └──────┬───────┘
             ▼
Phase 7 US4 (T035-T039)   ← independent of US1-US3; could run earlier if desired
             │
             ▼
Phase 8 US5 (T040-T043)   ← fully independent; only ordered here by priority (P3)
             │
             ▼
Phase 9 polish (T044-T050)
```

- **Phase 2 blocks everything.** T004 is the reason any later E2E result can be believed.
- **US1 blocks US2 and US3**: there is nothing to enforce or adopt until the registry
  exists.
- **US3's queue work (Phase 6) depends on US3's adoption work**, because the queue path
  compares against a recorded identity.
- **US4 and US5 are independent** of US1–US3 and of each other. They are sequenced by the
  spec's priorities, not by any technical dependency; either can be pulled forward.

## Parallel execution

Within Phase 2: T006 (unit tests) is `[P]` against T003/T004 — different files, no shared
state.

Within each user story phase, the `[P]` test tasks can be written concurrently because each
lands in a different file or a different test function; the implementation tasks that follow
them are serial, because T019, T020, and T021 all touch `_engine/` modules that the others
read.

Across phases: US4 (T035-T039) and US5 (T040-T043) touch `schema.py` / `admin.py` / `docs/`
and share no file with US1–US3's enforcement work, so they can proceed in parallel with
Phase 4-6 by a second worker.

## Implementation strategy

**MVP** is US1 + US2: record the identity and refuse the conflicting writer. That is the
defect — vectors from two models sharing a vector space with no error anywhere. US1 alone
records the truth without acting on it; US2 alone has nothing to compare against.

**US3 is required before release**, not optional: without adoption, every existing
installation would either refuse all writes or silently claim a wrong identity on upgrade.
It is ranked P1 for that reason.

**US4 and US5 are separable.** Both correct untruths rather than fixing data corruption. If
3.2.0 has to ship narrow, they can follow — but T037 (the `-257` regression test) should
land with US4 regardless, because the parameter looks unfinished and "finishing" it is a
one-line change that trades a correct error for a silently wrong distance.

## Notes

- **Baseline from T002** (2026-09-19, `ivg-iris-enterprise` 31972):
  - `tests/unit`: **8709 passed, 20 skipped, 13 deselected, 0 failed** (82s).
  - Scoped `tests/integration` (14 suites touching embeddings/schema/admin/index/vector):
    **263 passed, 4 skipped, 15 failed** (106s). The 15 are pre-existing: reification and
    system-procedure failures in `test_schema_and_engine_procs.py` / `test_schema_deep.py`,
    `_table` import errors in `test_vector_engine_deep.py`, and 2 in
    `test_embed_queue_e2e.py`.
  - A single-process run of all of `tests/integration` is **not obtainable**: the IRIS
    driver SIGSEGVs (no exception, process death) in `test_cypher_multi_type.py` and again
    in `test_cypher_rd.py`. Pre-existing, matches the known rel-var-MATCH crash shape, and
    unrelated to this feature.
- **Found while taking the baseline** — `tests/integration/conftest.py:33-56`: the `engine`
  fixture constructs at `embedding_dimension=768` and its teardown deletes every embedding
  row and re-migrates the columns to `128`. The live declared width therefore oscillates
  between 768 and 128 depending on which fixture ran last, and
  `test_embed_queue_e2e.py`'s 384-dim stand-in embedder agrees with neither. This is the
  defect this spec exists to fix, with the test suite itself as the second writer. Adoption
  tests must read the width at test time rather than hardcode 128.
- The two `test_embed_queue_e2e.py` baseline failures are **not** width errors. The recorded
  queue errors are `No embedder or embedding_config configured, and
  'sentence-transformers' not installed` (on entries where `engine.embedder` was set, so the
  worker is not consulting it on some path) and `<LIST ERROR> Incorrect list format,
  unsupported type for IRISList`. Both are embedder-resolution and queue-pollution bugs,
  orthogonal to identity and width, but they sit on the Phase 6 seam — expect to meet them
  again at T028–T034 and do not mistake either for a regression.
- Container: `ivg-iris-enterprise`, TCP 31972. Never `ivg-iris`.
- `specs/` is gitignored (`.gitignore:161`) — these artifacts are local by repo convention.
  The two ADRs live in `docs/adr/` precisely so they are committed.
