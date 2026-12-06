# Feature Specification: Embedding Identity and Width Contract

**Feature Branch**: `226-embedding-identity-contract`
**Created**: 2026-09-19
**Status**: Draft
**Target release**: 3.2.0 (deprecation shims), removals land in 4.0.0
**Relates to**: Spec 199 (embed queue), Spec 212 (namespace-aware engine), Spec 214
(named graphs for nodes), ADR-0005, ADR-0006

---

## Overview

Nothing in the database records which embedding model produced a stored vector, or
what width that model emits. The engine holds an `embedding_config` per instance and
throws it away on exit; the vector columns hold a width that no artifact agrees with;
and a second writer using a different model can insert rows that sit alongside the
first writer's rows and corrupt every nearest-neighbour result returned afterwards.

Two models of the **same** width are the dangerous case. IRIS catches a width change
(see Measured facts below), so a mismatched *width* fails loudly at INSERT. A
mismatched *model* at a matching width produces no error at all — the vectors are
well-formed, the cosine distances are computable, and the rankings are meaningless.

This feature gives each embedding table one recorded, enforced statement of what it
holds: which model, which width, which dtype. Writers that disagree with that
statement are refused. It also removes two parameters that look like they control
width and control nothing, and corrects a status report that claims an index exists
when it does not.

**This feature does not make embedding models per-graph.** That remains impossible and
stays out of scope; see Non-goals.

---

## Measured facts

Every claim here was measured on 2026-09-19 against `ivg-iris-enterprise` (port 31972).
They are recorded because the repository currently documents the opposite in code
comments, and the design depends on which way round they are.

