# Feature Specification: SDK Documentation & Hygiene

**Feature Branch**: `174-sdk-docs-hygiene`
**Created**: 2026-05-29
**Status**: Draft
**Related**: specs 162-173 (all algorithm specs whose public API this documents)

---

## Motivation

IVG v2.0.0 ships 9 graph algorithm methods (betweenness, closeness, eigenvector, degree,
leiden, triangle count, SCC, k-core, neighborhood-betweenness) across ~7,000 lines of
`engine.py`. An audit found:

1. **Zero docstrings** on any centrality or community method — users have no IDE hover
   help, `help()` shows nothing, Sphinx generates empty stubs.
2. **Zero return type annotations** on the same methods — mypy/pyright cannot verify
   caller code, IDE autocomplete shows `Any` for return values.
3. **Inconsistent return dict keys** — `degree_centrality` returns `{id, score, degree}`,
   `betweenness_centrality` returns `{id, score}`, `leiden_communities` returns
   `{id, community, size}`. Users must read source code to know what keys to expect.
4. **No User Guide** — developers using the library for the first time have only the
   README and must read source code to understand parameters, return formats, and errors.
5. **No Admin Guide** — ops/DBA deploying IVG must piece together container setup,
   accelerator deployment, env vars, and index management from scattered docs.

This spec closes all five gaps for the v2.0.0 major release.

---

## Clarifications

### 2026-05-29 — Return dict key strategy

Three options exist for the inconsistent return dicts:

