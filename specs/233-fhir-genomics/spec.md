# Feature Specification: Genomics on the FHIR graph

**Feature Branch**: `233-fhir-genomics`
**Created**: 2026-09-24
**Status**: Draft
**Input**: Spec 233. Gene and variant concepts to ranked patients, plus model
results with provenance. A 4.1.0 follow-on that lands on top of spec 232.

## Context

The genomics pitch describes IRIS FHIR + IVG as the semantic layer for Genomic
Intelligence. Every genomics claim in it is unmeasured today:

- In the HL7 Genomics Reporting IG, the gene and the variant are codes in
  Observation components. They are tokens, not references, so they are not
  edges.
- Only the `code` token param has been tested through concept resolution.
- No genomics fixture exists.

This spec turns those claims into measured facts using the existing 231/232
graph, resolve and PPR operators. It adds no new operator. It does add one
parameter to an existing operator: a `direction` flag on concept expansion
(FR-014), because an OWL-shaped ontology points `subClassOf` edges from child
to parent.

## Clarifications

### Session 2026-09-24

- Q: Which tests gate the phase: the pinned IG selection, a hand-built fixture,
  or both? → A: The pinned IG selection gates. Tests assert exact keys and
  edges derived from the vendored files; no hand-built genomics fixture.
- Q: Do the IG example Bundles' entries go into the fixture? → A: Yes.
  Standalone examples plus every Bundle entry (377 resources after dedupe),
  with duplicate ids dropped (the standalone file wins) and `urn:uuid` references
  rewritten to `Type/id` at vendoring time.
- Q: Should variants be concept nodes? → A: Yes. HGVS and ClinVar codes map to
  variant concepts. The concept graph size is set by the fixture's distinct
  codes, not by a fixed cap. Edge directions are set by the ontology session
  below.
- Q: Do the timing targets fail the build? → A: No. Median resolve and
  concept-PPR times are recorded and published only. There is no threshold
  assertion.
- Q: How strict is the PPR ranking assertion? → A: Every Patient linked to the
  seed variants appears in the results and outranks every Patient not linked
  to them. The test prints the top 20 with resource types, and no positional
  cutoff is asserted.

### Session 2026-09-24 (ontology grilling)

- Q: Where does the RDF ontology work live? → A: A slice inside 233, not a new
  spec.
- Q: Which ontologies? → A: Sequence Ontology (SO) and MONDO, joined with
  Biolink Model predicates. HPO, GENO, FALDO, LOINC answer lists and
  System/UMLS/Wikidata id mapping are non-goals.
- Q: How is the ontology vendored? → A:
  `python -m tests.e2e.genomics_fixture vendor-ontology --so <path> --mondo <path>`
  parses the pinned OWL releases with rdflib and writes a deterministic
  `ontology.ttl`. SOURCE.md records release IRIs, sha256, licences and the
  Biolink version. The E2E loads the file into `concepts:ivg233` with
  `import_rdf`.
- Q: `subClassOf` points child → parent, but expansion walks out-edges. What
  gives? → A: `fhir_expand_concepts`, `ExpandConcepts` and `fhir_concept_ppr`
  gain `direction="out"|"in"|"both"`. A rule test comes first.
- Q: Which default? → A: `"in"`. The API is new in 4.1.0, so there is no
  compatibility to keep, and `subClassOf`, `skos:broader` and OBO `is_a` all
  point child → parent. Parent → child (`narrower`) graphs, such as the demo's,
  pass `"out"`.
- Q: Node ids? → A: Full IRIs. HGNC `http://identifiers.org/hgnc/N`, MONDO
  `http://purl.obolibrary.org/obo/MONDO_N`, SO
  `http://purl.obolibrary.org/obo/SO_N`, predicates under
  `https://w3id.org/biolink/vocab/`. Labels are `rdf_props`.
- Q: Crosswalk rules for flawed codings? → A: A pure, unit-tested
  `crosswalk_rows(resources)`. It accepts `SO:` and `SO_`. The code wins over
  the display (`HGNC:262` is displayed "CYP2C19"; CYP2C19 is `HGNC:2621`).
  Codeless genes (JAK2, KDR, ERBB4) stay unmapped. The wild-type SO codes map to
  their own IRIs. The E2E prints normalized, clean and unmapped counts.
