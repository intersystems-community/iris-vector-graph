<!-- markdownlint-disable MD013 -->

# Tasks: Genomics on the FHIR graph

**Input**: `specs/233-fhir-genomics/` (plan.md, spec.md, research.md, data-model.md, contracts/fixture.md, quickstart.md)

**Tests**: mandatory. Unit tests come first in every phase and must be seen failing before the code they cover. The E2E file for each story is its phase gate, run on `ivg-iris-enterprise` with `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972`.

**Format**: `- [ ] T### [P?] [US?] description with path`

## Phase 1: Setup

- [x] T001 Verify the IG tarball at `/tmp/gr/p.tgz` has sha256 `7a42cdfae8d47f0d39a2ad5c46ec9028ede4848655600e7deaff440b44d4d221`. If it is missing, fetch `https://packages.fhir.org/hl7.fhir.uv.genomics-reporting/3.0.0` to `/tmp/gr/p.tgz` and check again. Stop on a mismatch.
- [x] T002 Start `scripts/enterprise-container.sh up` if it is not running. Run `.venv/bin/pytest tests/e2e/test_231_*.py tests/e2e/test_232_*.py tests/e2e/test_fhir_demo_e2e.py` and record the pass/fail baseline in `specs/233-fhir-genomics/baseline.txt`, so FR-010 has a before state.

## Phase 2: Foundational (blocks all stories)

The shared fixture tooling. Every story loads the same vendored Bundle through `prefix_resources`.

### Tests first (Foundational)

- [x] T003 [P] Write `tests/unit/test_233_fixture_prefix.py` for `prefix_resources(resources, prefix)` in `tests/e2e/fhir_conftest.py`. Cover:
  - ids become `f"{prefix}-{id}"`;
  - `Type/id` inside `reference` strings is rewritten when followed by `"`, `|`, `/` or `#`;
  - when one id is a prefix of another (`Observation/a` and `Observation/ab`), both are rewritten correctly, longest first;
  - a `Type/id` naming a key not in the list is left alone;
  - `#contained` references are unchanged;
  - the input list is not mutated (deep copy).
- [x] T004 [P] Write `tests/unit/test_233_genomics_fixture.py::TestAssemble` for `assemble(examples)` in `tests/e2e/genomics_fixture.py`, using small synthetic examples:
  - Parameters are dropped and Bundles expanded;
  - a standalone beats a bundle entry, and the first bundle in sorted-id order beats later ones, with `dup_standalone`, `dup_bundle` and `differing` counted;
  - two bundles reusing the same `urn:uuid` for different resources each resolve through their own map;
  - an `http://example.org/fhir/Type/id` fullUrl resolves;
  - an id longer than 54 characters becomes `id[:41]+"-"+sha256(id)[:12]`, with its references rewritten and `shortened` counted;
  - an entry with no id gets the last segment of its fullUrl (the uuid for `urn:uuid:`) as its id, the same on every run, with `assigned` counted;
  - `text` is stripped;
  - `#x` references are counted in `contained_refs` and left alone;
  - a reference that resolves to nothing raises `ValueError`.
- [x] T005 [P] Write `tests/unit/test_233_genomics_fixture.py::TestVendoredFile` against the vendored `tests/e2e/fixtures/fhir/genomics/genomics-reporting-3.0.0.json`:
  - it holds 377 resources, with unique `Type/id` keys and every id at most 54 characters;
  - every `reference` is `Type/id` in the set or `#…` naming a contained resource of its own resource;
  - no reference starts with `urn:` or `http`;
  - there is no `text`;
  - the per-type counts match research R2 (Observation 263, DiagnosticReport 15, Patient 14, …);
  - when `/tmp/gr/p.tgz` exists, `assemble` over it reproduces the file and the counts in `SOURCE.md` (skip only that one test when the tarball is absent). The tarball is a developer-side vendoring input, not a container, so Gate 1's fail-not-skip rule does not cover it; record this exemption in `SOURCE.md`.
- [x] T006 Run T003–T005 and confirm they fail (ImportError or missing file).

### Implementation (Foundational)

