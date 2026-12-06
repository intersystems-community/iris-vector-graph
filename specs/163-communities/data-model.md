# Data Model: Community Detection Suite (Spec 163)

**Date**: 2026-05-28 | **For**: `specs/163-communities/plan.md`

---

## Entities

### 1. `IRISGraphStore` Python helpers (NEW — pure Python gref-bypass)

Following the spec 162 production pattern (`_betweenness_gref`, `_closeness_gref`,
`_eigenvector_gref`). All four read `^KG` directly via `iris.createIRIS().nextSubscript/get/set/kill`.

```python
class IRISGraphStore:
    def execute_leiden(...) -> IVGResult:                # Public protocol method
    def _leiden_gref(...) -> IVGResult:                  # Algorithm body

    def execute_triangle_count(...) -> IVGResult:        # Public protocol method
    def _triangle_count_gref(...) -> IVGResult:          # Algorithm body

    def execute_scc(...) -> IVGResult:                   # Public protocol method
    def _scc_gref(...) -> IVGResult:                     # Algorithm body (iterative Tarjan)

    def execute_k_core(...) -> IVGResult:                # Public protocol method
    def _k_core_gref(...) -> IVGResult:                  # Algorithm body (Batagelj-Zaversnik)
```

**Behavior contracts (all four)**:
- Empty graph (no `^KG("deg")` entries) → return `IVGResult(columns=..., rows=[])` immediately
- Invalid input (handled by Pydantic upstream — never reaches store)
- Process-private state cleaned up via Python GC (no `^||*` globals needed for v1 — pure-Python heap suffices)
- Read-only on `^KG`; writes only to `^IVG.warnings("communities", ...)` for memory-budget skips

---

### 2. `^IVG.warnings("communities", ...)` (durable warning log)

Mirrors spec 162 pattern (`^IVG.warnings("centrality", ...)`).

```
^IVG.warnings("communities", $H, source) = "<reason string>"
^IVG.warnings("communities", "_count")   = int    # total warnings ever logged (informational)
```

Used by `_leiden_gref` to record memory-budget skip events. New
`engine.get_community_warnings(max_entries=50)` method (FR-022) reads the last N entries.
Same Native API global access pattern as `engine.get_centrality_warnings()` (spec 162).

---

### 3. `GraphStore` Protocol additions

`iris_vector_graph/store_protocol.py` gains 4 new methods:

```python
def execute_leiden(
    self,
    max_levels: int,
    gamma: float,
    tol: float,
    top_k: int,
    mem_budget_mb: int,
    random_seed: Optional[int] = None,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> IVGResult:
    """Returns IVGResult with columns ['id', 'community', 'size'] sorted by descending size.
    May include trailing ['_meta', {'_approximate': True, '_skipped_levels': N}] on budget skip.
    """
    ...

def execute_triangle_count(
    self,
    top_k: int,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> IVGResult:
    """Returns IVGResult with columns ['id', 'triangles', 'lcc'].
    Triangle count uses symmetrized neighbor sets per Q1 clarification.
    """
    ...

def execute_scc(
    self,
    top_k: int,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> IVGResult:
    """Returns IVGResult with columns ['id', 'component', 'size'].
    Component IDs contiguous 0..K-1 sorted by descending size (component 0 = largest).
    """
    ...

def execute_k_core(
    self,
    top_k: int,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> IVGResult:
    """Returns IVGResult with columns ['id', 'coreness'].
    Coreness sorted descending; symmetrized adjacency per K-Core convention.
    """
    ...
```

`capabilities()` dict gains 4 new keys:
```python
{
    "leiden": True,           # IRISGraphStore: True
    "triangle_count": True,
    "scc": True,
    "k_core": True,
}
```

For non-IRIS stores (`MockGraphStore`, hypothetical `ArnoFjallStore`):
- May declare any subset as `True` to opt in
- Engine raises `NotImplementedError("Communities.<algo> not supported by store <type>")`
  when caller invokes a method declared `False` (FR-013)

---

### 4. Pydantic input models in `_validate.py`

Following the existing `iris_vector_graph/_validate.py` pattern (e.g., `BetweennessInput`):

```python
class LeidenInput(BaseModel):
    max_levels: Annotated[int, Field(ge=1, le=100)] = 10
    gamma: Annotated[float, Field(gt=0.0, le=100.0)] = 1.0
    tol: Annotated[float, Field(gt=0.0, lt=1.0)] = 1e-4
    top_k: Annotated[int, Field(ge=0, le=1_000_000)] = 10000
    mem_budget_mb: Annotated[int, Field(ge=16, le=8192)] = 256
    random_seed: Optional[Annotated[int, Field(ge=0, le=2**32 - 1)]] = None
    # progress_callback not validated (Callable, Pydantic skips)


class TriangleCountInput(BaseModel):
    top_k: Annotated[int, Field(ge=0, le=1_000_000)] = 10000


class SCCInput(BaseModel):
    top_k: Annotated[int, Field(ge=0, le=1_000_000)] = 10000


class KCoreInput(BaseModel):
    top_k: Annotated[int, Field(ge=0, le=1_000_000)] = 10000
```

