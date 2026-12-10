# Quickstart: typed storage (spec 266)

Each block is a known question with its known answer (openCypher's, checked against Neo4j or the TCK). They become
the first e2e tests.

## A string stays a string

```python
engine.create_node("note1", labels=["Note"], properties={"text": "[1, 2]", "flag": "true", "z": "\u0000"})
engine.execute_cypher("MATCH (n:Note {id: 'note1'}) RETURN n.text, n.flag, n.z")["rows"]
# → [['[1, 2]', 'true', '\x00']]
engine.execute_cypher("CREATE (:Note {id: 'note2', flag: true, tags: ['a', 'b']})")
engine.execute_cypher("MATCH (n:Note {id: 'note2'}) RETURN n.flag, n.tags")["rows"]
# → [[True, ['a', 'b']]]
```

## A relationship number survives a Cypher write

```python
engine.execute_cypher("CREATE (:S {id: 's'})-[:R {p: 0.95}]->(:T {id: 'a'})")
engine.execute_cypher("MATCH (s:S {id: 's'}) CREATE (s)-[:R {p: '0.95'}]->(:T {id: 'b'})")
engine.execute_cypher("MATCH (:S)-[r:R]->(t) WHERE r.p = 0.95 RETURN t.id")["rows"]
# → [['a']]
engine.execute_cypher("MATCH (:S)-[r:R]->(t) RETURN t.id, r.p ORDER BY t.id")["rows"]
# → [['a', 0.95], ['b', '0.95']]
```

## Sorting reads the type; arithmetic reads the text

```python
engine.execute_cypher("UNWIND ['10', '9'] AS v CREATE (:O {v: v})")
engine.execute_cypher("MATCH (o:O) RETURN o.v ORDER BY o.v")["rows"]
# → [['10'], ['9']]
engine.execute_cypher("CREATE (:C {code: '7'})")
engine.execute_cypher("MATCH (c:C) RETURN c.code + 1")["rows"]
# → [[8]]
engine.execute_cypher("MATCH (c:C) RETURN toString(c.code) + 1")["rows"]
# → [['71']]
```

In 4.9.0, arithmetic and `size()` read a stored string by its text, as 4.8.0 did: `c.code + 1` answers `8`, where
openCypher answers `'71'`, and `toString()` first gives the string's answer. Reading the type marker there is deferred
to the next release (scope freeze, 2026-12-10); see KNOWN_ISSUES,
[Arithmetic and `size()` read a stored string that spells a number, a list or a map as one](../../docs/KNOWN_ISSUES.md#arithmetic-and-size-read-a-stored-string-that-spells-a-number-a-list-or-a-map-as-one).

## The ledger keeps types

```python
from iris_vector_graph.ledger.changeset import Changeset

engine.ledger.enable()
engine.execute_cypher("CREATE (:L {node_id: 'l1', s: '30'})")
r = engine.ledger.commit(Changeset(actor="docs", actor_type="example").set_property("l1", "s", 30))
engine.execute_cypher("MATCH (x {node_id: 'l1'}) RETURN x.s")["rows"]
# → [[30]]
[(m.prior, m.prior_kind, m.new, m.new_kind) for m in engine.ledger.get_revision(r.revision.revision_id).records]
# → [('30', 'string', '30', 'integer')]
```

## Upgrade and status

```python
engine.initialize_schema()
engine.status()["typed_storage"]
# → {'on': True, 'classes_typed': True, 'markers': {'': ...}}
engine.retype_legacy_booleans(["active"])          # dry run by default
# → {'would_change': {'active': 120}, 'graph': None}
```

## Run the tests

```bash
export IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972
pytest tests/unit -k 266
pytest tests/e2e -k 266
```
