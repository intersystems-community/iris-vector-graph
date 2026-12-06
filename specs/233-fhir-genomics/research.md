<!-- markdownlint-disable MD013 -->

# Research: Genomics on the FHIR graph

Every fact below was measured on 2026-09-24. There are two sources:

- the IG package at `/tmp/gr/p.tgz`;
- the live `IVGFHIR` namespace on `ivg-iris-enterprise` (port 31972).

## R1: The package

- **Decision**: `hl7.fhir.uv.genomics-reporting` 3.0.0.
- **Facts**:
  - `package.json` gives license `CC0-1.0` and `fhirVersions` `["4.0.1"]`.
  - The tarball sha256 is `7a42cdfae8d47f0d39a2ad5c46ec9028ede4848655600e7deaff440b44d4d221`.
  - `package/example/` holds 204 files.
- **Rationale**: it is the latest release, and it is R4, the repository's version (`hl7.fhir.r4.core@4.0.1`).
- **Alternatives**: the 4.0.0 ballot (R5-only) was rejected, because the repository is R4.

## R2: Assembling the fixture (FR-013)

The fixture takes the standalone examples, minus Parameters and Bundle, plus every Bundle entry.

| Measure                                                      | Value                                                                                       |
| ------------------------------------------------------------ | ------------------------------------------------------------------------------------------- |
| Standalone resources                                         | 174                                                                                         |
| Bundle entries                                               | 223 (12 bundles)                                                                            |
| Entries with no `id`                                         | 0                                                                                           |
| Entries duplicating a standalone `Type/id`                   | 11 (standalone kept)                                                                        |
| Entries duplicating an earlier bundle's `Type/id`            | 9                                                                                           |
| Duplicates whose content differs from the kept copy          | 8 raw; 0 once narrative is stripped and references rewritten (measured at T011)             |
| **Merged resources**                                         | **377**                                                                                     |
| `urn:uuid` fullUrls / distinct                               | 173 / 140                                                                                   |
| `urn:uuid` fullUrls reused across bundles for different keys | 15                                                                                          |
| References after merge: `Type/id` / `urn:` / `#contained`    | 640 / 473 / 2                                                                               |
| Dangling `Type/id` or `urn:` after rewrite                   | 0                                                                                           |
| Ids longer than 54 characters                                | 6 (`Inline-Instance-for-oncologyexamples-r4-withGrouping-10`…`-15`, one a DiagnosticReport) |

The merged set by type:

- Observation 263, DiagnosticReport 15, Patient 14, MolecularSequence 14;
- DocumentReference 13, Specimen 12, Procedure 11, Task 9, ServiceRequest 8;
- Organization 7, Practitioner 7, MedicationStatement 2, RiskAssessment 1, Device 1.

### Decisions

- **`urn:uuid` rewriting is scoped to its bundle.** Each bundle's references are rewritten through that bundle's own `fullUrl → Type/id` map. A global map would send 15 references to the wrong resource.
- **Duplicate precedence.** A standalone example beats a bundle entry. Among bundles, the first in sorted bundle-id order wins. Both counts go in SOURCE.md.
- **Long ids are shortened, not dropped.** The test prefix is `t` + 8 hex + `-`, 10 characters, and FHIR ids are limited to 64. Any id longer than 54 characters becomes `id[:41] + "-" + sha256(id)[:12]`, and every reference to it is rewritten the same way. Dropping the ids would lose a DiagnosticReport and its result edges. This replaces the spec's "excluded" edge case for ids.
- **Contained resources stay as they are.** 2 `#…` references point to contained resources in two oncology bundles. They are local to their resource and are neither edges nor unresolved rows. SOURCE.md records them.
- **`http://example.org/fhir/Type/id` fullUrls** (50) are resolved to `Type/id` like `urn:uuid` ones. After the merge, no reference uses an absolute URL.
- **Narrative `text` is removed**, as for CPG. Nothing else changes.

The vendored output is one `collection` Bundle, `tests/e2e/fixtures/fhir/genomics/genomics-reporting-3.0.0.json`. Its `entry.resource` already holds `Type/id` references, so the loader PUTs each resource in turn, as the CPG smoke does.

**Alternatives**:

- POSTing the IG's transaction bundles was rejected: server-assigned ids break the fixed expected keys (FR-012), and two of the bundles are `collection`, not `transaction`.
- One global urn map was rejected because it misroutes references (the 15 collisions above).

## R3: Search params the fixture exercises

Probed with `HS_FHIRServer_Storage_Json.SearchColumn` for repo `1||1`.

