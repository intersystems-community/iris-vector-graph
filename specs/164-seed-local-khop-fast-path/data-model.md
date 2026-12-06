# Data Model: Seed-Local K-Hop Fast Path

**Spec**: 164-seed-local-khop-fast-path
**Phase**: 1 (Design & Contracts)
**Date**: 2026-05-29

This feature reads from existing storage (`^NKG` integer index from spec 028, `^KG` string-keyed adjacency from spec 022) and adds **one new piece of state**: a per-process module-level flag for warning emission.

---

## Reads (existing storage — no schema changes)

### `^NKG` integer index (read by primary fast path)

| Subscript | Value | Used by |
|---|---|---|
| `^NKG("$NI", node_id)` | `idx` (positive integer) | seed lookup `sIdx = $Get(^NKG("$NI", seedId))`; FR-164-008 staleness signal |
| `^NKG("$ND", idx)` | `node_id` (string) | result emission — convert dst `oIdx` back to user-facing string |
| `^NKG("$LI", predicate)` | `pred_idx` | predicate filter — `negP = -(pred_idx + 1)` |
| `^NKG(-1, sIdx, negP, oIdx)` | `weight` (typically 1) | the hot loop — `$Order` over outbound edges |
| `^NKG("$meta", "version")` | int (incremented each `BuildNKG`) | NOT directly read by this spec; checked by upstream `_nkg_dirty` only |

### `^KG` string-keyed adjacency (read by fallback path FR-164-008)

| Subscript | Value | Used by |
|---|---|---|
| `^KG("out", 0, srcId, predicate, dstId)` | `weight` | fallback when `^NKG("$NI", seedId)` is empty |

---

## New state (this spec)

### Process-private dedup global

```
^||khop_seen(oIdx)      = 1     ; fast path (^NKG-keyed integer dedup)
^||khop_seen_id(nodeId) = 1     ; ^KG fallback (string-keyed dedup, round-2 Q3)
```

- Scope: process-private (cleared by IRIS at process end)
- Lifetime: cleared at method entry via `Kill ^||khop_seen, ^||khop_seen_id, ^||khop_result`
- Purpose: dedup destinations across multiple predicates (`predicate=""` case per FR-164-003) and across BFS layers (hop 1 → hop 2)
- **Why two variants**: the `^NKG` fast path operates on integer indices (`oIdx`) so dedup keys are ints; the `^KG` fallback path (FR-164-008) walks string-keyed adjacency directly, so dedup keys are full string `nodeId`s. Both paths emit identical JSON output schema (round-2 Q3) — only the dedup key type differs internally.

### Process-private result accumulator

```
^||khop_result(idx) = JSON_OBJECT_STRING
```

- Scope: process-private
- Lifetime: built within method, serialized to single JSON array string, killed before return
- Format: ordered numerically by insertion order (BFS layer + `^NKG` subscript order per Q1 clarification)

### Python module-level flag

```python
# iris_vector_graph/stores/_khop_state.py
_khop_nkg_warning_emitted: bool = False

def reset_khop_warnings() -> None:
    """Test helper: re-arm the per-process warning flag."""
    global _khop_nkg_warning_emitted
    _khop_nkg_warning_emitted = False
```

- Scope: Python process (resets only on Python interpreter restart or via `reset_khop_warnings()`)
- Purpose: ensures `RuntimeWarning` for missing `^NKG` (FR-164-008) fires exactly once per Python process per Q3 clarification
- Mirror pattern of: `engine._nkg_dirty` at `engine.py:3389`

---

## Result shape

JSON array, ordered hops-ascending then `^NKG` subscript order within each hop (Q1 clarification):

```json
[
  {"node_id": "alice",   "hops": 1},
  {"node_id": "bob",     "hops": 1},
  {"node_id": "carol",   "hops": 1},
  {"node_id": "dave",    "hops": 2},
  {"node_id": "eve",     "hops": 2}
]
```

- `node_id`: string (resolved from `^NKG("$ND", oIdx)` for the fast path or `dstId` directly for the `^KG` fallback)
- `hops`: integer ∈ {1, 2} (matches the `hops` argument; `hops=0` returns `[]` per FR-164-004)

### Empty results

- `^NKG("$NI", seedId)` missing AND `^KG("out", 0, seedId)` empty → `[]`
- `hops=0` → `[]`
- `seedId` not found in any index → `[]`
- `predicate` provided but `^NKG("$LI", predicate)` missing → `[]`

### Capped results

- `maxResults > 0`: emission halts when `count == maxResults`. Last-emitted entry's `hops` may be 1 (cap reached during hop-1 expansion) or 2 (cap reached during hop-2 expansion).
- `maxResults = 0`: no cap (per FR-164-004 / Q5 clarification).

---

## Constraints

- **No `^NKG("q",...)` references** — that's spec 168 (NICHE-quantized embeddings, separate spec).
- **No edge weights in result** — `weight` from `^NKG(-1, sIdx, negP, oIdx)` is read implicitly via `$Data` checks; not surfaced to caller. Future spec may add a `with_weights=True` option.
- **No predicate label in result** — caller already knows the predicate (passed in or "all"). Adding it would bloat JSON for the common 1-pred case; deferred to a future spec if multi-predicate consumers ask.