- [x] T007 Add `prefix_resources(resources, prefix)` to `tests/e2e/fhir_conftest.py`, moving the rule from `_prefixed` in `tests/e2e/test_232_fhir_cpg_smoke_e2e.py`: longest id first, lookahead `(?=["|/#])`, over `json.dumps` of each resource. Make T003 pass.
- [x] T008 Replace `_prefixed` in `tests/e2e/test_232_fhir_cpg_smoke_e2e.py` with a call to `prefix_resources(entries, ld.prefix)`. Behaviour must not change; T003 plus a run of that file (it is `slow`, so run it explicitly) confirm this.
- [x] T009 Implement `assemble`, `load_fixture`, `SYSTEMS`, `CONCEPT_GRAPH` and `FIXTURE` in `tests/e2e/genomics_fixture.py`, following `specs/233-fhir-genomics/contracts/fixture.md` and research R2. Make T004 pass.
- [x] T010 Add the CLI to `tests/e2e/genomics_fixture.py`: `python -m tests.e2e.genomics_fixture vendor <tgz> [--exclude Type/id ...]`. It checks the pinned sha256 (exit 1 on a mismatch), reads `package/example/*.json`, calls `assemble`, writes the collection Bundle to `FIXTURE` with sorted keys and a 1-space indent, and prints the counts block.
- [x] T011 Run the T010 vendor command on `/tmp/gr/p.tgz` to produce `tests/e2e/fixtures/fhir/genomics/genomics-reporting-3.0.0.json`. Check the printed counts against research R2: kept 377, duplicates 11 + 9, differing 8, shortened 6, contained 2. Any difference is a finding, recorded in research.md before continuing.
- [x] T012 Write `tests/e2e/fixtures/fhir/genomics/SOURCE.md`, modelled on `tests/e2e/fixtures/fhir/cpg/SOURCE.md`: package, version 3.0.0, the tarball URL, sha256, license CC0-1.0, fetch date 2026-09-24, the selection rule, the changes (urn rewrite per bundle, ids shortened, text stripped), a counts block matching T011's output, and an excluded list (empty for now). Run `markdownlint-cli2 --fix` and `prettier --write` on it. Make T005 pass.
- [x] T013 Add `fhir_conn_required` to `tests/e2e/fhir_conftest.py`. It wraps `fhir_conn` so that, when `os.environ.get("SKIP_IRIS_TESTS", "false") == "false"`, an unreachable IVGFHIR or a missing FHIR server calls `pytest.fail` instead of skipping (Principle VIII). The existing `fhir_conn` is unchanged, so the 231/232 files are unaffected. Add `graph_edges(conn, keys)` and `neighbourhood(conn, key, hops)`, as in contracts/fixture.md, over `Graph_KG.rdf_edges WHERE graph_id = GRAPH`.
- [x] T014 Add a module-scoped `genomics_loaded` fixture to `tests/e2e/fhir_conftest.py`. It uses `fhir_conn_required` and `FhirLoader`, then:
  - prefixes `load_fixture()`;
  - PUTs each resource through `FhirLoader.put`, collecting any rejected by the server (status ≥ 400) and failing with the list, since a rejection is a finding for SOURCE.md's excluded list via T010's `--exclude`;
  - registers with `denylist=[]` and syncs;
  - yields `(prefix, resources)`;
  - at teardown calls `teardown_run(conn, loader, resources)`, a module-level helper in the same file that deletes in reverse and syncs, so a test can call it directly.

**Checkpoint**: T003–T005 pass, and `ruff check tests/e2e/genomics_fixture.py tests/e2e/fhir_conftest.py` is clean.

## Phase 3: User Story 1, genomics report topology (P1) 🎯 MVP

**Goal**: the reference edges the IG shape yields are asserted exactly, with counts printed per param.
**Independent test**: `.venv/bin/pytest tests/e2e/test_233_genomics_topology_e2e.py -s`.

### Tests first (US1)

