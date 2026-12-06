# Quickstart: Embedding Identity and Width Contract

**Spec**: 226 · **Branch**: `226-embedding-identity-contract`

## Container

Every scenario below needs the enterprise container. The community container is **not**
usable (`MaxServerConn=1` causes license failures).

```bash
scripts/enterprise-container.sh up
docker ps --filter name=ivg-iris-enterprise --format '{{.Names}} {{.Status}} {{.Ports}}'
export IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972
```

Confirm the status column says `Up ... (healthy)` before running anything. A container in
state `Exited` used to let `IRISContainer.attach` succeed, and the suite fell through to
`localhost:1972`. The `iris_test_container` fixture now refuses instead:

```text
Failed: IRIS container 'ivg-iris-enterprise' is not running.
Start it with: scripts/enterprise-container.sh up
```

Every snippet below needs a connection. The engine takes one as its first positional
argument — there is no implicit connect:

```python
import iris.dbapi as dbapi
from iris_vector_graph.engine import IRISGraphEngine

conn = dbapi.connect(
    hostname="localhost", port=31972, namespace="USER",
    username="_SYSTEM", password="SYS",
)
```

## Scenario 1 — a fresh installation records its identity (US1)

```python
engine = IRISGraphEngine(conn, embedding_config="my-model-v1", embedding_dimension=128)
engine.initialize_schema()

print(engine.get_embedding_identity("kg_NodeEmbeddings"))
# EmbeddingIdentity(mechanism='iris-embedding-config', model_key='my-model-v1',
#                   declared_config='my-model-v1', dimension=128, dtype='DOUBLE')
```

Verify in SQL:

```sql
SELECT table_name, mechanism, model_key, dimension, set_by
  FROM Graph_KG.embedding_registry
```

Expect one row per embedding table, `set_by = 'claimed'`.

## Scenario 2 — a second writer is refused (US2)

The case that matters is **same width, different model**: no IRIS error fires, distances
compute, rankings are garbage.

`store_embedding` writes to an existing node, so create it first — otherwise you get
`ValueError: Node does not exist: node-1` and never reach the identity check.

```python
from iris_vector_graph.exceptions import EmbeddingIdentityConflict

engine.create_node("node-1")

other = IRISGraphEngine(conn, embedding_config="different-model-v2", embedding_dimension=128)
try:
    other.store_embedding("node-1", [0.1] * 128)
except EmbeddingIdentityConflict as exc:
    print(exc)   # names the table, the recorded model, the offered model
# Embedding identity conflict on kg_NodeEmbeddings: recorded model 'my-model-v1' but this
# writer declares 'different-model-v2'. Vectors from two models are not comparable even at
# the same width: distances compute and the rankings are meaningless. ...
```

Then confirm nothing was written. The key column on the embedding tables is `id`, not
`node_id`:

```sql
SELECT COUNT(*) FROM Graph_KG.kg_NodeEmbeddings WHERE id = 'node-1'
```

Expect `0`. Same width means IRIS would have accepted the INSERT; the refusal is the whole
point.

## Scenario 3 — an existing installation adopts its identity (US3)

Start from a database that already holds vectors and has no registry table.

```python
engine = IRISGraphEngine(conn, embedding_config="my-model-v1")
report = engine.initialize_schema()   # creates the registry, then adopts
print(engine.get_embedding_identity("kg_NodeEmbeddings"))
```

The adopted row's `model_key` is `None` — **explicitly unknown**. Adoption asserts only
what the database knows: the width and dtype from the live column declaration, not from
`.cls` and not from `constants.DEFAULT_EMBEDDING_DIMENSION`. On `ivg-iris-enterprise` today
all three tables declare `LEN,128` while the `.cls` says 384 and the library default is 768,
so adoption reporting `128` is correct behaviour, not a bug.

The first writer that declares a model **at that width** claims the row:

```python
engine.store_embedding("node-1", [0.1] * 128)          # claims: model now recorded
engine.get_embedding_identity("kg_NodeEmbeddings")     # set_by='claimed'
```

A writer at the wrong width is refused even though the model was never claimed — this is
the pre-existing contradiction FR-021 warns about in the release notes:

```python
wrong = IRISGraphEngine(conn, embedding_config="my-model-v1", embedding_dimension=768)
wrong.store_embedding("node-2", [0.1] * 768)   # EmbeddingIdentityConflict: width 768 vs 128
```

No operator action is required for the adoption itself, and existing reads and writes at the
declared width keep working.