- Q: Rely on `materialize_inference` for the closure? → A: No. An E2E proves
  whether inferred edges reach `^KG`; if they don't, that is an engine finding
  fixed in this spec. The concept E2E walks asserted `subClassOf` edges with
  hops.
- Q: How much of the ontology is vendored? → A: The full ancestor closure of
  the fixture's codes, minus a named stop-list of roots and upper groupings
  (reasons in SOURCE.md). A test asserts no stop-listed IRI is in the file.
- Q: Where do gene→disease edges come from? → A: MONDO's RO:0004003 ("has
  material basis in germline mutation in") axioms.
- Q: What is the oracle? → A: A pure `expected(...)`, unit-tested first. Four
  seeds: a MONDO ancestor of ACAD9 deficiency, CYP2C19 at hops=0, an absent
  gene (empty, no error), and an SO ancestor of the fixture's variant
  consequences. Resolve MUST equal the oracle. In concept-PPR every oracle
  patient scores above 0 and above every other patient. Resolve and PPR
  medians are printed.
- Q: Teardown of the concept graph? → A: A module fixture loads
  `concepts:ivg233` and drops it in `finally`. A test asserts no concept IRI
  remains.

## User Scenarios & Testing _(mandatory)_

### User Story 1 - Genomics report topology (Priority: P1)

A developer loads the published Genomics Reporting IG examples into the FHIR
repository, syncs the graph and sees which report structure becomes edges:

- report → result Observations;
- implication → variant (derived-from);
- grouping (has-member);
- Observation → Patient;
- Observation → Specimen.

The developer also sees what stays unresolved and why.

**Why this priority**: every later story sits on this fixture. It also settles,
with numbers, the claim that the report chain is in the graph.

**Independent Test**: load the vendored example set, sync, and read the
per-param edge counts and the link report. No other story is needed.

**Acceptance Scenarios**:

1. **Given** the vendored examples loaded through the FHIR service with a
   per-run id prefix, **When** the graph syncs, **Then** a DiagnosticReport in the
   set has a `result` edge to each result Observation it lists that the set
   carries.
2. **Given** an implication Observation whose `derivedFrom` names a variant
   Observation in the set, **When** the graph syncs, **Then** a `derived-from` edge
   runs from the implication to the variant.
3. **Given** the loaded set, **When** the developer requests the link report and
   per-param edge counts, **Then** every reference the set carries is an edge,
   an unresolved row with a named reason, a `#contained` reference, or an
   unindexed reference named by its element path (one no search param covers,
   such as an extension), and the counts are printed.
4. **Given** the run finishes, **When** teardown runs, **Then** every loaded
   resource is deleted and the graph resynced.

---

### User Story 2 - Ontology concept to ranked patients (Priority: P1)

An analyst starts from an ontology class: a MONDO disease grouping, an HGNC
gene, or an SO variant-consequence class. The class lives in a vendored slice
of SO and MONDO joined by Biolink predicates. The analyst gets:

- the Observations whose values carry a code under that class;
- the patients ranked around them.

This uses the existing resolve and concept-PPR operators with the component
token params, plus the new `direction` flag on concept expansion.

**Why this priority**: this is the unmeasured link the pitch leans on hardest,
"disease → gene → variant → patient", on public ontologies rather than a
hand-built toy.

**Independent Test**: load `ontology.ttl` into `concepts:ivg233`, add the
crosswalk rows, then call resolve and concept-PPR with
`params=["component-value-concept", "value-concept"]`. Compare each seed with
the oracle.

**Acceptance Scenarios**:

1. **Given** the MONDO class "inborn errors of metabolism"
   (`MONDO_0019052`), **When** the analyst expands it with `direction="in"`
   and resolves, **Then** the result equals the oracle: every Observation
   carrying a code for a gene associated with a disease under that class, or
   for a variant of such a gene.
2. **Given** the CYP2C19 gene (`hgnc/2621`) at `hops=0`, **When** it is
   resolved, **Then** the result is exactly the Observations carrying
   `HGNC:2621`. The mis-displayed `HGNC:262` is not among them.
3. **Given** a gene with no code in the set (BRCA1, `hgnc/1100`), **When** it
   is resolved, **Then** the result is empty and no error is raised.
4. **Given** the SO class `protein_altering_variant` (`SO_0001818`), **When**
   it is expanded with `direction="in"` and resolved, **Then** the result equals
   the oracle: the Observations carrying frameshift, missense or stop-gained
   codes.
