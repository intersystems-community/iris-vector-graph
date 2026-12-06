# Spec 171 — Betweenness Centrality via arno Rust Callout

**Version target:** v2.0.0 (blocks release)  
**Status:** Draft  
**Author:** Tom Dyar

---

## Problem

Spec 170 implemented `BetweennessGlobal` in ObjectScript (Brandes 2001). Benchmark results:

| Fixture | IVG OS (sampled=200) | Neo4j GDS (exact) | GDS (sampled=200) |
|---------|---------------------|-------------------|-------------------|
| karate (34n) | 31ms | 3.5ms | 2.4ms |
| ER(500) | 994ms | 18ms | 11ms |
| ER(2000) | 9,626ms | 150ms | 35ms |

**IVG is 10–300× slower than GDS at every scale.** The ObjectScript Brandes is bottlenecked by interpreted per-hop global I/O — the same O(V×(V+E)) algorithm GDS runs in compiled parallel Java/C++.

Leiden, PageRank, WCC, triangle count, and SCC already run through the arno Rust callout (`kg_leiden_global`, `kg_pagerank_global`, etc.) and are competitive with GDS. Betweenness is missing.

The adjacency infrastructure is already in place:
- `native_algos::read_kg_adjacency_auto` reads `^NKG` → `(Vec<String>, Vec<Vec<usize>>)`
- `native_algos::symmetrize` exists for undirected Brandes
- The pattern `ffi_kg_X_global` → `X_on_adj` is established in ≥6 algorithms

**Only `betweenness_on_adj` is missing.**

---

## Goal

Add `kg_betweenness_global` to the arno callout so that `BetweennessGlobal` in ObjectScript dispatches through the Rust fast path (matching the Leiden pattern), bringing betweenness performance to GDS parity or better.

**Success gate:** `betweenness_on_adj` on ER(2000, sampled=200) completes in ≤50ms and Pearson vs GDS exact ≥ 0.85 on karate (exact, n=34).

---

## What Already Exists (Do Not Rewrite)

```
arno/iris-integration/arno-callout/src/kg_ffi.rs
  native_algos::read_kg_adjacency_auto(global_name)   → (Vec<String>, Vec<Vec<usize>>)
  native_algos::symmetrize(out_adj)                   → Vec<HashSet<usize>>
  native_algos::leiden_on_adj(nodes, out_adj, ...)    → String  ← COPY this pattern
  ffi_kg_leiden_global(global_name, ...)              → String  ← COPY this pattern

arno/iris-integration/arno-callout/src/lib.rs
  #[cfg(feature = "zf_global")] #[rzf]
  pub fn kg_leiden_global(global_name, ...) → String  ← COPY this pattern

iris_src/src/Graph/KG/NKGAccel.cls
  BetweennessGlobal(sampleSize, topK, maxSources)     ← ADD arno fast-path here

iris_vector_graph/stores/iris_sql_store.py
  _betweenness_gref(...)                              ← already has OS fast-path; add arno check before it
```

---

## Implementation Plan

### Step 1 — `betweenness_on_adj` in `native_algos` (kg_ffi.rs)

Add alongside `leiden_on_adj`, `triangle_count_on_adj`, etc.:

```rust
pub fn betweenness_on_adj(
    nodes: &[String],
    out_adj: &[Vec<usize>],
    sample_size: usize,   // 0 = all nodes (exact)
    top_k: usize,         // 0 = all nodes
) -> String
```

Algorithm: Brandes 2001 over symmetrized adjacency.

