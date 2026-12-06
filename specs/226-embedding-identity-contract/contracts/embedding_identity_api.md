# Contract: embedding identity API

**Spec**: 226 · **Decisions**: [ADR-0005](../../../docs/adr/0005-vector-width-is-not-declared-in-to-vector.md),
[ADR-0006](../../../docs/adr/0006-embedding-identity-lives-in-a-registry-not-the-ledger.md)

This feature adds no HTTP surface. The contract is the Python library interface plus one
ObjectScript payload change. Each item below states what a caller must know: signature,
invariants, error modes.

---

## `iris_vector_graph.embedding_identity`

New module. Pure — no IRIS import, no engine reference. This is the only part of the
feature covered by unit tests.

```python
MECHANISMS = ("iris-embedding-config", "sentence-transformers", "external")

@dataclass(frozen=True)
class EmbeddingIdentity:
    mechanism: str | None     # one of MECHANISMS, or None when the model is unknown
    model_key: str | None     # normalized, non-empty; None when the model is unknown
    declared_config: str | None = None
    dimension: int | None = None
    dtype: str = "DOUBLE"

    @property
    def is_unknown(self) -> bool: ...   # model_key is None
```

`mechanism` and `model_key` are `None` together — an undeclared model. That state arises
two ways, and both are legitimate:

- **adoption** writes it (FR-007): a width and dtype from the data dictionary, no claim
  about the model;
- **an engine with no `embedding_config` and no local embedder** offers it: it declares no
  model, so nothing about the model is compared, its **width is still enforced**, and it
  makes no claim on the recorded row.

Mechanism follows the engine's configuration, not the call site — see data-model.md. An
engine configured with `embedding_config` offers `iris-embedding-config` from every seam,
including `store_embedding`. Deriving it from the function called would make such an engine
conflict with its own registry row on every direct vector write.

```python
def normalize_model_key(raw: str) -> str
```

Strip, case-fold, collapse internal whitespace runs to one space.

- Raises `ValueError` when the result is empty. An empty configuration is not a model key;
  express caller-supplied vectors as `mechanism="external"` with an explicit `model_key`.
  "Unknown" is `None`, which only adoption writes, and which never compares equal.
- Does **not** parse or canonicalize JSON. Two configurations differing only in key order
  normalize to different keys and therefore conflict. This is deliberate: a false refusal
  is recoverable, a false match silently corrupts a vector space.

```python
def identity_from_config(
    embedding_config: str | None,
    *,
    mechanism: str | None = None,
    dimension: int | None = None,
    dtype: str = "DOUBLE",
) -> EmbeddingIdentity
```

Builds an identity from a declared configuration. `mechanism` defaults to
`iris-embedding-config` when `embedding_config` is non-empty, because a non-empty config
names a model IRIS resolves through `SELECT EMBEDDING(?, ?)`. An empty or `None`
`embedding_config` with no explicit `mechanism` yields the **undeclared** identity
(`mechanism=None`, `model_key=None`) rather than raising: the engine genuinely has no model
to name, and width-only enforcement is the honest result.

Callers pass `mechanism` explicitly where they know better: a worker with a local embedder
passes `sentence-transformers` and its model name; a caller asserting provenance for
vectors it computed elsewhere passes `external` with its own key.

```python
def conflicts(recorded: EmbeddingIdentity, offered: EmbeddingIdentity) -> str | None
```

Returns `None` when the two agree, or a human-readable reason when they do not. Comparison
rules:

| Field       | Rule                                                                                                                    |
| ----------- | ----------------------------------------------------------------------------------------------------------------------- |
| `model_key` | Conflict only when both are non-`None` and unequal. See the 2×2 below.                                                   |
| `mechanism` | Compared only when both `model_key`s are non-`None`; then must be equal.                                                 |
| `dimension` | Conflict only when both are non-`None` and differ. `None` on either side means "unknown", not "agrees".                   |
| `dtype`     | Must be equal, compared case-insensitively.                                                                             |

The `model_key` 2×2 is the whole enforcement model:

| recorded → offered ↓ | recorded model known                    | recorded model unknown (adopted)   |
| -------------------- | --------------------------------------- | ---------------------------------- |
| **offered known**    | must match, else conflict               | claim it (FR-008)                  |
| **offered unknown**  | no model comparison; width still checked | nothing to compare; no claim made  |

Width is enforced in **all four** cells. That is what makes a wrong-width writer refusable
on a never-claimed table, and what keeps an engine that declares no model from being a way
around the contract.

---

## `iris_vector_graph.exceptions.EmbeddingIdentityConflict`

```python
class EmbeddingIdentityConflict(ValueError): ...
```

Subclasses `ValueError` so existing `except ValueError` handlers around
`store_embedding` (which already raises `ValueError` on a width mismatch) keep behaving
sensibly. The message states the table, the recorded identity, the offered identity, and
the specific field that differs.

**Invariant**: when this is raised, no vector has been written and the registry row is
unchanged.

---

## Engine methods

```python
def get_embedding_identity(
    self, table_name: str = "kg_NodeEmbeddings", *, graph_id: str = ""
) -> EmbeddingIdentity | None
```

Reads the registry row. Returns `None` when the table has no recorded identity. Does not
adopt, does not write.

```python
def set_embedding_identity(
    self,
    identity: EmbeddingIdentity,
    table_name: str = "kg_NodeEmbeddings",
    *,
    graph_id: str = "",
    force: bool = False,
) -> EmbeddingIdentity
```

Records an identity. Four cases:

