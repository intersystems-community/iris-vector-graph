# Research: Seed-Local K-Hop Fast Path

**Spec**: 164-seed-local-khop-fast-path
**Phase**: 0 (Outline & Research)
**Date**: 2026-05-29

This research file resolves the three NEEDS CLARIFICATION items raised in `plan.md`'s Technical Context.

---

## R1 — Container-name reconciliation strategy

### Decision

**Use `IVG_TEST_CONTAINER` env var indirection. Default `ivg-iris` (matches `scripts/test-container.sh` and shipped specs 162/163).** File a separate housekeeping spec to reconcile the `docker-compose.yml` `container_name: iris_vector_graph` vs `scripts/test-container.sh:CONTAINER="${IVG_TEST_CONTAINER:-ivg-iris}"` — that reconciliation is out of scope for this spec.

### Rationale

Three authoritative sources disagree:

| Source | Container name |
|---|---|
| `docker-compose.yml:container_name:` | `iris_vector_graph` |
| `scripts/test-container.sh:CONTAINER=` | `ivg-iris` (default) |
| `AGENTS.md` "IRIS Test Container" section | `ivg-iris` |
| `<ConsumerC-repo>/tools/lab_manager/config/iris-container-registry.yaml` (per AGENTS.md) | `iris-vector-graph` → `container: ivg-iris` |
| Specs 162 (v1.98.0 shipped), 163 (v1.99.0 shipped) — passing CI | used `ivg-iris` |

Per Principle VI ("Authoritative sources: Container name → docker-compose.yml"), the constitution is technically right. But the **shipped reality** of the project — including the `iris-container-registry.yaml` registry, the running CI, two released versions, and the wrapper script that creates the container — uses `ivg-iris`.

Forcing `iris_vector_graph` here would:
1. Break the working `scripts/test-container.sh up` workflow
2. Require updates to AGENTS.md, the lab_manager registry, and any CI YAML referencing `ivg-iris`
3. Possibly break `iris-devtester`'s name-similarity scoring used to find the container (see `objectscript-plaza_iris_list_containers` MCP tool which scores by name match to workspace)

The right move is to file **spec 167b** (housekeeping: reconcile container naming, update either docker-compose.yml OR the constitution + registry + script + AGENTS.md to a single canonical name) and use the env-var indirection in the meantime.

### Implementation

Tests use the existing `iris_connection` fixture from `tests/conftest.py`. That fixture already calls `IRISContainer.attach(...)` with the name resolved at setup time. No code changes for this spec — just a documented tension.

### Alternatives considered

- **Force-rename to `iris_vector_graph` here**: rejected as scope-creep for a perf fast-path; would block the spec while a 5-day rename plays out.
- **Force-rename docker-compose.yml to `ivg-iris`**: rejected — the constitution explicitly cites docker-compose.yml as authoritative; changing the authoritative source to match the implementation is a constitutional amendment, not a research decision.
- **Inline both via Docker container alias `network alias`**: rejected — complicates the registry; "two names for one thing" is the bug, not the solution.

---

## R2 — ObjectScript dedup data structure for multi-predicate walk

### Decision

**Use process-private global `^||khop_seen(oIdx)` for dedup**, exactly mirroring `Graph.KG.Traversal.BFSFastJsonSorted` (already at `iris_src/src/Graph/KG/Traversal.cls:521`). Kill at method entry, never persists across calls.

### Rationale

Three options were on the table:

1. **Process-private global** (`^||khop_seen(oIdx)`)
   - Pros: O(1) `$Data(^||khop_seen(oIdx))` check; auto-cleaned by IRIS at process end; same pattern as existing BFS impls
   - Cons: subscript walks could be slightly slower than RAM-bound containers (negligible for ≤500 results)

2. **In-memory `%List` or `%Set`** via Embedded Python
   - Pros: pure-RAM; nominally faster
   - Cons: requires `Language=python` method (constitution-blocked for the Bug-S workaround pattern this spec uses); breaks the hot path at `$Order` speed
   - **Disqualified**: per AGENTS.md "Language=python ObjectScript methods must never be called via classMethodValue()" — this method WILL be called via `iris.classMethodValue()` from the Python side, so it must be pure ObjectScript

3. **Sorted-list scan on the result accumulator**
   - Pros: zero side state
   - Cons: O(n²) dedup; degrades for high-degree seeds (a single 500-result query becomes 125K compares)
   - **Disqualified**: violates NFR-164-001 (≤150µs) on dense graphs

The process-private global is the same pattern that achieves 86µs on Q2b (`Bench.BFS.OneHopGlobal` doesn't dedup because it's single-predicate, but the multi-predicate variant in `BFSFastJsonSorted` does, and clocks ≤200µs on the same fixture). Choosing it preserves the proven hot path.

### Alternatives considered

- **Hashtable in `^||` via `$Increment` counter**: same speed, more code; no advantage.
- **Dedup at the JSON-build step**: pushes the cost to a string scan after iteration; same-or-worse asymptotic but harder to bound.

---

## R3 — `^NKG` staleness detection

### Decision

**Check membership of `^NKG("$NI", seedId)` only.** Do NOT check `^NKG("$meta","version")` against an expected token in this fast path — that's an orthogonal concern handled by `engine._nkg_dirty` flag at `engine.py:3389` and the existing `engine.rebuild_nkg()` API. Spec 164's job is "if the seed isn't in the index, fall back to `^KG`" — narrowly scoped.

### Rationale

Two failure modes for `^NKG`:

| Failure mode | Detection signal | Recovery |
|---|---|---|
| `^NKG` was never built (fresh container) | `^NKG("$NI", seedId) = ""` (no entry) | Walk `^KG("out", 0, seedId, *, *)` instead — emit warning |
| `^NKG` was built but is stale (edges added after last `BuildNKG`) | `engine._nkg_dirty == True` (flag set by `bulk_ingest_edges`) | Already handled by `_execute_var_length_cypher` at engine.py:1481-1486 — emits `RuntimeWarning` separately |

For this spec, only the first failure mode matters. The seed-lookup is essentially free (`$Get(^NKG("$NI", seedId))` is one B-tree probe ≤ 5µs), and the answer is binary: present or not.

The second failure mode (`^NKG` exists but is partial after recent edge inserts) is **already covered** by the existing `_nkg_dirty` infrastructure. Adding a second version-token check here would be redundant and would risk confusion about which warning fires when.

### Implementation

```objectscript
Set sIdx = $Get(^NKG("$NI", seedId))
If sIdx = "" {
    // ^NKG missing — fall back to ^KG walk; emit warning once per process
    Quit ..KHopFromKGGlobalFallback(seedId, hops, predicate, maxResults)
}
// fast path: walk ^NKG(-1, sIdx, *, *)
```

### Alternatives considered

- **Version-token check in the fast path**: rejected — duplicates `_nkg_dirty` semantics; over-engineered.
- **Always do a full walk regardless of `^NKG`**: rejected — defeats the entire purpose of the spec (the index IS the speedup).
- **Refuse to run if `_nkg_dirty`**: rejected — strict but breaks ergonomics; existing patterns warn-and-proceed.

---

## Summary

All three NEEDS CLARIFICATION items resolved. No remaining open research questions. Phase 1 (Design & Contracts) is unblocked.
