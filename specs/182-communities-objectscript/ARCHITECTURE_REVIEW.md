# IVG Architecture Review — v2.0.0 Pre-Publication

**Date**: 2026-05-31
**Reviewer**: session synthesis (2 explore agents + oracle + direct verification)
**Scope**: connection layer, execution paths, dual implementations, the tensions surfaced this session

---

## 1. The Core Architectural Shape

IVG has converged on a **store-abstraction SDK** (spec 156) but the **default engine still hardwires `Graph_KG` + `^KG`/`^NKG`** in many paths. The IVR observation is accurate. The current shape:

```
                    IRISGraphEngine (public API)
                    ~140 public methods — but only graph ops route through the store
                                │
                  store= param: OPTIONAL (None → auto-builds IRISGraphStore)
                                │
        ┌───────────────────────┴───────────────────────┐
        │                                                 │
  ~43 self._store calls                       ~66 direct classMethodValue
  (BFS, PPR, centrality,                       + ~259 direct cursor.execute
   community, temporal)                        (embeddings, schema, introspection,
        │                                        bulk load — BYPASS the store)
        ▼
  GraphStore protocol (39 methods)
        │
  IRISGraphStore  ────────────  ArnoFjallStore / ArnoGlobalsStore
  (the ONLY impl today)          (spec BLUEPRINTS only — zero code, not stubs)
        │
   ┌────┼───────────┬─────────────────────┐
   ▼    ▼           ▼                     ▼
 Pure SQL  ObjectScript  Native-API gref      arno $ZF(-5)
 Graph_KG  classMethod   LazyKG (^KG)          Rust kernels
 tables    (^KG/^NKG)    avoids %SYS.DBSRV     (when libarno deployed)
                         class lookup
```

**Verdict**: The abstraction exists and is real, but it is *one store deep AND covers only ~a quarter of the engine surface*. Measured: 43 `self._store` calls vs 66 direct `classMethodValue` + 259 direct `cursor.execute`. Only graph operations (BFS/PPR/centrality/community/temporal) route through the protocol; embeddings, schema init, introspection, and bulk load bypass it. The protocol is 39 methods (not 25 — it grew with the v1.98 centrality + v1.99 community methods). `Graph_KG` and the `^KG`/`^NKG` global names are still baked into: `schema.py` DDL, the Cypher translator, every ObjectScript class, and ~20 `createIRIS` call sites. For IVR/HRP2: integrate through `engine.execute_cypher` / `engine.bulk_create_edges` / `EmbedSelector` / `engine.status()` — NOT by writing your own `Graph_KG.*` tables or `^KG` globals.

**Diagram corrections applied 2026-05-31** (verified against tree): method count 25→39; "everything routes through store" → ~43 store vs ~325 direct; `ArnoFjallStore`/`ArnoGlobalsStore` clarified as spec blueprints with zero code (not stubs); "Bug-S-immune" → "avoids %SYS.DBSRV class lookup" (Bug S was an SSH-tunnel artifact, not a real IRIS defect — see §3).

---

## 2. Tension #1 — Three Execution Surfaces, Two Algorithm Implementations

This is the central tension and the source of most of this session's bugs.

| Surface | Runs where | Reads | Algorithm impl |
|---|---|---|---|
| **External Python** (`engine.leiden_communities()`) | host venv | `^KG` via LazyKG Native API | leidenalg / igraph / networkx (C libs) — **canonical** |
| **Cypher CALL** (`CALL ivg.leiden(...)`) | inside IRIS, server-side | `^NKG` | pure ObjectScript (`Graph.KG.Communities`) — **greedy/approx** |
| **Embedded Python** (`Language=python` methods) | inside IRIS | `^KG`/`^NKG` | only used by PyOps (vectors), not graph algos |

**Why two impls today — and why that is a CHOICE, not a constraint**: The earlier claim that "the server-side Cypher path *cannot* reuse the Python algorithms; it must be pure ObjectScript with zero deps" is **FALSE**, disproven empirically this session. IRIS embedded Python is standard CPython 3.12.3, and `igraph`/`leidenalg`/`numpy` (C-extension wheels) install cleanly into `/usr/irissys/mgr/python` (auto-added to `sys.path`). Verified end-to-end: a `Language=python` SqlProc ran **canonical leidenalg** `find_partition(Zachary, ModularityVertexPartition)` → 4 communities, callable through the exact SQL-function path the Cypher `CALL` uses.

  So the real reason there are two implementations is a **dependency-footprint policy choice**, not a technical impossibility:
  - **Pure ObjectScript (current)**: zero deps, works on *stock* `intersystemsdc/iris-community:latest` with no setup. FR-001 honored. Greedy Leiden (ARI 0.50).
  - **Embedded-Python canonical (now proven viable)**: requires the container to ship `igraph`+`leidenalg` (one Dockerfile `RUN pip install --target /usr/irissys/mgr/python ...`, or runtime install, or named-volume durable %SYS). Gives ARI 1.0 server-side, eliminating the divergence entirely.

  **Recommendation**: offer BOTH via a tiered dispatch in the SQL function / `Communities.cls`: if `leidenalg` importable in embedded Python → use canonical; else fall back to greedy ObjectScript. This collapses Tension #1 for Leiden without breaking the zero-dep guarantee on stock containers. (Candidate spec 184 — see §7.)

