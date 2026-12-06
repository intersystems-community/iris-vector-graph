<!-- markdownlint-disable MD013 -->

# Quickstart: canonical links

All commands run against `ivg-iris-enterprise`, namespace `IVGFHIR`.

## Run the tests

```bash
scripts/enterprise-container.sh up
export IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972

# Unit tests (no IRIS)
.venv/bin/pytest tests/unit/test_232_fhir_links.py tests/unit/test_232_fhir_link_engine.py \
  tests/unit/test_232_cli_fhir_links.py -q

# Rule tests (ObjectScript pure methods, over TCP)
.venv/bin/pytest tests/e2e/test_232_fhir_link_rules_e2e.py -q

# Phase gates: the knowledge fixture, the split and extensions, the report
.venv/bin/pytest tests/e2e/test_232_fhir_canonical_e2e.py tests/e2e/test_232_fhir_json_links_e2e.py \
  tests/e2e/test_232_fhir_link_report_e2e.py -q

# Compatibility: the 231 suites and the demo run unchanged
.venv/bin/pytest tests/e2e/test_231_fhir_graph_build_e2e.py tests/e2e/test_231_fhir_graph_sync_e2e.py \
  tests/e2e/test_fhir_demo_e2e.py -q

# Non-gating CPG smoke
.venv/bin/pytest -m slow tests/e2e/test_232_fhir_cpg_smoke_e2e.py -q -s
```

## Use it

```python
eng.fhir_graph_register()        # default json links; canonical edges on
eng.fhir_graph_sync("fhir:IVGFHIR:X0001")
eng.fhir_graph_status("fhir:IVGFHIR:X0001")["json_links"]
# {'ActivityDefinition.library': 0, 'Measure.library': 0, 'PlanDefinition.library': 3, ...}

eng.fhir_link_report("fhir:IVGFHIR:X0001", source="PlanDefinition/pd1")["rows"]
```

```bash
ivg fhir register --deny CarePlan.instantiates-canonical
ivg fhir register --link PlanDefinition.library \
  --link extension:http://hl7.org/fhir/StructureDefinition/cqf-library \
  --link ActivityDefinition.profile        # a changed list rebuilds the graph
ivg fhir links fhir:IVGFHIR:X0001 --format table
```

## Expected knowledge fixture outcomes (SC-001, SC-002)

The fixture is loaded in stages, and the graph syncs once after each stage.

- Library `l1` is L at 1.0.0 and `l2` is L at 2.0.0.
- `b` carries B.
- `m` carries U1 (it is Library M).

Stage 1:

| Source         | Param                      | Value                           | Outcome                      |
| -------------- | -------------------------- | ------------------------------- | ---------------------------- |
| PD `pd1`       | `library`                  | `L\|1.0.0`                      | edge to `Library/l1`         |
| PD `pd1`       | `depends-on`               | `B`                             | edge to `Library/b`          |
| PD `pd1`       | `cqf-library`              | `U1`, on a nested action        | edge to `Library/m`          |
| PD `pd2`       | `depends-on`               | `L\|2.0.0`                      | edge to `Library/l2`         |
| PD `pd2`       | `depends-on`               | `L\|3.0.0`                      | `version-not-found`          |
| PD `pd2`       | `depends-on`               | `L`                             | `ambiguous`                  |
| PD `pd2`       | `depends-on`               | `http://hl7.org/fhir/Library/x` | `no-definition`              |
| PD `pd3`       | `library` and `depends-on` | `B` in both                     | two edges to `Library/b`     |
| AD `ad1`       | `depends-on`               | `U2`                            | `no-definition`              |
| CarePlan `cp1` | `instantiates-canonical`   | the url of `pd1`                | edge to `PlanDefinition/pd1` |

Stage 2: create `m2`, carrying U1. `pd1`'s `cqf-library` loses its edge and becomes
`ambiguous`. The edge is never moved to `m2`.

Stage 3: edit `m` from U1 to U2. In the same sync, `pd1`'s `cqf-library` resolves to
`Library/m2`, and `ad1`'s `depends-on` resolves to `Library/m`.

Stage 4: delete `l2`. In the same sync, `pd2`'s versionless `L` resolves to
`Library/l1`, and `L|2.0.0` becomes `version-not-found`.

Denylist variant: re-register with `CarePlan.instantiates-canonical` denied, then
rebuild. `cp1` has no edge, no `fhir_canonical_refs` row and no unresolved row. The
test then re-registers without the denylist and rebuilds, so the graph is left as it
was found.
