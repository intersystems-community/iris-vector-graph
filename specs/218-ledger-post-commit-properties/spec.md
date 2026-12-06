# Spec 218 — Ledger post_commit_properties: Atomically Attach revision_id to a Node

**Feature Branch**: `218-ledger-post-commit-properties`
**Created**: 2026-09-10
**Status**: Draft
**Priority**: P2 — usability improvement; workaround exists (second commit)
**Type**: Enhancement

---

## Problem Statement

`engine.ledger.commit(cs)` returns `CommitResult.revision.revision_id` only after
the commit completes. `revision_id` is a GUID assigned by `Graph.KG.Ledger.NewId()`
via `$System.Util.CreateGUID()` — it is non-deterministic and not computable
pre-commit.

This means a caller who wants to store the revision ID as a property on a node
(e.g., to build a "committed revision" audit trail on the node itself) must make a
mandatory second commit:

```python
# Commit 1 — creates the node
cs1 = Changeset(actor="ingest", actor_type="ingest")
cs1.create_node("audit-node-001")
result = cs1.commit()
rev_id = result.revision.revision_id

# Commit 2 — stamps the revision ID back onto the node
cs2 = Changeset(actor="ingest", actor_type="ingest")
cs2.set_property("audit-node-001", "committed_revision", rev_id)
engine.ledger.commit(cs2)
```

The second commit creates a second revision with its own revision_id, creating an
infinite regress problem for any audit trail that tracks the "latest revision" property.

**Root cause**: `revision_id` is assigned inside the IRIS transaction in `WriteRevision`;
there is no pre-commit hook that could run `set_property` before the transaction closes.

---

## User Scenarios & Testing

### US-1 — Attach revision_id to a node in the same commit

```python
cs = Changeset(actor="ingest", actor_type="ingest")
cs.create_node("audit-node-001", properties={"name": "Test"})
cs.post_commit_properties = {
    "audit-node-001": {"committed_revision": "$REVISION_ID"}
}
result = engine.ledger.commit(cs)
# After commit: audit-node-001.committed_revision == result.revision.revision_id
```

**Acceptance criteria**:
1. `Changeset.post_commit_properties: dict[str, dict[str, str]]` is a new optional
   field mapping node_id → {prop_key: prop_value}.
2. The sentinel value `"$REVISION_ID"` in any property value is replaced with the
   actual `revision_id` before writing.
3. The post-commit property writes happen inside the same IRIS transaction as the main
   commit, or immediately after with a second atomic write inside the same lock window.
4. `post_commit_properties` is applied after the main changeset operations — the node
   must exist before properties can be set.
5. `CommitResult.post_commit_applied: bool` indicates whether post-commit properties
   were applied.

### US-2 — Use revision_id as a relationship qualifier (stretch)

```python
cs.post_commit_rel_quals = {
    ("A", "CALLS", "B"): {"revision": "$REVISION_ID"}
}
```

This is a stretch. Implement only if the atomic write pattern is clean. May be deferred.

---

## Functional Requirements

| ID      | Requirement |
| ------- | ----------- |
| FR-001  | `Changeset` has a new field `post_commit_properties: dict[str, dict[str, str]] = field(default_factory=dict)`. |
| FR-002  | Keys are node IDs; values are dicts of property key → value. The sentinel string `"$REVISION_ID"` is substituted with the assigned `revision_id` before writing. |
| FR-003  | `GraphLedger.commit()` applies `post_commit_properties` after the main commit succeeds, using standard `set_property`-equivalent SQL writes scoped to the same ledger transaction or an immediate follow-up single-op changeset. |
| FR-004  | The preferred implementation: execute the post-commit writes inside a second mini-transaction in the same Python `commit()` call, before returning `CommitResult`. This avoids a caller-visible second commit but does NOT produce a second revision. |
| FR-005  | If `post_commit_properties` writes fail (e.g., node_id not found), `CommitResult.post_commit_error: Optional[str]` is set; the main commit is NOT rolled back. |
| FR-006  | `Changeset.to_wire()` includes `post_commit_properties` so it can be logged/debugged. |
| FR-007  | Unit test: `Changeset` with `post_commit_properties={"n": {"k": "$REVISION_ID"}}` — after commit, `engine.get_nodes(["n"], ["k"])` returns the correct revision_id value. |
| FR-008  | `docs/USER_GUIDE.md` §10 documents `post_commit_properties` with the audit trail example. |

---

## Implementation Notes

**Approach A (preferred) — immediate non-ledgered SQL write**:

After the main commit transaction closes and `revision_id` is known, issue direct SQL
`UPDATE rdf_props SET val = ? WHERE s = ? AND "key" = ?` (or INSERT/UPSERT) for each
`post_commit_properties` entry. This does NOT create a new ledger revision — the
properties are written outside the ledger transaction. Acceptable for an audit trail
where the property value IS the revision_id (self-referential, not a ledger event).

**Approach B — second mini-changeset**:

Build and commit a minimal `Changeset` containing only `set_property` ops for the
post-commit entries. This creates a second revision. The `$REVISION_ID` sentinel is
replaced with the first revision's ID. This makes the post-commit visible in history
but means the audit-trail node's `committed_revision` property points at the first
revision, while the node's property-set event appears in the second revision.

**Recommendation**: Approach A for now (simpler, no second revision). Approach B
can be offered via `post_commit_as_revision: bool = False` if callers need audit
trail completeness.

**$REVISION_ID sentinel**: implemented as a module constant:

```python
REVISION_ID_SENTINEL = "$REVISION_ID"
```

Substitution loop in `commit()` after `revision_id` is known:

```python
for nid, props in changeset.post_commit_properties.items():
    for k, v in props.items():
        actual_v = revision_id if v == REVISION_ID_SENTINEL else v
        # write actual_v to rdf_props for (nid, k)
```

---

## Success Criteria

- `post_commit_properties={"n": {"k": "$REVISION_ID"}}` results in `n.k == revision_id`
  after commit, verified in a live integration test.
- Main commit is unaffected if `post_commit_properties` is empty (default).
- If the target node doesn't exist, `CommitResult.post_commit_error` is set; no exception.
- Docs updated with the audit trail example.