| Existing row              | Without `force`                                                                  |
| ------------------------- | -------------------------------------------------------------------------------- |
| none                      | insert, `set_by='claimed'`                                                        |
| adopted (model `NULL`)     | claim it if the width agrees, `set_by='claimed'`; refuse on a width conflict      |
| claimed, same `model_key` | no-op, `set_at` unchanged                                                         |
| claimed, differs          | `EmbeddingIdentityConflict`                                                       |

With `force=True`, overwrites unconditionally and records `set_by='forced'` — an operator
action that invalidates every vector already in the table, logged at `WARNING` saying so.

- `table_name` MUST be in `constants.VECTOR_TABLE_NAMES`; otherwise `ValueError`.
- `graph_id` MUST be `""` in 3.2.0; otherwise `ValueError`.
- `identity.is_unknown` MUST be `False`; only `adopt_embedding_identities` writes unknowns.
- The claim is atomic (FR-009): the `UPDATE ... WHERE model_key IS NULL` in
  `contracts/embedding_registry.sql` means exactly one of two concurrent claimants updates
  a row. A rowcount of 0 sends the loser back to re-read and compare.

```python
def adopt_embedding_identities(self, cursor) -> dict[str, str]
```

Called from `initialize_schema`. For each table in `VECTOR_TABLE_NAMES` with no registry
row, records one whose width and dtype come from the live column declaration and whose
model is explicitly unknown (`mechanism=None`, `model_key=None`, `set_by='adopted'`).
Returns a per-table outcome map with values `adopted`, `already_recorded`,
`adopted_no_declared_width`, or `failed: <reason>`.

**Invariants**:

- Never overwrites an existing row.
- Never invents a `dimension` — a column with no declared length is recorded with
  `dimension = NULL` and reported as `adopted_no_declared_width`.
- Never guesses the model. `constants.DEFAULT_EMBEDDING_DIMENSION` and the engine's own
  `embedding_config` are not consulted (FR-006, FR-007).
- Never reads or modifies vector data. Adoption touches `%Dictionary.CompiledProperty` and
  a `COUNT(*)`, nothing else.

---

## Enforcement at the write seams

Every path below reads the registry once per call (not per vector) and compares before
writing. On conflict: `EmbeddingIdentityConflict`, nothing written.

| Seam                     | Behaviour added                                                                                            |
| ------------------------ | ---------------------------------------------------------------------------------------------------------- |
| `store_embedding`        | Check runs **before** the existing dimension-inference fallback, which otherwise adopts the wrong width.    |
| `store_embeddings`       | One check per call, before the per-item loop. All-or-nothing: a conflict writes no vectors from the batch.  |
| `_upsert_node_embedding` | Check against the identity the calling `process_embed_queue` resolved.                                      |
| `enqueue_for_embedding`  | A conflicting `embedding_config` is refused at enqueue time, so bad entries never enter the queue.           |
| `process_embed_queue`    | Compares each claimed entry's `config` against the registry; a conflicting entry is marked failed with the conflict reason and the batch continues, so one bad entry does not stall the queue. |

`initialize_schema`'s `try`/`except Exception` around `_migrate_vector_dimensions`
(`_engine/schema.py:273-276`) is narrowed so a conflict propagates instead of becoming a
`logger.warning`. Without this change every refusal above is decorative.

---

## `Graph.KG.EmbedQueue.ClaimPendingBatch`

Payload change only. Each claimed entry gains one field:

```objectscript
Set obj.config = $Get(^EmbedQueue(reqId, "config"))
```

Before: `{reqId, text, node_id}`. After: `{reqId, text, node_id, config}`.

- The global layout is unchanged — `"config"` has always been written by `Enqueue` and the
  text enqueue path; it was simply never surfaced to the batched consumer.
- Backwards compatible for any consumer reading by field name. A consumer that positionally
  unpacks the object would already be broken by IRIS's JSON field ordering; none exists in
  this repository.
- `config` may be `""` for entries queued without one. `process_embed_queue` computes the
  vector itself, so such an entry is treated as the worker's own identity —
  `mechanism="sentence-transformers"` with the worker's model as `model_key` — not as an
  unknown. An entry carrying a non-empty `config` is compared as declared, and a conflict
  fails that entry alone.

---

## Deprecations (3.2.0 warn, 4.0.0 remove)

```python
GraphSchema.get_procedures_sql_list(table_schema="Graph_KG", embedding_dimension=None)
```

Passing `embedding_dimension` emits `DeprecationWarning`. The generated SQL is
**unchanged** — the parameter has never had an effect and must not acquire one, because
wiring it into `TO_VECTOR` would trade a correct `SQLCODE -257` for a silently wrong
distance (ADR-0005, measured). Default becomes `None` so a caller relying on the old
default sees no behaviour change.

The generated `Graph_KG.kg_KNN_VEC` keeps its fourth parameter `embeddingConfig
VARCHAR(128)` in 3.2.0 so `kg_RRF_FUSE`'s four-argument `CALL` keeps working. The parameter
is documented as ignored, and a comment in the generated DDL says so. Removal in 4.0.0
changes both the procedure and `kg_RRF_FUSE` together.

## Index status

`_show_indexes` stops synthesizing a row. An HNSW index is reported only when
`%Dictionary.CompiledIndex` shows one, with its real name and type. Absent an index, no
row is emitted — not a row in state `BUILDING`. Five documentation passages claiming
`initialize_schema()` creates the index automatically are corrected to say index creation
is an explicit operator step.
