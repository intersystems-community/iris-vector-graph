# Implementation Plan: Namespace-Aware IVG Engine

**Branch**: `212-namespace-aware-engine` | **Date**: 2026-09-03 | **Spec**: [spec.md](spec.md)

## Summary

Add namespace awareness to `IRISGraphEngine` so that misconfigured IRIS namespace
deployments surface loud, actionable warnings instead of silently returning empty
graphs. Key changes: store `namespace` in `IRISGraphEngine.__init__`, add a
lazy `_check_namespace()` probe (`$Data(^KG("deg"))` via cursor), add a
class-existence check to `_detect_arno`, add a `NamespaceMismatchWarning` /
`NamespaceConsistencyError` exception pair, and add a namespace consistency
guard in `IRISGraphRAGBridge.__init__`.

## Technical Context

**Language/Version**: Python 3.10+ (3.13 verified)
**Primary Dependencies**: `intersystems-irispython` (DBAPI + Native API);
`iris_vector_graph` engine layer; `iris-devtester>=1.14.0`
**Storage**: InterSystems IRIS — `^KG` globals; `Graph_KG.*` SQL tables
**Testing**: `pytest>=7.4.0`; enterprise container `ivg-iris-enterprise` (port 31972)
for ALL tests — unit and integration alike. `ivg-iris` (Community, port 21972) has
MaxServerConn=1 and MUST NOT be used (see constitution Principle IV amendment).
**Target Platform**: Python library; Linux (container), macOS (dev)
**Performance Goals**: Namespace probe adds ≤1 round trip on first use only
(lazy, cached via `_namespace_checked` flag)
**Constraints**: No behaviour change for existing `USER`-namespace deployments;
all existing tests must pass unchanged; `iris-vector-rag` MUST NOT be added as
a dependency of `iris-vector-graph` (Constitution Additional Constraints)

## Constitution Check

**Principle I (Library-First)**: ✅ All changes in library codebase
(`engine.py`, `iris_sql_store.py`, `exceptions.py`). Bridge check in ConsumerA
`graphrag_bridge.py` is a separate downstream PR, not in this spec.

**Principle II (Compatibility-First)**: ✅ `namespace` param defaults to
`"USER"` — all existing call sites unchanged. `NamespaceMismatchWarning` is a
warning, not a hard error by default.

**Principle III (Test-First)**: ✅ Unit tests written before implementation in
each phase; integration tests before each phase gate.

**Principle IV (IRIS Integration Tests)**: ✅

- Named containers: `ivg-iris` (Community, port 21972) and
  `ivg-iris-enterprise` (Enterprise, port 31972).
- Ports via `IVG_PORT` / `IVG_TEST_CONTAINER` env vars — never hardcoded.
- Multi-namespace integration tests require creating a `IVGTEST` namespace in
  `ivg-iris-enterprise` as a setup task.
- `SKIP_IRIS_TESTS` defaults to `"false"`.
- Unit tests alone are NOT sufficient for the namespace probe (live database
  required to test `$Data(^KG("deg"))` response).

**Principle V (Simplicity)**: ✅ No `IRISConfig` wrapper class created.
`namespace` added directly to `__init__`. Probe is a single SQL cursor call.

**Principle VI (Grounding Rule)**: ✅

- Container names verified: `ivg-iris`, `ivg-iris-enterprise` from
  `scripts/test-container.sh` and `scripts/enterprise-container.sh`.
- Ports: `IVG_PORT=21972` (community), `IVG_PORT=31972` (enterprise).
- `IRISGraphEngine.__init__` at `engine.py:114` verified.
- `_detect_arno` at `iris_sql_store.py:67` verified.
- `IRISGraphRAGBridge.__init__` at `graphrag_bridge.py:117` verified — in
  ConsumerA repo, not IVG. FR-005 bridge guard deferred to ConsumerA PR.

**Principle VII (Cypher Conformance)**: ✅ Not applicable — no Cypher translator
changes.

**Complexity Tracking**: No constitution violations.

## Project Structure

### Documentation (this feature)

```text
specs/212-namespace-aware-engine/
├── plan.md           ← this file
├── research.md       ← Phase 0 output (done)
├── quickstart.md     ← Phase 1 output
└── tasks.md          ← /speckit.tasks output (not yet)
```

### Source Code (affected files)

```text
iris_vector_graph/
├── engine.py                          # __init__ gains namespace param + property
├── stores/
│   └── iris_sql_store.py              # _check_namespace(), _detect_arno class probe
└── exceptions.py                      # NamespaceMismatchWarning, NamespaceConsistencyError

tests/
├── unit/
│   └── test_namespace_aware.py        # new — mock-based unit tests
└── integration/
    └── test_namespace_integration.py  # new — requires IVGTEST namespace in enterprise container

README.md                              # new "Non-USER namespace deployment" section
```

**Structure Decision**: Single project (library). Bridge guard (FR-005) deferred
to ConsumerA repo — outside IVG's scope per constitution.

## Phases

### Phase 1 — Exceptions + engine.namespace property

**Goal**: `IRISGraphEngine` stores namespace and exposes it as a property. No
probe yet — pure config plumbing.

