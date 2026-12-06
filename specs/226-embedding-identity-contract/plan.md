# Implementation Plan: Embedding Identity and Width Contract

**Branch**: `226-embedding-identity-contract` | **Date**: 2026-09-19 | **Spec**: [spec.md](./spec.md)
**Input**: Feature specification from `/specs/226-embedding-identity-contract/spec.md`

## Summary

An embedding table's model and width are currently known only to whichever engine
instance is writing to it. Two writers configured differently each conclude the schema
agrees with them, and where the two models share a width, nothing anywhere raises:
vectors are well-formed, cosine distances compute, rankings are meaningless.

This feature records that identity in the database — `Graph_KG.embedding_registry`, one
row per embedding table — adopts it from the live column declaration for installations
that already hold vectors, and refuses a write whose declared identity disagrees with the
recorded one. Three adjacent untruths are corrected at the same time: the inert
`embedding_dimension` parameter is deprecated rather than completed (ADR-0005), the
fabricated HNSW index row is replaced with a dictionary read, and the test fixture that
cannot distinguish a stopped container from a missing one is hardened.

See [research.md](./research.md) for the measured basis, ADR-0005 for why the width is
never declared inside `TO_VECTOR`, and ADR-0006 for why the registry is not the revision
ledger.

## Technical Context

**Language/Version**: Python 3.10+ (3.11 in `.venv`, 3.13 verified); ObjectScript on IRIS
2024.1+
**Primary Dependencies**: `intersystems-irispython` (DB-API + Native API),
`iris-devtester>=1.14.0`, `pytest>=7.4.0`. **No new runtime dependency** — `hashlib` and
`json` from the standard library cover identity normalization.
**Storage**: InterSystems IRIS. New persistent table `Graph_KG.embedding_registry`
(`DdlAllowed`, created by `initialize_schema`). Existing `Graph_KG.kg_NodeEmbeddings`,
`kg_NodeEmbeddings_optimized`, `kg_EdgeEmbeddings` unchanged in shape; their `emb` column
declarations become the adoption source. Existing global `^EmbedQueue` gains no new
subscript — the `"config"` subscript already written is simply surfaced.
**Testing**: `pytest`. Live-first against `ivg-iris-enterprise` (TCP 31972). Unit tests
only for pure code — the normalization module and the extracted container-status helper; no
`mock.patch` of engine attributes in this feature (see Constitution Gate rationale below).
**Target Platform**: Linux/macOS developer machines and IRIS server deployments.
**Project Type**: single Python library plus ObjectScript classes deployed into IRIS.
**Performance Goals**: enforcement is one indexed single-row read per embedding write
call (not per vector — the batch path reads once per batch). Registry adoption runs once,
inside `initialize_schema`.
**Constraints**: the refusal must not be swallowed — `_engine/schema.py:273-276`
currently converts any exception from dimension migration into a log line. An existing
installation holding vectors must keep working without operator action (FR-006–009).
Deprecations land in 3.2.0; removals wait for 4.0.0.
**Scale/Scope**: 3 embedding tables × 1 registry row each. 21 functional requirements,
5 user stories. Touches 6 Python modules, 1 ObjectScript class, 5 documentation files,
1 test fixture.

## Constitution Check

_GATE: Must pass before Phase 0 research. Re-check after Phase 1 design._

Constitution v1.3.0, eight principles. Assessed per principle:

| Principle                    | Status | How this plan satisfies it                                                                                                                                                 |
| ---------------------------- | ------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| I. Library-First             | PASS   | `iris_vector_graph/embedding_identity.py` is importable standalone; no CLI or service added.                                                                               |
| II. Explicit Interfaces      | PASS   | Registry read/write are engine methods with typed returns; the refusal is a named exception, not a bool.                                                                   |
| III. Test-First              | PASS   | Every task group in `tasks.md` places its tests before its implementation, and each task's test must be observed failing first.                                            |
| IV. IRIS E2E Testing         | PASS   | See the gate checklist below.                                                                                                                                              |
| V. Simplicity                | PASS   | One new table, one new module, no new abstraction layer. The `GraphStore` Protocol is deliberately not extended (research §8).                                             |
| VI. Grounding Rule           | PASS   | Every file:line and every IRIS behaviour in spec/plan/research was read or measured this session; three carried-in claims were corrected in the process.                   |
| VII. Backwards Compatibility | PASS   | Adoption (FR-006–009) means an existing installation keeps working untouched. Both deprecated parameters keep their current behaviour in 3.2.0 and warn; removal is 4.0.0. |
| VIII. Spec-Hygiene Gates     | PASS   | Gates 1–4 addressed individually below.                                                                                                                                    |

**Principle IV gate (IRIS-backend features)**:

- [x] A dedicated, named IRIS container — `ivg-iris-enterprise`, verified running by
      `docker ps` (`Up 2 hours (healthy)`, `0.0.0.0:31972->1972/tcp`) before any
      measurement in research.md. Lifecycle only via `scripts/enterprise-container.sh`.
      **The community container `ivg-iris` is not used** (`MaxServerConn=1` causes license
      failures); this supersedes the template's `iris_vector_graph` example name.