- **Observation reference params**: `based-on`, `derived-from`, `device`, `encounter`, `focus`, `has-member`, `part-of`, `patient`, `performer`, `specimen`, `subject`.
  - `subject` and `patient` both index `Observation.subject`, so a Patient subject gives two edges. The counts in US1 report both.
- **Observation token params**: `component-value-concept` (child table `componentValueConcept`), `component-code`, `combo-code`, `value-concept` and `code`. All are multi-value.
- **DiagnosticReport**: `result`, `specimen`, `subject`, `patient`, `performer`, `results-interpreter`, `based-on`.
- **Provenance**: `target`, `agent`, `entity`, `patient` and `location` are references.
- **MolecularSequence**: only `patient` is a reference.
  - FHIRPath would allow `Observation.derivedFrom` → MolecularSequence, and derived-from covers it.
- **Device**: `patient`, `organization` and `location` are references.

The token tables are 220 characters wide (`value_System`, `value_Value`). The longest crosswalked code, an HGVS string, is 54 characters, so nothing truncates.

**Decision**: no registration change. The default 231/232 registration with `denylist=[]` (the test convention) admits every one of these params.

## R4: Component token resolution (FR-006)

`Graph.KG.FHIRGraph.ResolveConcepts` looks up `SearchColumn` generically: `Type='token'` and `ParamName=?`. For a multi-value param it queries `<schema>_<table>.<col>` on `value_System` and `value_Value`.

`component-value-concept` is multi-value with table `Observation`, column `componentValueConcept`. That is the same shape as `code` on Observation, which spec 231 tests. `value-concept` covers the 16 ClinVar codings that sit on `Observation.valueCodeableConcept` rather than on a component.

| System  | Resource         | Path                                       | Codings |
| ------- | ---------------- | ------------------------------------------ | ------- |
| HGNC    | Observation      | `component.valueCodeableConcept`           | 79      |
| HGNC    | DiagnosticReport | `code`                                     | 2       |
| HGNC    | Procedure        | `extension.extension.valueCodeableConcept` | 6       |
| HGVS    | Observation      | `component.valueCodeableConcept`           | 84      |
| SO      | Observation      | `component.valueCodeableConcept`           | 51      |
| SO      | Procedure        | `extension.valueCodeableConcept`           | 10      |
| MONDO   | Observation      | `component.valueCodeableConcept`           | 3       |
| ClinVar | Observation      | `component.valueCodeableConcept`           | 10      |
| ClinVar | Observation      | `valueCodeableConcept`                     | 6       |

- **Decision**: resolve with `params=["component-value-concept", "value-concept"]`. The oracle counts only Observations on those two paths; the Procedure extension and DiagnosticReport `code` codings are not in the oracle.
- **Contingency**: if resolution fails, the fix lands in `ResolveConcepts` under FR-006, with a rule test first.

## R5: The ontology slice (FR-005)

### Pins

| Source        | Pin                                                                                                                               | sha256                                                             | Licence   |
| ------------- | --------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ | --------- |
| MONDO         | release `2026-09-01`, `http://purl.obolibrary.org/obo/mondo/releases/2026-09-01/mondo.owl` (254,230,660 bytes, 3,196,166 triples) | `358230f024897bdb7dd29ef3c19c59df3c6d7597d0b74b5ce926f7591f215105` | CC BY 4.0 |
| SO            | git commit `4340c143bac3578bba0c013d02e8c5f0e51ad14a` (2026-08-07), `Ontology_Files/so.owl` (3,974,970 bytes, 45,661 triples)     | `28d19f7767d8848ceb9088658079ede9b467f4ee95205220520229a45582c6aa` | CC BY 4.0 |
| Biolink Model | tag `v4.4.5` (the yaml reports 4.4.4)                                                                                             | n/a (predicate IRIs only)                                          | CC0       |

The SO versionIRI `http://purl.obolibrary.org/obo/so/2026-08-07/so.owl` returns 404: the PURL redirects to a retired SourceForge svn path. The GitHub release tag `v3.1` is from 2018. A commit pin on the raw GitHub URL is the only reproducible SO pin.

### Ids

| Kind    | IRI                                                      |
| ------- | -------------------------------------------------------- |
| gene    | `http://identifiers.org/hgnc/N` (Biolink prefix map)     |
| disease | `http://purl.obolibrary.org/obo/MONDO_N`                 |
| SO      | `http://purl.obolibrary.org/obo/SO_N`                    |
| ClinVar | `http://identifiers.org/clinvar:N`                       |
| HGVS    | `urn:ivg233:hgvs:` + `urllib.parse.quote(code, safe="")` |