**Files changed**:

- `iris_vector_graph/exceptions.py` — create/extend with
  `NamespaceMismatchWarning(UserWarning)` and `NamespaceConsistencyError(ValueError)`
- `iris_vector_graph/engine.py` — `__init__` gains `namespace: str = "USER"`;
  stores `self._namespace = namespace`; `from_connect` / `from_embedded`
  thread through; `namespace` property added

**Tests first**:

- Unit: `test_namespace_aware.py::TestNamespaceProperty` — `engine.namespace`
  returns correct value; no IRIS call during construction

**Phase gate**: `pytest tests/unit/test_namespace_aware.py::TestNamespaceProperty`

---

### Phase 2 — Namespace probe (_check_namespace)

**Goal**: On first use, probe `$Data(^KG("deg"))` and compare `conn.namespace`
vs `self._namespace`. Emit `logging.warning` on mismatch/absent globals; raise
`NamespaceMismatchWarning` if `IVG_STRICT_NAMESPACE=1`.

**Files changed**:

- `iris_vector_graph/stores/iris_sql_store.py` — add `_namespace_checked: bool`
  flag; add `_check_namespace()` method; call from top of `_detect_arno()` and
  from first `execute_*` method

**Tests first**:

- Unit: `test_namespace_aware.py::TestNamespaceProbe` — mock conn.namespace
  mismatch, mock cursor returning 0 from `$Data`; verify warning logged and
  `NamespaceMismatchWarning` raised when `IVG_STRICT_NAMESPACE=1`
- Unit: `test_namespace_aware.py::TestNamespaceProbeSkip` — verify
  `IVG_IGNORE_NAMESPACE_CHECK=1` skips probe entirely

**Phase gate**: `pytest tests/unit/test_namespace_aware.py::TestNamespaceProbe
tests/unit/test_namespace_aware.py::TestNamespaceProbeSkip`

---

### Phase 3 — _detect_arno class-existence check

**Goal**: `_detect_arno` calls `%SYSTEM.OBJ.Exists("Graph.KG.ArnoAccel")` before
`IsAvailable()`. Logs distinct "class not found in namespace [ns]" message if 0.

**Files changed**:

- `iris_vector_graph/stores/iris_sql_store.py` — prefix to existing
  `_detect_arno` body

**Tests first**:

- Unit: `test_namespace_aware.py::TestDetectArnoClassProbe` — mock
  `%SYSTEM.OBJ.Exists` returning 0; verify "class not found" log message and
  False return; mock returning 1 proceeds to `IsAvailable()` as before

**Phase gate**: `pytest tests/unit/test_namespace_aware.py::TestDetectArnoClassProbe`

---

### Phase 4 — Integration tests (multi-namespace)

**Goal**: Verify all three probes work correctly against a live IRIS instance
with a second namespace (`IVGTEST`) that has no `^KG` globals and no
`Graph.KG.*` classes compiled.

**Setup task**: Create `IVGTEST` namespace in `ivg-iris-enterprise` container
using `iris session IRIS -U %SYS` and `Do ##class(Config.Namespaces).Create(...)`.
Namespace setup is idempotent — safe to repeat.

**Files changed**:

- `tests/integration/test_namespace_integration.py` — new; uses
  `ivg-iris-enterprise` only (auto-skip when not running)

**Tests**:

- `TestNamespaceProbeIntegration::test_probe_warns_wrong_namespace` — engine
  connected to `IVGTEST`, no `^KG`, verifies warning logged
- `TestNamespaceProbeIntegration::test_probe_clean_user_namespace` — engine in
  `USER`, no warning
- `TestDetectArnoIntegration::test_arno_class_not_found_in_ivgtest` — `_detect_arno`
  in `IVGTEST` logs "class not found" message
- `TestDetectArnoIntegration::test_arno_class_found_in_user` — `_detect_arno` in
  `USER` proceeds normally

**Phase gate**: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest
tests/integration/test_namespace_integration.py -v`

---

### Phase 5 — README + polish

**Goal**: Add "Non-USER namespace deployment" section to README. Run full
regression. Bump version to 2.15.0.

**Files changed**:

- `README.md` — new section with CPF mapping example and `namespace=` param usage
- `pyproject.toml` — version 2.14.0 → 2.15.0
- `CHANGELOG.md` — v2.15.0 entry

**Phase gate**: Full regression — `pytest tests/unit/ tests/integration/ -x`

---

## Deferred (out of scope for this spec)

- **FR-005 bridge guard** (`IRISGraphRAGBridge` namespace consistency check) —
  deferred to ConsumerA repo. The bridge is outside `iris-vector-graph`.
  Once `engine.namespace` exists (Phase 1), ConsumerA can add a one-line check.
- **`IRISVectorStore.namespace`** — no `.namespace` attribute on vector store;
  adding one requires iris-vector-rag changes. Track as spec 211 follow-on.
- **CPF mapping automation** — creating CPF entries programmatically. Out of scope.
- **Namespace switching mid-session** (`ZN` in ObjectScript) — `_namespace_checked`
  is a one-shot cache; reconnect clears it. Full mid-session detection deferred.