5. **Given** the default params (`code` only), **When** the CYP2C19 gene is
   resolved, **Then** the variant Observations are not returned. This records
   that component params must be named.
6. **Given** each non-empty seed, **When** the analyst runs concept-PPR,
   **Then** every Patient the oracle Observations reference scores above 0 and
   above every Patient they don't reference. The test prints the top 20 with
   resource types.

---

### User Story 3 - Model result with provenance (Priority: P2)

A data scientist writes a model's prediction back as an Observation, with a
Provenance naming:

- the prediction (target);
- the model version as a Device (agent);
- the input Observations (entity).

After sync, the prediction's neighbourhood reaches the model and the inputs.

**Why this priority**: this is the learning loop the requesters asked for, using
only standard FHIR. It ranks below the gene path because it proves plumbing
rather than a new query.

**Independent Test**: PUT a Device, a prediction Observation and a Provenance
against fixture inputs, sync, and assert the edges and the neighbourhood.

**Acceptance Scenarios**:

1. **Given** a Provenance with target, agent.who and entity set, **When** the
   graph syncs, **Then** edges `target` → prediction, `agent` → Device and `entity`
   → each input exist, sourced from the Provenance.
2. **Given** the synced graph, **When** the neighbourhood of the prediction is
   read to two hops, **Then** it contains the Device and every input Observation.
3. **Given** a second model version (a new Device) and its own Provenance on a
   new prediction, **When** the graph syncs, **Then** each prediction reaches only
   its own Device through its Provenance.
4. **Given** the Provenance is deleted, **When** the graph syncs, **Then** its
   edges are gone.

---

### User Story 4 - Documented genomics shape (Priority: P3)

A reader of the FHIR graph documentation learns:

- which parts of a genomics report are edges, which are tokens resolved through
  the crosswalk, and which live in the concept graph;
- the arrow directions (event → patient);
- the measured numbers from stories 1–3;
- what is not built.

**Why this priority**: it stops the pitch from overclaiming, but it depends on
the measurements.

**Independent Test**: the section exists, and its numbers match those printed by
the story 1–3 tests. Markdown lint is clean.

**Acceptance Scenarios**:

1. **Given** the doc section, **When** it is compared with the test output,
   **Then** the counts match, and the timings are the medians the story 2
   test printed.
2. **Given** the doc section, **When** it is read, **Then** it lists each
   non-goal below as not built.

### Edge Cases

- **A reference to a resource the vendored set doesn't carry** (for example an
  Organization or Practitioner left out of the selection): it is reported as
  unresolved with a named reason, not dropped silently. None occur at 3.0.0
  after the reference rewrite; the story 1 test asserts the rule in general.
- **Variant codes in systems with no crosswalk row** (RefSeq): they resolve
  to nothing, by design. HGNC, HGVS, ClinVar, SO and MONDO are crosswalked.
- **Flawed codings in the IG examples**: `SO_0002054` (underscore form) is
  normalized; `HGNC:262` displayed "CYP2C19" maps by code, not display; genes
  with a display and no code (JAK2, KDR, ERBB4) stay unmapped. The E2E prints
  each count.
- **Ontology roots and upper groupings** (BFO, `disease`, `human disease`, the
  "disease by …" groupings, `sequence_feature`, `region`): left out of the
  vendored slice through a named stop-list, so a walk never floods through a
  root.
- **Component values carried as a Quantity or string** rather than a
  CodeableConcept: they are not token matches. These are reported, not claimed.
- **Provenance.target as a PPR hub**: many predictions under one Provenance turn
  it into a hub. Documented as a denylist candidate (`Provenance.target`), not
  denied by default.
- **Ids that would exceed 64 characters after prefixing** (6 at 3.0.0, all
  over 54): shortened at vendoring to `id[:41]-sha256(id)[:12]`, with every
  reference to them rewritten. SOURCE.md records the count.
- **Examples that fail FHIR validation on PUT**: excluded, and the exclusion
  is recorded in SOURCE.md.
- **Contained resources** (2 `#…` references in two oncology Bundles): left
  as they are. They are neither edges nor unresolved rows.
- **Other runs' resources in the shared test namespace**: every assertion
  filters to this run's prefixed keys.

## Requirements _(mandatory)_

### Functional Requirements