Biolink's prefix map gives CLINVAR as `http://identifiers.org/clinvar` with no separator, so a naive expansion yields `…/clinvar13961`. The fixture uses the identifiers.org `clinvar:` form, and a unit test pins it. Some fixture ClinVar codes are RCV accessions (`RCV000664188.1`), not variation ids; they are kept as given. Biolink has no HGVS prefix, hence the `urn:` form.

### Predicates

- `rdfs:subClassOf`, child → parent, asserted named-class edges only.
- `biolink:gene_associated_with_condition`, gene → disease. MONDO states `MONDO_X rdfs:subClassOf [owl:onProperty RO_0004003; owl:someValuesFrom hgnc/N]` (7,450 such axioms). Biolink maps no predicate to RO:0004003; its parent RO:0004000 is a narrow mapping of `condition associated with gene`, whose inverse `gene associated with condition` has domain gene and range disease.
- `biolink:is_sequence_variant_of`, variant → gene, when an HGVS or ClinVar code and an HGNC code are in the same Observation.

All three point toward the disease or class, so one `direction="in"` walk goes class → subclass → gene → variant.

### Closure

- 72 MONDO diseases have an RO:0004003 axiom to one of the fixture's 42 HGNC codes, covering 29 genes. With cystic fibrosis (`MONDO_0009061`, coded in the fixture; CFTR is not in the fixture) that is 73 seeds and 269 ancestors.
- SO: the 20 fixture codes have 26 ancestors.
- Codeless genes (JAK2, KDR, ERBB4) have a display only, and stay unmapped.

### Stop-list

| IRI                                               | Label                                       | Why                                  |
| ------------------------------------------------- | ------------------------------------------- | ------------------------------------ |
| `BFO_0000001`, `…0002`, `…0016`, `…0017`, `…0020` | BFO upper classes                           | not diseases                         |
| `MONDO_0000001`                                   | disease                                     | root; above all 73 seeds             |
| `MONDO_0700096`                                   | human disease                               | above all 73 seeds                   |
| `MONDO_0003847`                                   | hereditary disease                          | above 70+ seeds                      |
| `MONDO_7770006` to `MONDO_7770009`                | "disease by …" groupings                    | organizational, not clinical classes |
| `SO_0000110`, `SO_0000001`, `SO_0001411`          | sequence_feature, region, biological_region | roots                                |
| `SO_0001060`, `SO_0002072`                        | sequence_variant, sequence_comparison       | above every fixture variant code     |

### Seeds

| Seed                        | IRI             | Walk         | Why                                                                                                           |
| --------------------------- | --------------- | ------------ | ------------------------------------------------------------------------------------------------------------- |
| inborn errors of metabolism | `MONDO_0019052` | `in`, hops 6 | 4 levels above ACAD9 deficiency (`MONDO_0012624`, via `MONDO_0017713` fatty acid oxidation), + gene + variant |
| CYP2C19                     | `hgnc/2621`     | hops 0       | the display trap: `HGNC:262` is displayed CYP2C19                                                             |
| BRCA1                       | `hgnc/1100`     | hops 0       | absent from the fixture: empty, no error                                                                      |
| protein_altering_variant    | `SO_0001818`    | `in`, hops 3 | covers frameshift directly, missense and stop_gained through `SO_0001992` nonsynonymous_variant               |

### Coding flaws in the IG examples

- `SO_0002054` uses the underscore form; normalized.
- `HGNC:262` is displayed "CYP2C19"; the code wins (CYP2C19 is `HGNC:2621`).
- SO now labels `SO_0002073` "no_sequence_alteration"; the fixture says "wild type". Both wild-type codes (`SO:0002073`, `SO:1000002`) map to their own IRIs.

**Alternatives**:

- The hand-built `diseases.json` of 4 diseases was replaced by the vendored ontology (ontology session Q2).
- `materialize_inference` for the closure was rejected until FR-015's E2E shows its edges reach `^KG` (Q7).
- HPO, GENO and FALDO were rejected as non-goals.

## R6: PPR ranking (FR-007)

`fhir_concept_ppr` does expand → resolve → `kg_PERSONALIZED_PAGERANK(bidirectional=True, graph=g)` with `top_k=50` by default.

The repository also holds spec 231's 2,000 bulk resources and other runs' fixtures, so the test passes `top_k=None`. A linked Patient cannot then fall off a cut.

