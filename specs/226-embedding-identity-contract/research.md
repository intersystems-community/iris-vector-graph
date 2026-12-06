# Phase 0 Research: Embedding Identity and Width Contract

**Date**: 2026-09-19
**Method**: direct read of the current tree on `226-embedding-identity-contract`, plus the
live measurements recorded in the spec's Measured facts section (taken against
`ivg-iris-enterprise`, port 31972, verified `Up 2 hours (healthy)` by `docker ps` before
use).

Every infrastructure detail below was verified against an authoritative source per
Constitution Principle VI. No value here is carried over from notes.

---

## 1. Where the width expectation currently lives

**Decision**: the registry is a new table, and `_migrate_vector_dimensions` keeps its
current job (making columns match) while gaining a caller that knows what the columns
*should* be.

**Findings**:

- `iris_vector_graph/constants.py` is the single source of the fallback width:
  `DEFAULT_EMBEDDING_DIMENSION = 768`, `VECTOR_TABLE_NAMES = ("kg_NodeEmbeddings",
  "kg_NodeEmbeddings_optimized", "kg_EdgeEmbeddings")`, `DEFAULT_EMBEDDING_TABLE =
  "Graph_KG.kg_NodeEmbeddings"`. `_engine/schema.py:16` aliases `VECTOR_TABLES =
  VECTOR_TABLE_NAMES`, so the three-table list is already centralized — the registry
  iterates the same tuple.
- `GraphSchema.get_embedding_dimension(cursor, table_name)` (`schema.py:810`) already
  reads the live declaration through `%Dictionary.CompiledClass` →
  `%Dictionary.CompiledProperty`, and its docstring already records that answering about
  the wrong table was a shipped bug. **This is the adoption primitive; nothing new is
  needed to read a width.** It returns `None` for "no declared width", which maps
  directly onto the spec's `-260` edge case.
- `_migrate_vector_dimensions` (`_engine/schema.py:95-177`) compares each table's live
  width against the *calling engine's* `dim` and returns a four-key report. It is
  per-table already (fixed in 3.1.0). What it cannot do is notice that another process
  wrote at a different width with the same declaration — there is nothing persistent to
  compare against. The registry supplies exactly that.

**Rationale**: reading a declared width is solved. The gap is a persisted expectation
and a comparison of *model* identity, which no existing code has anywhere to put.

**Alternatives considered**: extending the report dict with a "second writer" key —
rejected, the information isn't available at that point in the call because nothing
recorded the first writer.

---

## 2. The exception that would make enforcement decorative

**Decision**: narrow `_engine/schema.py:273-276` to the exception types that ALTER
legitimately raises, and let a registry conflict propagate.

**Findings** — the call site, verbatim:

```python
# 4. Bring every vector column to the configured dimension
try:
    self._migrate_vector_dimensions(cursor, dim)
except Exception as e:
    logger.warning("Could not verify embedding dimension: %s", e)
```

`_migrate_vector_dimensions` already raises `ValueError` on a bad `dim`
(`_engine/schema.py:113-114`), and that raise is currently swallowed into a warning.
Any refusal raised from an enforcement check placed on this path would be swallowed the
same way, satisfying the code while defeating the feature. FR-012 exists because of this
line.

**Rationale**: SC-006 is unachievable without this change, and it is two lines.

**Alternatives considered**: raising a `BaseException` subclass that bypasses `except
Exception` — rejected as an abuse of the exception hierarchy that would surprise every
caller, and Constitution Principle V (simplicity) points the other way.

---

## 3. The embed queue does not hand the config to Python

**Decision**: `Graph.KG.EmbedQueue.ClaimPendingBatch` must include `config` in its
payload. This is the one ObjectScript change in the feature.

**Findings**:

- `Enqueue` (`EmbedQueue.cls:36`) and the text variant (`:73`) both store
  `^EmbedQueue(reqId, "config") = embeddingConfig`.
- `ClaimPendingBatch` (`EmbedQueue.cls:82-102`) builds each entry with **`reqId`,
  `text`, and `node_id` only**. `config` is stored and then never surfaced to the
  batched path.
- Only the legacy `ProcessBatch` (`:151-194`) reads it, at `:165`, for the native
  `EMBEDDING()` call — a path the class's own header comment says is retained for
  callers that do not use the Python batched path.
- Python's `process_embed_queue` (`_engine/embeddings.py:703`) therefore embeds with the
  engine's own embedder and `_upsert_node_embedding`s the result (`:784`), with no
  reference to the config the entry was queued with. A node queued under model A is
  embedded by whatever model the worker happens to hold.

**Rationale**: FR-011 requires comparing the queue entry's declared config against the
registry. The value exists in the global; it just never crosses the seam. Adding one
line to the claim payload is strictly smaller than teaching Python to re-read the global.

**Alternatives considered**: reading `^EmbedQueue(reqId,"config")` from Python via
`_call_classmethod` per entry — rejected: N extra round trips per batch, and it
duplicates knowledge of the global's layout on the Python side, which ADR-0002 (temporal
globals are not directly accessible) argues against as a pattern.

---

## 4. Which write seams exist

