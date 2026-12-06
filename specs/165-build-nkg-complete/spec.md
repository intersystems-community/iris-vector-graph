# Feature Specification: BuildNKGComplete — Batch 5 IRIS Round-Trips into 1

**Status**: Draft
**Spec ID**: 165-build-nkg-complete
**Owner**: Tom Dyar
**Predecessor**: spec 164 (seed-local k-hop fast path — established the path-prefix single-round-trip pattern)
**Target release**: v1.99.2 (patch; small surface area)

## Clarifications

### Session 2026-05-29

- Q: Should `BuildNKGComplete` be a new ClassMethod on an existing class or a new class? → A: New ClassMethod on existing `Graph.KG.Traversal` class alongside `BuildNKG`. Follows established pattern; no new class needed.
- Q: Should the method return a status object or fire-and-forget? → A: Return a discriminated status string `"OK:<edgeCount>:<nodeCount>"` mirroring the spec 164 path-prefix pattern — allows Python to detect failures without a second round-trip.
- Q: Should `Build2HopExactStats` be included? → A: Yes — it's currently called on every `rebuild_nkg()` as one of the 5 round-trips. Including it eliminates the biggest latency contributor when libarno is absent.
- Q: How to handle the `BuildNKGRust` path (arno acceleration)? → A: Try `BuildNKGRust` first (same as current), fall through to `BuildNKG` on failure. Both paths wrapped inside `BuildNKGComplete`. Python no longer needs to know which path was taken.
- Q: What happens to the existing `rebuild_nkg()` Python method? → A: Routing layer updated to call `BuildNKGComplete` when objectscript is deployed, keeping the old 5-call path as a fallback. Backward-compatible — no API changes.
- Q: `_arno_available` cache update on `"OS:"` path? → A: On `"OS:"` result, set `self._arno_available = False` (arno was not available). On `"RUST:"` result, set `self._arno_available = True`. This replaces the `_detect_arno()` probe entirely — BuildNKGComplete is now the canonical arno-detection mechanism for the NKG-rebuild flow.

## TL;DR

`engine.rebuild_nkg()` currently makes **5 sequential IRIS round-trips**:
1. `BuildNKGRust` (try arno acceleration)
2. `BuildNKG` (ObjectScript fallback)
3. `Build2HopStats`
4. `Build2HopExactStats`
5. `InvalidateAdjCache`

This spec adds `Graph.KG.Traversal.BuildNKGComplete()` that executes all 5 steps server-side in **1 round-trip**, returning a discriminated status string. Expected: **5× speedup** on every `engine.rebuild_nkg()` call. Zero new infrastructure — pure ObjectScript batching using the path-prefix pattern proven in spec 164.

## The Problem (measured)

From spec 164 perf sweep (`rebuild_kg()` = 591µs warm baseline):

```
rebuild_nkg (5 calls):
  call 1: BuildNKGRust  → try $ZF(-5, libarno, "kg_nkg_build")   ~120µs if libarno; raise if not
  call 2: BuildNKG      → $Order loop over ^KG, InternNode, etc.  ~200ms on large graphs
  call 3: Build2HopStats                                           ~50µs
  call 4: Build2HopExactStats → calls ##class(NKGAccel).Build2HopExact() ~150ms on large graphs  
  call 5: InvalidateAdjCache                                       ~30µs
```

Each `classMethodValue` / `classMethodVoid` call from Python pays a full TCP round-trip overhead (~30-130µs on a container, more over a network). On large graphs, the per-call overhead is dominated by the algorithm time, but on small graphs or repeated calls, the 5× multiplier is significant.

Additionally: `_detect_arno()` at the start of `rebuild_nkg()` makes **its own** 2 classmethod calls (`Load()` for `ArnoAccel` and `NKGAccel`), adding 2 more round-trips **before** the 5 builds. Total: up to **7 round-trips** per `rebuild_nkg()`.

## The Insight

Spec 164's `KHopNeighborsSeedLocal` proved the pattern: **move the decision + dispatch into ObjectScript, return a discriminated prefix in the result string.** The Python caller inspects the prefix without any extra round-trip.

Applying the same pattern to NKG rebuild:

```objectscript
ClassMethod BuildNKGComplete(libPath As %String = "/usr/irissys/mgr/libarno_callout.so") As %String
{
    // Step 1: Try arno Rust path (same as Python's _detect_arno + BuildNKGRust)
    Set rustOk = 0
    Try {
        Set dllid = $ZF(-4, 1, libPath)
        If dllid > 0 {
            Set fnid = $ZF(-4, 3, dllid, "kg_nkg_build")
            If fnid > 0 {
                Do $ZF(-5, dllid, fnid)
                Set rustOk = 1
            }
        }
    } Catch {}
    
    // Step 2: ObjectScript fallback if Rust not available
    If 'rustOk Do ..BuildNKG()
    
    // Step 3: Stats + cache invalidation (always)
    Do ..Build2HopStats()
    Do ..Build2HopExactStats()
    Try { Do ##class(Graph.KG.NKGAccel).InvalidateAdjCache() } Catch {}
    
    Set ec = $Get(^NKG("$meta", "edgeCount"), 0)
    Set nc = $Get(^NKG("$meta", "nodeCount"), 0)
    If rustOk Quit "RUST:"_ec_":"_nc
    Quit "OS:"_ec_":"_nc
}
```

Python `rebuild_nkg()` calls this single method and parses the prefix to know which path was taken. 7 round-trips → **1**.

## Functional Requirements

- **FR-165-001**: New ClassMethod `Graph.KG.Traversal.BuildNKGComplete(libPath As %String = "/usr/irissys/mgr/libarno_callout.so") As %String` that executes all 5 NKG-rebuild steps server-side in one ObjectScript method body.
- **FR-165-002**: Method tries the Rust `kg_nkg_build` arno kernel first (using `$ZF(-4,1)` + `$ZF(-4,3)` + `$ZF(-5)` directly — avoids `##class(NKGAccel).Load()` which is a separate IRIS call). Falls through to `..BuildNKG()` when arno unavailable.
- **FR-165-003**: Method always runs `..Build2HopStats()` + `..Build2HopExactStats()` + `##class(NKGAccel).InvalidateAdjCache()` (wrapped in `Try/Catch`) regardless of which primary path succeeded.
- **FR-165-004**: Method returns discriminated status string: `"RUST:<edgeCount>:<nodeCount>"` (arno path) or `"OS:<edgeCount>:<nodeCount>"` (ObjectScript path) or `"ERROR:<message>"` on failure.
- **FR-165-005**: `engine.rebuild_nkg()` updated to dispatch to `BuildNKGComplete` when `objectscript_deployed` is True. Parses the returned prefix to set `self._arno_available = True` (RUST: path) or `self._arno_available = False` (OS: path), and `self._nkg_dirty = False`. Falls back to existing 5-call sequence on any exception. The `_detect_arno()` probe is NOT called before `BuildNKGComplete` (per FR-165-006 and round-3 Q6 clarification — `BuildNKGComplete` is now the canonical arno-detection for the NKG-rebuild flow).
- **FR-165-006**: `engine._detect_arno()` is **not** called before `BuildNKGComplete` — the method self-detects arno availability internally. This eliminates 2 additional round-trips.
- **FR-165-007**: `BuildNKGComplete` is idempotent — calling it twice in succession produces the same `^NKG` state (second call rebuilds from current `^KG`).
- **FR-165-008**: Return value from `rebuild_nkg()` is extended to include path info: `{"path": "rust" | "objectscript" | "fallback", "edge_count": N, "node_count": M}` instead of bare `bool`. Backward-compatible since old callers only used truthiness.

## Non-Functional Requirements

- **NFR-165-001**: `engine.rebuild_nkg()` call count: **7 IRIS round-trips → 1** (reduction from 5 method calls + 2 detect-arno calls).
- **NFR-165-002**: On a 50K-node graph, `engine.rebuild_nkg()` wall-clock time does not regress vs the current 5-call sequence (algorithm work is the same; only transport overhead reduced).
- **NFR-165-003**: `BuildNKGComplete` compiles cleanly in a fresh IRIS 2025.1+ container (no `%AI.*` superclass dependencies).

## Acceptance Scenarios

### AS-165-1: Single round-trip verified

