# Feature Specification: Structured Embed Params

**Feature Branch**: `179-structured-embed-params`
**Created**: 2026-05-30
**Status**: Done
**Related**: RUBRIC.md (Principle 3); 175 (EmbeddingsMissingError)

---

## Motivation

`embed_nodes` and `embed_edges` accept a raw `where=` SQL fragment:

```python
engine.embed_nodes(where="node_id NOT LIKE 'NCIT:%'")
engine.embed_edges(where="...")
```

This leaks the SQL schema — users must know table names (`nodes`, `rdf_edges`)
and column names (`s`, `p`, `o_id`) — and is an injection surface (only partly
mitigated by a keyword blocklist). `embed_nodes` already added safe `label=`/
`node_ids=` params with a deprecation on `where=`; `embed_edges` never got the
parity treatment and still takes only `where=`.

This is schema-leakage, database-agnostic — not an IRIS strength. Fix it with a
structured selector model.

---

## Clarifications

### 2026-05-30 — EmbedSelector Pydantic model
Both methods take selection via a typed `EmbedSelector` (or equivalent kwargs):
`label`, `node_ids` (nodes); `predicate`, `source_label`/`target_label` (edges);
shared `exclude_pattern` (glob, not SQL), `missing_only: bool` (only embed rows
not already in the embeddings table — replaces the hand-written NOT IN subquery).

### 2026-05-30 — where= removed (waiver)
Per the arc waiver, `where=` is removed outright from both methods (not
deprecation-cycled). The selector covers every documented use of `where=`:
`NOT LIKE 'X%'` → `exclude_pattern="X*"`; the NOT-IN-embeddings idiom →
`missing_only=True`.

---

## Requirements

- **FR-179-001** `EmbedSelector` Pydantic model (`iris_vector_graph/embed_selector.py`).
- **FR-179-002** `embed_nodes(..., label=, node_ids=, exclude_pattern=, missing_only=)`; `where=` removed.
- **FR-179-003** `embed_edges(..., predicate=, source_label=, target_label=, exclude_pattern=, missing_only=)`; `where=` removed.
- **FR-179-004** Selector translated to parameterized SQL internally (no string interpolation of user input).
- **FR-179-005** `missing_only=True` performs the anti-join against the embeddings table internally.

---

## Acceptance Criteria (rubric-gated)

- **P3**: no table/column names in the public params; `exclude_pattern` is a glob, not SQL.
- Security: no code path interpolates user strings into SQL; verified by test passing `"; DROP"`-style input and asserting it is treated as a literal pattern / rejected by the model.
- e2e (live `ivg-iris`): `embed_nodes(label="Gene", missing_only=True)` embeds only un-embedded Gene nodes; `embed_edges(predicate="INTERACTS_WITH")` scopes correctly.
