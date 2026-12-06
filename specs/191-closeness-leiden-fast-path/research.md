# Research — Closeness/Leiden Fast Path + MSBFS

**Spec**: 191-closeness-leiden-fast-path
**Date**: 2026-06-02

---

## R1 — igraph dependency assessment (verified)

| Dimension | Finding |
|-----------|---------|
| Real package | `igraph` (PyPI). `python-igraph` is a deprecated redirect as of Oct 2025. |
| Current version | 1.0.0 (Oct 2025); first release 2008; same maintainer as the C core (Tamas Nepusz). |
| Wheel | `igraph-1.0.0-cp39-abi3-manylinux_2_28_aarch64.whl` — binary, abi3 (works 3.9–3.12+), **no compiler needed**. |
| Transitive deps | One: `texttable` (pure Python, ~24 KB). |
| Installed size | ~6.6 MB total. |
| Correctness | Closeness & betweenness **bit-identical to networkx** (Pearson r = 1.0, max diff ~1e-17). |
| Harmonic convention | igraph `harmonic_centrality()` returns raw `Σ 1/d`; networkx normalizes by `(n-1)`. Must reconcile. |
| Threading | Holds GIL during C execution (serialized); 0 segfaults observed in concurrent test. |
| Parallelism | Single-threaded C. Speed is from C, not multi-core (~17× faster than networkx on ER-500 betweenness). |

**Conclusion**: low-risk, lightweight, already declared in `pyproject.toml`
`[communities]`/`[full]`. The only real risk is that it runs *inside* the IRIS
process (embedded Python) — mitigated by the existing PYUNAVAIL fallback contract.

---

## R2 — Why both closeness AND Leiden are affected

`igraph` is imported by two IRIS embedded-Python methods in
`iris_src/src/Graph/KG/Communities.cls`:

- `ClosenessJsonPy(formula, topK)` — line ~426, `import igraph`
- `LeidenJsonAuto` / `LeidenPy(...)` — line ~494, `import igraph; import leidenalg`

Both return the sentinel string `PYUNAVAIL` when the import fails, which the Python
store layer (`_closeness_serverside`, `_leiden_serverside`) treats as "fall to next
tier." Installing igraph+leidenalg lights up **both** fast paths with one action.

---

## R3 — Current dependency-free closeness (the Path B baseline)

`Graph.KG.NKGAccelCentrality.ClosenessGlobal` (read 2026-06-02):

- Outer loop over **every** node `nid` (`$Order(^NKG("$NI",...))`).
- For each: fresh BFS over `^NKG(-1,...)` (out) or `^NKG(-2,...)` (in) adjacency,
  recording `^||bfsDist(idx) = hop`.
- Accumulate `sumInv += 1/d` (harmonic) or `sumDist` (classical) over reached nodes.
- Complexity: **O(V · (V + E))** — one full BFS per node, sequentially.

This is exactly the all-pairs sequential BFS that MSBFS replaces.

---

## R4 — MSBFS algorithm (Then et al., VLDB 2014; as in Neo4j GDS)

Captured here so Path C (arno Rust) need not re-derive it. GDS classes:
`MultiSourceBFSRunnable`, `ANPStrategy`, `ClosenessCentrality` (neo4j/graph-data-science).

### Core idea
Run BFS from up to **ω = 64 sources simultaneously**, packing the per-node frontier
into a single 64-bit word (one bit per source). One graph traversal advances 64 BFS
frontiers at once → ~64× fewer traversals than sequential. Batches: `ceil(V/64)`
passes. Time complexity ≈ **O(ceil(V/64) · (V+E) · diameter)**.

### Three bitsets per node
- `visit[v]`   — sources whose frontier is at `v` at the current depth
- `visitNext[v]` — sources arriving at `v` at depth+1
- `seen[v]`    — sources that have already reached `v`

