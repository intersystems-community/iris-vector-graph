# Python Contracts: IVG Temporal Engine Gaps (Spec 205)

---

## PurgeResult namedtuple (`iris_vector_graph/_engine/temporal.py`)

```python
from typing import NamedTuple

class PurgeResult(NamedTuple):
    deleted: int
    skipped: int

    def __int__(self) -> int:
        """Backward-compat: int(result) == result.deleted."""
        return self.deleted
```

---

## TemporalMixin.purge_raw_before

```python
def purge_raw_before(self, ts_end: int, ts_start: int = 0) -> PurgeResult:
    """Delete raw temporal edges in [ts_start, ts_end). Preserves aggregates.

    ts_start=0 (default): byte-identical to v2.8.0 behavior (all edges
    before ts_end are deleted; skipped count is always 0 for ts_start=0).

    Returns PurgeResult(deleted, skipped). int(result) == result.deleted
    for backward-compatible callers.
    """
```

**Store signature** (`IRISGraphStore.purge_raw_before`):

```python
def purge_raw_before(self, ts_end: int, ts_start: int = 0) -> PurgeResult:
    raw = self._call_classmethod(
        "Graph.KG.TemporalIndex", "PurgeRawBefore", str(ts_end), str(ts_start)
    )
    deleted, _, skipped = str(raw).partition(":")
    return PurgeResult(int(deleted), int(skipped) if skipped else 0)
```

---

## TemporalMixin.get_distinct_count

```python
def get_distinct_count(
    self,
    source: str,
    predicate: str,
    ts_start: int,
    ts_end: int,
) -> int:
    """Count distinct target nodes for source+predicate in a time window.

    When source="" (empty string), counts across ALL sources for the given
    predicate (or all predicates when predicate="" also). Uses HLL sketch
    merge; ~26% error rate.
    """
```

---

## TemporalMixin.get_edges_in_window

```python
def get_edges_in_window(
    self,
    source: str = "",
    predicate: str = "",
    start: int = 0,
    end: int = 0,
    direction: str = "out",
) -> list:
    """Return edges in a time window.

    direction="in" queries inbound edges (QueryWindowInbound).
    WARNING: Edges written with suppress_reverse_index=True are NOT visible
    when direction="in". Those edges have no ^KG("tin") entry by design.
    Callers mixing suppressed and non-suppressed writes will see only
    non-suppressed edges in inbound queries.
    """
```

---

## NodesEdgesMixin.bulk_load_session

```python
@contextmanager
def bulk_load_session(self, max_retries: int = 3, rebuild_indexes: bool = True,
                      incremental: bool = True):
    """Context manager for bulk load operations.

    While the session is active, any call to bulk_create_edges() or
    bulk_create_nodes() with auto_sync=True (explicit or default) will have
    the sync suppressed. A DEBUG-level log message is emitted per suppressed
    call. One sync runs at session exit if any data was added.

    This prevents the per-batch BuildKG+BuildNKG+Build2HopStats cost that
    would otherwise fire on every bulk_create_edges call inside the session.
    """
```

---

## IRISGraphEngine._in_bulk_load

```python
class IRISGraphEngine:
    _in_bulk_load: bool = False
    # Set True on bulk_load_session entry, False in finally before teardown sync.
    # Single-threaded assumption — not protected against concurrent access.
```

---

## TemporalMixin.intern_label_set

```python
def intern_label_set(self, attrs: dict) -> str:
    """Canonicalize, hash, and intern an attribute dict. Returns SHA1 hex hash.

    Type fidelity: numeric values intern as numbers, booleans as booleans,
    nulls as null. {"port": 1972} resolves as integer 1972, not "1972".

    ^KG("labelset") is append-only and never touched by purge operations.
    Interned label sets outlive raw edges and aggregate data — safe for
    long-term retention scenarios (e.g., 13-month aggregate windows).
    """
```
