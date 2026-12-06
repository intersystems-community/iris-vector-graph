<!-- markdownlint-disable MD013 -->

# Contract: fixture tooling and the direction flag

The public library interface gains one parameter (below). The existing operators cover every other call the spec makes:

- `fhir_graph_register`, `fhir_graph_sync` and `fhir_link_report`;
- `fhir_resolve_concepts`, `fhir_expand_concepts` and `fhir_concept_ppr`;
- `code_crosswalk_add`, `import_rdf` and `kg_PERSONALIZED_PAGERANK`.

## `direction` (FR-014)

```python
engine.fhir_expand_concepts(concept_graph, ids, predicates=None, hops=1, direction="out")
engine.fhir_concept_ppr(graph, concept_graph, ids, hops=1, ..., direction="out")
```

```objectscript
ClassMethod ExpandConcepts(pConceptGraph, pIdsJson, pPredicatesJson, pHops, pDirection As %String = "out") As %String
```

- `"out"` walks `^KG("out", gk, s, p, o)`, as before; `"in"` walks `^KG("in", gk, o, p, s)`; `"both"` does both at every hop.
- Python raises `ValueError` for any other value before IRIS is called. ObjectScript returns `{"status":"error"}`.
- Seeds are always in the result.

The FR-006 contingency in `ResolveConcepts` keeps its signature. The FR-015 fix to `materialize_inference` keeps its signature.

## `tests/e2e/fhir_conftest.py`

```python
def prefix_resources(resources: list[dict], prefix: str) -> list[dict]:
    """Deep copies with every id set to f"{prefix}-{id}", and every `Type/id`
    substring naming one of `resources` rewritten to `Type/{prefix}-id`, but only
    where it is followed by `"`, `|`, `/` or `#`. Longest ids are rewritten first.
    Substrings naming a key outside `resources` are left alone."""
```

`test_232_fhir_cpg_smoke_e2e._prefixed` becomes a call to `prefix_resources` on the bundle's entries. Its behaviour does not change.

## `tests/e2e/genomics_fixture.py`

These functions are pure: none touches IRIS.

```python
SYSTEMS = {
    "http://www.genenames.org": "hgnc",
    "http://varnomen.hgvs.org": "hgvs",
    "http://www.ncbi.nlm.nih.gov/clinvar": "clinvar",
}
CONCEPT_GRAPH = "concepts:ivg233"
FIXTURE = "tests/e2e/fixtures/fhir/genomics/genomics-reporting-3.0.0.json"

def assemble(examples: list[dict]) -> tuple[list[dict], dict]:
    """IG example resources -> (merged resources, counts).

    - Drops Parameters, expands Bundles, and rewrites each bundle's `urn:`/`http`
      fullUrl references through that bundle's own map.
    - Dedupes with standalone first, then bundles in sorted-id order.
    - Shortens ids over 54 characters to `id[:41]-sha256(id)[:12]`, together with
      their references, and strips `text`.
    - counts keys: standalone, bundle_entries, dup_standalone, dup_bundle,
      differing, shortened, contained_refs, assigned, kept.
    - Raises ValueError on a reference that resolves to no resource in its scope."""

def expected_edges(resources: list[dict]) -> set[tuple[str, str, str]]:
    """(s_key, param, o_key) for every reference element, mapped to its search
    param per research R3. A Patient subject yields both `subject` and `patient`.
    This is the oracle for FR-004 and SC-001."""

def model_result(version: int, patient_key: str, input_keys: list[str]) -> list[dict]:
    """[Device model-v{version}, Observation pred-v{version}, Provenance prov-v{version}],
    shaped as in data-model.md. Unprefixed; the caller prefixes."""

def load_fixture(path: str = FIXTURE) -> list[dict]:
    """The vendored collection Bundle's resources."""

STOP: dict[str, str]  # IRI -> reason, research R5

