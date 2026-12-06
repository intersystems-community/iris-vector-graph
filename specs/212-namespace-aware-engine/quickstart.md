# Quickstart: Namespace-Aware IVG Engine (Spec 212)

## What changes

`IRISGraphEngine` gains a `namespace` parameter and a lazy probe that warns when
the connected IRIS namespace doesn't have `^KG` globals accessible.

## Default behaviour (no change for USER deployments)

```python
# Existing code — unchanged
eng = IRISGraphEngine(conn)
# eng.namespace == "USER"  ← new property, defaults match existing behaviour
```

## Non-USER namespace deployment

```python
eng = IRISGraphEngine(conn, namespace="HSCUSTOM")
# On first use: probes $Data(^KG("deg")) in HSCUSTOM
# If absent: logs WARNING and (if IVG_STRICT_NAMESPACE=1) raises NamespaceMismatchWarning
```

## Env var control

```bash
# Suppress probe entirely (HealthShare / platform-managed namespaces)
export IVG_IGNORE_NAMESPACE_CHECK=1

# Upgrade warning to exception (CI/CD strict mode)
export IVG_STRICT_NAMESPACE=1
```

## Arno class-existence probe

```python
# Before this spec: $ZF callout silently fails with <CLASS DOES NOT EXIST>
# After this spec: _detect_arno logs "Arno class not found in namespace HSCUSTOM"
# and returns False immediately — no silent exception swallowing
```

## Test scenarios

### US1 — Namespace mismatch warning

```python
# Connect to IVGTEST namespace (no ^KG globals)
conn = iris.connect(hostname="localhost", port=31972, namespace="IVGTEST", ...)
eng = IRISGraphEngine(conn, namespace="IVGTEST")
with pytest.warns(NamespaceMismatchWarning):
    eng.nodes()  # triggers probe on first use
```

### US2 — Arno class not found

```python
# _detect_arno in IVGTEST where Graph.KG.ArnoAccel is not compiled
with caplog.at_level(logging.WARNING):
    eng._store._detect_arno()
assert "class not found in namespace IVGTEST" in caplog.text
```

### US3 — namespace property

```python
eng = IRISGraphEngine(conn, namespace="USER")
assert eng.namespace == "USER"
# No IRIS call made
```

## CPF global mapping (non-USER deployments)

To suppress the warning for a legitimate non-USER namespace, map `^KG` in the
CPF file:

```ini
[Map.HSCUSTOM]
Global=^KG,Directory=/db/IRISLOCALDATA/
```

After mapping, `$Data(^KG("deg"))` returns non-zero → probe passes → no warning.

## Multi-namespace integration test setup

The integration tests (Phase 4) require a `IVGTEST` namespace in
`ivg-iris-enterprise` with no `^KG` globals and no `Graph.KG.*` classes compiled:

```bash
docker exec ivg-iris-enterprise bash -c \
  'echo -e "Do ##class(Config.Namespaces).Create(\"IVGTEST\",\"IRISLOCALDATA\",\"IRISLIB\")\nHalt" \
  | iris session IRIS -U %SYS'
```
