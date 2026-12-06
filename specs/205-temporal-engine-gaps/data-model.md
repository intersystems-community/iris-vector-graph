# Data Model: IVG Temporal Engine Gaps (Spec 205)

No new storage entities. All changes operate on existing `^KG` globals.

## Existing Globals (affected)

| Global | Key structure | Effect of spec 205 |
|--------|---------------|---------------------|
| `^KG("tout", ts, s, p, o)` | weight | A1: bounded by `[tsStart, tsEnd)`; A6: source="" scans all |
| `^KG("tin", ts, o, p, s)` | weight | A2: skip write when `"sri":1` |
| `^KG("tagg", b, s, p, metric)` | value | A4: bucket guard tested; A6: HLL merged across sources |
| `^KG("bucket", b, s)` | count | unchanged |
| `^KG("edgeprop", ts, s, p, o, key)` | value | A1: deleted with raw edges |
| `^KG("labelset", hash)` | canonical JSON | A5: confirmed append-only, never purged |

## New Python Type

```python
from typing import NamedTuple

class PurgeResult(NamedTuple):
    deleted: int
    skipped: int
```

Lives in `iris_vector_graph/_engine/temporal.py` (or imported from there).
Returned by `engine.purge_raw_before(ts_end, ts_start=0)`.

## New Engine Attribute

```python
class IRISGraphEngine:
    _in_bulk_load: bool = False  # set in bulk_load_session context manager
```

Single-threaded, not persisted. Set to `True` on context enter, `False`
in `finally` before teardown sync.

## Return Type Change: PurgeRawBefore

| | v2.8.0 | v2.9.0 (spec 205) |
|--|--------|-------------------|
| ObjectScript return | `%Integer` (deleted count) | `%String` `"{deleted}:{skipped}"` |
| Python return | `int` | `PurgeResult(deleted, skipped)` |

**Backward compatibility**: Callers that only use the integer value can do
`result.deleted` or `int(result)` (PurgeResult.deleted is the first field).
Callers that treated the result as a plain int will break — this is a minor
break documented in CHANGELOG. The spec notes `tsStart=0` default preserves
behavior; only the return type changes.

**Note**: If breaking the return type is unacceptable, consider making
`PurgeResult` behave as an int via `__int__` and `__index__`. Decision:
add `__int__` to `PurgeResult` returning `self.deleted` for
backward-compatibility.