All four exported from `iris_vector_graph.__init__` (matches the v1.97.0 + v1.98.0 export
pattern — 14 input models total now).

---

### 5. `IRISGraphEngine` engine method additions

5 new public methods on `iris_vector_graph/engine.py`:

```python
def leiden_communities(
    self,
    max_levels: int = 10,
    gamma: float = 1.0,
    tol: float = 1e-4,
    top_k: int = 10000,
    mem_budget_mb: int = 256,
    random_seed: Optional[int] = None,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> List[Dict[str, Any]]: ...

def triangle_count(
    self,
    top_k: int = 10000,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> List[Dict[str, Any]]: ...

def strongly_connected_components(
    self,
    top_k: int = 10000,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> List[Dict[str, Any]]: ...

def k_core(
    self,
    top_k: int = 10000,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> List[Dict[str, Any]]: ...

def get_community_warnings(self, max_entries: int = 50) -> List[Dict[str, Any]]:
    """Read ^IVG.warnings('communities', ...) — operations log."""
    ...
```

All five route through `self._store.execute_*`. Engine-level responsibilities:
- Pydantic validation (raises `ValueError` on bad input)
- `RuntimeWarning` when `top_k=0` and `engine.get_node_count() > 100_000`
- `NotImplementedError` when `self._store.capabilities()[<algo>] is False`
- Convert `IVGResult` → `list[dict]` per FR-006/008/009/010 result shapes
- Unwrap trailing `_meta` row into separate dict (Leiden only) per FR-021

---

### 6. Cypher procedure surface (`iris_vector_graph/cypher/translator.py`)

4 new procedure handlers (xfail until Bug S resolved per FR-014):

```python
def _translate_leiden(proc, context) -> None:
    """CALL ivg.leiden({maxLevels:10, gamma:1.0, randomSeed:42, topK:100}) YIELD node, community"""

def _translate_triangle_count(proc, context) -> None:
    """CALL ivg.triangleCount({topK:50}) YIELD node, triangles, lcc"""

def _translate_scc(proc, context) -> None:
    """CALL ivg.scc({topK:50}) YIELD node, component"""

def _translate_kcore(proc, context) -> None:
    """CALL ivg.kcore({topK:50}) YIELD node, coreness"""
```

Each generates a CTE with named columns matching the SQL function output:

```sql
WITH Leiden AS (
    SELECT j.node_id AS node, j.community, j.size
    FROM JSON_TABLE(
        Graph_KG.kg_Leiden(?, ?, ?, ?, ?, ?, ?),
        '$[*]' COLUMNS(
            node_id VARCHAR(256) PATH '$.id',
            community INTEGER PATH '$.community',
            size INTEGER PATH '$.size'
        )
    ) j
)
SELECT ... FROM Leiden ...
```

This requires 4 new `CREATE OR REPLACE FUNCTION` DDL entries in
`schema.py::get_procedures_sql_list()` — `kg_Leiden`, `kg_TriangleCount`, `kg_SCC`,
`kg_KCore`. Pattern matches existing `kg_PPR` / `kg_DegreeCentrality` / `kg_Betweenness`
DDLs (LANGUAGE OBJECTSCRIPT body that calls `##class()`). Bug S will block these at
runtime (same as spec 162 Cypher path) — that's expected per FR-014, e2e tests are
xfail-marked.

CTE alias allowlist (`translator.py:3463`) gains 4 new entries:
```python
or alias_name in ("VecSearch", "BM25", "PPR", "IVF_SEARCH",
                  "DegCent", "Betweenness", "Closeness", "Eigenvector",
                  "Leiden", "TriangleCount", "SCC", "KCore")
```

---

### 7. Map parameter validation (FR-015)

Translator's procedure-call map validator gains entries for the 4 new procedures.
`weighted` reserved for Phase 2 forward-compat:

```python
CENTRALITY_ALLOWED_KEYS  # spec 162 — already exists
COMMUNITY_ALLOWED_KEYS = {
    "ivg.leiden":         {"maxLevels", "gamma", "tol", "topK", "memBudgetMB", "randomSeed"},
    "ivg.triangleCount":  {"topK"},
    "ivg.scc":            {"topK"},
    "ivg.kcore":          {"topK"},
}

def _validate_community_proc_map(proc_name, map_keys):
    allowed = COMMUNITY_ALLOWED_KEYS.get(proc_name, set())
    unknown = set(map_keys) - allowed
    if unknown:
        raise ValueError(
            f"Unknown parameters for {proc_name}: {sorted(unknown)}. "
            f"Allowed: {sorted(allowed)}"
        )
```

Per FR-015: passing `weighted: true` to any community procedure is rejected with a
clear error message in v1; Phase 2 will add it non-breakingly (Cypher map syntax is
forward-extensible).

---

### 8. SQL function DDLs (FR-014)

