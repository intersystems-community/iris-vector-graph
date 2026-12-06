# Tasks: Namespace-Aware IVG Engine

**Input**: Design documents from `specs/212-namespace-aware-engine/`
**Branch**: `212-namespace-aware-engine`
**Version target**: 2.15.0

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (US1–US5)

---

## Phase 1: Setup

**Purpose**: Branch ready, no code conflicts.

- [ ] T001 Verify `ivg-iris-enterprise` running: `docker ps | grep ivg-iris-enterprise`
- [ ] T002 Verify on branch `212-namespace-aware-engine`: `git branch --show-current`

**Checkpoint**: Container up, on correct branch.

---

## Phase 2: Foundational — Exceptions module

**Purpose**: `NamespaceMismatchWarning` and `NamespaceConsistencyError` must exist before any
story can import them. Blocks US1–US4.

- [ ] T003 Confirm `iris_vector_graph/exceptions.py` exists or is absent: `ls iris_vector_graph/exceptions.py`
- [ ] T004 Create (or extend) `iris_vector_graph/exceptions.py` with `NamespaceMismatchWarning(UserWarning)` and `NamespaceConsistencyError(ValueError)` — each includes `actual_ns`, `expected_ns`, and `hint` in message. Use this exact fix hint text: `"Set namespace='{expected}' or map ^KG globals for '{actual}' in the CPF file. See README 'Non-USER namespace deployment'."`
- [ ] T005 Export both symbols from `iris_vector_graph/__init__.py`
- [ ] T006 [P] Write unit test `tests/unit/test_exceptions.py` — assert both types are importable, message includes namespace names and hint, `NamespaceMismatchWarning` is a `UserWarning` subclass, `NamespaceConsistencyError` is a `ValueError` subclass
- [ ] T007 Run phase gate: `pytest tests/unit/test_exceptions.py -v` — must pass

**Checkpoint**: Both exception types importable; unit tests green.

---

## Phase 3: User Story 3 — `engine.namespace` property (Priority: P2) 🎯 MVP

**Goal**: `IRISGraphEngine` stores and exposes the configured namespace. No IRIS call
needed. All existing `USER`-namespace call sites unchanged.

**Independent Test**: `eng = IRISGraphEngine(conn); assert eng.namespace == "USER"` — no IRIS
connection needed.

### Tests for US3

> **Write these tests FIRST — they must FAIL before T013**

- [ ] T008 [US3] Write `tests/unit/test_namespace_aware.py::TestNamespaceProperty`:
  - `test_default_namespace_is_user` — `IRISGraphEngine(mock_conn).namespace == "USER"`
  - `test_explicit_namespace_stored` — `IRISGraphEngine(mock_conn, namespace="HSANALYTICS").namespace == "HSANALYTICS"`
  - `test_no_iris_call_on_construction` — mock conn never `.execute()`d during `__init__`
  - Run and confirm FAIL (attribute does not exist yet)

### Implementation for US3

- [ ] T009 [US3] Read `iris_vector_graph/engine.py` lines 100–200 (contains `__init__` and classmethods)
- [ ] T010 [US3] Edit `iris_vector_graph/engine.py::IRISGraphEngine.__init__` — add `namespace: str = "USER"` param; store `self._namespace = namespace`
- [ ] T011 [US3] Edit `from_connect` and `from_embedded` classmethods to accept and thread `namespace` kwarg through to `__init__`
- [ ] T012 [US3] Add `@property namespace(self) -> str: return self._namespace` to `IRISGraphEngine`
- [ ] T013 [US3] Run phase gate: `pytest tests/unit/test_namespace_aware.py::TestNamespaceProperty -v` — must pass

**Checkpoint**: `engine.namespace` works; no regressions. Run `pytest tests/unit/ -x -q`.

---

## Phase 4: User Story 1 — Namespace probe (Priority: P1)

**Goal**: On first use, probe `$Data(^KG("deg"))` via SQL cursor and compare
`self._namespace` vs `getattr(conn, "namespace", None)`. Emit `logging.warning` on
mismatch or absent globals. Raise `NamespaceMismatchWarning` if `IVG_STRICT_NAMESPACE=1`.
Skip entirely if `IVG_IGNORE_NAMESPACE_CHECK=1`.

**Independent Test**: Mock conn returns `0` from `$Data` cursor → warning logged. Set
`IVG_STRICT_NAMESPACE=1` → `NamespaceMismatchWarning` raised.

### Tests for US1

> **Write these tests FIRST — they must FAIL before T021**

