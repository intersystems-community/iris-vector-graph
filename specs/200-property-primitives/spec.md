# Feature Specification: Property-Side Read Primitives

**Feature Branch**: `200-property-primitives`
**Created**: 2026-07-29
**Status**: Implemented
**Input**: User description: "Property-side read primitives for IRISGraphEngine — 9 new methods in _engine/nodes_edges.py mirroring the existing get_node_ids_by_label / get_nodes_by_label pattern but operating on the rdf_props EAV table instead of rdf_labels."

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Lookup nodes by property key/value (Priority: P1)

A caller wants to find graph nodes that carry a particular property key, optionally filtered to an exact value, without writing raw SQL against internal graph tables. For example: "give me all nodes where `status = active`" or "give me every node that has a `source_url` property at all."

**Why this priority**: Most common graph read pattern in the EAV schema. Eliminates the entire class of hand-rolled SQL in consumer code (ConsumerC `eav.py`). Blocking dependency for all downstream primitives.

**Independent Test**: Verified by inserting test nodes with known properties and asserting `get_node_ids_by_property` returns the correct subject ids.

**Acceptance Scenarios**:

1. **Given** nodes with property `status=active` and `status=inactive`, **When** `get_node_ids_by_property("status", val="active")`, **Then** only the active node ids are returned.
2. **Given** nodes with various properties, **When** `get_node_ids_by_property("status")` (no val), **Then** all nodes carrying any value for `status` are returned.
3. **Given** `limit=2` and 5 matching nodes, **When** `get_node_ids_by_property("status", limit=2)`, **Then** at most 2 ids are returned and no FETCH FIRST appears in the query.
4. **Given** `limit=0`, **When** the method is called, **Then** no TOP 0 clause is emitted (non-positive limit means no cap).

---

### User Story 2 - Hydrated node objects by property (Priority: P2)

A caller wants fully hydrated node dicts (same shape as `get_nodes`) for nodes matching a property criterion, without manually fetching ids then calling `get_nodes`.

**Why this priority**: Convenience wrapper that eliminates a two-step pattern common in consumer code.

**Independent Test**: Verified by asserting `get_nodes_by_property` returns dicts with `id` key matching the expected node ids.

**Acceptance Scenarios**:

1. **Given** matching nodes, **When** `get_nodes_by_property("status", val="active")`, **Then** returns list of node dicts each with key `id` equal to a known active node id.
2. **Given** no matching nodes, **When** `get_nodes_by_property("missing_key")`, **Then** returns `[]` without calling `get_nodes`.

---

### User Story 3 - Bulk (subject, value) pair scans (Priority: P2)

A caller needs to iterate all `(subject_id, value)` pairs for a property key — e.g., to build a lookup table or dedup set — without hydrating full node objects. Covers both exact and LIKE-filtered variants.

**Why this priority**: Needed for seeding dedup sets and keyword search. No Cypher equivalent exists for LIKE scans or value-only projections.

**Independent Test**: Verified by inserting known nodes and asserting `get_property_pairs` and `get_property_pairs_like` return expected `(id, value)` tuples.

**Acceptance Scenarios**:

1. **Given** 5 nodes with property `name`, **When** `get_property_pairs("name")`, **Then** returns exactly 5 `(id, name_value)` tuples.
2. **Given** nodes with names containing "Test Node", **When** `get_property_pairs_like("name", "Test Node%")`, **Then** returns only matching pairs.
3. **Given** `limit=2`, **When** `get_property_pairs_like("name", "Test%", limit=2)`, **Then** at most 2 pairs returned.

---

### User Story 4 - Value-only and existence probes (Priority: P2)

A caller needs either (a) every value stored under a key across all subjects (for dedup sets, without subject ids), (b) a boolean existence check using a LIKE pattern, or (c) a server-side integer count of subjects carrying a property.

**Why this priority**: These avoid moving large data to Python. `property_value_exists` is a TOP 1 probe — efficient cardinality check.

**Independent Test**: Verified by asserting `get_property_values` returns known inserted values, `property_value_exists` returns `True`/`False` correctly, and `count_subjects_with_property` matches insert count.

**Acceptance Scenarios**:

1. **Given** nodes with `status=active` and `status=inactive`, **When** `get_property_values("status")`, **Then** both `"active"` and `"inactive"` are in the result.
2. **Given** a node with `name="Test Node 0"`, **When** `property_value_exists("name", "Test Node%")`, **Then** returns `True`.
3. **Given** no node matches pattern, **When** `property_value_exists("name", "NONEXISTENT%")`, **Then** returns `False`.
4. **Given** 5 nodes with `status` property, **When** `count_subjects_with_property("status")`, **Then** returns integer >= 5.

---

### User Story 5 - Server-side JSON field extraction (Priority: P3)

A caller stores JSON blobs as property values and wants to extract a single named field from all rows server-side, without pulling full JSON blobs to Python.

**Why this priority**: Performance optimization for large datasets (e.g., 1.2M metadata rows). P3 because it uses an IRIS-specific SQL function but is valuable for production workloads.

**Independent Test**: Verified by inserting a node with a JSON metadata property and asserting `get_json_field_values("metadata", "source_url")` returns the extracted URL.

**Acceptance Scenarios**:

