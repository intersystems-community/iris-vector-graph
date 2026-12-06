# Quickstart: Arno Algorithm Dispatch Bugs (Spec 209)

## Test scenarios

### B1 — PPR via Arno path

```python
# Enterprise container, Arno loaded
eng = IRISGraphEngine(conn, embedding_dimension=128)
# build a small graph with known reachability
result = eng._store.execute_ppr(["node_a"], 0.85, 20)
assert not result.error
assert len(result.rows) > 0  # was: empty due to parsing error

# multi-seed — same call, no silent discard
result = eng._store.execute_ppr(["node_a", "node_b"], 0.85, 20)
assert result.rows is not None  # no ValueError, no silent empty
```

### B2 — WCC/CDLP fallback (IVG_DISABLE_ARNO=1)

```bash
export IVG_DISABLE_ARNO=1
```

```python
result = eng._store.execute_wcc()
assert len(result.rows) > 0   # was: empty — METHOD DOES NOT EXIST swallowed

result = eng._store.execute_cdlp(10)
assert len(result.rows) > 0   # same
```

### B3 — PageRank fallback (IVG_DISABLE_ARNO=1)

```python
result = eng._store.execute_pagerank(0.85, 20)
assert len(result.rows) > 0   # was: undefined (damping passed as seedJson)
for node_id, score in result.rows:
    assert isinstance(score, float)
```

## Running the integration tests

```bash
# All three bug fixes
IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 \
    pytest tests/integration/test_arno_dispatch_bugs.py -v

# Fallback path only (no enterprise container needed)
IVG_DISABLE_ARNO=1 pytest tests/integration/test_arno_dispatch_bugs.py -v -k "fallback"
```
