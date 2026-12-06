<!-- markdownlint-disable MD013 -->

# Quickstart: Named Graphs for Nodes

Validates the four primary flows end to end against `ivg-iris-enterprise`.

## Prerequisites

```bash
scripts/enterprise-container.sh up          # ivg-iris-enterprise, host port 31972
scripts/enterprise-container.sh tcp-deploy  # deploys updated ObjectScript classes
```

## 1. Materialize a spec-213 reconstruction into a named graph

```python
from iris_vector_graph.engine import IRISGraphEngine

conn = iris.connect("localhost", 31972, "USER", "_SYSTEM", "SYS")
engine = IRISGraphEngine(conn, embedding_dimension=4)
engine.initialize_schema()   # runs migration if needed; idempotent

# Build some live data and a ledger
engine.ledger.enable()
cs = Changeset(actor="seed", actor_type="system")
cs.create_node("pump-7", labels=["Equipment"], properties={"status": "ok"})
cs.create_node("tank-2")
cs.create_relationship("pump-7", "FEEDS", "tank-2")
result = engine.ledger.commit(cs)

# Export reconstruction at that revision
engine.ledger.export_reconstruction(result.revision.revision_id, "/tmp/rev.ndjson")

# Import into a named graph
engine.import_graph_ndjson("/tmp/rev.ndjson", graph="snapshot:H1")

# Query: only snapshot graph
rows = engine.execute_cypher(
    "USE GRAPH 'snapshot:H1' MATCH (n:Equipment) RETURN n.node_id AS id"
)["rows"]
assert rows == [("pump-7",)]

# Default graph unchanged
live = engine.execute_cypher("MATCH (n:Equipment) RETURN n.node_id AS id")["rows"]
assert live == [("pump-7",)]  # same node_id, different graph_id internally
```

## 2. Graph-scoped edge deletion

```python
engine.create_node("A"); engine.create_node("B")
engine.create_edge("A", "R", "B")                          # default graph
engine.create_edge("A", "R", "B", graph="staging")         # named graph

# Delete only the staging edge
engine.delete_edge("A", "R", "B", graph="staging")
assert engine.execute_cypher(
    "USE GRAPH 'staging' MATCH (a)-[:R]->(b) RETURN count(*)"
)["rows"][0][0] == 0

# Default graph edge still present
assert engine.execute_cypher(
    "MATCH (a {node_id:'A'})-[:R]->(b) RETURN count(*)"
)["rows"][0][0] == 1

# Cross-graph deletion (opt-in; restores pre-214 behaviour)
engine.delete_edge("A", "R", "B", all_graphs=True)
```

## 3. Multi-tenant graph-filtered traversal

```python
engine.create_node("drug-1", graph="umls")
engine.create_node("gene-1", graph="go")
engine.create_edge("drug-1", "TARGETS", "gene-1", graph="umls")
engine.create_edge("drug-1", "TARGETS", "gene-1", graph="go")

# Degree in umls only
degree = engine.execute_cypher(
    "USE GRAPH 'umls' MATCH (n {node_id:'drug-1'})-[r]->(b) RETURN count(r)"
)["rows"][0][0]
assert degree == 1

# After sync(), graph-filtered algorithms work
engine.sync()
centrality = engine.degree_centrality(graph="umls")
assert centrality.get("drug-1", 0) == 1
```

## 4. Cypher CREATE under USE GRAPH

```python
engine.execute_cypher(
    "USE GRAPH 'staging' CREATE (n:Device {node_id:'sensor-1'})"
)
rows = engine.execute_cypher(
    "USE GRAPH 'staging' MATCH (n:Device) RETURN n.node_id"
)["rows"]
assert ("sensor-1",) in rows

# No default-graph pollution
default = engine.execute_cypher(
    "MATCH (n:Device {node_id:'sensor-1'}) RETURN count(n)"
)["rows"][0][0]
assert default == 0
```

## Run the tests

```bash
# Unit (no container): migration logic, API defaults, guard
.venv/bin/pytest tests/unit/test_214_named_graphs.py -q

# Integration (enterprise container)
.venv/bin/pytest tests/integration/test_214_*.py -q
```
