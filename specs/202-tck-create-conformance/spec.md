# Spec 202 — TCK CREATE Clause Conformance

## Status

ACTIVE — branch `201-opencypher-tck-harness`

## Background

openCypher TCK clauses/create suite has 78 scenarios across Create1–Create6.
After the harness comparison fix (spec-201), 36 pass and 42 fail with real IVG defects.

Goal: fix the tractable defects to maximise pass rate. Relationship-property storage
(requiring schema changes to `rdf_edges`) is explicitly out of scope for this spec.

## Failing Scenarios Summary

| Theme | Scenarios | Root Cause |
|-------|-----------|------------|
| A: NULL node props | Create1:[11], Create2:[17] | `{p: null}` stored but returned wrong |
| B: Large integer precision | Create1:[12] | int64 stored as float loses bits |
| C: VariableAlreadyBound | Create1:[13-20], Create2:[23-24] | No SyntaxError for rebinding |
| D: Reverse-direction CREATE | Create2:[4,6], Create5:[2-5] | `(:A)<-[:R]-(:B)` MATCH returns 0 |
| E: Relationship property RETURN | Create2:[14,16,17] | No rel-property storage (out of scope) |
| F: CREATE syntax validation | Create2:[18-22] | SyntaxErrors not raised |
| G: WITH+CREATE alias semantics | Create3:[5-8] | Wrong node count with aliases |
| H: UNWIND+CREATE+RETURN pipeline | Create6:[3-7,10-14] | SKIP/LIMIT/WHERE/aggregation after CREATE |

## Scope

**In scope (tractable fixes):**

- **Theme A**: NULL property filtering — `RETURN n.p` where `p` was set to null should return null (not omit)
- **Theme B**: Large integer precision — store/retrieve int64 without float conversion
- **Theme C**: VariableAlreadyBound — raise SyntaxError when CREATE rebinds a MATCH variable
- **Theme D**: Reverse-direction CREATE — `CREATE (:A)<-[:R]-(:B)` must store edge as B→A with type R;
  MATCH `(a:A)<-[:R]-(b:B)` must find it
- **Theme F**: Basic syntax validation — no rel type, no direction, two directions, multi-type, variable-length

**Out of scope:**
- Theme E: Relationship property storage requires `rdf_edges` schema change — separate spec
- Theme G: WITH+CREATE alias semantics — complex scope resolution, separate spec
- Theme H: UNWIND+CREATE+RETURN with SKIP/LIMIT/aggregation — large pipeline rewrite, separate spec

## Functional Requirements

- **FR-001**: `CREATE (n {p: null})` must store a null sentinel and `RETURN n.p` must return null.
- **FR-002**: Integer literals up to 2^63-1 must round-trip without precision loss.
- **FR-003**: `MATCH (n) CREATE (n)` and `MATCH (n) CREATE (n:A)` must raise SyntaxError.
- **FR-004**: `CREATE (:A)<-[:R]-(:B)` must insert edge with source=B, target=A in `rdf_edges`.
- **FR-005**: `MATCH (a:A)<-[:R]-(b:B)` must correctly match incoming edges on `a`.
- **FR-006**: `CREATE ()-->()` (no type) must raise SyntaxError.
- **FR-007**: `CREATE (a)-[:FOO]-(b)` (no direction) must raise SyntaxError.
- **FR-008**: `CREATE (a)<-[:FOO]->(b)` (two directions) must raise SyntaxError.
- **FR-009**: `CREATE ()-[:A|:B]->()` (multi-type) must raise SyntaxError.
- **FR-010**: `CREATE ()-[:FOO*2]->()` (variable-length) must raise SyntaxError.

## Non-Functional Requirements

- All existing tests must continue to pass.
- Changes to null handling must not break existing null-property semantics.
- No schema changes to `rdf_props`, `rdf_edges`, or `rdf_labels`.

## Acceptance Criteria

1. `Create1.feature` scenarios [11] (null), [12] (large int), [13-20] (VariableAlreadyBound) all pass.
2. `Create2.feature` scenarios [4] (reverse direction), [6] (reverse direction MATCH), [18-24] (syntax validation) all pass.
3. `Create5.feature` scenarios [2-5] (multi-hop reverse/mixed direction) all pass.
4. All 76 TCK unit tests continue to pass.
5. No regression on existing `pytest tests/unit/` suite.
