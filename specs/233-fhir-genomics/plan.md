<!-- markdownlint-disable MD013 -->

# Implementation Plan: Genomics on the FHIR graph

**Branch**: `233-fhir-genomics` | **Date**: 2026-09-24 | **Spec**: [spec.md](spec.md)
**Input**: `specs/233-fhir-genomics/spec.md`. A 4.1.0 follow-on on top of 232.

## Summary

This spec measures the genomics claims on the existing 231/232 FHIR graph. Its engine changes are a `direction` parameter on concept expansion and, if the E2E confirms the gap, a `materialize_inference` fix.

- **Fixture.** The HL7 Genomics Reporting IG 3.0.0 examples, pinned by sha256 and CC0, are merged into one collection Bundle of 377 resources.
  - Duplicates are dropped: a standalone example wins over a bundle entry, and between bundles the first in sorted order wins.
  - `urn:uuid` references are rewritten per bundle.
  - 6 long ids are shortened. Narrative text is removed.
  - The Bundle loads through `DispatchRequest`, with a per-run prefix.
- **US1.** Reference edges per param (`result`, `derived-from`, `has-member`, `subject`, `specimen` and the rest) are asserted exactly against the counts derived from the fixture. The link report counts the unresolved rows.
- **US2.** A vendored slice of SO and MONDO (pinned OWL releases, parsed with rdflib at vendoring time) is written to `ontology.ttl` and loaded into `concepts:ivg233` with `import_rdf`. Biolink predicates join genes to diseases (from MONDO's RO:0004003 axioms) and variants to genes (co-occurrence in one Observation). Every edge points toward the class, so `direction="in"` walks class → subclass → gene → variant. Four seeds are checked against a pure oracle, through `component-value-concept` and `value-concept`, then through concept-PPR.
- **US3.** A Device, a prediction Observation and a Provenance written back give `target`, `agent` and `entity` edges. A graph-scoped SQL walk and PPR both show the Device and the inputs within two hops.
- **US4.** A genomics section in `docs/FHIR_GRAPH.md` carries the measured numbers. Tests parse the docs to check they match.

Library changes:

- `direction` on `fhir_expand_concepts`, `ExpandConcepts` and `fhir_concept_ppr` (FR-014), with unit and integration rule tests first;
- `materialize_inference` graph scoping and `^KG` rebuild (FR-015), only if its E2E fails;
- the FR-006 fix in `ResolveConcepts`, only if component resolution fails live (research R4).

## Technical Context

**Language/Version**: Python 3.10+ (`.venv` 3.11, 3.13 verified); ObjectScript on IRIS 2024.1+ (test image `irishealth:2026.3.0AI.113.0`)
**Primary Dependencies**:

- `intersystems-irispython`, already required;
- the standard library for IG vendoring (`tarfile`, `hashlib`, `json`);
- `rdflib`, already in the `[full]` extra, for `vendor-ontology` only. Tests read the vendored `ontology.ttl` through `import_rdf`.

No new dependency.

**Storage**:

- No schema change.
- The existing `Graph_KG` tables are used: `nodes`, `rdf_edges`, `code_crosswalk`, `fhir_unresolved`.
- The IVGFHIR FHIR repository (`1||1`) and its search tables.

**Testing**: pytest.

- Unit tests, with no IRIS, cover the fixture assembly, the crosswalk and ontology builders, the oracle, `prefix_resources`, the direction flag and the docs parity.
- Integration tests call `ExpandConcepts` directly (Principle IV).
- E2E runs on `ivg-iris-enterprise`, namespace `IVGFHIR`, through `tests/e2e/fhir_conftest.py`.

**Target Platform**: IRIS for Health namespaces that have a JsonAdvSQL R4 repository.
**Project Type**: single library. This feature adds tests, fixtures and one parameter.
**Performance Goals**: none enforced (clarify Q4). The tests print the median resolve and concept-PPR times over 5 runs, and the docs record them next to spec 231's 6.6 ms and 67 ms.
**Constraints**:

- No new operator and no cross-graph query (spec non-goals). `direction` is a parameter on an existing operator.
- Assertions are filtered to this run's prefixed keys, because the namespace is shared with other runs and with 231's 2,000 bulk resources.
- Prefixed ids stay at 64 characters or fewer.

**Scale/Scope**: 377 FHIR resources. The concept slice is the ancestor closure of 20 SO codes and 73 MONDO diseases (about 300 classes), plus 42 genes and 84 variants; `vendor-ontology` prints the exact counts.

Every unknown was resolved by measuring the package and probing the live SearchColumn. See [research.md](research.md) R1 to R10. Nothing is left as NEEDS CLARIFICATION.

## Constitution Check

_Gate before Phase 0; re-checked after Phase 1 design (below)._

| Principle                              | Status | How                                                                                                                                                                                                                                                                    |
| -------------------------------------- | ------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| III: Test-first                        | Pass   | The unit tests for `assemble`, `concept_graph`, `prefix_resources` and docs parity are written, and seen failing, before the helpers. Each story's E2E is written before any FR-006 fix.                                                                               |
| IV: E2E on a live, dedicated container | Pass   | Container `ivg-iris-enterprise` (`IVG_TEST_CONTAINER`), with the port from `IVG_PORT`, never hardcoded. `SKIP_IRIS_TESTS` defaults to `"false"`. One E2E file per story is the phase gate. The template's `iris_vector_graph` name does not apply here (Principle VI). |
| VI: Grounding                          | Pass   | Every count (377, 38/62/7/52, 473 urn references, 6 long ids) was measured from the package. The params were probed in the live SearchColumn. The ontology pins, closures, stop-list and Biolink mappings were measured on the pinned OWL files (research R5).         |
| VIII: Gates                            | Pass   | A missing container is `pytest.fail` in the new files. A compile error in `deploy()` fails the run. Gate 4 is unaffected, because no protocol or schema changes.                                                                                                       |
| New schema tables need justification   | N/A    | None added.                                                                                                                                                                                                                                                            |

**Principle IV gate (IRIS-backend features)**:

- [x] A dedicated, named IRIS container: `ivg-iris-enterprise`, via `scripts/enterprise-container.sh`.
- [x] An explicit E2E phase per user story (US1 to US3), not in polish. US4's docs parity check runs inside the US1 E2E.
- [x] `SKIP_IRIS_TESTS` defaults to `"false"` in new test files.
- [x] No hardcoded ports: `IVG_PORT` through `tests/e2e/fhir_conftest.py`.

**Post-design re-check**: Pass.

- There is no new library module, table or dependency. `direction` defaults to the old behaviour.
- `prefix_resources` moves into the shared conftest, so the CPG smoke and the genomics tests use one rule instead of two copies.
- The graph-scoped neighbourhood is a test helper over `rdf_edges`, not a new operator (research R7).

## Design

### Vendoring (`tests/e2e/genomics_fixture.py vendor`)

```text
tgz --sha256 check--> package/example/*.json
  standalone = [r for r if type not in {Parameters, Bundle}]
  for bundle in sorted(bundles, key=id):
      map = {fullUrl -> Type/id}                  # this bundle only
      rewrite every entry's reference via map     # urn:uuid and http://example.org/fhir/...
  merged = standalone ∪ bundle entries (first wins; count dup_standalone, dup_bundle, differing)
  shorten ids > 54 chars; rewrite references to them
  strip text; assert every reference is Type/id in merged, or #contained
  write collection Bundle; print counts for SOURCE.md
```

### Loading (per E2E module)

```text
prefix = "t" + 8 hex
resources = prefix_resources(load_fixture(), prefix)
for r in resources: FhirLoader.put(r)             # DispatchRequest PUT
fhir_graph_register(GRAPH, denylist=[]); fhir_graph_sync(GRAPH)
... assertions filtered to keys starting with f"{Type}/{prefix}-" ...
teardown: delete in reverse; sync
```

The concept graph (US2) is loaded from `ontology.ttl` into `concepts:ivg233` with its crosswalk rows by a module fixture, and dropped in `finally`. It is not prefixed.

### Assertions

| Story | Expected (derived from the fixture in the test)                                | Observed                                                       |
| ----- | ------------------------------------------------------------------------------ | -------------------------------------------------------------- |
| US1   | for each resource and each reference param path, the `(s, param, o)` set       | `rdf_edges` in GRAPH for this run's keys                       |
| US1   | unresolved rows: none except contained references, which are not rows          | `fhir_link_report` / `fhir_unresolved`                         |
| US2   | `expected(resources, expand(...))` for the four seeds                          | `fhir_expand_concepts` + `fhir_resolve_concepts` (two params)  |
| US2   | the default `params=["code"]` returns no variant Observations                  | same call, default params                                      |
| US2   | every oracle Patient scores above 0 and above every other Patient              | `fhir_concept_ppr(..., direction="in", top_k=None)`            |
| US2   | an inferred edge reaches `^KG`, and rules stay in their graph                  | `import_rdf(..., infer="rdfs")` in a scratch graph             |
| US3   | the `target`, `agent` and `entity` edges; after DELETE of the Provenance, none | `rdf_edges` and `neighbourhood(pred, 2)`, cross-checked by PPR |

## Project Structure

### Documentation (this feature)

```text
specs/233-fhir-genomics/
├── plan.md, research.md, data-model.md, quickstart.md
├── contracts/fixture.md
└── tasks.md            # /speckit.tasks
```

### Source Code (repository root)

```text
tests/e2e/fixtures/fhir/genomics/genomics-reporting-3.0.0.json  # vendored, 377 resources
tests/e2e/fixtures/fhir/genomics/ontology.ttl                   # SO + MONDO slice, Biolink edges
tests/e2e/fixtures/fhir/genomics/SOURCE.md                      # pin, license, counts
tests/e2e/genomics_fixture.py            # assemble, crosswalk_rows, ontology_triples, expand, expected, CLI
tests/e2e/fhir_conftest.py               # + prefix_resources, graph_edges, neighbourhood
tests/e2e/test_232_fhir_cpg_smoke_e2e.py # switched to prefix_resources (behaviour unchanged)

tests/unit/test_233_fixture_prefix.py
tests/unit/test_233_genomics_fixture.py
tests/unit/test_233_genomics_ontology.py
tests/unit/test_233_genomics_docs.py
tests/integration/test_233_expand_direction.py
tests/e2e/test_233_inference_adjacency_e2e.py # FR-015
tests/e2e/test_233_genomics_topology_e2e.py   # US1 gate (+ docs edge table parity)
tests/e2e/test_233_genomics_concepts_e2e.py   # US2 gate
tests/e2e/test_233_provenance_e2e.py          # US3 gate

docs/FHIR_GRAPH.md                         # genomics section (US4)
CHANGELOG.md                               # 4.1.0 entry
iris_src/src/Graph/KG/FHIRGraph.cls        # ExpandConcepts pDirection; ResolveConcepts only if FR-006
iris_vector_graph/_engine/fhir_graph.py    # direction on fhir_expand_concepts / fhir_concept_ppr
iris_vector_graph/_engine/schema.py        # materialize_inference, only if FR-015 E2E fails
```

**Structure Decision**: this is the existing single-library layout. Most work lives in `tests/` and `docs/`. No source module is added; two existing ones gain a parameter or a fix.

## Complexity Tracking

No constitution violations. Nothing to justify.