**Assertion**:

- Every run-prefixed Patient that the oracle Observations reference is in the results with a score above 0.
- Its score is greater than the maximum score of every Patient no seed Observation references, from any run.

The test prints the top 20 as `(key, type, score)`.

## R7: Neighbourhood for US3

`kg_SUBGRAPH`, `khop` and `kg_NEIGHBORS` take no graph id and walk `^KG` or Cypher over every graph. They are not graph-scoped.

**Decision**: US3 reads the two-hop neighbourhood as an undirected walk over `Graph_KG.rdf_edges WHERE graph_id = ?`, using a test helper. The chain it walks is prediction ← `target` ← Provenance → `agent` Device / `entity` inputs, which is two hops with one reversal.

The test cross-checks with `kg_PERSONALIZED_PAGERANK([prediction], bidirectional=True, graph=GRAPH, return_top_k=None)`. The Device and every input must get a non-zero score.

**Alternative**: adding a `graph` argument to `kg_SUBGRAPH` was rejected. It is a new operator surface, which the spec's non-goals exclude.

## R8: Loading and prefixing (FR-002, FR-003)

The CPG smoke's `_prefixed` rewrites every `Type/id` substring that is followed by `"`, `|`, `/` or `#`, longest id first. The same rule applies to the genomics bundle once the vendored file holds only `Type/id` references.

**Decision**: move the helper to `tests/e2e/fhir_conftest.py` as `prefix_resources(resources, prefix) -> list[dict]`. It takes a resource list and does not read the file. The CPG smoke switches to it unchanged.

- Unit tests pin the rule, including an id that is a prefix of another id.
- Load goes through `FhirLoader.put`, which is `IVGTest.FHIRLoad.Dispatch`. Teardown deletes in reverse order, then syncs.

An example that the server rejects on PUT is a finding. It is recorded in SOURCE.md and dropped by the vendoring script's exclusion list. The first E2E run shows whether any exist, and the plan does not assume any.

## R9: Timings (FR-011)

Each measurement is the median of 5 runs, taken with `time.perf_counter`:

- `fhir_resolve_concepts` for the expanded `MONDO_0019052` seed;
- `fhir_concept_ppr` from `MONDO_0019052` with `direction="in"`, `hops=6`.

The test prints both and `docs/FHIR_GRAPH.md` records them next to spec 231's figures (resolve 6.6 ms and pipeline 67 ms at 2,000 resources). The tests assert no threshold.

## R10: Docs parity (US4)

- **Decision**: the docs' genomics section carries a per-param edge-count table for the fixture.
  - The US1 E2E parses that table and asserts it equals the live counts for this run's keys.
  - A unit test asserts the section exists and names each non-goal. The concept counts in the doc must equal those computed from the vendored files.
- **Rationale**: this turns "numbers match" into a check instead of a promise. Timings vary, so they are the one unchecked number.

## Measured (US1)

`tests/e2e/test_233_genomics_topology_e2e.py -s`, 2026-09-24, 377 resources, about 40 s.

| param                | edges |
| -------------------- | ----- |
| based-on             | 14    |
| collector            | 4     |
| derived-from         | 113   |
| focus                | 3     |
| general-practitioner | 3     |
| has-member           | 41    |
| patient              | 314   |
| performer            | 279   |
| requester            | 4     |
| result               | 203   |
| results-interpreter  | 2     |
| specimen             | 69    |
| subject              | 314   |

Total 1,363 edges. Contained references 2. Unresolved rows: none.

The first run failed on 60 references with no edge. None is an engine gap: no
search param indexes their element path, so the sync correctly makes no edge.
`unindexed_refs` names them by path (distinct source, path and target):

| element path                         | refs |
| ------------------------------------ | ---- |
| `extension.valueReference`           | 33   |
| `extension.extension.valueReference` | 16   |
| `reasonReference` (Task)             | 9    |
| `asserter`                           | 2    |
| `parent`                             | 1    |
| `request`                            | 1    |

That is 62 in total. The 60 were occurrences whose source and target pair had
no edge; 4 of the 62 extension references share a pair with an indexed edge,
and 2 occurrences repeat. Task `reasonReference` has no R4 search param, so the
IG's recommendation Tasks do not link to the Observations they cite.

## Measured (US2)

`tests/e2e/test_233_genomics_concepts_e2e.py -s`, 2026-09-24.

`import_rdf(ontology.ttl, graph="concepts:ivg233")`: 1,049 triples, 456 nodes,
650 edges, 399 labels. Crosswalk: 136 clean, 1 normalized, 3 unmapped.

