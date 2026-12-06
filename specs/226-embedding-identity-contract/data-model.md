# Phase 1 Data Model: Embedding Identity and Width Contract

**Date**: 2026-09-19
**Spec**: [spec.md](./spec.md) · **Decision**: [ADR-0006](../../docs/adr/0006-embedding-identity-lives-in-a-registry-not-the-ledger.md)

## Entities

### Embedding registry entry

One row per embedding table. This is **current state**, not history: the row says what the
table holds now, and it is read on every embedding write.

Table: `Graph_KG.embedding_registry` (class `Graph.KG.EmbeddingRegistry`, `DdlAllowed`).

| Column           | Type            | Null | Default              | Meaning                                                                                                     |
| ---------------- | --------------- | ---- | -------------------- | ----------------------------------------------------------------------------------------------------------- |
| `table_name`     | `VARCHAR(128)`  | NO   | —                    | Unqualified embedding table name, e.g. `kg_NodeEmbeddings`. Primary key component.                          |
| `graph_id`       | `VARCHAR(256)`  | NO   | `''`                 | **Reserved.** `''` means "all graphs". Primary key component. Nothing may read it for behaviour in 3.2.0.    |
| `mechanism`      | `VARCHAR(32)`   | YES  | `NULL`               | How vectors are produced. Closed set: `iris-embedding-config`, `sentence-transformers`, `external`. `NULL` = unknown. |
| `model_key`      | `VARCHAR(256)`  | YES  | `NULL`               | Normalized model identifier, compared on every write. `NULL` = explicitly unknown, set only by adoption (FR-007). |
| `declared_config`| `VARCHAR(512)`  | YES  | `NULL`               | The raw configuration string as the caller declared it, kept verbatim for diagnostics.                      |
| `dimension`      | `INTEGER`       | YES  | `NULL`               | Recorded vector width. `NULL` means the column carries no declared length (the `SQLCODE -260` case).        |
| `dtype`          | `VARCHAR(16)`   | NO   | `'DOUBLE'`           | Element type of the vector column, as declared.                                                             |
| `set_at`         | `TIMESTAMP`     | NO   | `CURRENT_TIMESTAMP`  | When this identity was recorded or last changed.                                                            |
| `set_by`         | `VARCHAR(128)`  | YES  | `NULL`               | Provenance: `adopted` (width/dtype from a live column declaration, model unknown), `claimed` (a writer declared a model), or `forced` (operator override). |

`mechanism` and `model_key` are `NULL` together or non-`NULL` together — an identity with
one but not the other is not a state this feature produces. FR-007 requires adoption to
record the model as **explicitly unknown**, and `NULL` is that record: an adopted row
asserts a width and dtype read from the data dictionary, and asserts nothing about the
model, because nothing in the database knows it.

**Primary key**: `(table_name, graph_id)`.
**Uniqueness**: the primary key is the only uniqueness constraint. With `graph_id`
fixed at `''` in 3.2.0 this is effectively one row per table, which is the intent.

**Row count**: bounded by `len(VECTOR_TABLE_NAMES)` = 3 in 3.2.0.

#### Validation rules

- `table_name` MUST be a member of `iris_vector_graph.constants.VECTOR_TABLE_NAMES`. A
  registry row for any other table is rejected — the registry does not describe arbitrary
  tables.
- `mechanism`, when not `NULL`, MUST be one of `iris-embedding-config`,
  `sentence-transformers`, `external` (FR-004). Any other value is rejected.
- `model_key`, when not `NULL`, MUST be non-empty after normalization. An engine that
  cannot state what produces its vectors cannot **claim** a table; it can only leave the
  adopted unknown in place.
- `mechanism` and `model_key` MUST be `NULL` together. Only adoption may write `NULL`.
- `dimension`, when not `NULL`, MUST be a positive integer. (`_migrate_vector_dimensions`
  already raises `ValueError` on a non-positive width; the registry applies the same rule
  at the boundary.)
