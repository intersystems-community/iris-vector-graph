# Contract: `Graph.KG.NKGAccel.KHopNeighborsSeedLocal` ObjectScript ClassMethod

**Spec**: 164-seed-local-khop-fast-path
**Component**: ObjectScript
**File**: `iris_src/src/Graph/KG/NKGAccel.cls` (extension; new method, existing class)

## Signature

```objectscript
ClassMethod KHopNeighborsSeedLocal(
    seedId As %String,
    hops As %Integer = 1,
    predicate As %String = "",
    maxResults As %Integer = 10000
) As %String
```

## Returns

A JSON-encoded string of the form `[{"node_id": "...", "hops": N}, ...]`.

- Empty array `"[]"` for: no seed in either index, `hops=0`, or `seedId=""`.
- Ordered: hops-ascending, then `^NKG` subscript order within each hop (per spec FR-164-001 / clarification Q1).
- Length capped: at most `maxResults` rows when `maxResults > 0`; unlimited when `maxResults = 0` (clarification Q5).

## Inputs

- `seedId` — the user-facing string node id. Method looks up `^NKG("$NI", seedId)` first; falls back to `^KG("out", 0, seedId, *)` walk if missing (FR-164-008).
- `hops` — integer in `{0, 1, 2}` for the seed-local fast path. Caller-side routing in `engine.khop()` only dispatches here when `hops <= IVG_KHOP_SEEDLOCAL_MAX_HOPS` (default 2).
  - `hops = 0` → returns `"[]"` immediately.
  - `hops = 1` → walks one frontier from seed.
  - `hops = 2` → walks one frontier, dedups to `^||khop_seen`, expands frontier.
- `predicate` — predicate filter. Empty string `""` means "all predicates" (per FR-164-003 / Q4 — dedup-per-node across predicates). Specific predicate must exist in `^NKG("$LI", predicate)` or method returns `"[]"`.
- `maxResults` — cap on emitted rows. `0` means unlimited (per FR-164-004 / Q5).

## Errors

This method does NOT raise. All error-like conditions return `"[]"`:

- Empty `seedId` → `"[]"`
- `^NKG("$NI", seedId)` empty AND `^KG("out", 0, seedId)` empty → `"[]"`
- `predicate` provided but `^NKG("$LI", predicate)` missing → `"[]"`

## Side effects

- `Kill ^||khop_seen, ^||khop_seen_id, ^||khop_result` at method entry.
- All three globals fully cleared before return.
- No persistent globals modified.
- No `RuntimeWarning` (Python-side concern; the warning when `^NKG` is missing is emitted by the Python caller after observing the result via a separate `^NKG("$NI", seedId)` probe — kept simple to avoid Python↔ObjectScript callbacks).

## Fallback path (`^KG` walk when `^NKG("$NI", seedId)` is empty)

When the fast path detects the `^NKG` index is missing for the seed, it delegates to an internal helper that walks `^KG("out", 0, seedId, *, *)` using string subscripts directly. Per round-2 Q3, the fallback path:

- Emits **identical JSON schema** to the fast path: `[{"node_id": "...", "hops": N}, ...]` ordered hops-ascending.
- Uses **identical dedup semantics** via `^||khop_seen_id(nodeId)` (string-keyed) — the structural equivalent of `^||khop_seen(oIdx)` (integer-keyed) used by the fast path.
- The Python caller distinguishes paths via `result["path"]` ("seedlocal" vs "kg_fallback") — set-equality holds across both paths.

## Soft-deprecation of related ObjectScript methods (round-2 Q2)

The existing `Graph.KG.Traversal.KHopNeighborIds` and `Graph.KG.Traversal.KHop2NeighborIds` ClassMethods are **kept and soft-deprecated** as part of this spec — not deleted. The Phase 2 task list will add a docstring to each that says:

```objectscript
/// DEPRECATED (spec 164, 2026-05-29): Prefer
/// Graph.KG.NKGAccel.KHopNeighborsSeedLocal which walks ^NKG directly
/// via $Order without the whole-graph serialization tax. This method is
/// retained for backward compatibility with direct-classMethodValue
/// callers outside the engine layer (custom dashboards, debug scripts);
/// the engine itself no longer dispatches here.
```

Removal is deferred to a future spec that audits external callers.

## Performance contract

| `hops` | Fixture | Median (target) | Hard gate (NFR) |
|---|---|---|---|
| 1 | ivg-arno-bench (50K nodes / 145K edges) | ≤ 100µs (matches Q2b) | ≤ 150µs |
| 2 | ivg-arno-bench | ≤ 200µs | ≤ 300µs |

## Reference: hot loop

```objectscript
Set sIdx = $Get(^NKG("$NI", seedId))
If sIdx = "" Quit ..KHopFromKGGlobalFallback(seedId, hops, predicate, maxResults)

Kill ^||khop_seen, ^||khop_result
Set ^||khop_seen(sIdx) = 0
Set count = 0, frontStart = 1, frontEnd = 0

If predicate '= "" {
    Set pIdx = $Get(^NKG("$LI", predicate))
    If pIdx = "" Quit "[]"
    Set negP = -(pIdx + 1)
    Set oIdx = $Order(^NKG(-1, sIdx, negP, ""))
    While oIdx '= "" && ((maxResults = 0) || (count < maxResults)) {
        If '$Data(^||khop_seen(oIdx)) {
            Set ^||khop_seen(oIdx) = 1
            Set count = count + 1
            Set frontEnd = frontEnd + 1
            Set ^||khop_result(count) = "{""node_id"":"_$$JSONStr($Get(^NKG("$ND", oIdx)))_",""hops"":1}"
        }
        Set oIdx = $Order(^NKG(-1, sIdx, negP, oIdx))
    }
} Else {
    // walk all predicates, dedup-per-node via ^||khop_seen
    ; ... see implementation sketch in spec.md ...
}

If hops >= 2 && (count < maxResults) {
    For i = frontStart:1:frontEnd {
        Set frontierIdx = $$ExtractIdxFromResult(^||khop_result(i))
        // walk ^NKG(-1, frontierIdx, *, *), dedup, emit hops=2
    }
}

Set json = ..BuildJsonFromTemp(count)
Kill ^||khop_seen, ^||khop_result
Quit json
```

## Test fixtures

The 5 e2e tests will exercise:
- Single seed, single predicate, 1-hop (matches Q2b reference)
- Single seed, no predicate, 1-hop (multi-predicate dedup via `^||khop_seen`)
- Single seed, single predicate, 2-hop (frontier expansion)
- Stale `^NKG` (seed not in `$NI` → `^KG` fallback)
- `hops=0` and `maxResults=0` edge cases