- [ ] T014 [US1] Add `tests/unit/test_namespace_aware.py::TestNamespaceProbe`:
  - `test_probe_warns_when_kgdata_returns_zero` — mock cursor returns `0`; assert `logging.WARNING` emitted; message MUST contain actual ns, expected ns, and fix hint substring `"map ^KG globals"` (FR-006)
  - `test_probe_strict_mode_raises_warning` — mock cursor returns `0`; `IVG_STRICT_NAMESPACE=1`; assert `pytest.warns(NamespaceMismatchWarning)`; assert warning message contains both namespace names
  - `test_probe_passes_when_kgdata_nonzero` — mock cursor returns `1`; assert no warning
  - `test_probe_warns_conn_namespace_mismatch` — `self._namespace="USER"` but `conn.namespace="HSANALYTICS"`; assert warning logged with both namespaces in message (FR-003 divergence case)
  - `test_probe_runs_once` — trigger probe twice; assert cursor executed only once (`_namespace_checked` cache)
- [ ] T015 [US1] Add `tests/unit/test_namespace_aware.py::TestNamespaceProbeSkip`:
  - `test_ignore_env_skips_probe` — set `IVG_IGNORE_NAMESPACE_CHECK=1`; assert cursor never called
  - `test_ignore_takes_precedence_over_strict` — set both env vars; assert no raise, no probe
  - Run and confirm FAIL

### Implementation for US1

- [ ] T016 [US1] Read `iris_vector_graph/stores/iris_sql_store.py` (full file)
- [ ] T017 [US1] Add `_namespace_checked: bool = False` flag in the store's `__init__` — use the class name confirmed in T016 (do not assume `IRISGraphSQLStore`); also confirm `reconnect()`/`connect()` resets this flag if such a method exists
- [ ] T018 [US1] Implement `_check_namespace(self) -> None` method in `iris_sql_store.py`:
  - Short-circuit if `IVG_IGNORE_NAMESPACE_CHECK=1` or `_namespace_checked`
  - Compare `self._engine._namespace` vs `getattr(self._engine.conn, "namespace", None)` — warn on divergence
  - Execute `SELECT $Data(^KG("deg"))` via cursor; if result `== 0`: call `logging.warning(msg)` where `msg` contains actual ns, expected ns, and fix hint `"map ^KG globals"` substring (FR-006); if `IVG_STRICT_NAMESPACE=1` also `warnings.warn(msg, NamespaceMismatchWarning)`
  - Set `_namespace_checked = True`
- [ ] T019 [US1] Call `self._check_namespace()` at top of `_detect_arno()` in `iris_sql_store.py`
- [ ] T020 [US1] Call `self._check_namespace()` at top of the first SQL-executing method (e.g. `execute_query` or equivalent) so non-Arno paths also trigger the probe
- [ ] T021 [US1] Run phase gate: `pytest tests/unit/test_namespace_aware.py::TestNamespaceProbe tests/unit/test_namespace_aware.py::TestNamespaceProbeSkip -v` — must pass

**Checkpoint**: Probe working in unit tests; no regressions. Run `pytest tests/unit/ -x -q`.

---

## Phase 5: User Story 2 — Arno class-existence check (Priority: P1)

**Goal**: `_detect_arno` calls `%SYSTEM.OBJ.Exists("Graph.KG.ArnoAccel")` before any
`$ZF` callout. Returns `False` with a distinct "class not found in namespace [ns]" log
message if absent. Preserves `IVG_DISABLE_ARNO` short-circuit.

**Independent Test**: Mock `%SYSTEM.OBJ.Exists` returning `0` → `_detect_arno` returns
`False`, log contains "class not found in namespace".

### Tests for US2

> **Write these tests FIRST — they must FAIL before T029**

- [ ] T022 [US2] Add `tests/unit/test_namespace_aware.py::TestDetectArnoClassProbe`:
  - `test_arno_class_absent_returns_false` — mock `iris_obj.classMethodValue("%SYSTEM.OBJ", "Exists", "Graph.KG.ArnoAccel")` returning `0`; assert `_detect_arno()` returns `False`
  - `test_arno_class_absent_logs_not_found` — same mock; assert log contains `"class not found in namespace"`
  - `test_arno_class_absent_no_zf_call` — same mock; assert `classMethodValue` for `IsAvailable` never called
  - `test_arno_class_present_proceeds_to_isavailable` — mock Exists returning `1`; assert `IsAvailable` is called
  - `test_disable_arno_env_skips_class_probe` — `IVG_DISABLE_ARNO=1`; assert `%SYSTEM.OBJ.Exists` never called
  - Run and confirm FAIL

### Implementation for US2

