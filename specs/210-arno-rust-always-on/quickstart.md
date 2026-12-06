# Quickstart: Arno Rust Always-On (Spec 210)

## The problem (current state)

```python
# Load .so on connection A
iris_obj_a.classMethodValue("Graph.KG.ArnoAccel", "Load", "/tmp/libarno.so")

# Capabilities on connection B (different IRIS worker) → rust_callout: false
iris_obj_b.classMethodValue("Graph.KG.NKGAccel", "Capabilities")
# {"rust_callout": false, "rust_algorithms": []}  ← Rust never fires
```

## After the fix

```python
# Load on any connection — dllid stored in ^ArnoAccel (not ^||ArnoAccel)
iris_obj_a.classMethodValue("Graph.KG.ArnoAccel", "Load", "/tmp/libarno.so")

# Fresh connection sees the same dllid
iris_obj_b.classMethodValue("Graph.KG.NKGAccel", "Capabilities")
# {"rust_callout": true, "rust_algorithms": ["pagerank","wcc","cdlp","bfs"]}
```

## Verifying the fix

```python
eng = IRISGraphEngine(conn, embedding_dimension=128)
# ... build graph, call sync() ...

result = eng._store.execute_pagerank(0.85, 20)
assert result.rows  # non-empty
assert eng._store._arno_capabilities["rust_callout"] is True
assert "pagerank" in eng._store._arno_capabilities.get("rust_algorithms", [])
```

## Running the tests

```bash
# All spec 210 tests
IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 \
    pytest tests/integration/test_arno_rust_always_on.py -v

# Unit tests (no container)
pytest tests/unit/test_arno_reload_guard.py -v

# Full E2E gate (spec 208 + 209 regression included)
IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 \
    pytest tests/integration/test_arno_rust_always_on.py \
           tests/integration/test_arno_dispatch_bugs.py \
           tests/integration/test_arno_deploy.py \
           tests/unit/test_arno_reload_guard.py -v
```
