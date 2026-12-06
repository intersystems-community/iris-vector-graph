# Tasks — Spec 215: Ledger API Doc Gaps

## Phase 1: DiffEntry.rel_info (US1)

**Phase gate**: `pytest tests/unit/test_215_ledger_doc_gaps.py -v` — all Phase 1 tests pass.

- [ ] T001 [US1] Write unit test `test_rel_info_returns_dict_for_create_rel` — DiffEntry with entity_kind="rel", after='{"s":"A","p":"CALLS","o":"B","graph":""}' → rel_info == {"s":"A","p":"CALLS","o":"B","graph":""} — must FAIL before T002
- [ ] T002 [US1] Write unit test `test_rel_info_returns_none_for_delete_rel_uses_before` — entity_kind="rel", after=None, before='{"s":"A","p":"CALLS","o":"B","graph":""}' → rel_info["s"]=="A" — must FAIL before T002 impl
- [ ] T003 [US1] Write unit test `test_rel_info_returns_none_for_node_entry` — entity_kind="node" → rel_info is None — must FAIL before T004
- [ ] T004 [US1] Write unit test `test_to_wire_unchanged` — DiffEntry.to_wire() does NOT contain "rel_info" key — must FAIL if T005 adds it to to_wire
- [ ] T005 [P] [US1] Implement `rel_info` property on `DiffEntry` in `iris_vector_graph/ledger/replay.py`
- [ ] T006 [US1] Run: `pytest tests/unit/test_215_ledger_doc_gaps.py -v -k "rel_info"` — T001-T004 pass ✅ Phase 1 E2E gate

## Phase 2: Fingerprint docstring + docs (US2)

**Phase gate**: `pytest tests/unit/test_215_ledger_doc_gaps.py -v` — all tests pass.

- [ ] T007 [US2] Write unit test `test_fingerprint_same_with_different_expected_head` — cs1 and cs2 same actor+ops, different expected_head → fingerprint() equal — must FAIL before T008
- [ ] T008 [US2] Write unit test `test_fingerprint_differs_with_different_ops` — different ops → fingerprint() not equal — must FAIL before T008 impl
- [ ] T009 [P] [US2] Add docstring to `Changeset.fingerprint()` in `changeset.py`: state included fields (actor, actor_type, ops) and excluded fields (expected_head, idempotency_key, message, correlation_id)
- [ ] T010 [P] [US2] Add docstring note to `CommitResult`: "replayed=True can occur even with a different expected_head if actor+ops match"
- [ ] T011 [US2] Add "Idempotency" subsection to `docs/USER_GUIDE.md` §10 after the Commit subsection: explain fingerprint scope, $REVISION_ID_SENTINEL is excluded, give code example of replay behavior
- [ ] T012 Run: `pytest tests/unit/test_215_ledger_doc_gaps.py -v` — all 6 tests pass ✅ Phase 2 gate