- [x] An explicit e2e test phase, non-optional, not in "polish" — every user story phase
      in `tasks.md` ends with a live E2E phase gate, and US2 (refusal) is E2E-only
      because the defect is a database-visible one.
- [x] `SKIP_IRIS_TESTS` defaults to `"false"` in all new test files.
- [x] No hardcoded IRIS ports — resolved via `IVG_PORT` / the `iris_connection` fixture,
      which reads the exposed port from the attached container.

**Gate 1 (pytest.fail not skip)**: new integration tests use the `iris_connection`
fixture, which fails rather than skips on a missing container. This feature _strengthens_
the gate: T-hardening adds a Docker status assertion so a **stopped** container also
fails loudly (research §7).

**Gate 2 (no `|| true` on compile)**: the `EmbedQueue.cls` change is pushed with
`iris_doc(mode="put", compile=true)` and the compile result is asserted, not discarded.

**Gate 3 (adjacency smoke test)**: not applicable — this feature adds no adjacency or
traversal path. No `^KG` subscript layout changes.

**Gate 4 (protocol drift detection)**: `GraphStore` / `store_protocol.py` is deliberately
**not** extended (research §8), so no `MockGraphStore` update is owed. If a later change
does push registry access behind the Protocol, Gate 4 applies then.

**Mocking note**: `embeddings.py` has a recorded history of `mock.patch(..., create=True)`
fabricating missing attributes and hiding three real `NameError`/`AttributeError` bugs.
Enforcement tests therefore run live. Unit tests cover only code with no IRIS dependency to
mock: `embedding_identity.py`, and the container-status helper extracted from
`tests/conftest.py`, which is a pure function over a Docker state string. Nothing that
touches a cursor, a vector, or the registry is unit-tested.

_Post-Phase 1 re-check_: no new violations. The data model adds one table and no
relationships; contracts add no network surface. Complexity Tracking stays empty.

## Project Structure

### Documentation (this feature)

```text
specs/226-embedding-identity-contract/
├── spec.md              # Feature specification (complete)
├── plan.md              # This file
├── research.md          # Phase 0 output (complete)
├── data-model.md        # Phase 1 output
├── quickstart.md        # Phase 1 output
├── contracts/           # Phase 1 output
│   ├── embedding_registry.sql
│   └── embedding_identity_api.md
├── checklists/
│   └── requirements.md  # Spec quality checklist (complete)
└── tasks.md             # Phase 2 output (/speckit.tasks — not created here)
```

Supporting decisions live outside the spec directory because they outlive it:
`docs/adr/0005-vector-width-is-not-declared-in-to-vector.md` and
`docs/adr/0006-embedding-identity-lives-in-a-registry-not-the-ledger.md`.

### Source Code (repository root)

```text
iris_vector_graph/
├── embedding_identity.py          # NEW — normalization + EmbeddingIdentity dataclass
├── constants.py                   # VECTOR_TABLE_NAMES, DEFAULT_EMBEDDING_DIMENSION
├── schema.py                      # GraphSchema: get_embedding_dimension (adoption
│                                  #   primitive), get_procedures_sql_list (deprecation),
│                                  #   generated kg_KNN_VEC (embeddingConfig deprecation)
├── exceptions.py                  # NEW/EXTENDED — EmbeddingIdentityConflict
└── _engine/
    ├── schema.py                  # registry DDL + adoption in initialize_schema;
    │                              #   narrow the except at :273-276
    ├── embeddings.py              # enforcement at store_embedding, store_embeddings,
    │                              #   _upsert_node_embedding, enqueue_for_embedding,
    │                              #   process_embed_queue
    └── admin.py                   # _show_indexes: replace the fabricated HNSW row

iris_src/src/Graph/KG/
└── EmbedQueue.cls                 # ClaimPendingBatch: add config to the claim payload

tests/
├── conftest.py                    # harden iris_test_container: require Docker "running"
├── unit/
│   └── test_embedding_identity_normalization.py   # NEW — pure, no container
└── integration/
    ├── test_embedding_registry_e2e.py             # NEW — US1 record, US3 adopt
    ├── test_embedding_identity_refusal_e2e.py     # NEW — US2 second writer refused
    ├── test_to_vector_width_regression_e2e.py     # NEW — pins -257 (ADR-0005)
    └── test_index_status_honesty_e2e.py           # NEW — US5

docs/
├── OPERATIONS.md                  # :19, :67 HNSW auto-creation claims
├── ADMIN_API.md                   # :40 fabricated row in example output
├── ADMIN_GUIDE.md                 # :284
├── KNOWN_ISSUES.md                # :367 "the ledger is the natural place"
└── architecture/embedded_python_architecture.md   # :397
```

**Structure Decision**: the existing single-library layout is kept. The library facade is
`iris_vector_graph/engine.py` over `_engine/` mixins, and this feature adds behaviour to
two of those mixins (`SchemaMixin`, `EmbeddingsMixin`) plus one new top-level module.
Integration tests live in `tests/integration/` alongside the existing
`test_embed_queue_e2e.py` and `test_embeddings_integration.py`, which cover the same code
paths and must keep passing. No new package, no new tier.

## Complexity Tracking

> No Constitution Check violations. Section intentionally empty.
