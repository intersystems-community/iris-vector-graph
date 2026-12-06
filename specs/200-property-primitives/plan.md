# Implementation Plan: Property-Side Read Primitives

**Branch**: `200-property-primitives` | **Date**: 2026-07-29 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `/specs/200-property-primitives/spec.md`

## Summary

Add 9 property-side read primitives to `IRISGraphEngine` that scan the `rdf_props` EAV table
directly using single-table SQL (TOP n, no JOIN, no FETCH FIRST). Mirrors the existing
label-side scan pattern (`get_node_ids_by_label`). Primary consumer is ConsumerC `eav.py`, which
can be deleted once these are available in ivg 2.5.0.

**Status**: Implementation complete. Branch `200-property-primitives` has all code committed.
This plan documents the as-built architecture retroactively to satisfy the speckit process.

## Technical Context

**Language/Version**: Python 3.10+ (3.13 verified)
**Primary Dependencies**: `intersystems-iris>=1.0.0`, `iris-embedded-python-wrapper>=0.5.20`
**Storage**: InterSystems IRIS — `Graph_KG.rdf_props` (EAV), `Graph_KG.nodes`
**Testing**: pytest 7.4+, iris-devtester>=1.18.1
**Target Platform**: IRIS Community (ivg-iris) and Enterprise (ivg-iris-enterprise) containers
**Performance Goals**: Single-table scans — no JOIN overhead; TOP n limits result set at DB layer
**Constraints**: No FETCH FIRST (IRIS AI build SIGSEGV); no JOIN (avoids %qaqpre compiler path); TOP 0 footgun avoided by treating non-positive limit as unlimited

## Constitution Check

**Principle IV gate (IRIS-backend features)**:

- [x] Dedicated named container: `ivg-iris` (community, port 21972) and `ivg-iris-enterprise` (port 31972)
- [x] E2E test phase: `TestPropertyPrimitivesIntegration` — 15 tests against live ivg-iris container
- [x] `SKIP_IRIS_TESTS` defaults to `"false"` in `test_property_primitives.py`
- [x] No hardcoded IRIS ports in production code; test fixtures use `iris_connection` fixture from `iris-devtester`

No constitution violations.

## Project Structure

### Documentation (this feature)

```text
specs/200-property-primitives/
├── plan.md              # This file
├── tasks.md             # Task breakdown
└── checklists/
    └── requirements.md  # Spec quality checklist
```

### Source Code

```text
iris_vector_graph/
├── _engine/
│   └── nodes_edges.py   # 9 new methods added here (after get_nodes_by_label)
└── engine.py            # Facade — inherits all 9 methods via NodeEdgeMixin

tests/unit/
└── test_property_primitives.py   # 32 unit + 15 integration tests
```

## Architecture Decisions

### Single-table SQL, not Cypher

The Cypher translator compiles `MATCH (n) WHERE n.key = val` to a multi-table JOIN against
`rdf_props` and `rdf_labels`. For primitives 3-9 (LIKE scans, $PIECE extraction, value-only
projections, pair scans), no Cypher equivalent exists. For primitives 1-2, a single-table
`rdf_props` scan is structurally simpler and avoids the JOIN path entirely. This follows the
same rationale as the existing `get_node_ids_by_label` bypass (added in spec-088).

### TOP n, never FETCH FIRST

`FETCH FIRST n ROWS ONLY` SIGSEGVs on IRIS AI builds (an IRIS defect report, fixed in ivg 2.4.3 for the
translator). All new primitives use `TOP n` exclusively. Non-positive limit → no clause emitted
(avoids `TOP 0` which would return zero rows instead of unlimited).

### `replace_multivalued_property` removed

`rdf_props` has `PRIMARY KEY (s, key)` — one value per (subject, key) is enforced at the schema
level. A replace-multivalued primitive is impossible; any attempt raises a unique constraint error.
Removed from scope.

### `kg_NEIGHBORS` unchanged

`kg_NEIGHBORS` correctly uses `execute_cypher` → Cypher translator → SQL JOIN. The %qaqpre JOIN
fault that affected one instance was caused by stale IRISLIB (instance-specific, now fixed).
`kg_NEIGHBORS` is not a property primitive and is not touched.

## Phases

### Phase 1 — Core property key/value scan (US1 + US2)

`get_node_ids_by_property` and `get_nodes_by_property`. These are the most-used primitives and
the foundation for all consumer migration.

### Phase 2 — Pair and value scans (US3 + US4)

`get_property_pairs`, `get_property_values`, `property_value_exists`, `get_property_pairs_like`,
`count_subjects_with_property`. All single-table, covers all bulk scan patterns.

### Phase 3 — Utility and JSON extraction (US5 + US6)

`get_json_field_values` (IRIS `$PIECE` extraction) and `get_node_ids_like` (nodes table scan).

### Phase 4 — Integration tests

`TestPropertyPrimitivesIntegration` against live ivg-iris container. Phase gate: all 15 must pass.

### Phase 5 — Version bump and changelog

`pyproject.toml` version → 2.5.0; `CHANGELOG.md` entry documenting all 9 primitives.