- [x] T015 [P] [US1] Add `tests/unit/test_233_genomics_fixture.py::TestExpectedEdges` for `expected_edges(resources)` in `tests/e2e/genomics_fixture.py`. It maps each resource's reference elements to search-param predicates: `DiagnosticReport.result→result`, `.specimen→specimen`, `.subject→subject`+`patient` when the target is a Patient, `.performer→performer`, `.resultsInterpreter→results-interpreter`, `.basedOn→based-on`; `Observation.derivedFrom→derived-from`, `.hasMember→has-member`, `.subject→subject`+`patient` for Patient, `.specimen→specimen`, `.focus→focus`, `.device→device`, `.performer→performer`, `.basedOn→based-on`, `.partOf→part-of`; plus the parameters research R3 lists for the other types. It returns a set of `(s_key, param, o_key)`. Cover a DiagnosticReport with two results, an implication with a `derivedFrom`, a grouper with `hasMember`, and a Patient subject that gives both `subject` and `patient`.
- [x] T016 [US1] Write `tests/e2e/test_233_genomics_topology_e2e.py` with `pytestmark = [pytest.mark.e2e]` (no `slow`), using `genomics_loaded`:
  - `test_edges_match_fixture`: `graph_edges(conn, run_keys)` equals `expected_edges(prefixed)` exactly, and per-param counts are printed as a table (acceptance scenario 1, scenario 2, FR-004);
  - `test_every_reference_accounted`: every reference in the prefixed set is an edge, or appears in `fhir_link_report`/`fhir_unresolved` with a named reason, or is `#contained` (scenario 3, SC-001); unresolved counts per reason are printed;
  - `test_result_and_derived_from_present`: at least one `result` and one `derived-from` edge exist for this run (a guard against the empty-set case);
  - `test_docs_edge_table_matches`: parse the per-param table under the genomics section of `docs/FHIR_GRAPH.md` and assert it equals the live counts. Mark it `xfail(strict=True)` until T031 writes the table, then remove the marker.
  - `test_teardown_leaves_no_run_keys` (scenario 4): load a slice of the fixture (one DiagnosticReport, its result Observations and its Patient) under a fresh prefix, sync, call `teardown_run`, then assert that no `rdf_edges` row in GRAPH and no FHIR resource key starts with that prefix. It does not depend on `genomics_loaded`'s finalizer order.
- [x] T017 [US1] Run T015 (it must fail) and T016 (it must fail or error before T018).

### Implementation (US1)

- [x] T018 [US1] Implement `expected_edges(resources)` in `tests/e2e/genomics_fixture.py`. Make T015 pass.
- [X] T019 [US1] Run T016 against the live container. Any mismatch between expected and live edges is a finding: fix the test's param map if the SearchParameter differs (re-probe `HS_FHIRServer_Storage_Json.SearchColumn`, and record it in research R3). Change no engine code. Record the printed per-param and unresolved counts in `specs/233-fhir-genomics/research.md` under a new "Measured (US1)" heading.

**Phase gate**: `.venv/bin/pytest tests/unit/test_233_*.py tests/e2e/test_233_genomics_topology_e2e.py -s` passes, apart from the one strict-xfail docs test.

## Phase 4: User Story 2, ontology concept to ranked patients (P1)

**Goal**: a vendored SO + MONDO slice, joined by Biolink predicates, resolves through `component-value-concept` and `value-concept` to exactly the oracle's Observations for four seeds, and concept-PPR ranks the oracle's Patients first.
**Independent test**: `.venv/bin/pytest tests/e2e/test_233_genomics_concepts_e2e.py -s`.

### Tests first (US2)

- [X] T020 [P] [US2] Add `tests/unit/test_233_genomics_ontology.py` for the pure helpers in `tests/e2e/genomics_fixture.py`, on synthetic inputs first and then the vendored files:
  - `code_iri(system, code)`: HGNC `HGNC:2621` → `http://identifiers.org/hgnc/2621`; SO `SO:0001583` and `SO_0002054` → `http://purl.obolibrary.org/obo/SO_…`; MONDO `MONDO:0012624` → `…/obo/MONDO_0012624`; ClinVar `13961` → `http://identifiers.org/clinvar:13961`, not Biolink's naive `…/clinvar13961`; HGVS → `urn:ivg233:hgvs:` + `quote(code, safe="")`; RefSeq → `None`;
  - `crosswalk_rows(resources)`: the code wins over the display (`HGNC:262` displayed CYP2C19 maps to `hgnc/262`), a coding with no code is unmapped, and the counts dict reports `normalized`, `clean` and `unmapped`;
  - `ontology_triples(so, mondo, resources)` over small rdflib graphs: the ancestor closure over `rdfs:subClassOf` named classes only (no blank nodes), stop-listed IRIs absent, `gene_associated_with_condition` from an RO:0004003 restriction, `is_sequence_variant_of` from HGNC + HGVS/ClinVar in one Observation, and `rdfs:label` literals;
  - `expand(edges, seeds, hops, direction)` mirrors `ExpandConcepts` (seeds included, `out`/`in`/`both`);
  - `expected(resources, iris)` returns the Observations whose `component[*].valueCodeableConcept` or `valueCodeableConcept` carries a code mapped to any of `iris`; `patients_of` follows `subject` to a Patient only;
  - on the vendored `ontology.ttl`: no stop-listed IRI appears, every fixture SO and MONDO code is a node, and the four seeds are nodes except the absent gene.
