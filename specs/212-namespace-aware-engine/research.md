# Research: Namespace-Aware IVG Engine (Spec 212)

## Decision 1: IRISConfig — create new class or extend engine.**init**

**Decision**: Add `namespace: str = "USER"` directly to `IRISGraphEngine.__init__`
and store as `self._namespace`. Do NOT create a new `IRISConfig` wrapper class.

**Rationale**: `IRISConfig` does not exist. `IRISGraphEngine.__init__` already
takes a bare `connection` object; adding a `namespace` keyword arg is the minimal
change that satisfies FR-002/FR-003 with zero new abstractions. The `from_connect`
and `from_embedded` classmethods already thread `namespace` to
`iris.connect()` —
storing it on `self` is a one-line addition. All existing call sites pass nothing
and get the `"USER"` default, so there is no breaking change.

**Alternatives considered**:

- New `IRISConfig` dataclass at `iris_vector_graph/config.py`: adds a layer,
  requires updating all call sites. Rejected — Principle V (Simplicity) and
  Constitution Principle II (Compatibility-First).
- Read namespace from live connection via `SELECT $NAMESPACE`: adds a round trip
  per engine construction. Rejected — FR-003 requires no live IRIS call for
  `engine.namespace`.

**Spec impact**: FR-002 "IRISConfig MUST accept namespace parameter" means
`IRISGraphEngine.__init__(namespace=...)` in implementation.

---

## Decision 2: Namespace probe method

**Decision**: Two-step probe on first use:

1. Compare `self._namespace` vs `getattr(self.conn, "namespace", None)` — catches
   config/connection mismatch (no round trip, per clarification Q2).
2. `cursor.execute("SELECT $Data(^KG(\"deg\"))")` — one round trip, directly tests
   global accessibility in the current namespace.

**Rationale**: `self.conn.namespace` is the namespace the DBAPI connection was
opened against (set at connect time, no query needed). `SELECT $Data(^KG("deg"))`
tests the actual storage question ("can I reach the graph?") without requiring any
`Graph.KG.*` class to be compiled — works even before classes are deployed.
`$Data` returns 0 if global absent (fresh/wrong namespace), >0 if present.
CPF-mapped globals appear as data, so mapped namespaces pass correctly.

**Alternatives considered**:

- `SELECT $NAMESPACE`: returns live namespace after any `ZN` switch but doesn't
  test global accessibility. Insufficient alone.
- `$SYSTEM.OBJ.Exists("Graph.KG.Traversal")`: tests class compilation, not global
  accessibility. FR-001 is about `^KG` being reachable, not about classes.
- `Graph.KG.Traversal.KGExists()` new classmethod: adds ObjectScript dependency.
  Rejected — pure SQL cursor call is simpler and has no class-compile dependency.

---

## Decision 3: First-use hook placement

**Decision**: Add `_namespace_checked: bool = False` flag in `IRISGraphEngine.__init__`
(same lazy-init pattern as `_arno_available`). Check fires in `iris_sql_store.py`
inside a new `_check_namespace()` method called at the top of `_detect_arno()` and
at the top of `execute_query()` or equivalent first-SQL method (guard:
runs once per engine lifetime; reset on reconnect).

**Rationale**: The existing lazy-init pattern (`_arno_available is not None`) is
the established IVG idiom. Attaching namespace check to `_detect_arno` ensures it
runs before Arno probing. Adding the same guard to a first-SQL path covers
non-Arno code paths.

---

## Decision 4: FR-005 consistency check — bridge approach

**Decision**: FR-005 guard lives in `IRISGraphRAGBridge.__init__` (ConsumerA repo,
deferred from this spec). It checks `self._pipeline.iris_engine.namespace` vs
`self._iris_namespace`. Since both engine and vector store are built from the same
`IRIS_NAMESPACE` env var inside `HybridGraphRAGPipeline`, they are always
consistent within the bridge. The guard therefore catches the case where
`IRISGraphRAGBridge` is constructed with an `iris_namespace` that doesn't match
the engine's configured namespace.

**`IRISVectorStore` has no `.namespace` attribute** (research finding). The
cross-check cannot compare two `.namespace` properties. Instead: after pipeline
construction, assert `engine.namespace == bridge._iris_namespace`. A follow-on
IVR enhancement should add `IRISVectorStore.namespace` for a direct comparison.

**This spec scope**: `engine.namespace` property (Phase 1). Bridge guard deferred
to ConsumerA PR.

---

## Decision 5: _detect_arno class-existence check (FR-004)

**Decision**: Before calling `ArnoAccel.IsAvailable()`, check:

```python
iris_obj.classMethodValue("%SYSTEM.OBJ", "Exists", "Graph.KG.ArnoAccel")
```

Returns 1 if compiled in current namespace, 0 if absent. If 0: log distinct
"Arno class not found in namespace [ns]" message and return False immediately.

**Rationale**: `classMethodValue` on `%SYSTEM.OBJ.Exists` is already the IVG
pattern for class-existence checks (used in `NKGAccelLoader.Capabilities()`).
Works correctly with routine namespace mapping — if the class is mapped, Exists
returns 1.

---

## Decision 6: Warning/exception types and env vars

**Decision**:

- `NamespaceMismatchWarning(UserWarning)` — new class in
  `iris_vector_graph/exceptions.py` (create if doesn't exist, else append).
- `NamespaceConsistencyError(ValueError)` — same file.
- Default: `logging.warning(...)` on mismatch, execution continues.
- `IVG_STRICT_NAMESPACE=1` → additionally call `warnings.warn(..., NamespaceMismatchWarning)`.
- `IVG_IGNORE_NAMESPACE_CHECK=1` → skip probe entirely; takes precedence
  over `IVG_STRICT_NAMESPACE=1`.

| Env var                       | Effect                                           |
| ----------------------------- | ------------------------------------------------ |
| (neither)                     | `logging.warning` on mismatch, continues         |
| `IVG_STRICT_NAMESPACE=1`      | `logging.warning` + `warnings.warn(...Warning)`  |
| `IVG_IGNORE_NAMESPACE_CHECK=1`| Skip probe entirely                              |

---

## Verified facts

- `IRISGraphEngine.__init__` at `engine.py:114` — no `namespace` on `self`.
- `IRISGraphEngine.from_connect` at `engine.py:175` — takes
  `namespace: str = "USER"`.
- `getattr(self.conn, "namespace", None)` in use at `engine.py:931`.
- `_detect_arno` lazy pattern at `iris_sql_store.py:67` — `is None` gate.
- `IRISVectorStore` — no `.namespace` attr; namespace via `IRIS_NAMESPACE` env.
- `IRISGraphRAGBridge.__init__` at `graphrag_bridge.py:117` — stores
  `_iris_namespace`, sets env var at line 139, constructs pipeline at 143.
- No `IRISConfig` class anywhere in `iris_vector_graph/`.
- No `exceptions.py` confirmed absent — verify before creating.
