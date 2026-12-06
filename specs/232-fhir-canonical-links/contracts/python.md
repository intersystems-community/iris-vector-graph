<!-- markdownlint-disable MD013 -->

# Contract: engine and CLI

## `iris_vector_graph/fhir_links.py` (new, pure Python)

```python
DEFAULT_EXTENSIONS: tuple[str, ...] = (
    "extension:http://hl7.org/fhir/StructureDefinition/cqf-library",
)

def parse_json_links(entries: Sequence[str]) -> list[str]:
    """Validate link entries (research R5). Returns them unchanged and in order.
    Raises ValueError naming the first bad entry, the first duplicate, or the first
    pair that gives the same predicate."""

def link_predicate(entry: str) -> str:
    """'PlanDefinition.library' -> 'library'; 'extension:http://x/y/cqf-library' -> 'cqf-library'."""
```

## `FhirGraphMixin`

```python
def fhir_graph_register(
    self,
    endpoint: str = "",
    denylist: Optional[List[str]] = None,
    interval_s: int = 60,
    json_links: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """json_links=None keeps the default list; [] turns body links off. A changed
    list rebuilds the graph (reply has "rebuilt")."""
```

The method validates with `parse_json_links` before any round trip, then calls
`Register(endpoint, deny_json, interval_s, "" if json_links is None else json.dumps(json_links))`.

```python
def fhir_link_report(self, graph: str, source: Optional[str] = None) -> Dict[str, Any]:
    """Every canonical and body link in `graph` (or from `source`), with its outcome
    and totals per param and per link entry. Read-only."""
```

`source` must be a non-empty `Type/id` string when it is given. Otherwise the method
raises `ValueError`.

`GraphStore` protocol: unchanged. These are engine-only methods, like the 231 FHIR
methods, so `MockGraphStore` and Gate 4 do not move.

## CLI

```text
ivg fhir register [--endpoint E] [--deny T.p ...] [--interval S]
                  [--link ENTRY ...] [--no-links]
ivg fhir links GRAPH [--source KEY] [--format table|json]
```

- `register`:
  - `--link` is repeatable and replaces the default list.
  - `--no-links` passes `[]`.
  - Passing both is a usage error.
  - With neither, `json_links` is `None`.
- `links --format json` (the default is `table`) prints the `fhir_link_report` dict.
- `links --format table` prints:
  - one row per report row, with columns `SOURCE PARAM URL VERSION ORIGIN STATUS`;
  - then a `param` totals block and a `link` totals block.
  - The version shows `-` when it is null.
- Exit status is 1 on error, as in `_fhir_run`.