**Decision**: four Python seams and one queue seam, all inside `EmbeddingsMixin`.

**Findings** (`iris_vector_graph/_engine/embeddings.py`):

| Seam                       | Line | Current width check                              |
| -------------------------- | ---- | ------------------------------------------------ |
| `store_embedding`          | ~180 | `len(embedding) != dim` → `ValueError` (`:192`)   |
| `store_embeddings` (batch) | ~215 | same check per item (`:233`)                      |
| `_upsert_node_embedding`   | 784  | none — called from `process_embed_queue`          |
| `enqueue_for_embedding`    | 662  | none — takes `embedding_config: str = ""`         |
| `process_embed_queue`      | 703  | none                                              |

Both existing guards derive `dim` from `self._get_embedding_dimension()` and, on
failure, **infer the dimension from the input and mutate `self.embedding_dimension`**
(`:183-190`, `:220-227`). That inference is what lets a second writer at a different
width proceed as if it were authoritative; the registry check must run *before* it, or
the engine will have already adopted the wrong width.

**Rationale**: placing the check at these five points covers every supported path to a
vector column. Direct operator SQL is explicitly out of scope per the spec's Assumptions.

---

## 5. Index status fabrication

**Decision**: replace the synthesized row with a `%Dictionary` read.

**Findings**: `_engine/admin.py:95-114` counts rows in `kg_NodeEmbeddings_optimized` and
appends a literal row `["hnsw_node_embeddings", "VECTOR(HNSW)", "NODE", ["*"], ["emb"],
"ONLINE" if hnsw_count > 0 else "BUILDING"]`. The name, type, and state are all
invented; the only real input is a row count. The neighbouring `kg_IVFMeta` and
`kg_BM25Meta` loops read actual metadata tables, so the honest pattern is already
present in the same function.

Documentation claims to correct, verified by grep: `docs/OPERATIONS.md:19` and `:67`
(":67" says "created automatically by `initialize_schema()`"), `docs/ADMIN_API.md:40`
(the fabricated row, reproduced as example output), `docs/ADMIN_GUIDE.md:284`,
`docs/architecture/embedded_python_architecture.md:397`.
`docs/dc_contest_raw.md:53` mentions HNSW but describes an IRIS build with vector
indexing available, which is true — **not** corrected.

---

## 6. `kg_KNN_VEC` as generated today

**Findings** (`schema.py:945-960`): the procedure declares four parameters
(`queryInput`, `k`, `labelFilter`, `embeddingConfig`) and its body references the first
three. The vector conversion is `TO_VECTOR(:queryInput, DOUBLE)` — **unlengthed**, which
ADR-0005 establishes as load-bearing. `get_procedures_sql_list`
(`schema.py:888-909`) accepts `embedding_dimension: int = DEFAULT_EMBEDDING_DIMENSION`
and its own docstring already says "**Currently unused.**" and explains the 1000-vs-768
history. The only generated caller passing a fourth argument is `kg_RRF_FUSE`
(`schema.py:~995`), which passes literal `NULL`.

**Decision**: deprecate both parameters (FR-015, FR-017) without changing the generated
SQL, so `kg_RRF_FUSE` keeps working unmodified in 3.2.0.

---

## 7. Test fixture cannot tell stopped from missing

**Decision**: add a Docker status assertion to `iris_test_container`.

**Findings** (`tests/conftest.py:41-92`): the fixture calls
`IRISContainer.attach(_GQS_CONTAINER)`, and on success sets `attached = True` with **no
check of the container's actual state**. `attach` succeeds against an `Exited`
container. The `pytest.fail` branch at `:76` — added for Constitution Gate 1 — is only
reached when `attach` *raises*, i.e. when the container is absent, not when it is merely
stopped. This is the documented defect that has voided two measurements in this project
(`PRE_RELEASE_CHECKLIST.md` §3.1.1 sign-off, and the void 2026-09-16 3.1.0 run).

**Rationale**: Constitution Gate 1's intent is "a missing container is a developer
error, not an expected environment variant." A stopped container is the same error
wearing a disguise. Spec 226's live tests are worthless if they can silently run
elsewhere.

**Alternatives considered**: asserting inside each new test — rejected, it fixes this
spec's tests and leaves every other integration test exposed.

---

## 8. Naming and placement of the new code

**Decision**: a new module `iris_vector_graph/embedding_identity.py` holding the pure
normalization and the identity dataclass, with the registry read/write and enforcement
living in `_engine/schema.py` (DDL, adoption) and `_engine/embeddings.py` (enforcement at
the write seams).

**Rationale**: normalization is the only genuinely pure, unit-testable piece, and the
spec's testing strategy confines unit tests to it. Keeping it in its own module means its
tests need no container and no mock — which matters here, because
`embeddings_unimported_name_bugs` records three real bugs in `embeddings.py` that
`mock.patch(..., create=True)` hid by fabricating the missing attributes.

**Alternatives considered**: a `stores/`-level abstraction behind `GraphStore` — rejected
under Constitution Principle V and Gate 4: adding Protocol members obliges a
`MockGraphStore` update, and the registry is not a store operation a caller chooses
between backends for.