```rust
// Symmetrize (undirected Brandes)
let sym = symmetrize(out_adj);
let n = nodes.len();

// Source selection: sample_size=0 → all n sources
let sources: Vec<usize> = if sample_size == 0 || sample_size >= n {
    (0..n).collect()
} else {
    // Uniform random sample, seeded deterministically
    use std::collections::HashSet;
    let mut rng_state = 12345u64;
    let mut seen = HashSet::new();
    let mut src = Vec::with_capacity(sample_size);
    while src.len() < sample_size {
        rng_state ^= rng_state << 13;
        rng_state ^= rng_state >> 7;
        rng_state ^= rng_state << 17;
        let idx = (rng_state % n as u64) as usize;
        if seen.insert(idx) { src.push(idx); }
    }
    src
};
let scale = n as f64 / sources.len() as f64;

let mut bc = vec![0f64; n];

// Brandes reverse-accumulation per source (sequential — rayon optional)
for &s in &sources {
    let mut sigma = vec![0f64; n];
    let mut dist  = vec![-1i32; n];
    let mut delta = vec![0f64; n];
    let mut pred: Vec<Vec<usize>> = vec![Vec::new(); n];
    let mut stack: Vec<usize> = Vec::new();
    let mut queue: VecDeque<usize> = VecDeque::new();

    sigma[s] = 1.0;
    dist[s]  = 0;
    queue.push_back(s);

    while let Some(v) = queue.pop_front() {
        stack.push(v);
        let dv = dist[v];
        for &w in &sym[v] {
            if dist[w] < 0 {
                queue.push_back(w);
                dist[w] = dv + 1;
            }
            if dist[w] == dv + 1 {
                sigma[w] += sigma[v];
                pred[w].push(v);
            }
        }
    }

    while let Some(w) = stack.pop() {
        for &v in &pred[w] {
            delta[v] += (sigma[v] / sigma[w]) * (1.0 + delta[w]);
        }
        if w != s {
            bc[w] += delta[w] * scale;
        }
    }
}

// Build top-K JSON output
let mut indexed: Vec<(usize, f64)> = bc.iter().cloned().enumerate().collect();
indexed.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal));
if top_k > 0 && indexed.len() > top_k {
    indexed.truncate(top_k);
}
let arr: Vec<serde_json::Value> = indexed.iter()
    .map(|&(i, score)| serde_json::json!({"id": nodes[i], "score": score}))
    .collect();
format!("OK:{}", serde_json::to_string(&arr).unwrap_or_else(|_| "[]".to_string()))
```

**Note on rayon:** The per-source Brandes loop is embarrassingly parallel. Add `rayon` parallel iterator as Phase 2 if sequential is still not fast enough. Do NOT add rayon in Phase 1 — keep the diff minimal to unblock v2.0.0.

### Step 2 — `ffi_kg_betweenness_global` (kg_ffi.rs)

Add alongside `ffi_kg_leiden_global`:

```rust
#[cfg(feature = "zf_global")]
pub fn ffi_kg_betweenness_global(
    global_name: String,
    sample_size: usize,
    top_k: usize,
) -> String {
    match native_algos::read_kg_adjacency_auto(&global_name) {
        Ok((nodes, out_adj)) => native_algos::betweenness_on_adj(&nodes, &out_adj, sample_size, top_k),
        Err(e) => format!("ERROR: {e}"),
    }
}
```

### Step 3 — `kg_betweenness_global` #[rzf] entry (lib.rs)

Add alongside `kg_leiden_global`:

```rust
#[cfg(feature = "zf_global")]
#[rzf]
pub fn kg_betweenness_global(
    global_name: String,
    sample_size: i64,
    top_k: i64,
) -> String {
    crate::kg_ffi::ffi_kg_betweenness_global(global_name, sample_size as usize, top_k as usize)
}
```

### Step 4 — ObjectScript dispatch (NKGAccel.cls)

In `BetweennessGlobal`, add arno fast-path **before** the existing ^NKG ObjectScript loop:

```objectscript
// Spec 171: arno Rust fast path (overrides ObjectScript Brandes)
If ##class(Graph.KG.NKGAccel).IsLoaded() {
    Set raw = $ZF(-5, "", 1, "kg_betweenness_global", "^NKG", sampleSize, topK)
    If $Extract(raw,1,3) = "OK:" {
        Quit raw
    }
}
// Fall through to ObjectScript Brandes (spec 170)
```

### Step 5 — Python dispatch update (iris_sql_store.py)

In `_betweenness_gref`, the existing OS fast-path call to `BetweennessGlobal` already picks up the arno path transparently (since `BetweennessGlobal` dispatches to arno internally). **No Python changes needed.**

---

## Files to Change