- [ ] T023 [US2] Read current `_detect_arno()` body in `iris_vector_graph/stores/iris_sql_store.py`
- [ ] T024 [US2] Add `Graph.KG.ArnoAccel` class-existence check at top of `_detect_arno()` body (after `IVG_DISABLE_ARNO` short-circuit, before `IsAvailable()` call). **Prerequisite T023 must be complete**: use the actual native-API object variable name found in T023 (may be `iris_obj`, `self._iris`, or similar — do not assume). Pattern:

  ```python
  exists = <native_obj>.classMethodValue("%SYSTEM.OBJ", "Exists", "Graph.KG.ArnoAccel")
  if not exists:
      logger.warning("Arno class not found in namespace %s — Arno unavailable", self._engine._namespace)
      self._arno_available = False
      return False
  ```

- [ ] T025 [US2] Run phase gate: `pytest tests/unit/test_namespace_aware.py::TestDetectArnoClassProbe -v` — must pass

**Checkpoint**: Arno class probe works in unit tests; no regressions. Run `pytest tests/unit/ -x -q`.

---

## Phase 6: Integration Tests — multi-namespace (Priority: P1/P2)

**Purpose**: Verify all three probes against a live IRIS instance. Requires creating
`IVGTEST` namespace in `ivg-iris-enterprise` (no `^KG` globals, no `Graph.KG.*` classes).

**Setup task (idempotent)**:

- [ ] T026 Create `IVGTEST` namespace in `ivg-iris-enterprise` container. **First** verify actual database names with: `docker exec ivg-iris-enterprise iris session IRIS -U %SYS -e "Do ##class(Config.Databases).Print()"` — confirm the data and lib database names before substituting into the Create call. Then:

  ```bash
  docker exec ivg-iris-enterprise bash -c \
    'echo -e "Do ##class(Config.Namespaces).Create(\"IVGTEST\",\"<DATA-DB>\",\"<LIB-DB>\")\nHalt" \
    | iris session IRIS -U %SYS'
  ```

  Replace `<DATA-DB>` and `<LIB-DB>` with names confirmed above (commonly `IRISLOCALDATA` / `IRISLIB` but must be verified — Principle VI).
  Verify namespace created: `docker exec ivg-iris-enterprise iris session IRIS -U IVGTEST -e "Write $NAMESPACE,!" | grep IVGTEST`

### Tests for US1/US2 (integration)

- [ ] T027 [P] [US1] Write `tests/integration/test_namespace_integration.py::TestNamespaceProbeIntegration`:
  - `test_probe_warns_wrong_namespace` — connect to `IVGTEST`; engine `namespace="IVGTEST"`; trigger `_check_namespace()`; verify `logging.WARNING` with namespace in message
  - `test_probe_clean_user_namespace` — connect to `USER`; verify no warning emitted
  - Fixture uses `ivg-iris-enterprise` only; auto-skip with `pytest.mark.skipif` when container not running
  - Use `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972` env vars (never hardcode)

- [ ] T028 [P] [US2] Write `tests/integration/test_namespace_integration.py::TestDetectArnoIntegration`:
  - `test_arno_class_not_found_in_ivgtest` — connect to `IVGTEST`; call `_detect_arno()`; assert log contains `"class not found in namespace IVGTEST"`
  - `test_arno_class_found_in_user` — connect to `USER`; call `_detect_arno()`; assert no class-not-found message (may still be unavailable for other reasons)

### Tests for US3 (integration)

- [ ] T029 [US3] Write `tests/integration/test_namespace_integration.py::TestNamespacePropertyIntegration`:
  - `test_namespace_property_user` — connect to enterprise container; `eng.namespace == "USER"` after construction; no IRIS call made post-connect

- [ ] T030 Run integration phase gate:

  ```bash
  IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_namespace_integration.py -v
  ```

**Checkpoint**: All integration tests pass against live IRIS.

---

## Phase 7: User Story 4 — Namespace consistency guard (Priority: P2)

**Goal**: Deferred to ConsumerA repo (per plan.md). Requires `engine.namespace` (Phase 3)
to be shipped first.

**Action**: No implementation tasks in this repo. Note in tasks for ConsumerA engineer:

- Once 212 merges, add `NamespaceConsistencyError` check in `graphrag_bridge.py:__init__`
  comparing `self.iris_engine.namespace` vs `self._iris_namespace`.

- [ ] T031 [US4] Add comment block to `iris_vector_graph/exceptions.py` documenting that `NamespaceConsistencyError` is intended for use by `IRISGraphRAGBridge` in ConsumerA repo

---

## Phase 8: User Story 5 — README documentation (Priority: P3)

**Goal**: Add "Non-USER namespace deployment" section to README covering CPF global
mapping, `namespace=` param, and env var controls.

### Tests for US5

- [ ] T032 [US5] Verify README contains required content after T033: grep for "Non-USER", "CPF", "IVG_STRICT_NAMESPACE", "IVG_IGNORE_NAMESPACE_CHECK"

### Implementation for US5