- [X] T021 [P] [US2] Add direction-flag rule tests: unit tests in `tests/unit/test_231_fhir_concepts.py` that `fhir_expand_concepts(..., direction=...)` passes the direction as the fifth argument, defaults to `"out"`, and raises `ValueError` on anything else before IRIS is called; and that `fhir_concept_ppr` passes it through. Add `tests/integration/test_233_expand_direction.py`, which builds a three-node chain in a scratch graph and calls `Graph.KG.FHIRGraph.ExpandConcepts` directly for `out`, `in` and `both` (constitution IV).
- [X] T022 [US2] Add `tests/e2e/test_233_inference_adjacency_e2e.py`: load a two-class `subClassOf` chain plus an instance with `import_rdf(..., infer="rdfs")` into a scratch graph, then assert the inferred edge is in `rdf_edges` and in `^KG("out", …)`, and that a second graph's edges are not used by the rules (FR-015).
- [X] T023 [US2] Write `tests/e2e/test_233_genomics_concepts_e2e.py` with `pytestmark = [pytest.mark.e2e]`, using `genomics_loaded`. A module fixture loads `ontology.ttl` into `concepts:ivg233` with `import_rdf`, adds `crosswalk_rows(load_fixture())` through `code_crosswalk_add(..., target_graph=CONCEPT_GRAPH, relation="exact", source="ivg233")`, and drops the graph and its crosswalk rows in `finally`. Params are `["component-value-concept", "value-concept"]`. Tests:
  - `test_crosswalk_counts`: prints the normalized, clean and unmapped counts;
  - `test_seed_resolves_to_oracle`, parametrized over the four seeds (`MONDO_0019052` hops 6 `in`, `hgnc/2621` hops 0, `hgnc/1100` hops 0, `SO_0001818` hops 3 `in`): expand plus resolve, filtered to run keys, equals the prefixed oracle (scenarios 1–4, FR-006, SC-002);
  - `test_default_params_miss_variants` (scenario 5);
  - `test_ppr_separation`, over the non-empty seeds: every run Patient in `patients_of(oracle)` scores above 0 and above every Patient no seed Observation's `subject` names; prints the top 20 (scenario 6, FR-007);
  - `test_timings`: medians of 5 resolve and 5 concept-PPR runs, printed with no assertion (FR-011, SC-004);
  - `test_teardown_drops_concepts` (module-last): after the fixture's drop, no `rdf_edges` or `nodes` row carries `concepts:ivg233`.
- [X] T024 [US2] Run T020–T023 and confirm they fail.

### Implementation (US2)

- [X] T025 [US2] Implement `code_iri`, `STOP`, `crosswalk_rows`, `ontology_triples`, the deterministic writer, `expand`, `expected`, `patients_of` and the `vendor-ontology --so <owl> --mondo <owl>` subcommand in `tests/e2e/genomics_fixture.py`. Remove the obsolete `DISEASES` path. Vendor `tests/e2e/fixtures/fhir/genomics/ontology.ttl` from the pinned files (research R5), and add the Ontology, Stop-list, Coding flaws and Mapping sections to `SOURCE.md`. Make T020 pass.
- [X] T026 [US2] Add `direction` to `fhir_expand_concepts` and `fhir_concept_ppr` in `iris_vector_graph/_engine/fhir_graph.py`, and `pDirection As %String = "out"` to `ExpandConcepts` in `iris_src/src/Graph/KG/FHIRGraph.cls` (objectscript-guardrails and objectscript-review first). Deploy over TCP. Update the mocked argument lists in `tests/unit/test_231_fhir_concepts.py`. Make T021 pass and rerun `tests/e2e/test_231_*.py`.
- [X] T027 [US2] If T022 fails, fix `materialize_inference` in `iris_vector_graph/_engine/schema.py`: scope every rule query to the target graph, and rebuild `^KG` for that graph after inserting. Make T022 pass.
- [X] T028 [US2] Run T023 live. A resolve mismatch is a FR-006 finding, fixed in `ResolveConcepts` with an integration rule test first. Record crosswalk counts, resolve counts per seed, the top-20 ranking and both medians in `research.md` under "Measured (US2)".

