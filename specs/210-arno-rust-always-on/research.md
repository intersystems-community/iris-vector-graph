# Research: Arno Rust Always-On (Spec 210)

## Decision 1: Which globals to change

**Decision**: Change `^||ArnoAccel` → `^ArnoAccel` in `ArnoAccel.cls` for the
dllid and fid handles. Leave `^||ArnoKG.JSON` unchanged.

**Rationale**:

- `^||ArnoAccel("dllid")` and `^||ArnoAccel("fid", fn)` are the DLL handle and
  function ID table. These must be visible to all IRIS worker processes so every
  `classMethodValue()` call can invoke `$ZF(-5)`. Making them process-global
  (`^ArnoAccel`) fixes the cross-worker visibility.
- `^||ArnoKG.JSON` (graph JSON cache in `CacheGraphJson`) is intentionally
  process-private — each worker rebuilds the graph JSON from `^KG` on first
  use. This is correct behaviour; changing it is out of scope.
- `^ArnoKG` (non-`||`, used in `CacheGraphJson` lines 63-69) is already a
  persistent global — no change needed there.

**Risk**: `^ArnoAccel("dllid")` survives IRIS worker recycling but is cleared
on IRIS restart. Python auto-reload (FR-005/FR-006) handles the restart case.

## Decision 2: Python auto-reload strategy

**Decision**: Add `_reload_arno_if_needed(iris_obj)` helper in
`iris_sql_store.py` called from `_detect_arno()` and `_arno_call()`.

**Rationale**: After IRIS restart, `^ArnoAccel("dllid")` is cleared. Without
auto-reload, every call fails until the Python process restarts too. The helper:

1. Calls `ArnoAccel.IsAvailable()` — if true, no-op.
2. If false, looks up `IVG_ARNO_LIB` env var or default path `/usr/irissys/mgr/libarno_callout.so`.
3. Calls `ArnoAccel.Load(path)` — if it returns 1, continues; if 0, raises.

**Load path resolution order**:

1. `IVG_ARNO_LIB` env var (override)
2. `/tmp/libarno_tcp_209.so` — the path used by spec 208/209 TCP deploy tests
3. `/usr/irissys/mgr/libarno_callout.so` — production default

Actually: the correct path is whatever was last loaded. We don't have a
"last loaded path" stored. Simplest approach: store the path in
`^ArnoAccel("lib_path")` when `Load()` succeeds. Python reads that back and
uses it for reload.

**Alternative considered**: Store lib path in `_arno_lib_path` instance var on
`IRISGraphStore`. Rejected — doesn't survive across `_detect_arno()` calls on
fresh store instances.

## Decision 3: NKGAccelLoader — no change needed

**Decision**: `NKGAccelLoader.Capabilities()` doesn't need modification.

**Rationale**: Once `^ArnoAccel("dllid")` is persistent, `ArnoAccel.IsAvailable()`
correctly returns true from any worker. `Capabilities()` calls `IsAvailable()`
which reads `^ArnoAccel` — it just works.

## Decision 4: Scope of `^||ArnoAccel` rename

**Count**: 8 occurrences in `ArnoAccel.cls`:

- `Load()`: lines 14, 17, 19 (write dllid, write fid table, read initfid)
- `IsAvailable()`: lines 29, 31, 32 (check data, read dllid twice for version probe)
- `CallFn()`: lines 41, 43 (read dllid, read fid)

All 8 → `^ArnoAccel`. No other `.cls` files reference `^||ArnoAccel`.

## Verified facts

- `CacheGraphJson` uses `^ArnoKG` (not `^||`) — already persistent. No change.
- `^||ArnoKG` does NOT appear in `ArnoAccel.cls` — the graph JSON cache uses
  `^ArnoKG`. The spec comment about `^||ArnoKG.JSON` in the class docstring is
  outdated/inaccurate.
- `NKGAccel.cls` line 134: `Capabilities()` delegates to `NKGAccelLoader`.
- `NKGAccelLoader.cls` line 81: calls `ArnoAccel.IsAvailable()` — fixed by FR-001.
- Confirmed probe 2026-09-01: same-process Load+Capabilities → `rust_callout: true`.
