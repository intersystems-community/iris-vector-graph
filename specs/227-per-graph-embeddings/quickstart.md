# Quickstart: Verifying Per-Graph Embeddings

**Spec**: [spec.md](./spec.md) **Plan**: [plan.md](./plan.md)

Everything in 227 is a storage-layout guarantee, so nothing here is verifiable
with mocks. Every command below runs against the live enterprise container.

---

## 0. Container

```bash
scripts/enterprise-container.sh up
export IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972
docker ps --filter name=ivg-iris-enterprise --format '{{.Names}}  {{.Status}}'
```

`ivg-iris-enterprise` on port 31972 is the only supported target. Never use
`ivg-iris` (port 21972): Community Edition allows one server connection, and
these tests open several. `tests/conftest.py:162` already defaults `IVG_PORT` to
`31972`.

A missing container is a **failure**, not a skip (constitution VIII):

```bash
bash .specify/scripts/bash/check-container.sh   # exit 1 → stop, start the container
```

---

## 1. The decisive fixture

Two graphs, the same node ID, two models, two widths. If this passes, the
feature's core claim holds; if it fails, nothing else matters.

```python
from iris_vector_graph.engine import IRISGraphEngine

# `initialize_schema()` declares a VECTOR width, so it needs one: constructing
# without `embedding_dimension` raises rather than picking a width by guess.
eng = IRISGraphEngine(conn, embedding_dimension=384)
eng.initialize_schema()

# same entity, two graphs
eng.create_node("node:1", labels=["Patient"], graph="A")
eng.create_node("node:1", labels=["Member"],  graph="B")   # impossible before 4.0.0

eng.store_embedding("node:1", [0.1] * 384, graph="A", model_key="m-a")
eng.store_embedding("node:1", [0.2] * 768, graph="B", model_key="m-b")

# `model_key` is not optional here. `(graph, None)` is its own pair, not "the
# graph's only model": an unrouted pair reads nothing and returns `[]` (FR-013),
# because every substitute table holds real vectors from the wrong space.
qa = "[" + ",".join(["0.1"] * 384) + "]"
qb = "[" + ",".join(["0.2"] * 768) + "]"
assert eng.kg_KNN_VEC(qa, k=10, graph="A", model_key="m-a") == [("node:1", 1.0)]
assert eng.kg_KNN_VEC(qb, k=10, graph="B", model_key="m-b") == [("node:1", 1.0)]

# graph A's width against graph B errors — it does not score a reshaped vector
import pytest
with pytest.raises(ValueError):
    eng.kg_KNN_VEC(qa, k=10, graph="B", model_key="m-b")
```

That last refusal is checked against the route's declared dimension before any
statement runs. It has to be: IRIS reports the mismatch as `SQLCODE -257`, which
`kg_KNN_VEC` cannot tell apart from "this build has no such procedure", so the
fallback chain used to swallow it three times over and answer `[]` — the caller
reading "graph B has no neighbours for you" from what was their own mistake.

The label assertion that goes with it (FR-035): a search of graph A filtered on
`Member` returns zero rows, even though `node:1` carries that label in B, while
the same search filtered on `Patient` returns `node:1`.

---

## 2. Per story

| Story | What to run                                     | Passes when                                                                                                                                                              |
| ----- | ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| US1   | `pytest tests/e2e/test_227_graph_scoped_knn.py` | every KNN row belongs to the searched graph, across the stored procedure, the engine method and the client-side fallback                                                 |
| US2   | `pytest tests/e2e/test_227_two_models.py`       | one node ID holds 384 and 768 wide vectors in two graphs; each registry row names its own model; a wrong-width write raises `EmbeddingIdentityConflict` naming the graph |
| US3   | `pytest tests/e2e/test_227_erase_isolation.py`  | erasing A leaves B's search results identical to a pre-erase snapshot, including B's registry `set_at`                                                                   |
| US4   | `pytest tests/e2e/test_227_inventory.py`        | one row per `(graph, model)`; a graph with no embeddings appears with no route; no index reported that `%Dictionary.CompiledIndex` does not hold                         |
| US5   | `pytest tests/e2e/test_227_migration.py`        | every pre-upgrade vector is placed or quarantined, zero deleted, zero placed by guess; a re-run after interruption produces the same placement                           |

Scale and recall, run once per release rather than per commit:

```bash
pytest tests/e2e/test_227_scale.py -k "fifty_graphs"    # 50 graphs x 2 models = 100 routes
pytest tests/e2e/test_227_recall.py                      # recall per route vs an exact scan
```

Phase 0 measured 100 routed tables at 5.9 s to create and 1.2 s to drop, so the
scale test is affordable; index builds are extra and are what the run reports.

---

## 3. Inspecting the layout by hand

```sql
-- every route, its table, width and index state
SELECT graph_id, model_key, table_name, dimension, dtype, index_state, index_error
FROM Graph_KG.embedding_registry
ORDER BY graph_id, model_key;

-- what IRIS actually holds (never trust a synthesized report)
SELECT parent, Name, TypeClass, Properties
FROM %Dictionary.CompiledIndex
WHERE TypeClass = '%SQL.Index.HNSW';

-- the quarantine, grouped by why
SELECT reason, COUNT(*), MIN(quarantined_at), MAX(quarantined_at)
FROM Graph_KG.embedding_quarantine
GROUP BY reason;
```

From Python:

```python
for row in eng.embedding_inventory():
    print(row.graph_id, row.model_key, row.table_name, row.dimension,
          row.row_count, row.index_state, row.index_error)
```

`len(eng.embedding_inventory())` is the route count FR-038 requires to be
visible. The tested ceiling is 100; beyond that the behaviour is unmeasured
rather than promised.

---

## 4. Upgrading a populated 3.2.0 install

```python
from iris_vector_graph.migrations import migrate_to_graph_scoped_embeddings

report = migrate_to_graph_scoped_embeddings(conn, dry_run=True)   # look first
print(report.rows_placed, report.rows_quarantined, report.indexes_refused)

def resolver(amb):
    # return a graph ID, or None to quarantine. None is always safe.
    return None

report = migrate_to_graph_scoped_embeddings(conn, resolver=resolver)
assert sum(report.rows_placed.values()) + sum(report.rows_quarantined.values()) == pre_upgrade_count
```

Rules the migration keeps: no vector is deleted; an ambiguous row is never
assigned to the default graph; a single-graph installation is not ambiguous, so
its one graph is a placement rather than a guess; an interrupted run is
re-runnable and produces the same placement.

Resolving a quarantined row afterwards:

```python
for q in eng.list_quarantine(reason="ambiguous_graph"):
    eng.place_quarantined(q.q_rowid, graph="A", model_key="m-a")   # refused on width mismatch
```

---

## 5. Building the 3.2.0 fixture

Story 5's installation is built from the real released tag, not a hand-written
approximation:

```bash
git worktree add /tmp/ivg-320 v3.2.0
# initialize the schema from that tree into a scratch namespace, populate it,
# then run the 4.0.0 migration against it
```

Snapshots land under `tests/fixtures/snapshots/` and are committed, so a later
change to the migration is compared against what 3.2.0 actually produced.

---

## 6. Things that will bite

- **`graph_id = ''` binds as `NULL`.** IRIS embedded SQL turns an empty host
  variable into SQL `NULL`, so `WHERE graph_id = :g` silently matches nothing
  for the default graph. Use `COALESCE` on both sides.
- **Don't restate a type in `ALTER COLUMN`.** `ALTER COLUMN graph_id NOT NULL`
  is correct; adding `VARCHAR(256) %EXACT` is `SQLCODE -25`, and a restated type
  without `%EXACT` drops the column to default collation.
- **Don't reconstruct a class name from a table name.** DDL strips underscores
  and suffixes collisions (`a_b_c` → `abc`, then `abc` → `abc0`). Read
  `%Dictionary.CompiledClass.SqlTableName`.
- **Filter catalog probes by `TABLE_SCHEMA = 'Graph_KG'`.** IRIS auto-generates
  a `SQLUser.*` view for each DDL table.
- **A wrong-width write can fail in the driver, not in IRIS.** Through
  `TO_VECTOR(?, DOUBLE)` it surfaces as `<LIST ERROR> ... type detected : 114`
  rather than `SQLCODE -104`. Assert the refusal, not the code.
- **`.cls` edits are not deployed until pushed.** After editing
  `Eraser.cls`/`kgNodeEmbeddings.cls`, run `iris_doc(mode="put", compile=true)`,
  and call `skill(action="describe")` for `objectscript-guardrails` and
  `objectscript-review` first.