**Phase gate**: `.venv/bin/pytest tests/unit/test_233_*.py tests/integration/test_233_*.py tests/e2e/test_233_genomics_concepts_e2e.py tests/e2e/test_233_inference_adjacency_e2e.py -s` passes, and the 231 E2E still passes.

## Phase 5: User Story 3, model result with provenance (P2)

**Goal**: a prediction's Provenance links it to its model Device and to its inputs in the graph, and deleting the Provenance removes those links.
**Independent test**: `.venv/bin/pytest tests/e2e/test_233_provenance_e2e.py -s`.

### Tests first (US3)

- [X] T029 [P] [US3] Add `tests/unit/test_233_genomics_fixture.py::TestModelResult` for `model_result(version, patient_key, input_keys)` in `tests/e2e/genomics_fixture.py`. It returns `[Device, Observation, Provenance]`, following data-model.md:
  - the ids are `model-v{version}`, `pred-v{version}` and `prov-v{version}`;
  - the Device has `version[0].value == str(version)` and `deviceName[0].name == "genomic-risk-model"`;
  - the Observation has `subject.reference == patient_key` and a `valueQuantity`;
  - the Provenance has `target == [pred]`, `agent[0].who == Device`, one `entity` per input with `role == "source"`, and a `recorded` timestamp.
- [X] T030 [US3] Write `tests/e2e/test_233_provenance_e2e.py` with `pytestmark = [pytest.mark.e2e]`, using `genomics_loaded`. The inputs are two variant Observations of `somaticPatient` from the fixture, and the three resources are PUT through `prefix_resources` with the run prefix. Tests:
  - `test_provenance_edges`: `Provenance target pred`, `agent Device` and `entity` for each input exist in `graph_edges` (scenario 1, FR-008);
  - `test_neighbourhood_two_hops`: `neighbourhood(conn, pred, 2)` contains the Device and every input (scenario 2, SC-003). As a cross-check, `kg_PERSONALIZED_PAGERANK([pred], bidirectional=True, graph=GRAPH, return_top_k=None)` gives the Device and the inputs non-zero scores;
  - `test_two_versions_isolated`: v7 and v8 each have their own prediction, and each prediction's Provenance `agent` reaches only its own Device (scenario 3);
  - `test_delete_provenance_removes_edges`: after DELETE of `prov-v7` and a sync, no edge has `prov-v7` as source or target, while `model-v7` and `pred-v7` stay as nodes (scenario 4);
  - teardown deletes the Device and Observation resources in reverse order and syncs.
- [X] T031 [US3] Run T029 (it must fail) and T030 (it must fail before T032).

### Implementation (US3)

- [X] T032 [US3] Implement `model_result` in `tests/e2e/genomics_fixture.py`. Make T029 pass, then run T030 live. Any missing edge is a finding: check the Provenance params in SearchColumn (research R3) before touching the tests. Change no engine code. Record the results in research.md under "Measured (US3)".

**Phase gate**: `.venv/bin/pytest tests/unit/test_233_*.py tests/e2e/test_233_provenance_e2e.py -s` passes.

## Phase 6: User Story 4, documented genomics shape (P3)

**Goal**: `docs/FHIR_GRAPH.md` states what is an edge, what is a token and what is in the concept graph, the arrow directions, the measured numbers and the non-goals. Tests check the numbers.
**Independent test**: `.venv/bin/pytest tests/unit/test_233_genomics_docs.py tests/e2e/test_233_genomics_topology_e2e.py::test_docs_edge_table_matches`.

### Tests first (US4)

- [X] T033 [P] [US4] Write `tests/unit/test_233_genomics_docs.py`. It asserts:
  - `docs/FHIR_GRAPH.md` has a `## Genomics` section placed after "From a concept to ranked resources" and before "Security model";
  - the section names each spec non-goal (patient/phenotype embeddings, literature/publication graph, VCF or raw variant storage, knowledge/patient co-residence as a security design, ValidatedBy/Publication links, any new operator or cross-graph query);
  - its concept counts equal those `ontology_triples` and `crosswalk_rows` compute over the vendored files;
  - it names `Provenance.target` as a denylist candidate;
  - it states the arrow direction event → patient;
  - it contains a per-param edge table with a header `| param | edges |`.

  Run it and confirm it fails.

