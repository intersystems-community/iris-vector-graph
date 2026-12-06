# Spec 222 — now_ts Parameter: Documentation for Historical Fixture Testing

**Feature Branch**: `222-now-ts-historical-testing`
**Created**: 2026-09-10
**Status**: Draft
**Priority**: P2 — doc-only; code already correct
**Type**: Doc gap

---

## Problem Statement

`get_edge_velocity()` and `find_burst_nodes()` compute time windows relative to
`time.time()` (current wall clock) unless `now_ts` is explicitly passed. When test
fixtures use historical timestamps (e.g., 2026-07-01 epoch = ~1751328000), the
window `[now - window_sec, now]` excludes all fixture data because `now` is 2026-09-10,
well past the fixture epoch.

**Source evidence:**

`temporal.py:217`:
```python
def get_edge_velocity(self, node_id: str, window_seconds: int = 300, ..., now_ts: int = 0) -> int:
```

`TemporalIndex.cls:282`:
```objectscript
Set now = $Select(nowTs > 0: nowTs,
    1: ##class(%SYSTEM.SQL).DATEDIFF("ss", "1970-01-01 00:00:00", $ZDateTime($ZTimeStamp, 3, 1)))
```

`now_ts=0` → wall clock. `now_ts > 0` → caller-supplied anchor. The parameter
**exists and works correctly** but is not mentioned in the `get_edge_velocity()`
docstring, not listed in `docs/USER_GUIDE.md`, and absent from `find_burst_nodes()`.

The `get_edges_in_window()` and `get_temporal_aggregate()` methods take explicit
`start`/`end` timestamps, so they are unaffected. Only velocity and burst detection
are implicitly time-anchored.

**Downstream impact** (confirmed ConsumerA): fixture tests that insert edges at
historical timestamps and then check `get_edge_velocity()` return 0 unless
`now_ts=fixture_epoch + window_sec` is passed. This is non-obvious and causes tests
to pass locally when run soon after data insertion but fail after a month.

---

## User Scenarios & Testing

### US-1 — Historical fixture in test

```python
FIXTURE_NOW = 1_751_328_000  # 2026-07-01T00:00:00Z
engine.create_edge_temporal("svc-auth", "CALLS", "svc-db",
                             timestamp=FIXTURE_NOW - 60, weight=1.0)
# Without now_ts: returns 0 because wall clock is months after fixture
velocity = engine.get_edge_velocity("svc-auth", window_seconds=300,
                                    now_ts=FIXTURE_NOW)
assert velocity == 1
```

**Acceptance criteria**:
1. `get_edge_velocity()` docstring documents `now_ts` parameter: "Unix timestamp to
   use as the current time. Default 0 = wall clock. Pass an explicit value when
   testing with historical fixture data."
2. `find_burst_nodes()` docstring similarly documents `now_ts`.
3. `docs/USER_GUIDE.md` §Temporal Graph has a "Testing with Historical Data" note.
4. A unit test demonstrates `now_ts` override (no container required — mock
   `classMethodValue` return).

---

## Functional Requirements

| ID      | Requirement |
| ------- | ----------- |
| FR-001  | `get_edge_velocity()` docstring documents `now_ts` with: default behavior, historical testing pattern, and example. |
| FR-002  | `find_burst_nodes()` signature adds `now_ts: int = 0` parameter (currently absent from Python wrapper) and passes it to `FindBursts` ObjectScript method. |
| FR-003  | `TemporalIndex.cls FindBursts` already accepts `nowTs` (`:294`); the Python wrapper (`temporal.py:224`) does not pass it. Add `now_ts` kwarg and pass it. |
| FR-004  | `docs/USER_GUIDE.md` §Temporal Graph: add "Testing with historical fixture data" subsection: explain `now_ts`, show the pattern. |
| FR-005  | Unit test: mock `classMethodValue`; assert `get_edge_velocity(..., now_ts=T)` passes `T` as the `nowTs` arg. |

---

## Implementation Notes

**FR-002/FR-003** — Python change in `temporal.py`:

```python
def find_burst_nodes(
    self, predicate: str = "", window_seconds: int = 300, threshold: int = 50,
    now_ts: int = 0,  # add this
) -> list:
    result = self._iris_obj().classMethodValue(
        "Graph.KG.TemporalIndex", "FindBursts", predicate, window_seconds, threshold,
        now_ts,  # add this
    )
    return json.loads(str(result))
```

No ObjectScript change — `FindBursts` already handles `nowTs` correctly.

**Backward compatibility**: `now_ts=0` is the existing default behavior; adding the
parameter is non-breaking.

---

## Success Criteria

- `find_burst_nodes(..., now_ts=T)` passes T to ObjectScript — unit test passes.
- `get_edge_velocity()` and `find_burst_nodes()` docstrings document `now_ts`.
- USER_GUIDE example for historical fixture testing is present.
- No behavior change for existing callers using default `now_ts=0`.
