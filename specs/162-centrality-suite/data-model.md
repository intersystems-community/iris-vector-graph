# Data Model: Centrality Suite (Spec 162)

**Date**: 2026-05-27 | **For**: `specs/162-centrality-suite/plan.md`

---

## Entities

### 1. `Graph.KG.Centrality` (NEW ObjectScript class)

Pure ObjectScript over `^KG`. No instance state — class is `Extends %RegisteredObject` for
namespace consistency only; all methods are `ClassMethod`. Mirrors `Graph.KG.PageRank`.

```objectscript
Class Graph.KG.Centrality Extends %RegisteredObject [ SqlSchemaName = Graph_KG ]
```

**Public ClassMethods (no-progress path)**:
| Method | Returns |
|---|---|
| `DegreeCentralityJson(direction, predicate, topK)` | `%String` (JSON array) |
| `BetweennessJson(sampleSize, direction, maxHops, topK, memBudgetMB)` | `%String` (JSON array) |
| `ClosenessJson(formula, direction, maxHops, topK)` | `%String` (JSON array) |
| `EigenvectorJson(maxIter, tol, topK)` | `%String` (JSON array) |

**Public ClassMethods (progress-driven path, called by Python per-source loop)**:
| Method | Returns | Notes |
|---|---|---|
| `BetweennessInit(direction, memBudgetMB)` | `%String` (status JSON) | Sets up `^||BC.bc`, params |
| `BetweennessProcessSource(sourceId, maxHops)` | `%String` (per-source status JSON) | Forward BFS + reverse pass for one source |
| `BetweennessFinalize(topK, sampleSize, totalSources)` | `%String` (JSON array) | Sort `^||BC.bc`, apply Brandes-Pich correction, return top-K |
| `BetweennessCleanup()` | `%Status` | Kill `^||BC.*` and `^||CENT.*` |
| `ClosenessInit(formula, direction)` | `%String` | |
| `ClosenessProcessSource(sourceId, maxHops)` | `%String` | |
| `ClosenessFinalize(topK)` | `%String` | |
| `ClosenessCleanup()` | `%Status` | |
| `EigenvectorInit()` | `%String` | Initialize `x(v) = 1/n` |
| `EigenvectorProcessIteration(iterIdx)` | `%String` (`{"converged": bool, "maxDelta": float}`) | One power-iteration step |
| `EigenvectorFinalize(topK)` | `%String` | |
| `EigenvectorCleanup()` | `%Status` | |
| `GetCandidateSources(sampleSize, direction)` | `%String` (JSON array of node IDs) | Helper for Python-driven loop |

**Behavior contracts (all methods)**:
- Empty graph (no `^KG("deg")` entries) → return `"[]"` immediately
- Invalid input (non-numeric topK, etc.) → return `"[]"` (never throw)
- Process-private globals cleaned up on every exit path (success, error, OOM)
- Read-only on `^KG`; writes only to `^||*` (process-private) and `^IVG.warnings` (durable warning log)

---

### 2. `^||CENT` (process-private global, sort scratch)

Used by all four algorithms for descending-by-score sort. Lifetime: created in `Finalize`,
killed before result is returned.

```
^||CENT(-score, node_id) = ""        # negative score → ascending $Order = desc by score
```

Pattern verbatim from `PageRank.RunJson` lines 97-128.

---

### 3. `^||BC` (process-private, Brandes-only)

```
^||BC.bc(node_id)               = float    # accumulating BC score across all sources
^||BC.dist(node_id)             = int      # distance from current source (per-source)
^||BC.sigma(node_id)            = int      # # shortest paths to node from current source
^||BC.preds(node_id, pred_id)   = ""       # predecessors set (per-source)
^||BC.stack(idx)                = node_id  # BFS-order push stack (per-source)
^||BC.stackTop                  = int      # top index of stack
^||BC.delta(node_id)            = float    # dependency δ(v) during reverse pass
^||BC.budgetCount               = int      # subscript count est. for memBudgetMB check
^||BC.config(key)               = value    # direction, memBudgetMB, etc. (init-time params)
^||BC.skippedSources            = int      # count of sources skipped due to mem budget
```

**Lifetime**:
- `BetweennessInit` sets `^||BC.config(...)`, `^||BC.skippedSources = 0`, kills any stale state
- `BetweennessProcessSource` kills per-source globals (`dist`, `sigma`, `preds`, `stack`, `delta`, `budgetCount`) at start, runs forward + reverse passes
- `BetweennessFinalize` reads `^||BC.bc(*)` for sort; doesn't kill
- `BetweennessCleanup` kills entire `^||BC` tree

---

### 4. `^||CL` (process-private, Closeness-only)

```
^||CL.score(node_id)            = float    # accumulating harmonic sum (or classical sum)
^||CL.dist(node_id)             = int      # distance from current source (per-source)
^||CL.config(key)               = value    # formula, direction, maxHops
^||CL.nodeCount                 = int      # cached n for normalization
```