**A recorded width is a snapshot, and it can go stale.** The registry records the width at
adoption, and `_sync_recorded_dimension` carries it forward only for tables an
`initialize_schema` call actually altered. A column that reaches its target width by some
other route leaves the old number behind, and then the conflict message blames the writer
for a width the column no longer declares:

```text
dimension mismatch: recorded dimension 768 but this writer declares 128
```

The walkthrough hit exactly this on `ivg-iris-enterprise`: all three columns read `LEN,128`
while `kg_NodeEmbeddings` and `kg_NodeEmbeddings_optimized` still had `dimension = 768,
set_by = 'adopted'` left over from a 768 fixture. Compare the two before believing the
message — `GraphSchema.get_embedding_dimension(cursor, "Graph_KG.kg_NodeEmbeddings")` reads
the column, the registry row reads the record. When they disagree, delete the row and
re-initialize; adoption re-reads the column.

## Scenario 4 — the queue carries its configuration (FR-011)

```python
engine.enqueue_for_embedding(node_ids=["n1", "n2"], embedding_config="my-model-v1")
result = engine.process_embed_queue(batch_size=10)
print(result)   # {'processed': 2, 'errors': 0}
```

`process_embed_queue` returns `processed` and `errors`, not `failed`. Note that
`my-model-v1` is a name for the *identity*, not a configuration IRIS knows: unless a matching
`%Embedding.Config` row exists, the native path fails with `SQLCODE -280` ("does not exist"),
the engine falls back to Python, and without `sentence-transformers` installed the entry is
counted under `errors` rather than `processed`. The identity contract is what this scenario
demonstrates; producing real vectors needs a real configuration or a real embedder.

Now enqueue one under a different model and process again:

```python
engine.enqueue_for_embedding(node_ids=["n3"], embedding_config="different-model-v2")
```

This raises `EmbeddingIdentityConflict` at enqueue time. An entry queued before this
release, carrying a conflicting config, is marked failed by `process_embed_queue` with the
conflict as its error and the rest of the batch proceeds.

Inspect the raw global to see the config that is now visible to Python. `iris session IRIS -U USER
'<expression>'` does **not** work — the argument is read as a routine name, so the command exits 0
and prints nothing. Use a heredoc:

```bash
docker exec -i ivg-iris-enterprise iris session IRIS -U USER <<'EOS'
 zwrite ^EmbedQueue
 halt
EOS
```

Each pending entry shows a `config` subscript carrying the declared model:

```text
^EmbedQueue(1,"config")="my-model-v1"
```

## Scenario 5 — a wrong-width query vector still errors (ADR-0005)

```sql
-- against a VECTOR(DOUBLE, 4) column
SELECT VECTOR_COSINE(emb, TO_VECTOR('0.1,0.2,0.3', DOUBLE)) FROM Graph_KG.kg_NodeEmbeddings
```

Expect `SQLCODE -257` (vectors of different lengths). If someone "completes" the
`embedding_dimension` parameter and the generated procedure starts emitting
`TO_VECTOR(:q, DOUBLE, 4)`, this returns `0.6831300510639733` instead — a plausible number
for a wrong answer. The regression test pins the `-257`.

## Scenario 6 — index status is honest (US5)

There is no `engine.show_indexes()` method. The index report is a Cypher command:

```python
for row in engine.execute_cypher("SHOW INDEXES"):
    print(row)
```

On a freshly initialized `ivg-iris-enterprise` that returns four rows and nothing else:

```text
nkg_adjacency   ADJACENCY(^NKG)   ONLINE
kg_adjacency    ADJACENCY(^KG)    NOT_BUILT
pk_nodes        UNIQUE
pk_rdf_edges    UNIQUE
```

No `hnsw_node_embeddings` row appears unless an HNSW index actually exists in
`%Dictionary.CompiledIndex`. Previously a row in state `BUILDING` or `ONLINE` was
synthesized from a row count in `kg_NodeEmbeddings_optimized`.

## Running the tests

```bash
export IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972

# unit — normalization only, no container needed
.venv/bin/pytest tests/unit/test_embedding_identity_normalization.py -v

# live E2E, the phase gates
.venv/bin/pytest tests/integration/test_embedding_registry_e2e.py \
                 tests/integration/test_embedding_identity_refusal_e2e.py \
                 tests/integration/test_to_vector_width_regression_e2e.py \
                 tests/integration/test_index_status_honesty_e2e.py -v

# the existing suites that cover the same code paths must keep passing
.venv/bin/pytest tests/integration/test_embed_queue_e2e.py \
                 tests/integration/test_embeddings_integration.py -v
```

Use `.venv/bin/pytest`, not a conda `pytest` — the project `.venv` is the environment the
`[rdf]` extras and the IRIS driver are installed into.
