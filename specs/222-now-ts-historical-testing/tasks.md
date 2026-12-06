# Tasks — Spec 222: now_ts Documentation + find_burst_nodes Fix

## Phase 1: Unit tests + Python fix

**Phase gate**: `pytest tests/unit/test_222_now_ts.py -v` — all pass.

- [ ] T001 [US1] Write unit test `test_get_edge_velocity_passes_now_ts` — mock `classMethodValue`; assert `get_edge_velocity("src", now_ts=12345)` passes 12345 as the nowTs argument — must FAIL before T003 (velocity already has now_ts, so this may PASS — verify)
- [ ] T002 [US1] Write unit test `test_find_burst_nodes_passes_now_ts` — mock `classMethodValue`; assert `find_burst_nodes(now_ts=12345)` passes 12345 as the nowTs arg — must FAIL before T003
- [ ] T003 [P] [US1] Add `now_ts: int = 0` parameter to `find_burst_nodes()` in `iris_vector_graph/_engine/temporal.py`; pass it to `FindBursts` classMethodValue call
- [ ] T004 [P] [US1] Add docstring to `get_edge_velocity()` documenting `now_ts` parameter: default=wall clock, override for historical testing
- [ ] T005 [P] [US1] Add docstring to `find_burst_nodes()` documenting `now_ts` parameter
- [ ] T006 [US1] Run: `pytest tests/unit/test_222_now_ts.py -v` — T001-T002 pass ✅

## Phase 2: Docs

- [ ] T007 Update `docs/USER_GUIDE.md` §Temporal Graph: add "Testing with Historical Data" subsection documenting now_ts for get_edge_velocity and find_burst_nodes