def code_iri(system: str, code: str) -> str | None:
    """The concept IRI for a coding, or None for an uncrosswalked system (RefSeq).
    Accepts `SO:` and `SO_`, `HGNC:`, `MONDO:`; ClinVar -> identifiers.org `clinvar:`;
    HGVS -> `urn:ivg233:hgvs:` + quote(code, safe="")."""

def crosswalk_rows(resources: list[dict]) -> tuple[list[tuple[str, str, str]], dict]:
    """Distinct (system, code, iri) over every coding in the resources, and
    counts {normalized, clean, unmapped}. The code wins over the display."""

def ontology_triples(so, mondo, resources: list[dict]) -> set[tuple]:
    """rdflib Graphs in, (s, p, o) IRI/Literal triples out: subClassOf closure minus
    STOP, rdfs:label, gene_associated_with_condition (RO:0004003), is_sequence_variant_of."""

def expand(edges, seeds: list[str], hops: int, direction: str = "out") -> set[str]:
    """Mirrors ExpandConcepts over (s, p, o) triples; seeds included."""

def expected(resources: list[dict], iris: set[str]) -> set[str]:
    """The `Observation/id` keys whose component value or value carries a code
    whose code_iri is in iris. The oracle for FR-006 and SC-002."""

def patients_of(resources: list[dict], obs_keys: set[str]) -> set[str]:
    """The `Patient/id` keys that `subject` points to from obs_keys."""
```

### CLI (vendoring, run once by a developer)

```text
python -m tests.e2e.genomics_fixture vendor <package.tgz> [--exclude Type/id ...]
```

- Verifies the tarball's sha256 against the pinned value, and exits 1 on a mismatch.
- Writes `genomics-reporting-3.0.0.json` and prints the counts block that SOURCE.md records.

```text
python -m tests.e2e.genomics_fixture vendor-ontology --so <so.owl> --mondo <mondo.owl>
```

- Verifies both sha256 values against research R5, and exits 1 on a mismatch.
- Writes `ontology.ttl` as sorted N-Triples lines and prints node and edge counts.

## `tests/e2e/fhir_conftest.py` additions for E2E

```python
def graph_edges(conn, keys: set[str]) -> list[tuple[str, str, str]]:
    """(s, p, o_id) in GRAPH where s is in keys."""

def neighbourhood(conn, key: str, hops: int) -> set[str]:
    """An undirected walk over Graph_KG.rdf_edges WHERE graph_id = GRAPH. The seed is excluded."""
```

## Test files

| File                                             | Kind        | Covers                                                                                |
| ------------------------------------------------ | ----------- | ------------------------------------------------------------------------------------- |
| `tests/unit/test_233_fixture_prefix.py`          | unit        | `prefix_resources`                                                                    |
| `tests/unit/test_233_genomics_fixture.py`        | unit        | `assemble`, `expected_edges`, the vendored-file invariants, and the SOURCE.md counts  |
| `tests/unit/test_233_genomics_ontology.py`       | unit        | `code_iri`, `crosswalk_rows`, `ontology_triples`, `expand`, `expected`, the stop-list |
| `tests/unit/test_233_genomics_docs.py`           | unit        | the docs section, the non-goals, and the concept counts                               |
| `tests/e2e/test_233_genomics_topology_e2e.py`    | E2E         | US1: FR-002 to FR-004, SC-001, and the docs edge table                                |
| `tests/e2e/test_233_genomics_concepts_e2e.py`    | E2E         | US2: FR-005 to FR-007, FR-011, FR-014, SC-002, SC-004                                 |
| `tests/e2e/test_233_provenance_e2e.py`           | E2E         | US3: FR-008, SC-003                                                                   |
| `tests/integration/test_233_expand_direction.py` | integration | FR-014 rule on `ExpandConcepts`                                                       |
| `tests/e2e/test_233_inference_adjacency_e2e.py`  | E2E         | FR-015                                                                                |

Every E2E file carries `pytestmark = [pytest.mark.e2e]` with no `slow` marker (FR-012).
