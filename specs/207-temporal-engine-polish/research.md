# Research: IVG Temporal Engine Polish (207)

## A13 — InsertEdge mode parameter

**Decision**: Add `mode As %String = ""` parameter to `InsertEdge` after the
existing `upsert` boolean. When `mode=""`, fall back to boolean upsert logic
(backward compat). `mode="skip"` → return early if exists. `mode="insert"` →
overwrite tout, merge edgeprop (current upsert=0). `mode="update"` → overwrite
tout AND kill+rewrite all edgeprop entries.

**Rationale**: The `upsert` boolean has two states but callers need three:
insert (fail/overwrite on collision), skip, and true update. Adding `mode` as
the canonical parameter while keeping `upsert` working avoids any breaking
change.

**Key implementation detail**: `mode="update"` must `Kill ^KG("edgeprop",
timestamp, source, predicate, target)` before re-writing attributes, otherwise
stale keys from prior writes survive.

**Python side**: `create_edge_temporal()` adds `mode: str = ""` parameter,
passed through to `write_temporal_edge()` and then to `InsertEdge`. The store
layer `write_temporal_edge` passes `mode` as an extra arg.

**Alternatives considered**: Separate `update_edge_temporal()` method — rejected
(callers need atomic insert-or-update; a separate method requires pre-existence
checks). New `upsert=2` integer — rejected (confusing; string enum is cleaner).

## A11 — bulk_delete_nodes error handling + dynamic chunking

**Decision**: Return a `DeleteResult(deleted, failed)` namedtuple with
`__int__ = deleted` for soft backward compat. Chunk batches dynamically:
compute max nodes per batch as `_IRIS_MAX_STMT_LEN // (avg_id_len + 3)` where
`_IRIS_MAX_STMT_LEN = 16384` (conservative; IRIS limit is ~32 KB). If a batch
fails, increment `failed` by `len(batch)` and continue (do not abort the entire
operation).

**Rationale**: The current fixed `batch_size=200` can still exceed the limit
with long IDs. SQLCODE -202 is a statement-length error; chunking against ID
length prevents it without requiring callers to tune `batch_size`.

**Soft backward compat**: `DeleteResult.__int__` returns `deleted`, so
`if bulk_delete_nodes(...) > 0:` and `count = bulk_delete_nodes(...)` still
work. Callers wanting the failure count use `result.failed`.

**Alternatives considered**: Raise on first batch failure — rejected (callers
may want partial success; the old silent-swallow is the precedent we're
improving, not eliminating). Return only a tuple — rejected (would break
existing `int`-using callers).

## A10 — BulkDeleteAdjacency

**Decision**: Add `ClassMethod BulkDeleteAdjacency(nodeIdsJSON As %String) As %Integer`
to `Graph.KG.EdgeScan`. Parse JSON array of node IDs. For each node, kill
`^KG("out", 0, node)`, `^KG("in", 0, *, *, node)` (requires walking in
reverse), and `^KG("deg", node)`. Return count of nodes processed.

**Key implementation detail**: `^KG("in", 0, target, pred, source)` — to remove
all "in" entries for a deleted source node, must walk `^KG("in", 0)` looking for
entries where the innermost subscript equals the deleted node. This is O(edges)
not O(nodes). Alternative: only delete `^KG("in", 0, deletedNode)` (which is
the in-adjacency for the deleted node as a target). For deletions, we want to
remove: (1) all "out" edges where the node is source, (2) all "in" entries where
the node is target, (3) the "deg" counter. Entries where the node is the source
of someone else's "in" record — those are `^KG("in", 0, otherTarget, pred, deletedNode)`.
These are harder to walk without an index. Decision: kill `^KG("out", 0, node)`,
`^KG("in", 0, node)` (node as target), and `^KG("deg", node)` — leaving
dangling in-refs where the node was source. This is consistent with the SQL-side
split DELETE semantics and is clearly documented.

**Alternatives considered**: Full reverse-index walk — O(edges), too slow for
bulk delete. Leave "in" entries entirely — inconsistent; chosen approach is the
same partial cleanup the SQL split-DELETE does.

## A8.1 — TemporalIndexMS promotion

**Decision**: `TemporalIndexMS.cls` already exists but is marked "test only —
never call from production". Remove that restriction; add `BUCKET` constant
alias so ms-mode callers use the same API as seconds-mode. Add Python wrapper
`create_edge_temporal_ms()` that calls `TemporalIndexMS.InsertEdge` instead of
`TemporalIndex.InsertEdge`, or expose a `cls_name` parameter on the store
method. Simplest: add a `temporal_class` parameter to `write_temporal_edge()`
defaulting to `"Graph.KG.TemporalIndex"`.

**Rationale**: The subclass already exists and works. The "test only" label is
the only barrier. Rather than a `bucket_width` per-call parameter (which would
require plumbing through every method), promoting the existing subclass is the
minimal change.

**Alternatives considered**: `bucket_width` parameter on all methods — more
flexible but invasive (every classmethod needs it). Two separate global classes
(`TemporalIndex` + `TemporalIndexMS`) — chosen; keeps them independently
testable.

## A8.2 — GetVelocity/FindBursts now_ts parameter

**Decision**: Add `nowTs As %Integer = 0` parameter to both `GetVelocity` and
`FindBursts`. When `nowTs = 0`, use `$ZH`-based seconds (existing behaviour).
When `nowTs > 0`, use `nowTs` directly as the epoch value for window arithmetic.
Python wrappers `get_edge_velocity()` and (if exposed) `find_bursts()` gain a
`now_ts: int = 0` parameter.

**Rationale**: The bug is: `now` is computed in seconds (`$ZH`-derived), but
bucket arithmetic uses `tBucketDiv = 300000` for ms mode, so `startBucket =
(now_seconds - 300) // 300000` ≈ 0. Real ms-mode edges have `bucket ~= 6e6`,
so the window `[0, 6]` contains nothing. Passing `now_ts=1_800_000_000_000`
(current epoch in ms) gives `startBucket ~= 5_999_999`, which is in the right
range.

**Alternatives considered**: Auto-detect unit from `TSUNIT` parameter — would
require subclass call semantics; complex. Let caller compute window buckets
directly — possible but forces every ms caller to understand bucket arithmetic.
`nowTs` parameter is the minimal, clean fix.