**Surface table corrected** — the "Embedded Python" row CAN host the canonical graph algorithms (not just PyOps vectors) when the libraries are present. The three server-side algo classes (Centrality/NKGAccel/Algorithms) are pure ObjectScript *by current choice* (zero-dep guarantee), not because embedded Python is incapable.

**Divergence risk** (ranked):
1. **Leiden** — HIGH. Python = canonical (ARI 1.0). ObjectScript = greedy (ARI 0.50). Results differ. Mitigated by xfail + docstring pointing users to the Python path for canonical results.
2. **Betweenness** — RESOLVED this session. Was undirected (symmetrized) in ObjectScript vs directed in Python/networkx → Pearson 0.74. Fixed `BuildBitAdj` to directed → Pearson 1.0.
3. **Triangle/SCC/KCore** — LOW. Both impls now exactly match networkx; ObjectScript verified exact this session.
4. **Closeness/Eigenvector** — LOW. Formula-matched; closeness classical-disconnected bug fixed this session.

---

## 3. Tension #2 — "Bug S" Was a Phantom

The single biggest correction this session. "Bug S" (`<CLASS DOES NOT EXIST> XDCall+11^%SYS.DBSRV.1`) was documented across 5 xfail tests + ENGINEERING_DEBT.md as an unfixable IRIS kernel/bindings-server defect.

**It was an SSH tunnel.** `localhost:1972` on Tom's machine is shadowed by an SSH port forward to another host → tests were silently hitting `ConsumerC-iris` (2026.2, ConsumerC) instead of `ivg-iris` (2025.1). The "missing class" was missing because it was *the wrong container*.

**Architectural consequence**: `tests/conftest.py:iris_connection` now resolves the container's Docker IP via `docker inspect` and connects directly — never trusts `localhost`. This makes test isolation immune to host-level port-forwarding. **This pattern should be the norm** for any multi-container dev machine.

**What remains real** after Bug S evaporated: the Cypher SQL-function → `##class()` path genuinely works (proven this session by un-xfailing degree/triangle/scc/kcore). The earlier "Bug S blocks all Cypher procedures" claim was false.

---

## 4. Tension #3 — Connection-Handling Sprawl (→ spec 183)

Inventory (verified): **20 `createIRIS()` sites across 6 files**, 13 `EmbeddedConnection` refs, 6 direct `iris.connect()`, plus `from_wrapper()`. Five+ ways to get a connection.

`iris-embedded-python-wrapper>=0.5.20` is pinned and provides a unified `iris.dbapi.connect()` (auto-detects embedded vs external) but is used in only 3 places. **Decision logged**: normalize all of this through the wrapper as **spec 183**, AFTER Communities — it's a cross-cutting refactor with real regression risk and deserves its own test pass, not to be smuggled into algorithm work.

---

## 5. Tension #4 — `^KG` vs `^NKG` Sync Discipline

Two adjacency globals, written at different times:
- `^KG("out"/"in", 0, ...)` — written **synchronously** by `create_edge`; **skipped** by `bulk_create_edges` (perf) → requires `engine.sync()`.
- `^NKG(-1/-2/-3, idx, ...)` — integer index, rebuilt by `BuildNKG` during `sync()`; needed by all centrality + community ObjectScript algos.

**Sync model** (spec 178, this arc): `engine.sync()` is now the one verb; `_nkg_dirty` flag tracks staleness; `IndexNotSyncedError` raised on stale var-length BFS. This is the right discipline — but note **every server-side graph algorithm depends on `^NKG` being current**, and `^NKG` is only as fresh as the last `sync()`. The `pending_sync` field in `status()` surfaces this.

**Residual risk**: a caller who does `bulk_ingest_edges(auto_sync=False)` then `CALL ivg.triangleCount` gets results over a stale `^NKG`. The error path covers var-length BFS but NOT the community/centrality procedures. Candidate hardening: have the community/centrality SQL functions check `^NKG("$meta","version")` vs a dirty marker. (Out of scope for v2.0.0; note for spec 183+.)