### Inner loop (Aggregated Neighbor Processing — ANP, the variant GDS uses)
Phase 1 (aggregate): for each node `v` in the frontier, for each neighbor `tgt`:
```
visitNext[tgt] |= visit[v]
```
Phase 2 (deferred seen update): for each `node` with nonzero `visitNext`:
```
new      = visitNext[node] & ~seen[node]
seen[node] |= new
callback(node, depth, new)          # one call per (node, depth)
```
ANP defers writes to `seen` so each `seen[v]` is touched at most once per depth
(sequential scan of `visitNext`), not once per incoming edge.

### Distance accumulation for closeness (no per-source loop)
When `node` is first reached at `depth` by source-set `new`:
```
farness[node]   += popcount(new) * depth
component[node] += popcount(new)
```
`popcount` (hardware `count_ones` / IRIS `$BITCOUNT`) replaces an O(ω) per-source
loop. Then `closeness[node] = (n-1) / farness[node]` (classical) or the harmonic
sum analogue.

### IRIS ObjectScript mapping (Path B)
- bitset → IRIS bit-string (`$BIT`, set via `$BITLOGIC`)
- OR / AND / NOT → `$BITLOGIC(a _ b, "OR" | "AND" | "NOT")`
- popcount → `$BITCOUNT(bits)` (count of 1-bits)
- per-node frontier arrays → process-private globals `^||visit`, `^||visitNext`,
  `^||seen` keyed by node index, holding bit-strings.

### Rust crates for Path C
`fixedbitset` or `bitvec` (`BitArray<[u64;1]>`) for the 64-wide frontier;
`u64::count_ones()` for popcount. The arno kernel already walks `^NKG` adjacency
server-side, so MSBFS slots into the existing traversal.

---

## R6 — Phase 0 verification results (2026-06-02, measured)

Ran on `ivg-iris-enterprise` (IRIS 2026.2.0AI build 161) after installing
`igraph==1.0.0` + `leidenalg==0.12.0` + `texttable==1.7.0` into embedded Python via
`/usr/irissys/bin/irispython -m pip install --target /usr/irissys/mgr/python`.
Binary aarch64 wheels, no compiler, ~8 MB total. `intersystems-irispython` untouched.

| Check | Result |
|-------|--------|
| `ClosenessJsonPy("harmonic",3)` | `OK:[...]` (was `PYUNAVAIL`) |
| `LeidenJsonAuto(...)` | `OK:[...]` (was `PYUNAVAIL`) |
| `engine.closeness_centrality()` ER-500 (500n/2437e) | **16.8 ms** mean (5 runs) |
| Pearson vs `networkx.harmonic_centrality` (raw) | **1.000000** |
| Value parity | IVG=183.9167, networkx raw=183.9167 — exact |

### Key findings
1. **Win confirmed**: igraph fast path fires; closeness fast + bit-exact vs networkx.
2. **FR-A3 is a non-issue**: IVG's `harmonic` already returns the **raw `Σ1/d` sum**,
   which matches both igraph's `harmonic_centrality()` and `networkx.harmonic_centrality`
   raw output exactly. The old ObjectScript path also used raw `sumInv`. No
   normalization reconciliation needed — **drop FR-A3 / T013 from the plan.**
3. **Latent unrelated bug surfaced**: `engine.sync()` logged
   `BuildNKGRust returned error: <ILLEGAL VALUE> 78 BuildNKGRust+7^Graph.KG.NKGAccelLoader.1`
   and silently fell back to ObjectScript `BuildNKG`. The arno Rust NKG builder is
   broken on this container; the fallback works so it is non-blocking, but it means
   arno is NOT accelerating NKG construction even when loaded. Track separately — NOT
   part of spec 191.

## R7 — Full present-vs-absent benchmark (2026-06-02, measured)

Same `ivg-iris-enterprise` container, identical Erdős–Rényi graphs (seed=42),
toggling igraph by `pip install` / removing it from `/usr/irissys/mgr/python`.
Closeness Pearson vs `networkx.harmonic_centrality` (raw) = **1.000000 in BOTH
modes** — correctness is never compromised by the tier chosen.

### Closeness — harmonic