- **FR-001**: The repository MUST vendor a pinned selection of the HL7 Genomics
  Reporting IG examples, with the package name, version, sha256, license, fetch
  date, selection rule and any changes recorded in a SOURCE.md.
- **FR-002**: The fixture MUST load through the FHIR service's request dispatch,
  not by direct table writes, so that search tables are the server's own.
- **FR-003**: Every id and every `Type/id` reference in the fixture MUST take a
  per-run prefix, so that runs never resolve against each other's resources.
- **FR-004**: The story 1 test MUST assert the `result`, `derived-from`,
  `subject` and `specimen` edges the fixture's references imply. It MUST also
  assert `has-member` wherever the fixture uses `hasMember`. It MUST print
  per-param edge and unresolved counts.
- **FR-005**: The concept fixture MUST be a vendored slice of SO and MONDO
  in `ontology.ttl`, written by `vendor-ontology` from the pinned OWL files.
  - Nodes are full IRIs (Clarifications, ontology session), with `rdfs:label`.
  - Class edges are asserted `rdfs:subClassOf` over the ancestor closure of the
    fixture's SO and MONDO codes and of every MONDO disease with an RO:0004003
    axiom to a fixture gene, minus the stop-list.
  - `gene biolink:gene_associated_with_condition disease` comes from the
    RO:0004003 axioms.
  - `variant biolink:is_sequence_variant_of gene` joins each HGVS or ClinVar
    code to each HGNC code in the same Observation.
  - Every edge points toward the disease or class, so one `direction="in"`
    walk goes class → subclass → gene → variant.
  - Crosswalk rows for every HGNC, HGVS, ClinVar, SO and MONDO code MUST be
    added through the existing crosswalk API.
  - Counts MUST be computed and printed, not hard-coded in the builder.
- **FR-006**: Resolution through `component-value-concept` and `value-concept`
  MUST return exactly the Observations whose component value or value carries
  a crosswalked code. If it does not, the defect MUST be fixed in the existing
  resolve path within this spec.
- **FR-007**: For each non-empty seed, concept-PPR MUST score every Patient the
  oracle Observations reference above 0 and above every Patient they don't
  reference. The test MUST print the top 20 results with their resource types,
  so hubs such as Organization and Practitioner are visible.
- **FR-008**: A model result written as Observation + Provenance + Device MUST
  yield `target`, `agent` and `entity` edges on the next sync, with no
  configuration beyond the default registration.
- **FR-009**: The documentation MUST gain a genomics section covering edges
  versus tokens versus concept graph, arrow direction, measured counts and
  timings, the hub caveat and the non-goals.
- **FR-010**: The existing 231 and 232 E2E suites and the FHIR demo E2E MUST
  pass unchanged.
- **FR-011**: Tests MUST record and print the median resolve time and
  concept-PPR time for the fixture size. They MUST NOT assert a time limit.

- **FR-012**: The pinned IG selection MUST be the phase-gate fixture. Expected
  keys, edges and resolve results MUST be derived from the vendored files, and
  the tests MUST assert them exactly. The tests are gating E2E tests, not
  `slow` smoke tests, and there is no separate hand-built genomics fixture.
- **FR-013**: The fixture MUST contain every standalone example except
  Parameters and Bundle, plus every entry of the 12 example Bundles. Where a
  Bundle entry has the same `Type/id` as a standalone example, it MUST be
  dropped and the standalone kept (11 at 3.0.0). Where two Bundles share a
  `Type/id`, the first in sorted bundle-id order MUST win (9 at 3.0.0). The
  `urn:uuid` and absolute fullUrl references (473 after the merge) MUST be
  rewritten to `Type/id` through each Bundle's own fullUrl map, because 15
  `urn:uuid` values are reused across Bundles for different resources. An
  entry with no id MUST get a deterministic one: the last segment of its
  fullUrl, which for `urn:uuid:` is the uuid (none at 3.0.0). SOURCE.md
  records the counts: kept, dropped as duplicates (standalone / bundle), ids
  shortened, contained references and ids assigned.
- **FR-014**: `fhir_expand_concepts`, `Graph.KG.FHIRGraph.ExpandConcepts` and
  `fhir_concept_ppr` MUST accept `direction` in `"out"`, `"in"`, `"both"`,
  default `"in"`. `"in"` walks `^KG("in", ...)`. Any other value raises
  `ValueError` before IRIS is called. Callers over `narrower` graphs (the demo
  and the 231 pipeline E2E) pass `"out"`.