**Option A — Minimal change**: Keep `{id, score}` as the standard for centrality;
add `degree` only to degree_centrality because it is genuinely a different quantity
than "score" (it's an integer edge count, not a normalized float). Leiden keeps
`{id, community, size}` because community membership is categorically different from
a scalar score. Document the asymmetry.

**Option B — Algo-specific metadata on all**: Every method returns `{id, score}` PLUS
optional algorithm-specific keys. Betweenness adds nothing extra; degree adds `degree`;
leiden adds `community` and `size`; triangle count adds `triangles` and `lcc`. Document
all keys in docstrings and User Guide.

**Option C — Typed dataclasses**: Replace `Dict` with `dataclass` or `TypedDict` —
`CentralityResult(id, score)`, `DegreeCentralityResult(id, score, degree)`,
`CommunityResult(id, community, size)`. Full static typing, no ambiguity. Breaking
change for any caller that does `result[0]["node_id"]` or iterates over keys.

**Recommended**: **Option B** — keep and document existing keys as-is (no breaking
change), add missing `degree` metadata to betweenness/closeness/eigenvector if callers
benefit, and document every key in docstrings. Avoids breakage, adds clarity.

**NEEDS CLARIFICATION Q1**: Tom to choose A, B, or C (or custom variant).

---

## Scope

### In scope

- Add return type annotations to all centrality and community engine methods
- Add Google-style docstrings to all centrality and community engine methods (and
  `create_node`, `create_edge` as the most-used mutation methods)
- Resolve return dict key inconsistency per chosen option
- Write `docs/USER_GUIDE.md` — developer-facing algorithm reference
- Write `docs/ADMIN_GUIDE.md` — operator-facing deployment and operations reference
- Update `docs/ADMIN_API.md` link from README (currently unlinked)
- Update `docs/architecture/ARCHITECTURE.md` with the tables removed from README

### Out of scope

- Docstrings on all 136 public engine methods (only the algorithm methods + mutations)
- API versioning or deprecation machinery
- Auto-generated Sphinx/MkDocs site (documentation-as-code pipeline)
- Changing Pydantic input model structure
- Adding new algorithms

---

## Functional Requirements

### FR-174-001: Return type annotations on algorithm methods

All of the following methods MUST have a return type annotation added:
- `degree_centrality` → `List[Dict[str, Any]]`
- `betweenness_centrality` → `List[Dict[str, Any]]`
- `betweenness_centrality_neighborhood` → `List[Dict[str, Any]]`
- `closeness_centrality` → `List[Dict[str, Any]]`
- `eigenvector_centrality` → `List[Dict[str, Any]]`
- `leiden_communities` → `List[Dict[str, Any]]`
- `triangle_count` → `List[Dict[str, Any]]`
- `strongly_connected_components` → `List[Dict[str, Any]]`
- `k_core_decomposition` → `List[Dict[str, Any]]`
- `create_node` → `bool` (already has it, verify)
- `create_edge` → `bool` (already has it, verify)

**Acceptance**: `mypy --strict iris_vector_graph/engine.py` passes with no missing-return-type errors on these methods.

### FR-174-002: Docstrings on algorithm methods (Google style)

Each algorithm method listed in FR-174-001 MUST have a Google-style docstring with:
- One-line summary
- `Args:` section listing every parameter with type and description
- `Returns:` section describing the list elements and ALL dict keys with types
- `Example:` section with a 2-4 line code snippet
- `Note:` section if the method has performance tiers or requires `^NKG` to be built

**Acceptance**: `help(engine.betweenness_centrality)` prints a non-empty, complete docstring.

### FR-174-003: Consistent return dict keys

Per the chosen clarification Q1 option, the return dicts MUST be documented with all keys.
No key name may appear undocumented in any public algorithm method.

Under **Option B** (recommended), the canonical keys are:

| Method | Keys |
|--------|------|
| `degree_centrality` | `id`, `score` (normalized), `degree` (raw int) |
| `betweenness_centrality` | `id`, `score` |
| `betweenness_centrality_neighborhood` | `id`, `score` |
| `closeness_centrality` | `id`, `score` |
| `eigenvector_centrality` | `id`, `score` |
| `leiden_communities` | `id`, `community` (int), `size` (int) |
| `triangle_count` | `id`, `triangles` (int), `lcc` (float) |
| `strongly_connected_components` | `id`, `component` (int), `size` (int) |
| `k_core_decomposition` | `id`, `coreness` (int) |

**Acceptance**: Every key in the above table is documented in the method's docstring Returns section.

### FR-174-004: User Guide

`docs/USER_GUIDE.md` MUST exist and cover:

1. **Connection & setup** — how to connect to IRIS, initialize engine, call `rebuild_kg()`
2. **Graph mutation** — `create_node`, `create_edge`, `rebuild_kg`, `rebuild_nkg`
3. **Cypher queries** — `execute_cypher` with examples; AQL variant
4. **Centrality algorithms** — one section per algorithm with: description, signature, parameters, return format, example, when to use
5. **Community algorithms** — same structure as centrality
6. **Vector search** — `vector_search`, `bm25_search` with examples
7. **Temporal graph** — `create_edge_temporal`, `get_edges_in_window` with examples
8. **Error handling** — what to do when `^NKG` not built, seed not found, connection drops
9. **Performance tiers** — brief note on accelerator library, link to `docs/performance/GRAPH_ALGORITHMS.md`

**Acceptance**: A developer who has never used IVG can connect, load a graph, and run `betweenness_centrality` by following the User Guide alone.

### FR-174-005: Admin Guide

`docs/ADMIN_GUIDE.md` MUST exist and cover:

1. **Prerequisites** — IRIS version, Python version, Docker
2. **Container setup** — `scripts/test-container.sh`, persistent vs ephemeral containers
3. **Schema initialization** — `engine.initialize_schema()`, what it creates, idempotency
4. **Index management** — `rebuild_kg()`, `rebuild_nkg()`, when each is needed, costs
5. **Accelerator library** — how to deploy, how to verify, `IVG_DISABLE_ACCEL` env var, what happens without it
6. **Environment variables** — complete table of all `IVG_*` env vars, types, defaults
7. **Health check** — `engine.status()` output interpretation
8. **Backup & restore** — globals (`^KG`, `^NKG`, `^VecIdx`) backup strategy
9. **Troubleshooting** — top 5 failure modes with diagnosis steps

**Acceptance**: An ops engineer can deploy IVG from scratch using only the Admin Guide.

### FR-174-006: Architecture reference doc updated

`docs/architecture/ARCHITECTURE.md` MUST contain the global structure, SQL schema, and ObjectScript class tables removed from README. README links to it.

**Acceptance**: `docs/architecture/ARCHITECTURE.md` contains all three tables. README `## Architecture` section contains only the ASCII diagram + link.

---

## Non-Functional Requirements

- **No breaking changes**: All return type additions and docstrings are additive. No key renames.
- **No new tests required**: This spec touches documentation only (plus type annotations which are additive). Existing test suite must remain green.
- **Consistency**: All docstrings follow the same Google-style format throughout.

---

## User Scenarios

### Scenario 1 — New developer, first day

Sam is a Python developer who just `pip install iris-vector-graph`. She types
`engine.betweenness_centrality(` in VS Code and sees parameter hints. She presses
F1 to view the docstring. She understands what `sample_size` does and what the return
dict contains without leaving her editor.

**Acceptance**: VS Code IntelliSense shows complete parameter documentation and return
type for `betweenness_centrality`.

### Scenario 2 — Ops engineer deploying to production

Alex is deploying IVG to a production IRIS instance. He needs to know: what env vars
to set, how to deploy the accelerator library, how to verify it loaded, and what
`rebuild_nkg()` does and costs. He opens `docs/ADMIN_GUIDE.md` and finds all of it.

**Acceptance**: Admin Guide covers all items in FR-174-005 without requiring Alex to
read source code.

### Scenario 3 — User iterating on algorithm results

Maria runs `engine.leiden_communities()` and gets back a list of dicts. She wants to
know if `community` is 0-indexed, what `size` means, and whether the list is sorted.
She checks the `leiden_communities` docstring and finds the answer.

**Acceptance**: Docstring `Returns:` section for `leiden_communities` answers all
three questions explicitly.

---

## Success Criteria

1. `mypy --strict` on `engine.py` shows 0 missing-return-type errors for algorithm methods
2. `help(engine.betweenness_centrality)` outputs ≥ 200 chars (non-trivial docstring)
3. All 9 algorithm method return dicts have every key documented in both docstring and User Guide
4. `docs/USER_GUIDE.md` exists with all 9 sections from FR-174-004
5. `docs/ADMIN_GUIDE.md` exists with all 9 sections from FR-174-005
6. Zero new test failures (existing suite green)
7. README has no dangling architecture table references

---

## Open Questions

1. **Q1 (critical)**: Return dict key strategy — Option A, B, or C? (see Clarifications)
2. **Q2**: Should `betweenness_centrality_neighborhood` be its own top-level section in
   the User Guide, or subsection under betweenness? (Suggested: subsection)
3. **Q3**: Admin Guide — cover MCP server deployment (spec 031) or defer to a separate doc?
   (Suggested: link to existing `docs/ADMIN_API.md` for MCP, keep Admin Guide focused on IRIS ops)
