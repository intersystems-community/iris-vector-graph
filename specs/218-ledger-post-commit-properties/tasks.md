# Tasks — Spec 218: post_commit_properties

## Phase 1: Changeset field + sentinel (US1 — unit)

**Phase gate**: `pytest tests/unit/test_218_post_commit_properties.py -v -k "sentinel or field"` — Phase 1 tests pass.

- [ ] T001 [US1] Write unit test `test_post_commit_properties_field_exists` — `Changeset(post_commit_properties={"n": {"k": "$REVISION_ID"}})` — field accessible, default is {} — must FAIL before T003
- [ ] T002 [US1] Write unit test `test_to_wire_includes_post_commit_properties` — `Changeset(post_commit_properties={"n":{"k":"v"}}).to_wire()` contains "post_commit_properties" — must FAIL before T003
- [ ] T003 [P] [US1] Add `post_commit_properties: Dict[str, Dict[str, str]] = field(default_factory=dict)` to `Changeset` in `changeset.py`; add `REVISION_ID_SENTINEL = "$REVISION_ID"` constant; update `to_wire()` to include the field
- [ ] T004 [US1] Run: `pytest tests/unit/test_218_post_commit_properties.py -v -k "sentinel or field"` — T001-T002 pass ✅ Phase 1 gate

## Phase 2: commit() applies post_commit_properties (US1 — E2E gate)

**Phase gate**: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_218_post_commit_properties_e2e.py -v` — all pass before Phase 3.

- [ ] T005 [P] [US1] Write unit test `test_sentinel_substituted_with_revision_id` — mock commit returning revision_id="abc123"; post_commit_properties={"n":{"k":"$REVISION_ID"}} → SQL write uses "abc123" not "$REVISION_ID" — must FAIL before T007
- [ ] T006 [US1] Write unit test `test_post_commit_error_set_on_failure` — mock SQL write failure for post_commit; `CommitResult.post_commit_error` is set, no exception raised — must FAIL before T007
- [ ] T007 [P] [US1] In `GraphLedger.commit()` in `client.py`: after successful commit and `revision_id` known, iterate `changeset.post_commit_properties`; substitute `REVISION_ID_SENTINEL`; write via direct SQL `INSERT/UPDATE` to `rdf_props`; set `CommitResult.post_commit_error` on failure
- [ ] T008 [P] [US1] Add `post_commit_applied: bool = False` and `post_commit_error: Optional[str] = None` to `CommitResult` dataclass
- [ ] T009 [P] [US1] Write E2E test `test_post_commit_revision_id_written_to_node_property` in `tests/integration/test_218_post_commit_properties_e2e.py`: enable ledger; create node "audit-001"; commit changeset with `post_commit_properties={"audit-001": {"committed_rev": "$REVISION_ID"}}`; assert `engine.get_nodes(["audit-001"], ["committed_rev"])` returns row where committed_rev == result.revision.revision_id — must FAIL before T007
- [ ] T010 [P] [US1] Write E2E test `test_post_commit_missing_node_sets_error_not_exception`: post_commit_properties targets a node that doesn't exist; no exception; `CommitResult.post_commit_error` is not None — must FAIL before T007
- [ ] T011 [US1] Run unit gate: `pytest tests/unit/test_218_post_commit_properties.py -v` — T005-T006 pass ✅ unit gate
- [ ] T012 [US1] Run E2E gate: `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest tests/integration/test_218_post_commit_properties_e2e.py -v` — T009-T010 pass ✅ Phase 2 E2E gate

## Phase 3: Docs

- [ ] T013 Update `docs/USER_GUIDE.md` §10 to document `post_commit_properties`, `REVISION_ID_SENTINEL`, and the audit trail use case; note that post-commit writes are not ledgered (no new revision)