**Given** a mocked IRIS connection that counts `classMethodValue` calls,
**When** calling `engine.rebuild_nkg()`,
**Then** exactly 1 `classMethodValue` / `classMethodVoid` call to `Graph.KG.Traversal` is made.

### AS-165-2: ^NKG correctly populated

**Given** a graph with 10 nodes and 20 edges in `^KG`,
**When** calling `engine.rebuild_nkg()` via `BuildNKGComplete`,
**Then** `^NKG("$NI", node)` exists for all 10 nodes AND `engine.rebuild_nkg()` returns `{"path": "objectscript", ...}` with `edge_count == 20`.

### AS-165-3: Rust path detected when libarno deployed

**Given** `libarno_callout.so` is deployed at `/usr/irissys/mgr/libarno_callout.so`,
**When** calling `engine.rebuild_nkg()`,
**Then** result `path == "rust"`.

### AS-165-4: Graceful fallback when BuildNKGComplete absent

**Given** `BuildNKGComplete` ClassMethod doesn't exist (old container),
**When** calling `engine.rebuild_nkg()`,
**Then** falls back to the existing 5-call sequence without error.

## Out of Scope

- Batching other IRIS multi-call sequences (centrality, community algorithms) — those are separate specs (166, 167).
- Making `Build2HopExactStats` optional (it's always needed for 2-hop count accuracy).
- Caching `BuildNKGComplete` results across connections.

## Implementation Sketch

**ObjectScript** (~40 LOC, new method on `Graph.KG.Traversal`):
See FR-165-001/002/003/004 code block above.

**Python** (~25 LOC, modify `engine.rebuild_nkg()`):
```python
def rebuild_nkg(self) -> dict:
    if self.capabilities.objectscript_deployed:
        try:
            iris_obj = self._iris_obj()
            raw = str(iris_obj.classMethodValue(
                "Graph.KG.Traversal", "BuildNKGComplete",
                os.environ.get("IVG_ARNO_LIB", "/usr/irissys/mgr/libarno_callout.so")
            ))
            if raw.startswith("RUST:"):
                _, ec, nc = raw.split(":")
                self._arno_available = True
                self._nkg_dirty = False
                return {"path": "rust", "edge_count": int(ec), "node_count": int(nc)}
            elif raw.startswith("OS:"):
                _, ec, nc = raw.split(":")
                self._nkg_dirty = False
                return {"path": "objectscript", "edge_count": int(ec), "node_count": int(nc)}
        except Exception as e:
            logger.warning("BuildNKGComplete failed, falling back: %s", e)
    
    # Existing 5-call fallback
    ...
    return {"path": "fallback", "edge_count": 0, "node_count": 0}
```

## Test Plan

- **Unit (2 tests)**: `tests/unit/test_rebuild_nkg_complete_unit.py`
  - Mock: `classMethodValue` returns `"OS:20:10"` → assert exactly 1 call + correct return dict
  - Mock: `BuildNKGComplete` raises → assert falls back to old sequence
- **E2E (3 tests)**: `tests/e2e/test_rebuild_nkg_complete_e2e.py`
  - Round-trip count: instrument `_iris_obj()` to count calls, assert == 1
  - Correctness: populate graph → `rebuild_nkg()` → verify `^NKG("$NI", node)` populated for all nodes
  - Idempotence: call twice → same `^NKG` state
- **Regression**: `pytest tests/e2e/test_khop_seedlocal_e2e.py` (spec 164) — must remain 12 PASS / 1 XFAIL

## Phases

- **Phase 1 (~2 hours)**: Write 2 unit tests (failing). Write `BuildNKGComplete` ObjectScript. Compile. Run unit tests → green.
- **Phase 2 (~1 hour)**: Write 3 e2e tests. Update `engine.rebuild_nkg()`. Run e2e tests → green.
- **Phase 3 (~30 min)**: Regression check. Version bump 1.99.1 → 1.99.2. AGENTS.md update.

**Total: ~3.5 hours.**

## Status

- **2026-05-29**: Spec drafted from perf sweep findings. round-trip reduction from 7 → 1 confirmed by explore agent analysis.
- TODO: /speckit.clarify; /speckit.plan; /speckit.tasks; implement.