| Seed                  | Walk       | Concepts | Observations | Oracle Patients                    |
| --------------------- | ---------- | -------- | ------------ | ---------------------------------- |
| `MONDO_0019052`       | in, hops 6 | 20       | 7            | ExamplePatient, CGPatientExample01 |
| `hgnc/2621` (CYP2C19) | hops 0     | 1        | 8            | CGPatientExample01                 |
| `hgnc/1100` (BRCA1)   | hops 0     | 1        | 0            | none                               |
| `SO_0001818`          | in, hops 3 | 6        | 7            | CGPatientExample01                 |

Resolve equals the oracle for every seed. In each non-empty concept-PPR every
oracle Patient scores above every other Patient: 0.105 and 0.087 for the
disease seed, 0.184 for CYP2C19, 0.132 for SO (next Patient: somaticPatient,
0.076; see SOURCE.md, Coding flaws).

The default params (`code` only) find none of the CYP2C19 Observations: the
genes sit in components.

Medians of 5 for the `MONDO_0019052` seed: resolve 4 ms, concept-PPR 25 ms.

The first vendored slice held 3 gene–disease edges, not 72: the streaming OWL
prefilter read only inline restrictions, and MONDO writes most as
`rdf:nodeID` blocks. A `load_owl` unit test now pins both forms.

FR-015: `materialize_inference` inserted inferred rows over SQL with no `^KG`
write, after `import_rdf` had run BuildKG, so no `^KG` walker saw them. Its
domain, range, TransitiveProperty and SymmetricProperty rules read
`rdf_edges` with no graph predicate (the domain/range read under
`LIMIT 50000`). Every read is now graph-scoped and unbounded, each inferred
edge goes through `EdgeScan.WriteAdjacency`, and `retract_inference` takes the
same edges back out of `^KG`.

FR-010: `test_231_ppr_graph_e2e::test_default_graph_walk_stays_in_the_default_graph`
fails whenever an earlier test on the same connection has loaded the Arno library.
Default-graph PPR goes to Arno's `PPRJson`. In a process that has loaded the library,
Rust answers from `^ArnoKG("KG","graph_json")`: its `^ArnoKG("KG","nkg_adj")`
snapshot is absent, and it cannot read the live `^KG("out",0,...)`. A process without
the library falls back to `Graph.KG.PageRank.RunJson` and is right. Two defects sat
behind that JSON:

- `ArnoAccel.BuildGraphJson` walked the pre-spec-214 layout `^KG("out",s,p,o)`.
  Under `^KG("out",graph,s,p,o)` it listed graph keys as nodes and nodes as edge
  types, so the seed had no out-edges. It now walks `GraphKey.ForIndex("")`, the
  default graph only.
- `CacheGraphJson` reuses the JSON while its stamp equals `^KG("__version")`, and
  only `Eraser` bumped that stamp. `EdgeScan.WriteAdjacency`, `WriteAdjacencyShadow`
  (on a new edge), `DeleteAdjacency`, `TraversalBuild.BuildKG` and the two
  `LedgerApply` weight writes now bump it too.

The first pass fixed only the stamp, and the failure came back in the Polish
regression run. `tests/integration/test_233_arno_cache_stamp.py` now calls `PPRJson`
in a process with Arno loaded and checks the rows come from Rust (`node`, not
`RunJson`'s `id`).

Not fixed, and outside this spec: `^ArnoKG("KG","nkg_adj")` is a snapshot of `^NKG`,
which has no graph dimension. The betweenness entry points warm it only when it is
absent, and only `BuildKG` clears it. Once it exists, every Arno `*_global` call
answers from it, across every graph, and stays stale until the next `BuildKG`.

## Measured (US3)

Two model versions (`model-v7`, `model-v8`), each a Device, a prediction
Observation for somaticPatient, and a Provenance whose `entity` is
`EGFR-L858R-var` and `ROS1-Fusion-var`. They were synced once, with no engine
change and no finding.

- `prov-v7` edges: `target` → `pred-v7`, `agent` → `model-v7`, and `entity` →
  each input: 4 edges.
- Within 2 hops of `pred-v7`, over `rdf_edges` both ways, are the Device and
  both inputs.
- Bidirectional PPR from `pred-v7` in the FHIR graph: Device 0.0136, each input
  0.0279.
- Each version's `agent` edge reaches only its own Device.
- After DELETE of `prov-v7` and a sync, no edge names it. `pred-v7` and
  `model-v7` remain nodes.