- [ ] T033 [P] [US5] Read `README.md` (find "## " section headings to pick insertion point)
- [ ] T034 [US5] Add "Non-USER namespace deployment" section to `README.md` after existing "Configuration" or "Usage" section:
  - What globals need mapping (`^KG`)
  - CPF mapping example (from quickstart.md)
  - `IRISGraphEngine(conn, namespace="HSCUSTOM")` param usage
  - `IVG_STRICT_NAMESPACE=1` and `IVG_IGNORE_NAMESPACE_CHECK=1` env var table
- [ ] T035 [US5] Run markdown lint: `markdownlint-cli2 --fix README.md && prettier --write README.md`
- [ ] T036 [US5] Run T032 grep verification

**Checkpoint**: README section present and lint-clean.

---

## Phase 9: Polish & Release

**Purpose**: Version bump, changelog, full regression.

- [ ] T037 Bump version `2.14.0` → `2.15.0` in `pyproject.toml`
- [ ] T038 Add v2.15.0 entry to `CHANGELOG.md` — namespace probe, `engine.namespace` property, Arno class-existence check, `NamespaceMismatchWarning`, `NamespaceConsistencyError`, `IVG_STRICT_NAMESPACE`, `IVG_IGNORE_NAMESPACE_CHECK`
- [ ] T039 Run markdown lint: `markdownlint-cli2 --fix CHANGELOG.md && prettier --write CHANGELOG.md`
- [ ] T040 Full regression (unit + integration):

  ```bash
  pytest tests/unit/ -x -q
  IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/ -x -q
  ```

- [ ] T041 [P] Run ruff + black + isort: `ruff check . && black . && isort .`
- [ ] T042 Commit all changes on branch `212-namespace-aware-engine`

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1** (Setup): No dependencies
- **Phase 2** (Foundational — exceptions): Blocks Phases 3–5 and 7
- **Phase 3** (US3 — namespace property): Blocks Phase 6 (integration fixtures need `engine.namespace`)
- **Phase 4** (US1 — probe): Depends on Phase 2; blocks Phase 6 integration tests for US1
- **Phase 5** (US2 — Arno class probe): Depends on Phase 2; blocks Phase 6 integration tests for US2
- **Phase 6** (Integration tests): Depends on Phases 3, 4, 5
- **Phase 7** (US4 — bridge guard): Depends on Phase 3 (deferred to ConsumerA)
- **Phase 8** (US5 — README): Independent; can run in parallel with Phases 4–6
- **Phase 9** (Polish): Depends on all phases

### Critical path

```text
Phase 1 → Phase 2 → Phase 3 → Phase 4 → Phase 6 → Phase 9
                           ↘ Phase 5 ↗
                  Phase 8 (parallel)
```

### Parallel opportunities

- T006 (exception unit tests) and T003 (container verify) can run in parallel
- T014 (US1 unit tests) and T022 (US2 unit tests) can be written in parallel after Phase 2
- T027 (US1 integration) and T028 (US2 integration) and T029 (US3 integration) all `[P]`
- T033 (README read) and T041 (lint) are independent

---

## Parallel Example: Phase 6 Integration Tests

```bash
# All three integration test classes can be written in parallel:
Task T027: test_namespace_integration.py::TestNamespaceProbeIntegration
Task T028: test_namespace_integration.py::TestDetectArnoIntegration
Task T029: test_namespace_integration.py::TestNamespacePropertyIntegration
```

---

## Implementation Strategy

### MVP First (US3 + US1 + US2)

1. Phase 1: Setup — container + branch
2. Phase 2: Foundational — exception types
3. Phase 3: US3 — `engine.namespace` property (zero behaviour change, easy win)
4. Phase 4: US1 — namespace probe
5. Phase 5: US2 — Arno class probe
6. **STOP and VALIDATE**: full unit suite green
7. Phase 6: Integration tests against live IRIS
8. **Demo**: connect to `IVGTEST` namespace → warning emitted

### Incremental Delivery

1. Phases 1–3 → `engine.namespace` exists → ConsumerA can add bridge check immediately
2. Phase 4 → namespace mismatch surfaced loudly → no more silent empty graphs
3. Phase 5 → Arno diagnostics improved → distinct log messages
4. Phase 6 → live IRIS verified
5. Phases 7–9 → docs + polish + release

---

## Notes

- Enterprise container ONLY (`ivg-iris-enterprise`, port 31972). Never `ivg-iris` — MaxServerConn=1 causes license failures.
- `IVG_IGNORE_NAMESPACE_CHECK=1` takes precedence over `IVG_STRICT_NAMESPACE=1` — implement and test this.
- `_namespace_checked` is a one-shot cache; reset on reconnect (out of scope for this spec).
- FR-005 bridge guard lives in ConsumerA repo — T031 is just a cross-repo pointer, not full implementation.
- `IRISConfig` does not exist — `namespace` param goes directly on `IRISGraphEngine.__init__`.
