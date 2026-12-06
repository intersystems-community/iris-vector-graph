# Spec 173 — Neighborhood Betweenness Centrality

**Version target:** v2.0.0 (capstone feature)  
**Status:** Draft  
**Author:** Tom Dyar

---

## The Story

Full-graph betweenness centrality on a 10M-node biomedical KG is impractical
(hours, even for GDS). But the question practitioners actually ask is:

> "Which nodes are the critical bottlenecks *within the disease neighborhood* of
> Multiple Myeloma? Which genes, pathways, or drugs sit at the intersection of
> all the shortest paths connecting its known targets?"

That neighborhood — 1-2 hops from the disease node — is typically 500-5K nodes.
Betweenness on *that* subgraph runs in milliseconds with arno.

This is the biomedical use case that makes IVG's centrality story coherent at
real KG scale (Hetionet, SPOKE, OpenBioLink: 10M+ nodes/edges).

---

## API

```python
# Engine method
result = engine.betweenness_centrality_neighborhood(
    seed="MESH:D009101",   # Multiple Myeloma
    hops=2,                # neighborhood radius
    sample_size=200,       # Brandes approximation budget
    top_k=20,              # return top-20 hub nodes
)
# result: [{"id": "NCBI:4609", "score": 1234.5}, ...]
# "TP53 is the highest-betweenness node in the MM 2-hop neighborhood"
```

```objectscript
// ObjectScript ClassMethod
Set raw = ##class(Graph.KG.NKGAccel).BetweennessNeighborhood(
    "MESH:D009101",   ; seed node
    2,                ; hops
    200,              ; sampleSize
    20                ; topK
)
// Returns "OK:[{"id":"...","score":...}]" or "ERROR:<msg>"
```

---

## Architecture

Two phases — both already have fast implementations:

```
Phase 1: Neighborhood extraction  (~0.5ms for hops=2, already implemented)
  KHopNeighbors(seed, hops) → Set of node indices
  Uses spec 164 seed-local BFS fast path over ^NKG

Phase 2: Subgraph betweenness  (~8ms for 3K-node neighborhood with arno)
  BetweennessNeighborhood: restrict Brandes to neighborhood nodes only
  Uses spec 171 arno kg_betweenness_neighborhood_v (new Rust function)
  Falls back to spec 172 $BITLOGIC parallel OS Brandes on subgraph
```

---

## Implementation Plan

### Step 1 — ObjectScript: `BetweennessNeighborhood` in NKGAccel.cls

```objectscript
ClassMethod BetweennessNeighborhood(
    seedId     As %String,
    hops       As %Integer = 2,
    sampleSize As %Integer = 200,
    topK       As %Integer = 20
) As %String
{
    // Phase 1: extract neighborhood node set via existing KHopNeighbors
    Set raw = ..KHopNeighbors(seedId, hops, 100000)
    If $Extract(raw,1,7) = "ERROR: " Quit raw
    
    // Parse node set from JSON — node indices into ^||nbhIdx
    Kill ^||nbhIdx, ^||nbhNodes
    Set obj = ##class(%DynamicObject).%FromJSON(raw)
    Set iter = obj.%GetIterator()
    Set n = 0
    While iter.%GetNext(.key, .val) {
        If key = "nodes" {
            Set arr = val
            Set aiter = arr.%GetIterator()
            While aiter.%GetNext(.ak, .nodeId) {
                Set idx = $Get(^NKG("$NI", nodeId), -1)
                If idx >= 0 {
                    Set ^||nbhIdx(idx) = ""
                    Set ^||nbhNodes(n) = nodeId
                    Set n = n + 1
                }
            }
        }
    }
    If n = 0 Quit "ERROR:empty neighborhood"
    
    // Phase 2: betweenness on subgraph
    // Try arno fast path first
    If ..IsLoaded() {
        Set dllid = $Get(^||NKGAccel("dllid"), 0)
        If dllid '= 0 {
            // Pass neighborhood as comma-delimited index list
            Set idxList = ""
            Set idx = ""
            For {
                Set idx = $Order(^||nbhIdx(idx))
                Quit:idx=""
                Set:idxList'="" idxList = idxList_","
                Set idxList = idxList _ idx
            }
            Set nkgVer = +$Get(^NKG("$meta","version"), -1)
            Set fnidN = $ZF(-4, 3, dllid, "kg_betweenness_neighborhood_v")
            If fnidN > 0 {
                Set raw = $ZF(-5, dllid, fnidN, "^NKG", idxList, sampleSize, topK, nkgVer)
                If $Extract(raw, 1, 3) = "OK:" {
                    Kill ^||nbhIdx, ^||nbhNodes
                    Quit raw
                }
            }
        }
    }
    
    // Fallback: $BITLOGIC parallel Brandes restricted to neighborhood
    Quit ..BetweennessNeighborhoodOS(n, sampleSize, topK)
}
```

### Step 2 — Rust: `kg_betweenness_neighborhood_v` in kg_ffi.rs

New function alongside `ffi_kg_betweenness_global_v`:

```rust
pub fn ffi_kg_betweenness_neighborhood_v(
    global_name: String,
    node_indices: String,     // comma-delimited: "0,5,12,347,..."
    sample_size: usize,
    top_k: usize,
    nkg_version: i64,
) -> String {
    // Parse node subset
    let subset: Vec<usize> = node_indices
        .split(',')
        .filter_map(|s| s.parse().ok())
        .collect();
    if subset.is_empty() {
        return "ERROR: empty node subset".to_string();
    }
    
    // Check Rust-side cache — use same BETWEENNESS_ADJ_CACHE
    // But extract the subgraph adjacency from the full adj
    let (full_nodes, full_adj) = match get_or_load_adj(&global_name, nkg_version) {
        Ok(v) => v,
        Err(e) => return format!("ERROR: {e}"),
    };
    
    // Build subgraph: remap subset indices to 0..n_sub
    let n_full = full_nodes.len();
    let mut in_subset = vec![false; n_full];
    for &idx in &subset { if idx < n_full { in_subset[idx] = true; } }
    
    let mut remap = vec![usize::MAX; n_full];
    let mut sub_nodes: Vec<String> = Vec::with_capacity(subset.len());
    for (new_idx, &old_idx) in subset.iter().enumerate() {
        if old_idx < n_full {
            remap[old_idx] = new_idx;
            sub_nodes.push(full_nodes[old_idx].clone());
        }
    }
    let n_sub = sub_nodes.len();
    
    // Build subgraph adjacency (restricted to subset nodes)
    let mut sub_adj: Vec<Vec<usize>> = vec![Vec::new(); n_sub];
    for &old_src in &subset {
        if old_src >= n_full { continue; }
        let new_src = remap[old_src];
        if new_src == usize::MAX { continue; }
        for &old_dst in &full_adj[old_src] {
            if old_dst < n_full && in_subset[old_dst] {
                let new_dst = remap[old_dst];
                if new_dst != usize::MAX {
                    sub_adj[new_src].push(new_dst);
                }
            }
        }
    }
    
    // Run betweenness on subgraph — same betweenness_on_adj
    native_algos::betweenness_on_adj(&sub_nodes, &sub_adj, sample_size, top_k)
}
```

**Key insight**: reuses `BETWEENNESS_ADJ_CACHE` for the full adjacency — no re-read from IRIS. The subgraph extraction is pure Rust in-process, O(|neighborhood|) time. For a 3K-node neighborhood from a 10M-node KG: the full adj is cached, subgraph extraction takes ~3K operations → microseconds.

### Step 3 — Python engine: `betweenness_centrality_neighborhood`

```python
def betweenness_centrality_neighborhood(
    self,
    seed: str,
    hops: int = 2,
    sample_size: int = 200,
    top_k: int = 20,
) -> List[Dict[str, Any]]:
    result = self._store.execute_betweenness_neighborhood(
        seed, hops, sample_size, top_k
    )
    if result.error:
        return []
    return [{"id": r[0], "score": r[1]} for r in result.rows]
```

---

## Files to Change

| File | Change |
|------|--------|
| `iris_src/src/Graph/KG/NKGAccel.cls` | Add `BetweennessNeighborhood` + `BetweennessNeighborhoodOS` |
| `arno/iris-integration/arno-callout/src/kg_ffi.rs` | Add `ffi_kg_betweenness_neighborhood_v` + `#[rzf]` export |
| `arno/iris-integration/arno-callout/src/lib.rs` | Add `kg_betweenness_neighborhood_v` |
| `iris_vector_graph/stores/iris_sql_store.py` | Add `execute_betweenness_neighborhood` |
| `iris_vector_graph/engine.py` | Add `betweenness_centrality_neighborhood` |
| `tests/e2e/test_betweenness_neighborhood_e2e.py` | 3 e2e tests |
| `tests/unit/test_betweenness_neighborhood_unit.py` | 2 unit tests |

---

## Acceptance Criteria

| ID | Test | Gate |
|----|------|------|
| FR-173-001 | `betweenness_centrality_neighborhood("k_0", hops=2)` returns non-empty | e2e |
| FR-173-002 | Center node of a star graph has highest neighborhood betweenness | e2e |
| FR-173-003 | hops=1 returns only direct neighbors' scores | e2e |
| FR-173-004 | Scores match arno full-graph betweenness restricted to neighborhood | e2e |
| FR-173-005 | arno fast path fires when loaded (subgraph extraction in Rust) | e2e |
| FR-173-006 | Falls back to OS $BITLOGIC when arno not loaded | e2e |
| NFR-173-001 | karate 2-hop neighborhood: < 5ms with arno | perf |
| NFR-173-002 | Handles isolated nodes (no edges in neighborhood) gracefully | unit |

---

## Performance Targets

| Graph | Neighborhood size | arno | OS-par |
|-------|-------------------|------|--------|
| karate, hops=2 | 34n | <2ms | <20ms |
| ER(2000), hops=2 | ~200n | <2ms | <30ms |
| Biomedical KG (10M nodes), hops=2 | ~3K-5K nodes | <10ms | <500ms |
| Biomedical KG (10M nodes), hops=3 | ~50K nodes | <50ms | ~5s |

**The critical property**: performance depends on *neighborhood size*, not *full graph size*. A 10M-node KG with a 5K-node neighborhood runs at the same speed as a 5K-node graph. The full adjacency is cached in Rust static memory once — subgraph extraction is O(neighborhood) regardless of total graph size.

---

## The Pitch

> IVG betweenness centrality scales to any graph size when used for neighborhood
> analysis. A 10M-node biomedical KG runs in the same milliseconds as a 2K-node
> test graph — because the computation always targets a disease-relevant subgraph,
> not the full KG. This is the right mental model for biological knowledge graphs:
> local topology answers local questions.
