# Tasks: Arno Rust Always-On (Spec 210)

**Branch**: `210-arno-rust-always-on`

---

## Phase 1: Setup

- [ ] T001 Confirm `ivg-iris-enterprise` running: `scripts/enterprise-container.sh status`
- [ ] T002 Confirm `arno_loaded_connection` fixture available in `tests/conftest.py` or `test_arno_deploy.py`
- [ ] T003 Confirm current `rust_callout` is `false` via probe script (documents the failing state)

**Checkpoint**: Container up, current `rust_callout: false` confirmed.

---

## Phase 2: Unit Tests (write-first, must FAIL before any fix)

- [ ] T004 [P] Create `tests/unit/test_arno_reload_guard.py` with `_make_store()` helper that builds an `IRISGraphStore` with mocked `_iris_obj()`
- [ ] T005 [P] Write `TestReloadGuard.test_detect_arno_reloads_when_unavailable`: mock `IsAvailable()` returns false then true after `Load()` → `_detect_arno()` returns True, Load was called
- [ ] T006 [P] Write `TestReloadGuard.test_arno_call_reloads_when_unavailable`: mock `IsAvailable()` false, `Load()` returns 1 → `_arno_call()` calls Load before dispatch
- [ ] T007 [P] Write `TestReloadGuard.test_arno_call_raises_if_reload_fails`: mock `IsAvailable()` false, `Load()` returns 0 → `ArnoError` raised
- [ ] T008 [P] Write `TestReloadGuard.test_disable_env_skips_reload`: `IVG_DISABLE_ARNO=1` → `_detect_arno()` returns False, no Load attempt
- [ ] T009 Run `pytest tests/unit/test_arno_reload_guard.py -v` — **confirm all FAIL** on current code

**Checkpoint**: Unit tests written and confirmed failing.

---

## Phase 3: Integration Tests (write-first, must FAIL before any fix)

- [ ] T010 Create `tests/integration/test_arno_rust_always_on.py` with module docstring, imports, and local `arno_loaded_connection_210` fixture (mirrors spec 208/209 pattern)
- [ ] T011 [P] [US1] Write `TestRustCallout.test_rust_callout_true_after_load`: assert `eng._store._arno_capabilities["rust_callout"] is True` after `arno_loaded_connection_210` setup
- [ ] T012 [P] [US1] Write `TestRustCallout.test_rust_algorithms_nonempty`: assert `rust_algorithms` contains `pagerank`, `wcc`, `cdlp`, `bfs`
- [ ] T013 [P] [US1] Write `TestRustCallout.test_capabilities_fresh_connection`: open second native conn without `Load()` → call `NKGAccel.Capabilities()` → `rust_callout: true` (because `^ArnoAccel` persists)
- [ ] T014 [P] [US1] Write `TestRustPath.test_pagerank_uses_rust_path`: `execute_pagerank(0.85, 20)` with Arno loaded → non-empty rows AND `rust_callout: true`
- [ ] T015 [P] [US1] Write `TestRustPath.test_wcc_uses_rust_path`: `execute_wcc()` with Arno loaded → non-empty rows
- [ ] T016 [P] [US1] Write `TestRustPath.test_cdlp_uses_rust_path`: `execute_cdlp(10)` with Arno loaded → non-empty rows
- [ ] T017 Run `pytest tests/integration/test_arno_rust_always_on.py -v` — **confirm all FAIL** on current code

**Checkpoint**: Integration tests written and confirmed failing.

---

## Phase 4: ObjectScript Fix (US1, US2, US3)

> **Apply after tests confirmed failing.**

