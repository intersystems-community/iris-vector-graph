<!-- markdownlint-disable MD013 -->

# Implementation Plan: Canonical and JSON-sourced links in the FHIR graph

**Branch**: `232-fhir-canonical-links` | **Date**: 2026-09-23 | **Spec**: [spec.md](spec.md)
**Input**: `specs/232-fhir-canonical-links/spec.md`. Lands in 4.1.0 on top of 231.

## Summary

The FHIR graph gains edges from the repository's 73 canonical search columns, and
from a bounded JSON read of two link shapes (`Type.element`, `extension:<url>`).

- Canonicals resolve against a per-graph record of which live resource declares which
  `(url, version)`. An exact match, or a unique versionless match, gives an edge.
  Anything else gives an unresolved row with a named reason.
- `library` is split out of `depends-on` using the SearchParameter expression held
  in `SearchColumn.FHIRPath`.
- A definition's change re-resolves every referrer of its old and new url in the same
  batch transaction.
- A read-only report and `ivg fhir links` show every link's outcome.

All of this lives in `Graph.KG.FHIRGraph`, where 231's sync already runs. Python
validates arguments and forwards them.

## Technical Context

**Language/Version**: Python 3.10+ (`.venv` 3.11, 3.13 verified); ObjectScript on IRIS
2024.1+ (test image `irishealth:2026.3.0AI.113.0`)
**Primary Dependencies**: `intersystems-irispython` (DB-API + Native API), already
required. HS.FHIRServer tables are read by dynamic SQL only (231 convention). No new
dependency.
**Storage**:

- IRIS `Graph_KG`: new `fhir_definitions` and `fhir_canonical_refs`; `fhir_graphs`
  gains `json_links`; `fhir_unresolved.reason` widens to 32.
- Reads `HS_FHIRServer_Storage_Json.SearchColumn` (including `FHIRPath`) and the
  repository's search tables.

**Testing**: pytest. Unit tests (no IRIS) cover the grammar, the engine and the CLI.
Rule tests call the ObjectScript pure methods over TCP. E2E runs on
`ivg-iris-enterprise`, namespace `IVGFHIR`, and loads fixtures through
`HS.FHIRServer.Service.DispatchRequest`.
**Target Platform**: IRIS for Health / HealthShare namespaces that have a JsonAdvSQL R4
repository.
**Project Type**: single library (`iris_vector_graph/`, `iris_src/src/`).
**Performance Goals**:

- A sync batch of 200 keys with no definitional keys does no extra work beyond one
  canonical out-query per canonical column of each key's type.
- Resolving one reference is one indexed lookup on `fhir_definitions (graph_id, url)`.
- A JSON parse happens only for types with a link or split rule, or when an
  `extension:` entry exists.

**Constraints**:

- Everything happens inside the existing batch transaction (FR-008).
- 231 graphs with no canonicals are unchanged (FR-023, SC-003).
- No FHIRPath evaluator.
- Urls and versions compare on their first 220 characters, the index's `MAXLEN`
  with `TRUNCATE=1` (research R7).

**Scale/Scope**: CPG-sized IGs (hundreds of definitional resources) against patient
repositories of up to the demo scale and beyond. `extension:` walks are capped at
depth 64 and 10k matches per resource.

Every unknown was resolved by live probes and by reading the FHIR server source in
Perforce (`HS.FHIRServer.Storage.JsonAdvSQL.Indexer`). See [research.md](research.md)
R1 to R4 and R7.

## Constitution Check

_Gate before Phase 0; re-checked after Phase 1 design (below)._

| Principle                              | Status | How                                                                                                                                                                                                                                                                                                           |
| -------------------------------------- | ------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| III: Test-first                        | Pass   | Each phase opens with unit and rule tests, which are written and seen failing before the code. The case table is shared by the Python and ObjectScript parsers.                                                                                                                                               |
| IV: E2E on a live, dedicated container | Pass   | Container `ivg-iris-enterprise` from `tests/conftest.py` (`IVG_TEST_CONTAINER`). Port from `IVG_PORT`, never hardcoded. `SKIP_IRIS_TESTS` defaults to `"false"`. One E2E file per user story is the phase gate. The template's `iris_vector_graph` container name does not apply to this repo (Principle VI). |
| VI: Grounding                          | Pass   | Column names, the canonical storage shape, the url/version columns and the location of the expressions were probed live (research R1 to R4), not assumed.                                                                                                                                                     |
| VIII: Gates                            | Pass   | A missing container is `pytest.fail`, not a skip. A compile error in `deploy()` fails the run. Gate 4 (`test_store_protocol`, `test_fhir_sql_columns_match_schema`) runs; the protocol does not change.                                                                                                       |
| New schema tables need justification   | Pass   | See Complexity Tracking.                                                                                                                                                                                                                                                                                      |

**Principle IV gate (IRIS-backend features)**:

- [x] A dedicated, named IRIS container: `ivg-iris-enterprise`, via
      `scripts/enterprise-container.sh`.
- [x] An explicit E2E phase per user story, not in polish.
- [x] `SKIP_IRIS_TESTS` defaults to `"false"` in new test files.
- [x] No hardcoded ports: `IVG_PORT` through `tests/e2e/fhir_conftest.py`.

**Post-design re-check**: Pass.

- The design adds two tables and one column. There is no new service and no new
  dependency.
- `GraphStore` is unchanged.
- The pure rule methods keep the resolution logic in one language (research R11). The
  grammar is the one deliberate duplicate, guarded by a shared case table.

## Design

### Column map (`LoadColumns`, `Open`)