| File | Change |
|------|--------|
| `arno/iris-integration/arno-callout/src/kg_ffi.rs` | Add `betweenness_on_adj` in `native_algos` + `ffi_kg_betweenness_global` |
| `arno/iris-integration/arno-callout/src/lib.rs` | Add `#[rzf] kg_betweenness_global` |
| `iris_src/src/Graph/KG/NKGAccel.cls` | Add arno guard in `BetweennessGlobal` |
| `tests/perf/test_betweenness_vs_gds.py` | Assert `speedup_ivg_sampled_vs_gds_sampled` ≥ 1.0× |

**Do NOT change:**
- `iris_vector_graph/stores/iris_sql_store.py` (no change needed — transparent dispatch)
- `iris_vector_graph/engine.py` (no change needed)
- pyproject.toml version (stays 2.0.0 — this completes v2.0.0)

---

## Acceptance Criteria

| ID | Test | Gate |
|----|------|------|
| FR-171-001 | `betweenness_on_adj` compiles with `cargo build --release -p arno-callout` | 0 errors |
| FR-171-002 | `kg_betweenness_global` registered in `GetZFTable` | `$ZF(-5,"",0,"kg_betweenness_global")` returns ≠ -1 |
| FR-171-003 | karate (34n exact): Pearson(arno, GDS exact) ≥ 0.85 | `tests/perf/test_betweenness_vs_gds.py` |
| FR-171-004 | ER(2000, sampled=200): arno ≤ 50ms wall clock | `tests/perf/test_betweenness_vs_gds.py` |
| FR-171-005 | Falls back to OS Brandes when arno not loaded | `test_betweenness_fallback_on_missing_nkg` still passes |
| FR-171-006 | v2.0.0 e2e suite green: `pytest tests/e2e/ -k betweenness` | All pass |

---

## Fallback Chain

All three tiers are automatic — no user configuration required:

```
engine.betweenness_centrality()
  └─ _betweenness_gref() [Python, iris_sql_store.py]
       └─ classMethodValue("Graph.KG.NKGAccel", "BetweennessGlobal", ...)
            ├─ IsLoaded() == true  → $ZF(-5) kg_betweenness_global [RUST, ~1ms]
            │   └─ returns "OK:[...]"
            ├─ IsLoaded() == false → ObjectScript Brandes, maxSources=200 [OS, ~10-100ms]
            │   └─ returns "OK:[...]"
            └─ ^NKG not built      → returns "ERROR:^NKG not built"
                 └─ _betweenness_gref catches → LazyKG Python Brandes [PYTHON, ~1-60s]
```

**Tier 1 — Rust (arno):** Fastest. Requires libarno_callout.so deployed in container and ^NKG built. Fires automatically when `IsLoaded()` returns true.

**Tier 2 — ObjectScript Brandes (spec 170):** Always available when ^NKG is built. Capped at maxSources=200 to bound runtime. No arno required.

**Tier 3 — Python LazyKG Brandes:** Always works. Reads ^KG via Native API. Slowest but zero prerequisites. Fires when BetweennessGlobal returns ERROR (^NKG not built) or throws.

The fallback is already implemented in spec 170. Spec 171 only adds Tier 1.

**Test coverage for fallback:**
- `test_betweenness_fallback_on_missing_nkg` — kills ^NKG, verifies Tier 3 fires and returns a list
- `test_betweenness_center_node_highest` — verifies Tier 1 or 2 gives correct ranking
- `FR-171-005` — verifies Tier 2 fires when arno not loaded (libarno absent)

---



- **`IsLoaded()` guard**: `<DYNAMIC LIBRARY LOAD>` is non-trappable — always guard with `IsLoaded()` before any `$ZF(-5)` call (same pattern as Leiden in `NKGAccel.cls`)
- **arno workspace build**: must `cargo build --release -p arno-callout` in `../arno`, then `cp target/release/libarno_callout.so` to the container
- **libarno not in ivg-iris container**: deploy step required before e2e tests can exercise the fast path; fallback to OS Brandes fires automatically when arno absent

---

## Non-Goals (out of scope for v2.0.0)

- rayon parallelism (Phase 2, separate spec)
- weighted betweenness (Dijkstra-based Brandes)
- directed betweenness (symmetrize is correct for undirected ^NKG)