4 new entries in `iris_vector_graph/schema.py::get_procedures_sql_list()`:

```python
f"""
CREATE OR REPLACE FUNCTION {table_schema}.kg_Leiden(
  maxLevels INT DEFAULT 10,
  gamma DOUBLE DEFAULT 1.0,
  tol DOUBLE DEFAULT 0.0001,
  topK INT DEFAULT 10000,
  memBudgetMB INT DEFAULT 256,
  randomSeed INT DEFAULT NULL,
  reserved INT DEFAULT 0
)
RETURNS VARCHAR(32000)
LANGUAGE OBJECTSCRIPT
{{
    set result = ##class(Graph.KG.Communities).LeidenJson(maxLevels, gamma, tol, topK, memBudgetMB, randomSeed)
    quit result
}}
""",
# ... + kg_TriangleCount, kg_SCC, kg_KCore
```

**Note**: The `Graph.KG.Communities` ObjectScript class is **deferred per FR-023**.
The DDL references it for forward-compat (when Bug S is fixed and we ship the
ObjectScript implementation, the SQL functions immediately work). In v1.99 the DDL
will be installed but the SQL functions will fail at runtime with `<CLASS DOES NOT
EXIST>` (Bug S) — exactly as in spec 162's xfail Cypher tests.

---

### 9. Result row shapes per algorithm

| Algorithm | Result columns | Row shape |
|---|---|---|
| Leiden | `["id", "community", "size"]` | `["node_id", 0, 42]` (`community` integer, `size` count) |
| Leiden (with skips) | trailing `["_meta", {...}]` | `["_meta", {"_approximate": True, "_skipped_levels": 2}]` |
| Triangle Count | `["id", "triangles", "lcc"]` | `["node_id", 5, 0.6667]` |
| SCC | `["id", "component", "size"]` | `["node_id", 0, 42]` |
| K-Core | `["id", "coreness"]` | `["node_id", 3]` |

---

## Validation Rules (cross-entity)

1. `gamma` must be `> 0`; typical range 0.1–10.0; values outside warned but accepted
2. `tol` must be `0 < tol < 1`; default 1e-4 matches networkx convention
3. `top_k=0` triggers `RuntimeWarning` in Python wrapper when `engine.get_node_count() > 100_000`
4. `mem_budget_mb` minimum 16 (below this Leiden hierarchy can't fit small graphs)
5. `random_seed` must be `None` or `0 <= seed <= 2**32 - 1` (Python `random.Random` constraint)
6. Empty graph returns empty result list (never errors)
7. Single-node graph returns single-row result with `community=0`/`component=0`/`coreness=0`/`triangles=0`

---

## State Transitions (Leiden iteration)

```
[Init]            ─── enumerate ^KG nodes ───→ [Adjacency built]
[Adjacency built] ─── Phase 1 local-move ────→ [Communities assigned (this level)]
[Communities]     ─── Phase 2 refinement ────→ [Refined communities]
[Refined]         ─── Phase 3 aggregation ───→ [Aggregate graph (level + 1)]
[Aggregate graph] ─── recurse Phase 1 ───────→ [Communities (next level)]
[Mid-iteration]   ─── ΔQ < tol or max_levels ─→ [Converged]
[Mid-iteration]   ─── mem_budget exceeded ───→ [Approximate result, ^IVG.warnings entry]
[Converged]       ─── post-process ──────────→ [Sort communities by size, remap to 0..K-1]
[Post-processed]  ─── return ────────────────→ [IVGResult with rows + optional _meta]
```

Python's GC handles cleanup of intermediate adjacency dicts at function return; no
process-private global cleanup needed.

---

## Comparison to Spec 162

| Aspect | Spec 162 (Centrality) | Spec 163 (Communities) |
|---|---|---|
| Algorithms | 4 (Degree, Betweenness, Closeness, Eigenvector) | 4 (Leiden, Triangle, SCC, K-Core) |
| Production path | gref bypass via Native API | gref bypass via Native API (same pattern) |
| ObjectScript ClassMethods | Skeleton only (T024 DegreeCentralityJson works) | Deferred entirely (FR-023) |
| Cypher CALL | xfail (Bug S) | xfail (Bug S — single coordinated unblock) |
| networkx parity | Pearson > 0.85 (4 algorithms, spec 162 v1.98.0) | ARI > 0.85 (Leiden), Pearson > 0.95 (Triangle), exact set-equality (SCC), exact per-node match (K-Core) |
| GraphStore protocol additions | 4 methods + 4 capability keys | 4 methods + 4 capability keys |
| Pydantic input models | 4 (DegreeCentralityInput, etc.) | 4 (LeidenInput, etc.) |
| `^IVG.warnings` namespace | `("centrality", ...)` | `("communities", ...)` |
| FR count | 29 | 23 |
| Algorithm complexity | Brandes is the hardest (well-defined) | Leiden 3-phase is the hardest (more code) |
| Estimated lines of Python | ~400 | ~600 (Leiden ~300, Triangle ~80, SCC ~120, K-Core ~80) |