---

### 5. `^||EIG` (process-private, Eigenvector-only)

```
^||EIG.x(node_id)               = float    # current iteration's score vector
^||EIG.xnew(node_id)            = float    # next iteration's score vector
^||EIG.norm                     = float    # L2 norm for normalization
^||EIG.config(key)              = value    # maxIter, tol
```

---

### 6. `^IVG.warnings` (durable warning log, NEW global)

```
^IVG.warnings("centrality", $H, source_id) = "<reason string>"
^IVG.warnings("centrality", "_count")      = int    # total warnings ever logged
```

`$H` is `$Horolog` (date,seconds-since-midnight). Used by `BetweennessJson` /
`BetweennessProcessSource` to record memory-budget skips. New `engine.get_centrality_warnings()`
method (FR-028) reads the last 50 entries. Unbounded growth controlled by a future TTL
sweep — out of scope for v1.

---

### 7. `GraphStore` Protocol additions

`iris_vector_graph/store_protocol.py` gains 4 new methods:

```python
def execute_degree_centrality(
    self, direction: str, predicate: str, top_k: int
) -> IVGResult:
    """Returns IVGResult with columns ['id', 'score', 'degree']."""
    ...

def execute_betweenness(
    self,
    sample_size: int,
    direction: str,
    max_hops: int,
    top_k: int,
    mem_budget_mb: int,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> IVGResult:
    """Returns IVGResult with columns ['id', 'score']. May include trailing
    metadata row {'_approximate': True, '_skipped_sources': N}."""
    ...

def execute_closeness(
    self,
    formula: str,
    direction: str,
    max_hops: int,
    top_k: int,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> IVGResult:
    """Returns IVGResult with columns ['id', 'score']."""
    ...

def execute_eigenvector(
    self,
    max_iter: int,
    tol: float,
    top_k: int,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> IVGResult:
    """Returns IVGResult with columns ['id', 'score']."""
    ...
```

`capabilities()` dict gains 4 keys:
```python
{
    "degree_centrality": True,    # IRISGraphStore: True
    "betweenness": True,          # IRISGraphStore: True
    "closeness": True,            # IRISGraphStore: True
    "eigenvector": True,          # IRISGraphStore: True
}
```

For non-IRIS stores (`ArnoFjallStore`, `ArnoGlobalsStore`, `MockGraphStore`):
- May declare any subset as `True` to opt in
- Engine raises `NotImplementedError("Centrality.<algo> not supported by store <type>")`
  when caller invokes a method declared `False` (FR-014)

---

### 8. Pydantic input models in `_validate.py`

Following the existing `iris_vector_graph/_validate.py` pattern (e.g., `KHop2Input`,
`VectorSearchInput`):

```python
class DegreeCentralityInput(BaseModel):
    direction: Literal["out", "in", "both"] = "out"
    predicate: Optional[str] = None
    top_k: Annotated[int, Field(ge=0, le=1_000_000)] = 10000

class BetweennessInput(BaseModel):
    sample_size: Annotated[int, Field(ge=0, le=1_000_000)] = 0
    direction: Literal["out", "in", "both"] = "out"
    max_hops: Annotated[int, Field(ge=0, le=1000)] = 0
    top_k: Annotated[int, Field(ge=0, le=1_000_000)] = 10000
    mem_budget_mb: Annotated[int, Field(ge=16, le=8192)] = 256
    # progress_callback not validated — Pydantic skips Callable

class ClosenessInput(BaseModel):
    formula: Literal["harmonic", "classical"] = "harmonic"
    direction: Literal["out", "in", "both"] = "out"
    max_hops: Annotated[int, Field(ge=0, le=1000)] = 0
    top_k: Annotated[int, Field(ge=0, le=1_000_000)] = 10000

class EigenvectorInput(BaseModel):
    max_iter: Annotated[int, Field(ge=1, le=1000)] = 30
    tol: Annotated[float, Field(gt=0, lt=1.0)] = 1e-6
    top_k: Annotated[int, Field(ge=0, le=1_000_000)] = 10000
```

All four exported from `iris_vector_graph.__init__` (matches existing pattern for the
10 input models from v1.87.0).

---

### 9. `IRISGraphEngine` engine method additions

4 new public methods on `iris_vector_graph/engine.py`:

```python
def degree_centrality(
    self,
    direction: str = "out",
    predicate: Optional[str] = None,
    top_k: int = 10000,
) -> list[dict]: ...

def betweenness_centrality(
    self,
    sample_size: int = 0,
    direction: str = "out",
    max_hops: int = 0,
    top_k: int = 10000,
    mem_budget_mb: int = 256,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> list[dict]: ...

def closeness_centrality(
    self,
    formula: str = "harmonic",
    direction: str = "out",
    max_hops: int = 0,
    top_k: int = 10000,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> list[dict]: ...

def eigenvector_centrality(
    self,
    max_iter: int = 30,
    tol: float = 1e-6,
    top_k: int = 10000,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> list[dict]: ...

def get_centrality_warnings(self, max_entries: int = 50) -> list[dict]:
    """Read ^IVG.warnings('centrality', ...) — operations log."""
    ...
```