1. **Given** a node with property `metadata = '{"source_url": "https://example.com/test"}'`, **When** `get_json_field_values("metadata", "source_url")`, **Then** `"https://example.com/test"` is in the result.
2. **Given** rows where the field is absent, **When** called, **Then** `None`/empty strings are filtered from the result.

---

### User Story 6 - Node id LIKE scan (Priority: P3)

A caller wants to find node ids matching a SQL LIKE pattern — primarily for test-fixture cleanup (delete nodes where `id LIKE "test-run-1234:%"`) and for producing id lists for `bulk_delete_nodes`.

**Why this priority**: Utility primitive used by test harnesses; not a primary business operation.

**Independent Test**: Verified by inserting nodes with a known prefix and asserting `get_node_ids_like("prefix:%")` returns exactly those ids.

**Acceptance Scenarios**:

1. **Given** 5 nodes with ids starting with a test prefix, **When** `get_node_ids_like("prefix:%")`, **Then** exactly those 5 ids are returned.
2. **Given** no matching nodes, **When** called, **Then** returns `[]`.

---

### Edge Cases

- `limit=0` or `limit=-1`: no TOP clause emitted (non-positive = no cap, not TOP 0).
- `val=None` vs `val=""`: `None` means "key exists at all"; empty string is an exact match against empty value.
- `None` rows from DB: all methods filter out `None` subjects/values from result lists.
- DB exception: methods return safe empty defaults (`[]`, `False`, `0`) and log at ERROR level.
- JSON extraction on malformed JSON: returns empty string — caller responsibility to validate.
- `rdf_props PRIMARY KEY (s, key)`: one value per (subject, key) — multi-valued properties are structurally impossible.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Engine MUST expose `get_node_ids_by_property(key, val=None, limit=None)` returning `list[str]` of subject ids.
- **FR-002**: Engine MUST expose `get_nodes_by_property(key, val=None, limit=None)` returning `list[dict]` of hydrated node objects.
- **FR-003**: Engine MUST expose `get_property_pairs(key)` returning `list[tuple[str, str]]` of `(subject, value)` pairs.
- **FR-004**: Engine MUST expose `get_property_values(key)` returning `list[str]` of values across all subjects.
- **FR-005**: Engine MUST expose `property_value_exists(key, like)` returning `bool`, using a TOP 1 probe.
- **FR-006**: Engine MUST expose `get_property_pairs_like(key, like, limit=None)` returning `list[tuple[str, str]]`.
- **FR-007**: Engine MUST expose `get_json_field_values(key, field)` returning `list[str]` extracted server-side.
- **FR-008**: Engine MUST expose `get_node_ids_like(pattern)` returning `list[str]` of matching node ids.
- **FR-009**: Engine MUST expose `count_subjects_with_property(key, val=None)` returning `int`.
- **FR-010**: All nine methods MUST use single-table SQL scans. No JOIN, no FETCH FIRST, no multi-table subqueries.
- **FR-011**: Limit parameters MUST emit `TOP n` when positive. Non-positive values MUST NOT emit any TOP clause.
- **FR-012**: All methods MUST return safe empty defaults (`[]`, `False`, `0`) on DB exception and log the error.
- **FR-013**: `None` values in DB rows MUST be filtered from all returned lists.
- **FR-014**: `kg_NEIGHBORS` MUST remain implemented via the Cypher translator. It is not a property primitive and is not affected by this feature.

### Key Entities

- **`rdf_props` table**: EAV triples `(s, key, val)` with `PRIMARY KEY (s, key)` — one value per (subject, key). Primary target for all property primitives.
- **`nodes` table**: Node registry with `node_id` column. Target for `get_node_ids_like`.
- **Property key**: A string identifier for a named attribute (e.g., `"status"`, `"source_url"`, `"metadata"`).
- **Subject id**: A string node identifier matching a row in `nodes`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All 9 primitives callable on any clean IRIS instance without raw SQL in the caller.
- **SC-002**: ConsumerC `eav.py` can be deleted — every function it contains has a named counterpart in ivg.
- **SC-003**: 32 unit tests (mocked connection) pass without any live IRIS container.
- **SC-004**: 15 integration tests pass against ivg-iris Community container.
- **SC-005**: No `FETCH FIRST` appears in any SQL emitted by the new methods (verified by unit test assertion).
- **SC-006**: Non-positive `limit` values produce no `TOP` clause (verified by unit test assertion).
- **SC-007**: All methods return `[]`/`False`/`0` (not raise) on DB exception.
- **SC-008**: Version bumped to 2.5.0 and CHANGELOG updated.

## Assumptions

- `rdf_props` schema is `(s, key, val)` with `PRIMARY KEY (s, key)` — one scalar value per (subject, key).
- IRIS SQL dialect supports `TOP n` for row limiting; `FETCH FIRST` is explicitly avoided.
- IRIS server-side string parsing functions are available for JSON field extraction.
- `get_nodes()` returns dicts with key `"id"` (primary) or `"node_id"` (fallback).
- The `%qaqpre` JOIN fault that motivated single-table SQL was an instance-specific issue (stale IRISLIB, now fixed). Single-table SQL is the correct design regardless.

## Out of Scope

- `replace_multivalued_property`: impossible with current `PRIMARY KEY (s, key)` schema.
- Cypher translator improvements to emit single-table scans for property lookups.
- ConsumerC `eav.py` deletion: ConsumerC task, depends on ivg 2.5.0 availability.
- `kg_NEIGHBORS` changes: remains Cypher-based by design.