- [ ] T018 Read `iris_src/src/Graph/KG/ArnoAccel.cls` to confirm exact 8 `^||ArnoAccel` locations
- [ ] T019 In `ArnoAccel.cls`: replace all 8 `^||ArnoAccel` with `^ArnoAccel` (Load lines 14/17/19, IsAvailable lines 29/31/32, CallFn lines 41/43)
- [ ] T020 In `ArnoAccel.cls` `Load()`: add `Set ^ArnoAccel("lib_path") = libPath` after dllid write (line ~14)
- [ ] T021 Add `ArnoAccel.GetLibPath()` classmethod: `Return $Get(^ArnoAccel("lib_path"), "")`
- [ ] T022 Push and compile: `iris_doc(mode="put", compile=true)` for `ArnoAccel.cls` to `ivg-iris-enterprise`
- [ ] T023 Smoke test: run `pytest tests/integration/test_arno_rust_always_on.py::TestRustCallout::test_rust_callout_true_after_load -v` — confirm PASS

**Checkpoint**: `rust_callout: true` confirmed in container.

---

## Phase 5: Python Fix (US2 — auto-reload guard)

- [ ] T024 In `iris_sql_store.py`: add `_reload_arno_if_needed(self, iris_obj) -> bool` method that: (1) checks `IsAvailable()`, (2) if false reads `^ArnoAccel("lib_path")` via `GetLibPath()`, falls back to `IVG_ARNO_LIB` env then `/usr/irissys/mgr/libarno_callout.so`, (3) calls `Load(path)`, returns bool
- [ ] T025 In `_detect_arno()`: after the two `Load()` attempts (lines 59-64), add `self._reload_arno_if_needed(iris_obj)` call before `Capabilities()`
- [ ] T026 In `_arno_call()`: add guard at top — call `self._reload_arno_if_needed(self._iris_obj())` before `classMethodValue` dispatch; if returns False raise `ArnoError("arno not loaded and reload failed")`
- [ ] T027 Run `pytest tests/unit/test_arno_reload_guard.py -v` — confirm all PASS

**Checkpoint**: Python reload guard works. Unit tests all green.

---

## Phase 6: E2E Gate

- [ ] T028 Run spec 210 integration suite: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_arno_rust_always_on.py -v --tb=short` — all 6 pass
- [ ] T029 Run spec 209 regression: `pytest tests/integration/test_arno_dispatch_bugs.py -v --tb=short` — 7 pass
- [ ] T030 Run spec 208 regression: `pytest tests/integration/test_arno_deploy.py tests/integration/test_arno_deploy_flow.py tests/integration/test_arno_adjacency_helpers.py -v --tb=short` — 26 pass, 2 skip
- [ ] T031 Run unit suite: `pytest tests/unit/test_arno_reload_guard.py tests/unit/test_dispatch_routing.py -v` — all pass
- [ ] T032 Coverage check on `iris_sql_store.py` dispatch + reload paths — confirm ≥90% on the `_detect_arno` / `_reload_arno_if_needed` / `_arno_call` methods

**⚠️ GATE**: Do NOT proceed to Phase 7 until T028–T032 all pass.

---

## Phase 7: Polish

- [ ] T033 Bump `pyproject.toml` version `2.13.0` → `2.14.0`
- [ ] T034 Add `v2.14.0` entry to `CHANGELOG.md`
- [ ] T035 Run `ruff check iris_vector_graph/stores/iris_sql_store.py` — no new errors from spec 210 changes
- [ ] T036 Run `markdownlint-cli2 --fix` + `prettier --write` on all spec 210 `.md` files
- [ ] T037 Commit: `fix(arno): v2.14.0 — ^ArnoAccel persists dllid cross-process, Python auto-reload guard`
- [ ] T038 Merge to main

---

## Dependencies

- T005–T008 depend on T004 (helper exists)
- T009 depends on T005–T008 (all written)
- T011–T016 depend on T010 (file + fixture exist)
- T017 depends on T011–T016 (all written)
- T018–T022 depend on T009 + T017 (tests confirmed failing)
- T023 depends on T022 (compiled)
- T024–T026 depend on T021 (GetLibPath exists in ObjectScript)
- T027 depends on T024–T026
- T028–T032 depend on T023 + T027 (both fix layers applied)
- T033–T038 depend on T028–T032 gate passing