---

## 6. Updated Cypher Procedure Status (ground truth, post-session)

| Procedure | SQL fn → ObjectScript | Cypher path | Notes |
|---|---|---|---|
| `ivg.degreeCentrality` | `Centrality.DegreeCentralityJson` | ✅ PASS | sink-node enumeration bug fixed |
| `ivg.betweenness` | `NKGAccel.BetweennessGlobal` | ✅ works | directed-symmetrize bug fixed (Pearson 1.0) |
| `ivg.closeness` | `NKGAccel.ClosenessGlobal` | ✅ works | topK + classical-disconnected bugs fixed |
| `ivg.eigenvector` | `NKGAccel.EigenvectorGlobal` | ✅ works | |
| `ivg.triangleCount` | `Communities.TriangleCountJson` | ✅ PASS | NEW, exact networkx parity |
| `ivg.scc` | `Communities.SCCJson` | ✅ PASS | NEW, exact; iterative-Tarjan loop bug fixed |
| `ivg.kcore` | `Communities.KCoreJson` | ✅ PASS | NEW, exact networkx parity |
| `ivg.leiden` | `Communities.LeidenJson` | ⚠ xfail | greedy approx (ARI 0.50); Python path canonical |

All 8 had two prior blocking bug classes — both translator-level (`-23` qualified CTE refs, `-400` OK:-prefix into JSON_TABLE) and both now fixed for the whole proc family.

---

## 7. Recommendations for v2.0.0 Publication

**Ship-ready:**
- 7 of 8 graph-analytics Cypher procedures fully working server-side.
- Centrality correctness verified exact vs networkx (was silently wrong before).
- Test isolation hardened against the SSH-tunnel class of failure.
- Unit 1517 / centrality e2e 16 / community e2e 17 green.

**Document honestly in release notes:**
- Community detection: triangle/scc/kcore exact in Cypher; **Leiden Cypher is a greedy approximation — use the Python `engine.leiden_communities()` for canonical quality.**
- `^NKG` must be synced (`engine.sync()`) before server-side analytics; bulk ingest defers it.

**Defer to follow-up specs:**
- **183**: `iris-embedded-python-wrapper` connection normalization (20 sites).
- **184 (candidate, now de-risked)**: tiered Leiden — embedded-Python canonical `leidenalg` when importable, greedy ObjectScript fallback otherwise. PROVEN viable this session: `igraph`+`leidenalg` install into `/usr/irissys/mgr/python` and run canonical `find_partition` via a `Language=python` SqlProc through the Cypher path. Closes the ARI 0.50→1.0 gap without losing the zero-dep guarantee on stock containers. Requires: (a) `Language=python` LeidenJson variant, (b) Dockerfile `RUN pip install --target /usr/irissys/mgr/python python-igraph leidenalg`, (c) import-guard dispatch. The same tiered pattern could upgrade triangle/scc/kcore to `igraph`/`networkx` quality too.
- **185 (candidate)**: `^NKG` staleness guard inside centrality/community SQL functions.

**Architectural note from the embedded-Python finding**: IVG's server-side compute is currently pure-ObjectScript *by a zero-dependency policy*, not by a platform limit. This is a deliberate, defensible position (works on any stock IRIS), but it means IVG is leaving the canonical scientific-Python stack on the table for in-database compute. A documented "performance/quality tier" (stock = ObjectScript/arno; enriched = embedded igraph/leidenalg) would let users opt into canonical quality server-side. This also reframes the arno Rust path: arno and embedded-Python are two routes to the same goal (fast/accurate server-side analytics beyond pure COS).

**Do NOT do before v2.0.0:** the wrapper refactor or the Leiden quality work — both are real but neither blocks a correct, honest v2.0.0. The corrected framing (canonical Leiden is *achievable* server-side, just not shipped) belongs in release notes as a known enhancement path, not a limitation.

---

## 8. arno-bench Message Reconciliation (2026-05-31)

The arno team sent integration findings from `../ivg-arno-bench`. Verified against the current IVG tree. Most findings held up; a couple of attributions referenced an older checkout. Reconciliation (corrected 2026-05-31 after arno-graph review feedback):