- **FR-015**: An E2E MUST show whether edges written by `materialize_inference`
  reach `^KG`. If they don't, the method MUST rebuild the adjacency it
  invalidates, and its rule queries MUST be scoped to the graph being
  inferred.

### Non-goals

- Patient or phenotype embeddings for FHIR nodes.
- A literature or publication graph, and "ValidatedBy Experiment" or
  "Publication" links.
- VCF or raw variant storage.
- Knowledge/patient namespace co-residence as a security design. The test
  co-locates the two graphs; the namespace remains the security boundary.
- Any new operator or cross-graph query. The `direction` flag (FR-014) is a
  parameter on an existing operator.
- HPO, GENO, FALDO, LOINC answer lists, and System/UMLS/Wikidata id mapping.
- Reasoning beyond asserted `subClassOf`: the E2E walks hops, it doesn't
  materialize a closure.
- Release or publish.

### Key Entities

- **Genomics fixture**: 377 resources, from the standalone IG examples
  plus the entries of the IG example Bundles. They include DiagnosticReports,
  variant, haplotype, genotype and implication Observations, MolecularSequence,
  Patient, Specimen, ServiceRequest, Organization, Practitioner and Task. They
  are loaded under a per-run prefix.
- **Ontology slice** (`concepts:ivg233`): SO and MONDO classes, HGNC genes,
  and HGVS/ClinVar variants as IRIs. `subClassOf` runs child → parent,
  `gene_associated_with_condition` gene → disease, and `is_sequence_variant_of`
  variant → gene.
- **Crosswalk row**: (code system, code) → IRI, for HGNC, HGVS, ClinVar, SO
  and MONDO.
- **Model result**: a prediction Observation, a Device standing for one model
  version, and a Provenance joining the prediction to the Device and the inputs.

## Success Criteria _(mandatory)_

### Measurable Outcomes

- **SC-001**: 100% of references in the loaded genomics set are edges,
  unresolved rows with a named reason, `#contained` references, or unindexed
  references named by element path.
- **SC-002**: Each of the four seeds resolves to exactly its oracle set. For
  each non-empty seed, every oracle Patient scores above 0 and above every
  other Patient in concept-PPR.
- **SC-003**: A prediction's two-hop neighbourhood contains its model Device and
  100% of its inputs.
- **SC-004**: Median resolve and concept-PPR times for the fixture are
  recorded and published in the docs, next to the spec 231 numbers for 2,000
  resources (resolve 6.6 ms, pipeline 67 ms). They are not asserted.
- **SC-005**: The 231, 232 and demo E2E suites keep a 100% pass rate.

## Assumptions

- **IG version**: `hl7.fhir.uv.genomics-reporting` 3.0.0, the latest release,
  targets R4. Its license is CC0-1.0, and the package sha256 is
  `7a42cdfae8d47f0d39a2ad5c46ec9028ede4848655600e7deaff440b44d4d221` (checked
  2026-09-24). The package has 204 examples. Counted over the standalone
  examples only, before the Bundle merge, Observation component values use
  HGNC (`http://www.genenames.org`, 46), HGVS (40), RefSeq (40), Sequence
  Ontology (39) and ClinVar (3). After the merge, 42 distinct HGNC codes, 73
  HGVS, 11 ClinVar, 20 SO and 2 MONDO codes appear across all resources
  (research R5).
- **Ontology pins**: MONDO release 2026-09-01, SO at git commit
  `4340c143bac3578bba0c013d02e8c5f0e51ad14a` (2026-08-07), both CC BY 4.0;
  Biolink Model v4.4.5, CC0.
- **Component params**: IVGFHIR indexes `component-value-concept`,
  `value-concept` and `component-code` as TOKEN search columns for Observation
  (verified in the live SearchColumn table). The resolve path looks params up
  generically, so no code change is expected. FR-006 covers the case where
  that is wrong.
- **Loader**: the id-prefixing logic from the CPG smoke is reused, factored into
  a shared helper if two tests need it.
- **Test environment**: tests run against `ivg-iris-enterprise` (port 31972),
  namespace IVGFHIR, with the concept graph in the same namespace for the test
  only.
- **Model version**: a model version is represented as a Device, with the
  version in `Device.version`. No new resource type or profile is introduced.