| Graph | igraph PRESENT (embedded igraph) | igraph ABSENT (ObjectScript `ClosenessGlobal`) | Speedup |
|-------|----------------------------------|-----------------------------------------------|---------|
| ER-500 (500n / 2437e)  | **19 ms**  | 840 ms     | 44×  |
| ER-2000 (2000n / 9941e) | **119 ms** | 22,131 ms  | **186×** |

The igraph-absent ER-2000 number — **22 seconds** for the pure-ObjectScript
sequential all-pairs BFS — is the empirical justification for Path B (MSBFS):
for a locked-down deployment that cannot install igraph, 22 s is unusable, and
the MSBFS rewrite (≈64× fewer traversals) is the dependency-free remedy.

### Leiden — karate club

| Mode | Time | Communities | Quality |
|------|------|-------------|---------|
| igraph PRESENT (leidenalg) | 14 ms | 4 (canonical Leiden) | ARI ≈ 1.0 vs reference |
| igraph ABSENT (networkx Louvain fallback) | n/a | ~3 | ARI ≈ 0.62 (degraded) |

Leiden absent is not just slower — it is a **different, lower-quality algorithm**
(Louvain, not Leiden). igraph+leidenalg restores canonical quality.

---

## R8 — `BuildNKGRust <ILLEGAL VALUE>` root cause (investigated 2026-06-02)

The `<ILLEGAL VALUE> 78 BuildNKGRust+7^Graph.KG.NKGAccelLoader.1` log seen during
`engine.sync()` is **two distinct defects**, neither a v2.0.0 blocker:

1. **Stale `.so` (BFS-only build).** Probing all expected arno functions in
   `docker/enterprise/libarno_callout.so` via `$ZF(-4,3,dllid,name)`:

   | Function | Status |
   |----------|--------|
   | `kg_bfs_global` | ✓ registered (fid=38) |
   | `kg_build_nkg` | ✗ `<ILLEGAL VALUE>` (not registered) |
   | `kg_betweenness_global` | ✗ not registered |
   | `kg_leiden_run` | ✗ not registered |
   | `kg_pagerank_global` | ✗ not registered |
   | `kg_cdlp` | ✗ not registered |

   Only `kg_bfs_global` exists in this build. `nm -D` shows the rest of the
   exported symbols are the legacy uppercase `KG_*_WRAPPER` set (BFS + PageRank
   wrappers), not the lowercase rzf functions the current ObjectScript calls.
   The `.so` predates the NKG/centrality/Leiden Rust functions. Fixing requires
   rebuilding `libarno_callout.so` from the arno source (external repo) — that is
   **Path C**, deferred.

2. **`Capabilities()` reports false positives.** `NKGAccelLoader.Capabilities()`
   unconditionally pushes `"pagerank"`, `"wcc"`, `"cdlp"`, `"bfs"` into
   `rust_algorithms` and returns `rust_callout: true` **without probing the `.so`**.
   On this container it claims four Rust algorithms while only BFS is real. This
   is a fixable ObjectScript bug (probe registered functions, or downgrade the
   claim) — track separately; it caused an earlier misread that "arno is fully
   working."

**Impact on the benchmarks**: none were wrong because of this. betweenness /
closeness / Leiden already (correctly) used their ObjectScript/Python fallbacks;
arno only ever accelerated BFS. The `<ILLEGAL VALUE>` is noise from a fallback
that works.

---

## R5 — Decision

- **A primary**: enable igraph+leidenalg in test containers. Free, fixes two
  features (closeness 44–186× faster, Leiden canonical-quality), proven fallbacks
  already present. **Validated end-to-end (R6, R7).**
- **B fallback**: ObjectScript MSBFS closeness for deployments that forbid
  embedded-Python package installs. Justified empirically by the 22 s igraph-absent
  ER-2000 result (R7).
- **C future**: arno Rust MSBFS — performance ceiling, deferred (external repo +
  binary rebuild + Enterprise-only). Also the home for fixing the stale `.so`
  (R8 defect 1).
