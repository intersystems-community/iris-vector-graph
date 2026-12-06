# Tasks — Spec 202 TCK CREATE Conformance

**Total tasks**: 24

## Phase 1 — Tests (write before implementation)

- [X] T001 Write unit test: null property stored and returned correctly in `tests/unit/test_create_null_prop.py`
- [ ] T002 Write unit test: large integer round-trip in `tests/unit/test_create_large_int.py`
- [X] T003 Write unit test: VariableAlreadyBound raises SyntaxError for node rebind in `tests/unit/test_create_validation.py`
- [X] T004 Write unit test: VariableAlreadyBound raises SyntaxError for relationship rebind in `tests/unit/test_create_validation.py`
- [X] T005 Write unit test: CREATE syntax validation — no type, no direction, two directions, multi-type, variable-length in `tests/unit/test_create_validation.py`
- [X] T006 Write unit test: reverse-direction CREATE stores edge as source→target correctly in `tests/unit/test_create_validation.py`
- [X] T007 Write unit test: far-end node labels applied in MATCH relationship patterns in `tests/unit/test_match_far_node_labels.py`

## Phase 2 — Theme A: NULL property semantics (FR-001)

- [ ] T008 [P] Investigate: trace `CREATE (n {p: null})` → `rdf_props` storage to determine if null is stored at all — read `iris_vector_graph/cypher/translator.py` around `_create_resolve_prop_value`
- [ ] T009 Fix `_create_resolve_prop_value` to store NULL sentinel and RETURN returns null (out of scope for this session — separate spec)
- [ ] T010 Fix RETURN `n.p` property access to return null when sentinel present (blocked on T009)

## Phase 3 — Theme B: Large integer precision (FR-002)

- [ ] T011 Investigate: trace `CREATE (n {id: 4611686018427387905})` storage/retrieval — check if IRIS stores as DECIMAL or DOUBLE in `rdf_props.val`
- [ ] T012 Fix property value INSERT to cast large integers as VARCHAR (not DOUBLE) in `iris_vector_graph/cypher/translator.py`
- [ ] T013 Fix property value read to convert string → int when value looks like an integer in `iris_vector_graph/cypher/translator.py`

## Phase 4 — Theme C: VariableAlreadyBound (FR-003)

- [X] T014 Add validation in `translate_create_clause` in `iris_vector_graph/cypher/translator.py` to check each CREATE node/rel variable against `context.variable_aliases` and raise `SyntaxError` if already bound
- [X] T015 Add validation for relationship variable rebinding similarly in `translate_create_clause`

## Phase 5 — Theme D: Reverse-direction CREATE (FR-004, FR-005)

- [X] T016 Investigate: read `_create_clause_relationship_entry` — INCOMING did not swap source/target
- [X] T017 Fix `_create_clause_relationship_entry` to swap source/target when `rel.direction == ast.Direction.INCOMING`
- [X] T018 Fix `translate_node_pattern` to apply labels on far-end (already-registered) nodes; fix `_inject_label` to skip MATCH-bound vars; fix parser to accept keyword tokens as labels

## Phase 6 — Theme F: CREATE syntax validation (FR-006 to FR-010)

- [X] T019 Add validation in `translate_create_clause` for missing rel type (`rel.types` empty) → raise SyntaxError
- [X] T020 Add validation for undirected relationship in CREATE (`rel.direction == BOTH`) → raise SyntaxError
- [X] T021 Add validation for bidirectional `<->` in CREATE → raise SyntaxError (parser rejects `<->` as CypherParseError, mapped to SyntaxError in results.py)
- [X] T022 Add validation for multi-type relationship in CREATE (`len(rel.types) > 1`) → raise SyntaxError
- [X] T023 Add validation for variable-length relationship in CREATE → raise SyntaxError

## Phase 7 — Integration Gate

- [ ] T024 Run `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 python3 -m behave tests/tck/features/clauses/create/Create1.feature tests/tck/features/clauses/create/Create2.feature tests/tck/features/clauses/create/Create5.feature` — all targeted scenarios must pass