1. **A declared vector width is enforced at INSERT.** `emb VECTOR(DOUBLE, 4)` rejects
   a 2-element vector and a 7-element vector alike, with `SQLCODE -104` ("Field ...
   failed validation"). Too short fails exactly like too long. A width-declared column
   therefore cannot accumulate rows of differing widths.

2. **`SQLCODE -260` is a property of the column declaration, not of the data.** A
   column created as `emb VECTOR(DOUBLE)` with no length accepts any width, and
   `VECTOR_COSINE` against it then fails with `-260: Cannot perform vector operation on
   vectors with unspecified length` — verified on a table holding two *uniform*
   4-element vectors. `_engine/schema.py` currently catches this and logs `"vector
   dimension mismatch in kg_NodeEmbeddings (table has mixed-dim vectors from tests).
   Non-fatal."` That diagnosis is wrong on both counts. Cleaning data can never clear
   it; only redeclaring the column with a length can.

3. **Declaring the width inside `TO_VECTOR` destroys a safety check.** Against a
   `VECTOR(DOUBLE, 4)` column, unlengthed `TO_VECTOR(:q, DOUBLE)` raises `SQLCODE -257`
   ("vectors of different lengths") on a wrong-size query vector. `TO_VECTOR(:q,
   DOUBLE, 4)` instead silently pads or truncates: a 3-element query returned
   `0.6831300510639733`, a 6-element query returned `1.0`. See ADR-0005.

4. **The `.cls` files are not authoritative for width.** `Graph.KG.kgNodeEmbeddings`
   and its siblings are `[ DdlAllowed ]`, so `CREATE TABLE` regenerates and overwrites
   the class definition. On `ivg-iris-enterprise` the compiled `emb` property reads
   `LEN,128` on all three embedding tables, while the checked-in `.cls` says
   `LEN = 384` and `constants.DEFAULT_EMBEDDING_DIMENSION` is 768. Three sources,
   three widths. Measured consequence: that live table accepts a 128-wide vector and
   rejects the library's own default with `-104`. `%Dictionary.CompiledProperty` is the
   only honest source.

---

## User Scenarios & Testing

### User Story 1 — A table states what it holds (Priority: P1)

An operator inspecting an installation can ask what model and width each embedding
table was populated with, and get an answer that came from the database rather than
from a constant in the client library. A fresh install records this the first time an
embedding is written; nothing has to be configured to make it happen.

**Why this priority**: Every other story in this spec is enforcement, and enforcement
needs something to enforce against. Without a recorded statement there is no way to
tell a legitimate writer from a corrupting one.

**Independent Test**: Against a live container, install the schema, write one embedding
through the engine with a declared model, then read the registry. It names that model,
its width, and its dtype, for that table. Delivers value on its own: an operator can
answer "what is in here?" without guessing.

**Acceptance Scenarios**:

1. **Given** a freshly installed schema with no embeddings written, **when** the
   registry is read, **then** a row exists for each embedding table with the width
   taken from the live column declaration and the model recorded as `unknown`.
2. **Given** that state, **when** the first embedding is written by an engine whose
   `embedding_config` names a model, **then** that table's row records the model,
   mechanism, normalized identifier, width and dtype, and the time it was set.
3. **Given** a table whose registry row names a model, **when** the registry is read,
   **then** the raw declared configuration string is available alongside the normalized
   identifier for diagnostics.

---

### User Story 2 — A second writer with a different model is refused (Priority: P1)

Two processes share a namespace. The first populated `kg_NodeEmbeddings` with a 768-wide
model. The second is configured with a *different* 768-wide model. Today the second
writes successfully and every subsequent search returns wrong neighbours. It must
instead be refused, with an error that names both models.

**Why this priority**: This is the defect. It is silent, it corrupts results rather
than failing, and no existing check can see it — `_migrate_vector_dimensions` compares
the declared column width, which is identical in this case.

**Independent Test**: Against a live container, claim a table for model A, then attempt
a write with an engine configured for model B at the same width, through both the
direct Python path and the embed queue. Both raise, and the stored vectors are
unchanged.

**Acceptance Scenarios**:

1. **Given** a table claimed by model A, **when** a writer configured for model B at
   the same width attempts an embedding write, **then** the write is refused with an
   error naming the recorded model, the offered model, and the table.
2. **Given** the same state, **when** the refused write is attempted through the embed
   queue, **then** the queue entry is marked failed with the same diagnosis and no row
   is inserted.
3. **Given** a table claimed by model A, **when** a writer configured for model A
   writes, **then** the write succeeds and the registry row is unchanged.
4. **Given** a table claimed by model A, **when** a writer configured for model A but
   with a differently-spelled identifier writes (case, whitespace, or a known alias),
   **then** normalization matches them and the write succeeds.
5. **Given** a refusal, **when** the surrounding installation code runs, **then** the
   refusal propagates to the caller rather than being logged as a warning and
   swallowed.

---

### User Story 3 — An existing installation adopts the contract (Priority: P1)

An installation upgraded to 3.2.0 has populated embedding tables and no registry. It
must not be required to re-embed, and it must not be told a comfortable lie. Adoption
reads the live column declaration, records that width, and records the model as
explicitly unknown — because on an upgraded install it genuinely is.

**Why this priority**: Without adoption, the feature only works on installs created
after it shipped, which is the population that needed it least.

**Independent Test**: Against a live container, populate a table and delete its
registry row (or install the schema at the prior release, populate, then upgrade).
Adoption records the live width with model `unknown`, existing reads keep working, and
the next writer that declares a model claims the row.

**Acceptance Scenarios**:

1. **Given** a populated embedding table with no registry row, **when** adoption runs,
   **then** a row is created holding the live declared width, dtype, and model
   `unknown`, and no vector data is read or modified.
2. **Given** an adopted row with model `unknown`, **when** a writer declaring a model
   at the recorded width writes, **then** it claims the row and subsequent conflicting
   models are refused.
3. **Given** an adopted row whose recorded width is 128 (as measured on the enterprise
   container) and an engine defaulting to 768, **when** a write is attempted, **then**
   it is refused with a message that names both widths and points at the column
   declaration as the thing to change — not at the data.
4. **Given** a column declared with no length at all, **when** adoption runs, **then**
   the row records the absent width and states that vector operations on this table
   will fail with `-260` until the column is redeclared.

---

### User Story 4 — Parameters that do nothing are gone (Priority: P2)

Two parameters look like they set the vector width and are read nowhere: the
`embedding_dimension` argument to the generated-procedure list, and the
`embeddingConfig` argument on `Graph_KG.kg_KNN_VEC`. Each invites a maintainer to
"finish the wiring", and for the first one that would actively introduce a bug.

**Why this priority**: Lower than the enforcement stories because nothing is currently
broken by them — but they are a live trap, and the reason they must stay unwired is
exactly the measured fact in ADR-0005.

**Independent Test**: Call the procedure-list function with the deprecated argument;
it emits a `DeprecationWarning`, the generated SQL is byte-identical to the call
without it, and a regression test asserts that a wrong-width query vector still raises
`-257` against a live table.

**Acceptance Scenarios**:

1. **Given** a caller passing `embedding_dimension`, **when** the procedure list is
   generated in 3.2.0, **then** a `DeprecationWarning` is emitted and the value is
   ignored.
2. **Given** the generated `kg_KNN_VEC`, **when** a query vector of the wrong width is
   passed against a width-declared table, **then** `SQLCODE -257` is raised — pinned by
   a test, so no future change can convert it to a silent score.
3. **Given** a caller passing a fourth argument to `Graph_KG.kg_KNN_VEC`, **when** it
   runs in 3.2.0, **then** the call still succeeds and the argument is documented as
   ignored and scheduled for removal.

---

### User Story 5 — Index status reports what exists (Priority: P3)

The admin index listing reports `hnsw_node_embeddings: ONLINE` for every installation.
It derives that line from `SELECT COUNT(*)` on `kg_NodeEmbeddings_optimized`; no HNSW
index is created anywhere in the codebase. Four documents repeat the claim, including
`docs/OPERATIONS.md`, which says the index "is created automatically by
`initialize_schema()`".

**Why this priority**: It misleads operators and has misled performance work, but it
does not corrupt data.

**Independent Test**: Against a live container with no HNSW index, the admin listing
reports no HNSW index. Create one by hand and it appears.

**Acceptance Scenarios**:

1. **Given** an installation with no HNSW index, **when** index status is requested,
   **then** no HNSW index is reported and the output derives from the data dictionary.
2. **Given** an installation where an HNSW index has been created out of band, **when**
   index status is requested, **then** it is reported with the name the dictionary
   holds.
3. **Given** the documentation set, **when** the four passages claiming automatic HNSW
   creation are read, **then** they state that no index is created automatically.

---

### Edge Cases

- A writer declares no model at all (`embedding_config` is `None`): the width is still
  checked; the model check is skipped and the row is not claimed. An unclaimed table
  stays unclaimed rather than being claimed by the absence of a declaration.
- Two writers race to claim the same unclaimed row: exactly one wins; the loser is
  refused with the winner's model. The claim is a conditional update inside a
  transaction, not read-then-write.
- The registry table itself is missing (an install predating this feature, or a
  DDL-only namespace as recorded in `ddl_only_namespace_is_a_shell`): the engine
  creates it and adopts, rather than failing to start.
- A column is declared with no length: adoption records the absence and the refusal
  message explains `-260` correctly rather than blaming test data.
- The registry says 768 and the column says 128: the width refusal fires before any
  INSERT, so the operator sees a diagnosis instead of a bare `-104`.
- `kg_EdgeEmbeddings` has no `metadata` column and no single-column primary key; its
  registry row is keyed by table name like the others, so this asymmetry does not leak
  into the design.
- An empty table with no rows still has an identity, because its column declaration
  does. The registry describes the table, not its contents.

---

## Requirements *(mandatory)*

### Functional Requirements

#### Recording identity

- **FR-001**: The system MUST record, per embedding table, the model identity, the
  vector width, the element dtype, and the time the identity was set.
- **FR-002**: That record MUST live in a dedicated table in the database, not in a
  per-row JSON column and not in the revision ledger. See ADR-0006.
- **FR-003**: The record MUST carry a graph identifier column, defaulting to the empty
  string, so that per-graph identity can be added later without a schema migration.
  3.2.0 MUST NOT interpret that column as anything other than "all graphs".
- **FR-004**: Model identity MUST be structured: a mechanism drawn from a closed set
  (`iris-embedding-config`, `sentence-transformers`, `external`), a normalized
  identifier, the width, and the dtype. The raw declared configuration string MUST be
  retained for diagnostics.
- **FR-005**: Identifier normalization MUST be deterministic and MUST be the only thing
  compared when deciding whether two declarations name the same model.

#### Adoption

- **FR-006**: On an installation with embedding tables and no registry row, the system
  MUST create a row per table, taking the width and dtype from the live column
  declaration in the data dictionary — never from a checked-in class definition or a
  client-side constant.
- **FR-007**: Adoption MUST record the model as explicitly unknown rather than
  assuming the configured default, and MUST NOT read or modify vector data.
- **FR-008**: A row whose model is unknown MUST be claimable by the first writer that
  declares a model at the recorded width. After a claim, conflicting models MUST be
  refused.
- **FR-009**: A claim MUST be atomic with respect to concurrent writers.

#### Enforcement

- **FR-010**: Embedding writes through the Python engine MUST be refused when the
  declared model conflicts with the recorded model, or when the offered vector width
  conflicts with the recorded width.
- **FR-011**: Embedding writes through the embed queue MUST be subject to the same
  check, comparing the configuration recorded with the queue entry — a value that is
  currently stored and discarded.
- **FR-012**: A refusal MUST raise to the caller. The exception handler that currently
  converts dimension-migration failures into a logged warning MUST be narrowed so that
  it cannot swallow a refusal.
- **FR-013**: A refusal message MUST name the table, the recorded identity, the offered
  identity, and — for a width conflict — state that the column declaration is what has
  to change.
- **FR-014**: Enforcement MUST raise in 3.2.0. It MUST NOT be opt-in and MUST NOT
  degrade to a warning, because the writes it blocks were producing wrong results.

#### Inert parameters

- **FR-015**: The `embedding_dimension` parameter of `GraphSchema.get_procedures_sql_list`
  MUST emit a `DeprecationWarning` when supplied, MUST be ignored, and MUST be removed
  in 4.0.0.
- **FR-016**: The generated `kg_KNN_VEC` MUST continue to use an unlengthed
  `TO_VECTOR`, and a test MUST pin the resulting `-257` on a wrong-width query vector.
- **FR-017**: The `embeddingConfig` parameter of `Graph_KG.kg_KNN_VEC` MUST be
  documented as ignored, MUST continue to accept a fourth argument in 3.2.0 so existing
  callers do not break, and MUST be removed in 4.0.0.

#### Index status

- **FR-018**: Index status MUST be derived from the data dictionary. It MUST NOT report
  an index that does not exist, and MUST NOT infer index state from a row count.
- **FR-019**: Documentation MUST state that no HNSW index is created automatically.
  Five passages across four documents currently claim otherwise and MUST be corrected:
  `docs/OPERATIONS.md:19` and `:67`, `docs/ADMIN_API.md:40`,
  `docs/ADMIN_GUIDE.md:284`, and
  `docs/architecture/embedded_python_architecture.md:397`. This feature MUST NOT create
  an index.

#### Compatibility

- **FR-020**: An installation upgraded to 3.2.0 MUST NOT be required to re-embed.
- **FR-021**: Release notes MUST state that adoption can surface an existing
  width contradiction as a new refusal on upgrade, and MUST explain that the
  contradiction predates the upgrade.

### Key Entities

- **Embedding registry entry**: one per embedding table (and, in future, per graph
  within it). Holds the table name, graph identifier (empty = all graphs), mechanism,
  normalized model identifier, raw declared configuration, vector width, dtype, and the
  timestamp the identity was set. The unit of claiming and of refusal.
- **Declared model identity**: what a writer asserts about itself, derived from the
  engine's configuration or from the configuration stored with an embed-queue entry.
  Compared against a registry entry after normalization.
- **Live column declaration**: what the data dictionary says the vector column is. The
  only authoritative source of width, and the thing an operator must change to resolve
  a width conflict.

---

## Non-goals

Each of these is deliberately excluded, with the evidence that it is a separate piece
of work rather than an oversight.

- **Per-graph embedding models and widths.** Neither `kg_NodeEmbeddings` nor
  `kg_EdgeEmbeddings` has a `graph_id` column, and `Graph_KG.nodes` still carries
  `CONSTRAINT uq_nodes_nodeid UNIQUE (node_id)` alongside its `(node_id, graph_id)`
  primary key — spec 214 left that constraint standing on purpose. Multiple models
  therefore still means one namespace per model. This spec records identity so that a
  later spec can add multiplicity on top of a contract that already exists. FR-003
  reserves the column.
- **The duplicate `kg_KNN_VEC`.** Two procedures share the name in a deployed
  container: the generated `Graph_KG.kg_KNN_VEC`, four parameters, reading
  `kg_NodeEmbeddings`; and `iris_vector_graph.kg_KNN_VEC` from
  `GraphOperators.cls`, three parameters, reading `kg_NodeEmbeddings_optimized`. Every
  raw caller found — including `Graph.KG.PyOps` — issues an unqualified three-argument
  `CALL`, so which one answers depends on the schema search path. Resolving this
  belongs with the wider question of what `kg_NodeEmbeddings_optimized` is for.
- **Creating an HNSW index.** FR-018 and FR-019 stop the codebase lying about it.
  Building one is a performance feature with its own benchmarks.
- **Re-embedding or migrating stored vectors.** This feature refuses bad writes and
  describes existing ones. It never rewrites a vector.

---

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Two writers configured with different models of the same width cannot
  both populate one embedding table; the second is refused. Demonstrated against a live
  container, which is the only place the defect exists.
- **SC-002**: For every embedding table on an installation, an operator can obtain the
  model and width from the database in a single query, with no reference to client-side
  constants.
- **SC-003**: An installation upgraded from 3.1.x with populated embedding tables
  continues to read and search without re-embedding, and its recorded width equals the
  width the data dictionary reports for the column.
- **SC-004**: A wrong-width query vector against a width-declared table raises
  `SQLCODE -257`, asserted by a test that fails if the width is ever declared inside
  `TO_VECTOR`.
- **SC-005**: Index status reports zero HNSW indexes on a default installation, and
  reports one after an index is created out of band.
- **SC-006**: No refusal defined by this spec can be reached through a code path that
  converts it into a log line.

---

## Assumptions

- IRIS enforces a declared vector width at INSERT, so the registry can trust the
  dictionary width without scanning rows. Measured; see Measured facts 1.
- The only writers that can reach an embedding table in a supported configuration go
  through the Python engine or the embed queue. Direct SQL INSERT by an operator is out
  of scope for enforcement — the registry still describes the table, but it cannot
  refuse what never asks.
- The enterprise container `ivg-iris-enterprise` (port 31972) is the test target.
  Community `ivg-iris` is not usable for this work: `MaxServerConn=1` produces spurious
  license failures under concurrent test processes, and the second-writer scenario is
  inherently concurrent.
- Normalization can be defined without a network lookup. Model identifiers are compared
  as strings after a deterministic transform; the system never contacts a model
  registry to decide whether two names refer to the same weights.

---

## Testing strategy

The decisive behaviours live in the database — a claim race, a refusal, a `-104`, a
`-257`, a column declaration — and none of them can be observed through a mock. Prior
experience in this repository is direct: `mock.patch(..., create=True)` fabricated the
very attributes that were missing and masked three real bugs in `embeddings.py` (see
`embeddings_unimported_name_bugs`). Therefore:

- Every acceptance scenario above is tested against a live `ivg-iris-enterprise`.
- Unit tests are confined to identifier normalization, which is pure.
- Test fixtures MUST assert the container's Docker status is `running`, not merely that
  `IRISContainer.attach` succeeded. Attach succeeds against an `Exited` container and
  the suite then silently falls through to `localhost:1972`; that defect has already
  voided two measurements in this project.
- Pre-state for the adoption tests is created with SQL in the test itself. Spec 225's
  snapshot machinery is available and deliberately not used here: the needed pre-state
  is a `CREATE TABLE` and an `INSERT`, and a recorded snapshot would obscure it.
- Per the project's test-first rule, unit tests for normalization precede its
  implementation, and each user story's live test is the phase gate for that story.

---

## Release plan

**3.2.0** — everything above. Enforcement raises. The two inert parameters are accepted
and ignored with a `DeprecationWarning`. No existing caller signature breaks.

**4.0.0** — the deprecated parameters are removed, and the reserved `graph_id` column
gains meaning if a per-graph spec lands. 4.0.0 is reserved for substantial breaking
changes; this feature does not justify one on its own.

Two ADRs accompany this spec:

- **ADR-0005** — vector width must not be declared inside `TO_VECTOR`, with the
  padding and truncation measurements, so nobody "finishes" the parameter that FR-015
  deprecates.
- **ADR-0006** — embedding identity lives in a dedicated registry, not the revision
  ledger. `docs/KNOWN_ISSUES.md:367` currently says of exactly this problem that
  "the ledger is the natural place"; that passage is corrected as part of this work.