- `graph_id` MUST be `''` in 3.2.0. A non-empty value is rejected on write, so that when
  per-graph identity arrives it arrives deliberately rather than by accident.

#### State transitions

```text
                   initialize_schema on a table holding vectors
   (absent) ──────────────────────────────────────────────────▶ adopted
       │                                                       (width + dtype known,
       │                                                        model NULL = unknown)
       │                                                            │
       │ first write declaring a model                               │ first write declaring
       │                                                             │ a model AT the recorded
       │                                                             │ width  (FR-008)
       └──────────────────────────────▶ claimed ◀────────────────────┘
                                           │  ▲
                                           │  └── same model_key restated:
                                           │      no-op, set_at unchanged
                                           │
                        write declaring a different model_key,
                        or a width conflicting with the recorded width
                                           │
                                           ▼
                            EmbeddingIdentityConflict raised;
                            row unchanged, no vector written
```

`adopted → claimed` is the only automatic identity change, and it only *adds* what was
unknown: a writer may fill in the model, but a writer whose width disagrees with the
adopted width is refused rather than allowed to overwrite it (FR-008). A width conflict on
an adopted row is the upgrade-surfaced contradiction FR-021 requires the release notes to
explain — it predates the upgrade.

There is no automatic transition out of `claimed`. Changing a claimed identity is an
explicit operator act (`set_embedding_identity(..., force=True)`, recorded as `forced`),
because it invalidates every vector already stored.

---

### Declared model identity

Not persisted on its own — the value an engine offers at a write, normalized before
comparison. Held in memory as a frozen dataclass in
`iris_vector_graph/embedding_identity.py`.

| Field             | Type            | Meaning                                                                                              |
| ----------------- | --------------- | ---------------------------------------------------------------------------------------------------- |
| `mechanism`       | `str \| None`   | `iris-embedding-config`, `sentence-transformers`, or `external`. `None` when the model is undeclared.  |
| `model_key`       | `str \| None`   | Normalized identifier, the comparison key. `None` when the model is undeclared.                       |
| `declared_config` | `str \| None`   | The caller's raw string, preserved.                                                                   |
| `dimension`       | `int \| None`   | Width the caller expects, `None` when unknown at declaration time.                                    |
| `dtype`           | `str`           | `DOUBLE` unless the engine is configured otherwise.                                                   |

`is_unknown` is a derived property: `model_key is None`. It arises in **two** places, and
conflating them would break either adoption or every existing caller:

- **Recorded unknown** — what adoption writes. The width is known, the model is not, and the
  first writer to declare a model at that width claims it (FR-008).
- **Offered unknown** — an engine with no `embedding_config` and no local embedder, storing
  a caller-supplied list. It declares no model, so there is no model to conflict with. Its
  **width is still enforced**, and it makes no claim: the row's recorded model, unknown or
  not, is left exactly as it was.

An offered unknown is not a loophole and not a degradation of FR-014. FR-010 refuses a
write "when the declared model conflicts"; a caller who declares nothing cannot conflict on
a model, and the width check — the part IRIS also enforces — still runs.

#### Mechanism is a property of the engine's configuration, not of the call site

One identity per engine instance, computed once from how that engine is configured, offered
at every write seam it owns:

| Engine configuration                                | Mechanism                    | `model_key` source                     |
| --------------------------------------------------- | ---------------------------- | -------------------------------------- |
| `embedding_config` non-empty                        | `iris-embedding-config`      | normalized `embedding_config`          |
| no `embedding_config`, local embedder configured    | `sentence-transformers`      | the embedder's model name              |
| neither                                             | `None` (offered unknown)     | `None` — width-only enforcement        |
| caller passes an explicit identity                  | `external`                   | the caller's declared key              |

Deriving the mechanism from *which function was called* instead would make an engine
configured with `embedding_config` claim `iris-embedding-config` at
`initialize_schema` and then offer `external` from `store_embedding`, so every direct
vector write by that engine would conflict with its own registry row. The engine's
configuration is the identity; the seam is just where it is checked.