| arno claim | Ground truth | Action |
|---|---|---|
| `khop(hops=1)` carries ~2× overhead vs raw `^NKG $Order` (Q2c 179µs vs Q2b 86µs, bfs_path=arno) | **CONFIRMED real and reproducible.** The bench measurement stands. My earlier "FALSE" verdict was an overreach: I verified that the *specific function* `build_kg_adjacency_serverside` is NOT on khop's path (true — that's community-algo only), but I wrongly extended that to "the finding is false." The finding was about *measured overhead*, not the function name. The 93µs gap is real — when arno is detected, khop routes to `Graph.KG.NKGAccel.KHopNeighbors` (arno path), whose dispatch/marshaling cost is ~2× a direct 1-hop `$Order` walk. | **`hops > 1` guard** so 1-hop skips the arno path entirely and uses the direct `BFSFastJson`/`^KG` walk. Correct fix regardless of the exact mechanism. Unit-tested (`test_khop_dispatch.py`). |
| 1-hop fast path missing | `BFSFastJson`/`BFSFastJsonSorted` already walk `^NKG`/`^KG` via `$Order` on the *fallback* path; the slow case was specifically the *arno-detected* path taking `KHopNeighbors` for a trivial query | Guard above completes it |
| Spec 168 = bfs_vector_rerank | **Two** spec-168 dirs existed: `168-closeness-os` (centrality suite, shipped this session) and `168-niche-quantized-embeddings` (bfs_vector_rerank, Phase 1 FAIL) | **Resolved**: renamed niche → `183-niche-quantized-embeddings`. 168 is now unambiguously closeness-os. NOTE: arno-bench `bench/results-*.json` notes still reference `spec-168` for Q4 — update those to `spec-183` on the arno side. |
| `rdf_edges.weight` column assumed but missing | TRUE — weight lives in `qualifiers` JSON, not a column. By design. | **Added `test_schema_contract.py`** incl. an explicit `test_rdf_edges_has_no_weight_column` regression guard |
| `test_schema_contract.py` would catch the Bug N/O/P/Q cascade | No such test existed | **Built it** — 14 contract assertions (SHOW COLUMNS vs expected DDL for all 12 Graph_KG tables). Caught the `edge_id`→`ID` projection nuance. |
| Bugs N/O/P/Q in ENGINEERING_DEBT | Only Bug Q present | No action (arno-side bug log) |

**Correction note**: my original §8 called the khop finding "stale/divergent." That was wrong — the bench numbers are reproducible. What was stale was one *attribution detail* (`build_kg_adjacency_serverside`), not the measurement or the conclusion. The overhead is real and the fix was correct to apply. (Credit: arno-graph review caught this overstatement.)

**Mechanism confirmed (post-review verification)**: inspecting `NKGAccel.KHopNeighbors` (the method khop's arno branch calls) shows it runs a full frontier-expansion BFS — kills/initializes `^||visited`/`^||frontier`/`^||nextFrontier` process-private globals, loops `For hop = 1:1:k` with visited-set bookkeeping, then builds a JSON object. For k=1 that machinery is pure overhead vs a raw 1-hop `^NKG $Order` walk (`OneHopGlobal`), which only runs the inner `$Order` loop and emits comma-separated IDs. The ~93µs gap (179µs vs 86µs) is exactly this frontier-BFS setup cost. The `hops > 1` guard avoids it. arno-graph's measurement was correct; my "FALSE" was not.

**Two-session attribution**: the embedded-Python leidenalg viability finding (§2) is **IVG spec-182 session work**, NOT from the arno-bench session — the arno-bench work never touched Leiden or embedded Python. §2 places it correctly; this note disambiguates so the two sessions aren't conflated.

**arno vs embedded-Python — Decision C RESOLVED**: They are **complementary, not competing** (the review's earlier "two routes to the same goal" framing was imprecise). arno = fused BFS+vector traversal (`bfs_vector_rerank`, spec 183 — the genuinely novel capability) and k≥2 whole-graph BFS. Embedded-Python (candidate spec 184) = canonical community detection (leidenalg ARI 1.0). arno does NOT do Leiden. They occupy different parts of the analytics surface.

**Renumbered candidate specs** (168-collision fixed shifted these):
- **184**: `iris-embedded-python-wrapper` connection normalization (was "183" in §7). Scope confirmed by research: solves connection-acquisition + mediates iris-module shadowing; does NOT install third-party packages.
- **185**: tiered Leiden — embedded-Python canonical when `leidenalg` importable, ObjectScript greedy fallback otherwise (was "184").
- **186**: `^NKG` staleness guard in centrality/community SQL functions (was "185").
- **183**: `niche-quantized-embeddings` / `bfs_vector_rerank` — now a real numbered spec, the arno fused-traversal target. Phase 0 gate: DRKG fixture (ConsumerC-iris embeddings have max cosine ~0.21, fail the IVF >0.7 bar — DRKG TransE embeddings are the correct fixture).

**New CI guards added this session** (all green):
- `tests/test_schema_contract.py` — 14 column-contract assertions, prevents the schema-drift bug class.
- `tests/unit/test_khop_dispatch.py` — 4 tests pinning the 1-hop fast-path routing.
