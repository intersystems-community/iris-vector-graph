# Implementation Plan: IVG Temporal Engine Gaps

**Branch**: `205-temporal-engine-gaps` | **Date**: 2026-09-01
**Spec**: [spec.md](./spec.md)

## Summary

Seven targeted fixes to `Graph.KG.TemporalIndex` (ObjectScript) and the
`iris_vector_graph` Python engine layer. P1 items fix data-corruption bugs and
a silent performance regression; P2/P3 items close usability gaps that blocked
the ConsumerA spec 028 direct-global elimination. All changes are
backward-compatible: every new parameter has a default that preserves existing
behavior exactly.

## Technical Context

**Language/Version**: Python 3.10+ (3.13 verified); ObjectScript (IRIS 2024.1+)  
**Primary Dependencies**: `intersystems-irispython` (DBAPI); `iris-devtester>=1.14.0`; `pytest>=7.4.0`  
**Storage**: `^KG` globals via `Graph.KG.TemporalIndex`; `IRISGraphStore._call_classmethod` bridge  
**Testing**: pytest + live `ivg-iris-enterprise` container (port 31972, namespace USER)  
**Target Platform**: IRIS 2024.1+ (enterprise container for all tests per memory rule)  
**Project Type**: Single library  
**Performance Goals**: PurgeRawBefore 10M edges / 50% in-window < 60s; 225k bulk ingest < 60s  
**Constraints**: All new parameters default-compatible; no schema changes; not thread-safe

## Constitution Check

**Principle III (Test-First)**: Tests written before implementation, per phase.
E2E test per user story is the phase gate.

**Principle IV gate (IRIS-backend)**:

- [x] Named container `ivg-iris-enterprise` managed by `iris-devtester`
- [x] Explicit E2E test phase per user story (not deferred to polish)
- [x] `SKIP_IRIS_TESTS` defaults to `"false"` in all new test files
- [x] No hardcoded IRIS ports — uses `IVG_PORT` env var / registry defaults

**Principle II (Compatibility-First)**: All new params have backward-compatible
defaults. `tsStart=0` is byte-identical to v2.8.0 for existing callers.

## Project Structure

### Documentation (this feature)

```text
specs/205-temporal-engine-gaps/
├── plan.md              # This file
├── research.md          # Phase 0 output
├── data-model.md        # Phase 1 output
├── quickstart.md        # Phase 1 output
├── contracts/
│   ├── objectscript.md  # Phase 1 output
│   └── python.md        # Phase 1 output
└── tasks.md             # Phase 2 output (speckit.tasks)
```

### Source Code (repository root)

```text
iris_src/src/Graph/KG/
├── TemporalIndex.cls        # A1 PurgeRawBefore tsStart, A2 BulkInsert sri,
│                            #   A4 PurgeBefore bucket guard, A5 docs,
│                            #   A6 GetDistinctCount/QueryWindow source="",
│                            #   A7 QueryWindowInbound docstring
├── TemporalIndexMS.cls      # unchanged (test subclass for TSUNIT="ms")

iris_vector_graph/
├── _engine/
│   ├── temporal.py          # A1 purge_raw_before(tsStart), A3 _in_bulk_load
│   │                        #   check, A5 docstrings, A6 get_distinct_count,
│   │                        #   A7 get_edges_in_window(direction="in") docstring
│   ├── nodes_edges.py       # A3 _in_bulk_load flag set/clear in bulk_load_session
├── stores/
│   └── iris_sql_store.py    # A1 purge_raw_before(tsStart, tsEnd)
tests/
├── unit/
│   └── test_temporal_engine_gaps.py   # new (spec 205 unit tests)
└── integration/
    └── test_temporal_engine_gaps_e2e.py  # new (spec 205 e2e tests)
```

**Structure Decision**: Single library, extending existing patterns. New test
files named `test_temporal_engine_gaps.py` / `_e2e.py` to keep spec 205 tests
separate from spec 204 tests.

## Complexity Tracking

No constitution violations. All items are backward-compatible extensions to
existing methods in existing files.