All five route through `self._store.execute_*`. When `progress_callback` is provided,
the wrapper uses the per-source iteration pattern from R3 (Python-driven loop).

---

### 10. Cypher procedure surface (`iris_vector_graph/cypher/translator.py`)

4 new procedure handlers:

```python
def _translate_degree_centrality(proc, context) -> None:
    """CALL ivg.degreeCentrality({direction: 'out', predicate: 'CITES', topK: 50})
       YIELD node, score, degree"""

def _translate_betweenness(proc, context) -> None:
    """CALL ivg.betweenness({sampleSize: 100, direction: 'out', topK: 20})
       YIELD node, score"""

def _translate_closeness(proc, context) -> None:
    """CALL ivg.closeness({formula: 'harmonic', topK: 20})
       YIELD node, score"""

def _translate_eigenvector(proc, context) -> None:
    """CALL ivg.eigenvector({maxIter: 50, topK: 20})
       YIELD node, score"""
```

Each generates a CTE with named columns matching the ObjectScript JSON output:

```sql
WITH Centrality AS (
    SELECT id AS node, score
    FROM JSON_TABLE(
        Graph_KG.kg_Betweenness(?, ?, ?, ?, ?),  -- SqlProc wrapper
        '$[*]' COLUMNS(id VARCHAR(500) PATH '$.id', score DOUBLE PATH '$.score')
    )
)
SELECT ... FROM Centrality ...
```

This requires 4 new SqlProc wrappers in `Centrality.cls`:
- `kg_DegreeCentrality(direction, predicate, topK)` → wraps `DegreeCentralityJson`
- `kg_Betweenness(sampleSize, direction, maxHops, topK, memBudgetMB)` → wraps `BetweennessJson`
- `kg_Closeness(formula, direction, maxHops, topK)` → wraps `ClosenessJson`
- `kg_Eigenvector(maxIter, tol, topK)` → wraps `EigenvectorJson`

Pattern matches existing `kg_BM25` / `kg_IVF` / `kg_PPR` SqlProc wrappers.

---

### 11. Map parameter validation (FR-029)

The translator's procedure-call map parameter validator must reject unknown keys for these
4 new procedures. For `ivg.betweenness`, `weighted` is the explicit reserved key per FR-029.
Translator behavior:

```python
ALLOWED_KEYS = {
    "ivg.degreeCentrality": {"direction", "predicate", "topK"},
    "ivg.betweenness":      {"sampleSize", "direction", "maxHops", "topK", "memBudgetMB"},
    "ivg.closeness":        {"formula", "direction", "maxHops", "topK"},
    "ivg.eigenvector":      {"maxIter", "tol", "topK"},
}

def _validate_proc_map(proc_name, map_keys):
    unknown = set(map_keys) - ALLOWED_KEYS[proc_name]
    if unknown:
        raise CypherTranslationError(
            f"Unknown parameters for {proc_name}: {sorted(unknown)}. "
            f"Allowed: {sorted(ALLOWED_KEYS[proc_name])}"
        )
```

---

## Validation Rules (cross-entity)

1. `direction` parameter must be one of `out`, `in`, `both` (Pydantic + ObjectScript double-validate)
2. `formula` parameter must be one of `harmonic`, `classical` (Pydantic + ObjectScript)
3. `top_k=0` triggers `RuntimeWarning` in Python wrapper when `engine.get_node_count() > 100_000`
4. `mem_budget_mb` minimum 16 (below this Brandes can't fit even small graphs)
5. `tol` for Eigenvector must be `> 0` and `< 1.0`
6. `max_iter` for Eigenvector capped at 1000 (anything higher is a configuration error)

---

## State Transitions (Brandes per-source iteration)

```
[Init]      ─── BetweennessInit() ───→ [Ready: ^||BC.config set, ^||BC.bc empty]
[Ready]     ─── BetweennessProcessSource(s_1) ───→ [Mid-run: ^||BC.bc accumulating]
[Mid-run]   ─── BetweennessProcessSource(s_n) ───→ [Mid-run: ^||BC.bc accumulating]
[Mid-run]   ─── (skipped due to mem budget) ──── → [Mid-run: ^IVG.warnings entry, source skipped]
[Mid-run]   ─── BetweennessFinalize(topK) ───→ [Result: JSON returned]
[Mid-run]   ─── BetweennessCleanup() ─────────→ [Cleaned: ^||BC.* killed]
[Result]    ─── BetweennessCleanup() ─────────→ [Cleaned]
[*]         ─── exception ──────────────────→ [Cleaned via try/finally in Python wrapper]
```

The Python wrapper enforces `try/finally` calling `BetweennessCleanup` on every exit path
including exceptions, preventing process-private global leaks across requests.
