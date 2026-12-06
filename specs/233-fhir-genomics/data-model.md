<!-- markdownlint-disable MD013 -->

# Data model: Genomics on the FHIR graph

This spec adds no schema, and no library table or column changes. Every entity below is fixture data held in existing structures. The one interface change is `direction` on concept expansion (spec FR-014).

## Vendored fixture (`tests/e2e/fixtures/fhir/genomics/`)

| File                            | Content                                                                                                                                                                            |
| ------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `genomics-reporting-3.0.0.json` | A `collection` Bundle holding the 377 merged resources (research R2). Every reference is `Type/id` or `#contained`, and there is no `text`.                                        |
| `ontology.ttl`                  | The SO + MONDO slice as sorted N-Triples (valid Turtle), written by `vendor-ontology`.                                                                                             |
| `SOURCE.md`                     | Package, version, sha256, license, fetch date, selection rule, changes, and counts: kept, duplicates dropped (standalone / bundle), ids shortened, contained references, excluded. |

### Validation rules (asserted by the unit tests on the vendored file)

- `Type/id` keys are unique, and every id is at most 54 characters.
- Every `reference` is either `Type/id` naming a resource in the bundle, or `#…` naming a contained resource of the same resource. Nothing starts with `urn:` or `http`.
- The counts in SOURCE.md equal those recomputed from the package, when the package is present.

## Concept graph `concepts:ivg233`

Loaded from `ontology.ttl` with `import_rdf(path, graph="concepts:ivg233")`, and dropped at module teardown. Ids are in research R5.

| Node    | IRI                                                              | Label source          |
| ------- | ---------------------------------------------------------------- | --------------------- |
| SO      | `http://purl.obolibrary.org/obo/SO_N`                            | SO `rdfs:label`       |
| Disease | `http://purl.obolibrary.org/obo/MONDO_N`                         | MONDO `rdfs:label`    |
| Gene    | `http://identifiers.org/hgnc/N`                                  | the fixture's display |
| Variant | `urn:ivg233:hgvs:<quoted>` or `http://identifiers.org/clinvar:N` | the fixture's display |

| Edge                                                  | Rule                                                              |
| ----------------------------------------------------- | ----------------------------------------------------------------- |
| class `rdfs:subClassOf` class                         | asserted named superclasses over the closure, minus the stop-list |
| gene `biolink:gene_associated_with_condition` disease | MONDO RO:0004003 `someValuesFrom` restriction                     |
| variant `biolink:is_sequence_variant_of` gene         | HGVS or ClinVar and HGNC in one Observation                       |

`vendor-ontology` prints the node and edge counts; the docs test pins them.

## Crosswalk rows (`Graph_KG.code_crosswalk`, existing)

`(code_system_uri, code) → (target_graph = "concepts:ivg233", target_node_id = IRI)`, with `relation="exact"`, `source="ivg233"` and `confidence=1.0`. One row per distinct (system, code) that `code_iri` maps.

| System URI                                 | Target  |
| ------------------------------------------ | ------- |
| `http://www.genenames.org`                 | gene    |
| `http://varnomen.hgvs.org`                 | variant |
| `http://www.ncbi.nlm.nih.gov/clinvar`      | variant |
| `http://www.sequenceontology.org`          | SO      |
| `http://purl.obolibrary.org/obo/mondo.owl` | disease |

RefSeq has no rows, by design. `crosswalk_rows` reports normalized (`SO_` form), clean and unmapped (no code) counts.

## Model-result resources (US3, written by the test)

| Resource    | Id (before prefix)     | Key fields                                                                                                                     |
| ----------- | ---------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| Device      | `model-v7`, `model-v8` | `deviceName[0].name = "genomic-risk-model"`, `version[0].value = "7"` / `"8"`                                                  |
| Observation | `pred-v7`, `pred-v8`   | `status = final`, `code.text = "genomic risk score"`, `valueQuantity`, `subject` = a fixture Patient                           |
| Provenance  | `prov-v7`, `prov-v8`   | `target = [prediction]`, `recorded`, `agent[0].who = Device`, `entity[*].what` = input Observations, `entity[*].role = source` |

### Edges after sync (graph `fhir:IVGFHIR:X0001`, predicate = search param name)

- `Provenance/prov-v7 target Observation/pred-v7`
- `Provenance/prov-v7 agent Device/model-v7`
- `Provenance/prov-v7 entity Observation/<input>`, one per input
- `Observation/pred-v7 subject Patient/<p>` and `Observation/pred-v7 patient Patient/<p>`

### Lifecycle

- PUT: the edges appear on the next sync.
- DELETE Provenance: its edges are gone on the next sync. The Device and the prediction stay.
- Teardown deletes the rest.

## Measurements (printed, not stored)

| Name                  | Unit | Source                                             |
| --------------------- | ---- | -------------------------------------------------- |
| edges per param       | rows | `rdf_edges` for this run's keys                    |
| unresolved per reason | rows | `fhir_unresolved` for this run's keys              |
| resolve median        | ms   | 5 × `fhir_resolve_concepts`                        |
| concept-PPR median    | ms   | 5 × `fhir_concept_ppr(direction="in", top_k=None)` |
