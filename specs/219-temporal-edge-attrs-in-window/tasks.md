# Tasks — Spec 219: Temporal Edge Attrs in QueryWindow (Option B — doc-only)

## Phase 1: Docstrings + USER_GUIDE

- [ ] T001 Write unit test `test_get_edges_in_window_docstring_documents_attrs_limitation` — read docstring of `get_edges_in_window`; assert "attrs" or "get_edge_attrs" appears in it — must FAIL before T002
- [ ] T002 [P] Add to `get_edges_in_window()` docstring: "Edge attributes written via `attrs=` are not included in the returned dicts. Call `get_edge_attrs(ts, source, predicate, target)` per edge to retrieve attrs."
- [ ] T003 [P] Improve `get_edge_attrs()` docstring: state it is the companion API for retrieving attrs written by `create_edge_temporal(attrs=...)`
- [ ] T004 Update `docs/USER_GUIDE.md` §Temporal Graph with a note: "get_edges_in_window returns (s,p,o,ts,w) only. Attrs are retrieved separately via get_edge_attrs()"
- [ ] T005 Run: `pytest tests/unit/test_219_attrs_doc.py -v` — T001 passes ✅
