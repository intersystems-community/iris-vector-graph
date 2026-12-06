# Spec 217 — Ledger create_relationship: Clear Missing-Node Error + Auto-Stub Option

**Feature Branch**: `217-ledger-relationship-missing-node`
**Created**: 2026-09-10
**Status**: Draft
**Priority**: P1 — causes silent commit failures with unhelpful error messages
**Type**: Bug fix + enhancement

---

## Problem Statement

`cs.create_relationship(s, p, o)` fails at commit time with a generic ledger
rejection if either `s` or `o` does not exist in the graph. The ObjectScript error
is already precise — `LedgerApply.OpCreateRel` returns `"node_not_found: 'X'"` —
but this string surfaces to the caller as an opaque `LedgerError` with no indication
of which node is missing or how to fix it.

**Current flow**:
1. Caller calls `cs.create_relationship("A", "CALLS", "B")`.
2. `cs.validate()` runs client-side checks (`changeset.py:269–283`) — checks only
   op_ref validity, not node existence.
3. `engine.ledger.commit(cs)` sends to IRIS.
4. `LedgerApply.OpCreateRel` checks `..NodeExists(tSchema, tO)` and returns
   `"node_not_found: 'B'"`.
5. Python catches this as a generic `CommitError` — the raw string from ObjectScript
   is buried in the error message but not structured.

**Two separate problems**:
- The Python error surface doesn't extract and expose the missing node name.
- There's no way to declare "auto-create stub nodes" for endpoints that may not
  exist yet without a separate `upsert_node` call.

**Workaround callers use today**: `cs.upsert_node(o, labels=[], properties={})` before
`cs.create_relationship(...)`. This works but requires callers to know in advance
which nodes might not exist.

---

## User Scenarios & Testing

### US-1 — Clear error for missing target node

```python
cs = Changeset(actor="test", actor_type="test")
cs.create_relationship("existing-node", "CALLS", "missing-node")
result = engine.ledger.commit(cs)
# Should raise: LedgerError("create_relationship failed: target node 'missing-node'
#   does not exist. Add upsert_node('missing-node') to the changeset first.")
```

**Acceptance criteria**:
1. When the commit fails with `node_not_found: 'X'`, a `NodeNotFoundError` (subclass
   of `LedgerError`) is raised with the missing node ID in `.missing_node`.
2. Error message names the missing node and suggests `upsert_node`.
3. `NodeNotFoundError` is exported from `iris_vector_graph.ledger`.

### US-2 — Auto-stub missing endpoint nodes

```python
cs = Changeset(actor="ingest", actor_type="ingest",
               auto_stub_missing_nodes=True)
cs.create_relationship("A", "CALLS", "B")  # "B" may not exist
result = engine.ledger.commit(cs)
# "B" is created with empty labels/properties if it didn't exist
```

**Acceptance criteria**:
1. `Changeset(auto_stub_missing_nodes=True)` causes `create_relationship` and
   `upsert_rel` to implicitly prepend a `upsert_node` for both `s` and `o` when
   they are not already referenced by another op in the same changeset.
2. The implicit `upsert_node` uses empty labels and empty properties.
3. The implicit stubs appear in the commit records (visible in `history`/`diff`).
4. Default is `False` (no behavior change for existing callers).

---

## Functional Requirements

| ID      | Requirement |
| ------- | ----------- |
| FR-001  | A new exception `NodeNotFoundError(LedgerError)` is added to `iris_vector_graph/ledger/errors.py` with a `.missing_node: str` attribute. |
| FR-002  | `GraphLedger.commit()` detects the `node_not_found: 'X'` response pattern and raises `NodeNotFoundError(missing_node="X")` with a helpful message. |
| FR-003  | `NodeNotFoundError` is exported from `iris_vector_graph.ledger.__init__`. |
| FR-004  | `Changeset.__init__` accepts `auto_stub_missing_nodes: bool = False`. |
| FR-005  | When `auto_stub_missing_nodes=True`, `Changeset.create_relationship(s, p, o)` prepends `upsert_node(s)` and `upsert_node(o)` if neither is already present as any op targeting those IDs in `self.ops`. |
| FR-006  | The deduplication check in FR-005 covers `create_node`, `upsert_node`, `delete_node` — don't add a stub if the node is already in the changeset under any of these ops. |
| FR-007  | Unit test: commit with `auto_stub_missing_nodes=False` and a missing node raises `NodeNotFoundError`. |
| FR-008  | Unit test: commit with `auto_stub_missing_nodes=True` and a missing node succeeds; the stubbed node appears in the post-commit graph. |
| FR-009  | `docs/USER_GUIDE.md` §10 documents `NodeNotFoundError` and `auto_stub_missing_nodes`. |

---

## Implementation Notes

**FR-002 — pattern detection** in `client.py` `commit()`:

The ObjectScript response string `"node_not_found: 'X'"` is returned via the ledger
rejection path. The Python `commit()` already parses the outcome JSON. Add:

```python
if outcome == "failed_op" and reason and reason.startswith("node_not_found: '"):
    missing = reason[len("node_not_found: '"):-1]
    raise NodeNotFoundError(
        f"create_relationship failed: node '{missing}' does not exist. "
        f"Add upsert_node('{missing}') to the changeset, or set "
        f"auto_stub_missing_nodes=True on the Changeset.",
        missing_node=missing,
    )
```

**FR-005 — stub insertion** in `changeset.py` `create_relationship()`:

```python
if self.auto_stub_missing_nodes:
    existing_ids = {op["id"] for op in self.ops if "id" in op}
    for nid in (source, target):
        if nid not in existing_ids:
            self.upsert_node(nid)
```

Order matters: stubs must appear before the `create_rel` op. Since `create_relationship`
appends the op, inserting stubs first is correct.

---

## Success Criteria

- `NodeNotFoundError` raised with correct `.missing_node` in unit test (no container).
- `auto_stub_missing_nodes=True` integration test passes: relationship created; target
  node visible in `engine.get_nodes([target_id], [])` post-commit.
- No behavior change for existing callers (`auto_stub_missing_nodes` defaults `False`).
