# Plan 194 — README Rewrite

**Branch**: `194-readme-rewrite` | **Date**: 2026-06-06 | **Spec**: [spec.md](spec.md)

## Technical Context

- **Library**: `iris-vector-graph` v2.0.0
- **PyPI name**: `iris-vector-graph`
- **Docker**: `docker-compose.yml` starts `iris_vector_graph` container on port 1972 / portal 52773
- **Existing docs**: `docs/USER_GUIDE.md`, `docs/ADMIN_GUIDE.md`, `docs/ADMIN_API.md`, `docs/performance/BENCHMARKS.md`, `docs/performance/GRAPH_ALGORITHMS.md`
- **Architecture diagram**: exists in current README — accurate, keep verbatim
- **No NEEDS CLARIFICATION items** — all grounded against live files

## Constitution Check

| Principle | Status | Notes |
|-----------|--------|-------|
| I. Library-First | ✅ | Docs change only |
| II. Compatibility-First | ✅ | No API changes |
| III. Test-First | ✅ | test_194_readme.py written before README |
| IV. IRIS containers | ✅ | docker-compose uses `iris_vector_graph`, port 1972 |
| V. Grounding Rule | ✅ | All facts verified: pyproject.toml, docker-compose.yml, benchmark_results.md |

## Design Decisions

### 1. Changelog extraction
All version entries move from README into `CHANGELOG.md` (two inline blocks in current README,
lines ~958–1162 and ~1474–1766). `CHANGELOG.md` orders newest-first. README keeps one link.

### 2. README structure (hard cap 350 lines)

```
Badges + one-liner              ~5 lines
Getting Started (3 steps)      ~45 lines
Feature Matrix table           ~30 lines
Performance headline tables    ~25 lines
Architecture diagram           ~55 lines
Documentation links            ~20 lines
License + Changelog link        ~5 lines
                        Total  ~185 lines + whitespace ≈ 220
```

### 3. Feature matrix
Single table: Feature / Notes. Covers Cypher, temporal edges, vector search (HNSW/IVF/PLAID),
BM25, graph analytics, shortest path, FHIR bridge, bulk loader, Bolt protocol, NKG fast-path.

### 4. Performance numbers (post-Spec 193, accurate)
- 1-hop neighbor lookup: ~0.4ms
- NKG fast-path `[*1..N]`: 4.9–13.4x faster than SQL translation (hops 2–5)
- IC3 2-hop with LIMIT: 1.2ms, 3.5x faster than GES
- IC13 shortest path (SF10): 2.1–3.2ms
- Vector search HNSW (768-dim): 1.7ms
- Link to `docs/performance/BENCHMARKS.md` for full methodology

### 5. Dropped sections
Interactive Demo, Compliance/HIPAA boilerplate, duplicate Quick Start,
inline temporal/vector/Cypher code walls, all version changelog entries.

## Test Plan

- **T194-01**: `wc -l README.md` ≤ 350
- **T194-02**: `CHANGELOG.md` exists, contains ≥ 50 version entries
- **T194-03**: `tests/unit/test_194_readme.py` — line count, no broken doc links, key sections present
- **T194-04**: Manual render check on GitHub (tables, no raw HTML)
- **T194-05**: Manual: Getting Started code runs against `ivg-iris` container

## Implementation Order

1. Write `tests/unit/test_194_readme.py` (test-first)
2. Extract changelog → `CHANGELOG.md`
3. Write new `README.md`
4. Run tests, fix until green
5. Commit, merge to main