- The admitted data types become `REFERENCE` and `CANONICAL`.
- `..Cols(type, param)` adds pieces 5 (the data type) and 6 (a split flag, from
  research R4).
- `Open` also loads the following.
  - `..DefTypes(type)` is the set of types that have a `url` column.
  - `..Links` is the parsed `json_links`:
    - `..Links(n) = $lb(entry, kind, type-or-url, predicate)`, with `kind` either
      `element` or `extension`;
    - `..LinkByType(type, element)` is an index over the element entries;
    - `..HasExt` is set when any `extension:` entry exists.

### Batch (`RunBatch`), two passes in one transaction

```text
pass 1  for key in batch where type in DefTypes:
          old = fhir_definitions(g, key).url
          new = search table url/version_Value (or none when not live)
          upsert/delete fhir_definitions; affected += {old, new}
pass 2  for key in batch + (sources in fhir_canonical_refs with url in affected):
          ResyncKey(key)                      # skips keys in ..Done
```

`Rebuild` runs pass 1 over every live key after clearing both tables, then runs
pass 2 over every live key.

### `ResyncKey` additions

```text
for each (type, param) column:
    REFERENCE -> 231 Classify, unchanged
    CANONICAL -> (url, version) rows -> Resolve over fhir_definitions
                 if split column: keep = SplitKeep(index urls, json.library, json.relatedArtifact)
if json needed: ExtractLinks(json, ..Links) -> canonical: Resolve; reference: Classify
drop values whose Type.predicate is denylisted
want edges    -> diff against rdf_edges / ^KG as 231 (qualifiers searchParam | jsonLink)
unresolved    -> replace fhir_unresolved rows for key (all reasons)
refs          -> replace fhir_canonical_refs rows for key
follow        -> 231 target-key follow, excluding canonical reasons
```

### `DropNode` additions

- Delete the source's `fhir_canonical_refs` rows and the key's `fhir_definitions`
  row.
- Its incoming canonical edges are handled by pass 2, where their sources re-resolve
  because the url is in `affected`. They are not turned into `deleted` rows.
- Incoming reference edges keep the 231 behaviour.

## Project Structure

### Documentation (this feature)

```text
specs/232-fhir-canonical-links/
├── plan.md, research.md, data-model.md, quickstart.md
├── contracts/objectscript.md, contracts/python.md
└── tasks.md            # /speckit.tasks
```

### Source Code (repository root)

```text
iris_src/src/Graph/KG/FHIRGraph.cls     # column map, passes, Resolve/Split/Extract, LinkReport, Register/Status
iris_src/src/Graph/KG/Eraser.cls        # two more tables in EraseFHIRGraphRows
iris_vector_graph/schema.py             # DDL: json_links, reason(32), two tables + indexes
iris_vector_graph/fhir_links.py         # new: parse_json_links, link_predicate
iris_vector_graph/_engine/fhir_graph.py # register(json_links=), fhir_link_report
iris_vector_graph/cli.py                # register --link/--no-links, fhir links
docs/FHIR_GRAPH.md, CHANGELOG.md        # 4.1.0 section

tests/fixtures/fhir_json_links_cases.json       # shared grammar case table
tests/unit/test_232_fhir_links.py               # grammar (exhaustive), predicate
tests/unit/test_232_fhir_link_engine.py         # engine validation + bridge args
tests/unit/test_232_cli_fhir_links.py           # CLI options, table/json output
tests/unit/test_231_fhir_graph_schema.py        # extended: new DDL
tests/e2e/fixtures/fhir/knowledge/*.json        # hand-built knowledge fixture (quickstart)
tests/e2e/fixtures/fhir/cpg/                    # vendored, pinned CPG example bundle
tests/e2e/test_232_fhir_link_rules_e2e.py       # Resolve/SplitKeep/ExtractLinks/ParseJsonLinks tables
tests/e2e/test_232_fhir_canonical_e2e.py        # US1 gate
tests/e2e/test_232_fhir_json_links_e2e.py       # US2 gate
tests/e2e/test_232_fhir_link_report_e2e.py      # US3 gate
tests/e2e/test_232_fhir_cpg_smoke_e2e.py        # @pytest.mark.slow, non-gating
```

**Structure Decision**: this is the existing single-library layout. The feature
extends the 231 FHIR files, and the only new source module is `fhir_links.py`.

## Complexity Tracking

| Addition                          | Why Needed                                                                                                                                                                      | Simpler Alternative Rejected Because                                                                                                                                                                |
| --------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Table `fhir_definitions`          | After a url edit, the old url is gone from the repository. Only a record from the last sync can find the referrers of U1 (FR-007). It also makes resolution one indexed lookup. | A `UNION` over the 31 definitional search tables at resolve time costs 31 queries per reference, and still cannot see an old url.                                                                   |
| Table `fhir_canonical_refs`       | It finds referrers by url when a definition changes, and it is the report's row source (FR-018, FR-021).                                                                        | `fhir_unresolved` holds only failures, so resolved references could not be found when their target changes. Re-reading every source's canonical columns per definition change scans the repository. |
| Column `fhir_graphs.json_links`   | A per-graph link list that is fixed at Register (FR-010, FR-013).                                                                                                               | A global setting cannot differ per graph, and has no change point at which to force a rebuild.                                                                                                      |
| Column `fhir_canonical_refs.kind` | `extension:` links can carry a `valueReference`, which resolves by the reference rule, and the report needs to know which rule to apply.                                        | Guessing from the value's shape: absolute Reference urls exist, so the shape does not tell the two apart.                                                                                           |
