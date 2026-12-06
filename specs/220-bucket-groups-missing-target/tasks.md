# Tasks — Spec 220: get_bucket_groups Missing Target (Option B — doc-only)

## Phase 1: Docstrings + USER_GUIDE

- [ ] T001 Write unit test `test_get_bucket_groups_docstring_documents_no_target` — read docstring of `get_bucket_groups`; assert "target" and "get_bucket_group_targets" appear — must FAIL before T002
- [ ] T002 [P] Add to `get_bucket_groups()` docstring: "Aggregates are per (source, predicate) only — no target dimension. When per-target statistics are needed, use get_bucket_group_targets() + get_edges_in_window() and aggregate in Python."
- [ ] T003 [P] Add `get_bucket_group_targets()` docstring: state it is the companion method for per-target breakdowns when bucket groups are insufficient
- [ ] T004 Update `docs/USER_GUIDE.md` §Temporal Graph: document get_bucket_groups limitation and the workaround pattern
- [ ] T005 Run: `pytest tests/unit/test_220_bucket_groups_doc.py -v` — T001 passes ✅