### Implementation (US4)

- [X] T034 [US4] Write the `## Genomics` section in `docs/FHIR_GRAPH.md`, using the numbers recorded in research.md "Measured (US1/US2/US3)":
  - edge vs token vs concept graph, with a small diagram;
  - arrow directions;
  - the per-param edge table and unresolved counts;
  - the concept counts;
  - resolve and PPR medians next to spec 231's 6.6 ms and 67 ms;
  - the `component-value-concept` / `value-concept` requirement (default params miss variants) and the `direction` flag;
  - the Provenance loop and the `Provenance.target` denylist note;
  - the namespace-as-security-boundary note;
  - the non-goals.

  Run `markdownlint-cli2 --fix docs/FHIR_GRAPH.md` and `prettier --write docs/FHIR_GRAPH.md`.

- [X] T035 [US4] Remove the `xfail` marker from `test_docs_edge_table_matches` in `tests/e2e/test_233_genomics_topology_e2e.py`.

**Phase gate**: T033 and `tests/e2e/test_233_genomics_topology_e2e.py` pass with no xfail, and markdownlint is clean on `docs/FHIR_GRAPH.md` (acceptance scenarios 1 and 2).

## Phase 7: Polish & cross-cutting

- [X] T036 Run FR-010 / SC-005: `.venv/bin/pytest tests/e2e/test_231_*.py tests/e2e/test_232_*.py tests/e2e/test_fhir_demo_e2e.py`, plus `tests/e2e/test_232_fhir_cpg_smoke_e2e.py` explicitly. Compare with `specs/233-fhir-genomics/baseline.txt`; any new failure blocks.
- [X] T037 [P] Run the full unit suite `.venv/bin/pytest tests/unit -q` and compare with the known baseline (1 pre-existing khop failure). Run `ruff check tests/e2e/genomics_fixture.py tests/e2e/fhir_conftest.py tests/unit/test_233_*.py tests/e2e/test_233_*.py`.
- [X] T038 [P] Add a 4.1.0 "Genomics on the FHIR graph" entry to `CHANGELOG.md`, covering the fixture, the measured counts and timings, the test files, and the FR-006 outcome (fixed or not needed). Run markdownlint and prettier on it.
- [X] T039 [P] Walk through `specs/233-fhir-genomics/quickstart.md` against the live container and correct any command or output that differs. Lint and format it.
- [X] T040 Update the counts in `specs/233-fhir-genomics/spec.md` and `research.md` if any measured value differs from the plan-time figures. Lint and format both.

## Dependencies

```text
Phase 1 ─▶ Phase 2 (T003–T014) ─┬─▶ US1 (T015–T019) ──────────────┐
                                 ├─▶ US2 (T020–T028)               ├─▶ US4 (T033–T035) ─▶ Polish
                                 └─▶ US3 (T029–T032)  ────────────┘
```

- US1, US2 and US3 each depend only on Phase 2, and can run in any order or in parallel.
- US4 needs the measured numbers from US1–US3 (T019, T026, T032).
- T035 depends on T034.
- T026 and T027 change library code, so the T002 baseline suites are rerun after them.

## Parallel examples

- **Phase 2 tests**: T003, T004 and T005 are separate files or classes, so they run in parallel.
- **US2**: T020 (ontology unit tests) and T021 (direction rule tests) run in parallel.
- **Across stories**: after Phase 2, one developer takes US1 (T015–T019), another US2 (T020–T028), and a third US3 (T029–T032). They share only `genomics_fixture.py`, so merge carefully; each story adds different functions.
- **Polish**: T037, T038 and T039 run in parallel.

## Implementation strategy

- **MVP**: Phases 1–3. The vendored fixture plus exact topology edges settle "the report chain is in the graph".
- **Next**: US2, the ontology → patient claim, which is the headline, then US3 (provenance).
- **Last**: US4 writes up the measured numbers. Docs never precede the measurements.
- Every phase ends at its gate, and no phase starts while the previous gate is red.
