<!-- markdownlint-disable MD013 -->

# Quickstart: Immutable Graph Revision Ledger

Validates the primary flow end to end against the project's enterprise
container. This is the scenario the US1 E2E test automates.

## Prerequisites

```bash
scripts/enterprise-container.sh up          # ivg-iris-enterprise, host port 31972
scripts/enterprise-container.sh deploy      # docker cp iris_src/src → container
scripts/enterprise-container.sh compile-all # compiles Graph.KG.Ledger* with the rest
```

Tests default to this container (`tests/conftest.py`, `IVG_TEST_CONTAINER`
defaults to `ivg-iris-enterprise`). Never point tests at the community
container.

## 1. Enable and inspect

```python
import iris
from iris_vector_graph.engine import IRISGraphEngine
from iris_vector_graph.ledger import Changeset

conn = iris.connect("localhost", 31972, "USER", "_SYSTEM", "SYS")
engine = IRISGraphEngine(conn, embedding_dimension=4)
engine.initialize_schema()

genesis = engine.ledger.enable()          # idempotent; captures existing graph
head = engine.ledger.head()
assert head.seq == 1 and head.parent_id is None
```

## 2. Commit an atomic changeset

```python
cs = Changeset(actor="ingest:etl-42", actor_type="ingest",
               message="equipment sync", expected_head=head.revision_id,
               idempotency_key="etl-42-2026-09-05-1")
cs.create_node("pump-7", labels=["Equipment"], properties={"status": "ok"})
cs.create_node("tank-2", labels=["Vessel"])
r = cs.create_relationship("pump-7", "FEEDS", "tank-2", qualifiers={"weight": "1.0"})
cs.set_qualifier(r, "capacity", "100")

result = engine.ledger.commit(cs)
assert result.revision.seq == 2 and result.revision.parent_id == head.revision_id
assert not result.replayed

# retry with the same key returns the same revision, applies nothing
again = engine.ledger.commit(cs)
assert again.replayed and again.revision.revision_id == result.revision.revision_id
```

Everything is visible through existing reads:

```python
engine.execute_cypher("MATCH (a {node_id:'pump-7'})-[:FEEDS]->(b) RETURN b.node_id")
```

## 3. Stale writer is rejected

```python
from iris_vector_graph.ledger.errors import StaleHeadError
stale = Changeset(actor="agent:planner", actor_type="agent", expected_head=head.revision_id)
stale.set_property("pump-7", "status", "warn")
try:
    engine.ledger.commit(stale)
except StaleHeadError as e:
    assert e.current_head == result.revision.revision_id
```

## 4. Failed operation rolls everything back

```python
from iris_vector_graph.ledger.errors import ChangesetOperationError
bad = Changeset(actor="human:tom", actor_type="human")
bad.set_property("pump-7", "status", "fault")
bad.create_relationship("pump-7", "FEEDS", "does-not-exist")
try:
    engine.ledger.commit(bad)
except ChangesetOperationError as e:
    assert e.op_index == 1
assert engine.ledger.head().seq == 2          # unchanged
```

## 5. History, diff, reconstruction, verification

```python
page = engine.ledger.history(limit=10)
rev = engine.ledger.get_revision(result.revision.revision_id)
for rec in rev.records:
    print(rec.ordinal, rec.op, rec.entity_id, rec.attr, rec.prior, rec.new)

d = engine.ledger.diff(genesis.revision_id, result.revision.revision_id)
assert d.inverse() == engine.ledger.diff(result.revision.revision_id, genesis.revision_id)

state = engine.ledger.reconstruct(genesis.revision_id)
assert "pump-7" not in state.nodes

report = engine.ledger.verify()
assert report.result == "equal"

engine.create_node("bypass-1")                # legacy write, unrecorded
assert engine.ledger.verify().classification == "unrecorded_writes"
adopted = engine.ledger.verify(adopt=True)
assert engine.ledger.verify().result == "equal"
```

## 6. Export a reconstruction

```python
engine.ledger.export_reconstruction(result.revision.revision_id, "/tmp/at-rev-2.ndjson")
```

## Run the tests

```bash
# Unit (no container): changeset canonicalization, fingerprint, replay fold, diff order
.venv/bin/pytest tests/unit/test_ledger_*.py -q

# Integration (enterprise container)
.venv/bin/pytest tests/integration/test_ledger_*.py -q

# Concurrency (8 processes × 50 commits) — SC-002
.venv/bin/pytest tests/integration/test_ledger_concurrency.py -q

# Embedded-mode atomicity — FR-047
.venv/bin/pytest tests/integration/test_ledger_embedded.py -q
```
