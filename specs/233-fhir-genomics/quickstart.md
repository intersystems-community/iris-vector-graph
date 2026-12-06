# Quickstart: Genomics on the FHIR graph

This guide uses the `ivg-iris-enterprise` container (port 31972) and the
`IVGFHIR` namespace, installed as described in `tests/e2e/fhir_conftest.py`.

## 1. Vendor the IG (once)

```bash
curl -sL https://packages.fhir.org/hl7.fhir.uv.genomics-reporting/3.0.0 -o /tmp/gr.tgz
.venv/bin/python -m tests.e2e.genomics_fixture vendor /tmp/gr.tgz
```

The command checks the sha256 first. It then writes
`tests/e2e/fixtures/fhir/genomics/genomics-reporting-3.0.0.json` and prints the
counts that `SOURCE.md` records: kept 377, duplicates 11 + 9, ids shortened 6,
contained references 2.

Vendor the ontology slice (once), from the pinned files in research R5:

```bash
.venv/bin/python -m tests.e2e.genomics_fixture vendor-ontology \
  --so /tmp/onto/so.owl --mondo /tmp/onto/mondo.owl
```

It prints `nodes: 456, edges: 650, labels: 399` and the edges per predicate
(subClassOf 523, gene_associated_with_condition 72, is_sequence_variant_of 55).
It took 7 s here.

## 2. Run the gates

```bash
export IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972
.venv/bin/pytest tests/unit/test_233_*.py
.venv/bin/pytest tests/e2e/test_233_genomics_topology_e2e.py -s   # US1
.venv/bin/pytest tests/integration/test_233_*.py tests/e2e/test_233_inference_adjacency_e2e.py
.venv/bin/pytest tests/e2e/test_233_genomics_concepts_e2e.py -s   # US2
.venv/bin/pytest tests/e2e/test_233_provenance_e2e.py -s          # US3
.venv/bin/pytest tests/e2e/test_231_*.py tests/e2e/test_232_*.py tests/e2e/test_fhir_demo_e2e.py
```

## 3. From an ontology class to ranked patients

```python
from tests.e2e.fhir_conftest import GRAPH
CG = "concepts:ivg233"
P = ["component-value-concept", "value-concept"]
IEM = "http://purl.obolibrary.org/obo/MONDO_0019052"  # inborn errors of metabolism

ids = engine.fhir_expand_concepts(CG, [IEM], hops=6, direction="in")
engine.fhir_resolve_concepts(GRAPH, CG, ids, params=P)
# -> the Observations carrying a gene or variant under that class
# with the default params=["code"] -> no variant Observations

scores = engine.fhir_concept_ppr(
    GRAPH, CG, [IEM], hops=6, direction="in", params=P, top_k=None,
)
# Patients the oracle Observations reference score above all others.
```

## 4. Model result with provenance

PUT these three resources:

- `Device/model-v7`;
- `Observation/pred-v7`;
- `Provenance/prov-v7`, with `target` set to pred-v7, `agent.who` to model-v7 and
  `entity.what` to the input Observations.

Then run `fhir_graph_sync(GRAPH)`. The prediction's two-hop neighbourhood now holds
the Device and every input.

`Provenance.target` is a PPR hub candidate. To keep it out of ranking, add it to
the denylist with `fhir_graph_register(denylist=["Provenance.target"])`. The change
takes effect at the next `fhir_graph_rebuild`.