The queue path is the one exception, and only because the declaration is older than the
worker: `process_embed_queue` compares against the `config` recorded with each entry when
that entry has one, falling back to the worker's own identity when it does not.

#### Normalization (the only unit-tested logic in this feature)

`model_key` is derived from the declared configuration so that two spellings of the same
model compare equal and two different models never do:

1. Strip leading and trailing whitespace.
2. Case-fold (IRIS string collation is case-insensitive for these values in practice;
   normalizing in Python makes the comparison independent of where it happens).
3. Collapse internal runs of whitespace to a single space.
4. An empty result is **not** a model key — it raises rather than silently matching
   anything. An engine with no `embedding_config` that stores caller-supplied vectors is
   `mechanism='external'` with an explicit `model_key`, never an empty key. "Unknown" is
   `None`, which only adoption writes, and which is never equal to anything.

Normalization is deliberately conservative: it does not parse, reorder, or canonicalize
JSON structure, and it does not hash. Two configurations that differ only in key order
compare **unequal** and produce a refusal. A false refusal is recoverable by an operator;
a false match corrupts a vector space silently.

---

### Live column declaration

Not persisted by this feature — read from IRIS, and the source of truth for `dimension`
during adoption.

Read via `GraphSchema.get_embedding_dimension(cursor, table_name)`, which resolves the
class through `%Dictionary.CompiledClass` (`SqlSchemaName`/`SqlTableName`) and then reads
the `emb` property's declared length from `%Dictionary.CompiledProperty`.

Facts that constrain how it is used:

- `DdlAllowed` classes are rewritten by DDL, so the `.cls` file on disk is **not**
  authoritative. On `ivg-iris-enterprise` all three embedding tables declare `LEN,128`
  while the `.cls` says 384 and `constants.DEFAULT_EMBEDDING_DIMENSION` is 768.
- `None` from this function means the column has no declared length. Such a column raises
  `SQLCODE -260` on any vector operation regardless of how uniform its data is, so it is
  recorded as `dimension = NULL` and flagged, not silently defaulted.
- A declared width is enforced at INSERT with `SQLCODE -104`, for vectors that are too
  short as well as too long. The registry does not duplicate that check; it adds the check
  IRIS cannot make — same width, different model.

---

## Relationships

```text
Graph_KG.embedding_registry (1 row)
        │  table_name
        ▼
Graph_KG.kg_NodeEmbeddings          ── emb VECTOR(DOUBLE, n) ──┐
Graph_KG.kg_NodeEmbeddings_optimized                           ├── declared width
Graph_KG.kg_EdgeEmbeddings                                     ┘   adopted into
                                                                   registry.dimension
```

No foreign key is declared. IRIS cannot express "this row describes that table's column",
and a constraint would not survive the DDL rewrites the embedding tables undergo. The
relationship is maintained by `initialize_schema` iterating `VECTOR_TABLE_NAMES` — the
same tuple `_migrate_vector_dimensions` iterates.

`^EmbedQueue(reqId, "config")` is an existing, unchanged global subscript. It becomes
*reachable* from Python when `ClaimPendingBatch` includes `config` in its payload; it
carries a raw declared configuration that is normalized and compared exactly like any
other declared identity.

## What is explicitly not modelled

- **Per-graph identity.** `graph_id` exists as a column and is pinned to `''`. Making it
  meaningful requires `graph_id` on the embedding tables and the removal of
  `uq_nodes_nodeid UNIQUE (node_id)` on `Graph_KG.nodes` — a named non-goal of this spec.
- **History of identity changes.** The registry records when an identity was set, not
  every identity a table has held. ADR-0006 keeps the door open to adding that to the
  ledger later, as well as, not instead of.
- **Per-vector provenance.** The `metadata` column on `kg_NodeEmbeddings` is untouched.
  `kg_EdgeEmbeddings` has no such column, so per-row provenance could not be symmetric
  across the three tables anyway.
