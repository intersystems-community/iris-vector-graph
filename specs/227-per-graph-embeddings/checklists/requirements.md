# Specification Quality Checklist: Per-Graph Embedding Configuration

**Purpose**: Validate specification completeness and quality before proceeding
to planning **Created**: 2026-09-19 **Feature**: [spec.md](../spec.md)

## Content Quality

- [x] No implementation details (languages, frameworks, APIs) — see Notes
- [x] Focused on user value and business needs
- [x] Written for non-technical stakeholders — see Notes
- [x] All mandatory sections completed

## Requirement Completeness

- [x] No [NEEDS CLARIFICATION] markers remain
- [x] Requirements are testable and unambiguous
- [x] Success criteria are measurable
- [x] Success criteria are technology-agnostic (no implementation details)
- [x] All acceptance scenarios are defined
- [x] Edge cases are identified
- [x] Scope is clearly bounded
- [x] Dependencies and assumptions identified

## Feature Readiness

- [x] All functional requirements have clear acceptance criteria
- [x] User scenarios cover primary flows
- [x] Feature meets measurable outcomes defined in Success Criteria
- [x] No implementation details leak into specification

## Notes

Two items are marked pass with a stated exception, consistent with specs 223,
225 and 226 in this repository:

1. **Implementation detail.** The subject of this feature _is_ a storage layout:
   which column holds a graph, which constraint forbids two vectors per entity,
   and which declared width IRIS enforces. The Established facts section cites
   tables, constraints and line numbers because the design turns on them and
   because the repository currently documents some of them wrongly. Requirements
   (FR-001 onward) are written as behaviour — "MUST constrain results to one
   graph" — not as DDL, and Success Criteria name no table, column or product.

2. **Non-technical stakeholders.** The audience is an operator running a shared
   namespace and a developer upgrading across a major version. Every story
   states the outcome in operator terms before the mechanism.

The clarify session of 2026-09-19 settled five decisions the first draft left
open — the reach of the constraint break into labels and properties, routing
granularity, the quarantine's shape, whether the generic vector-search helper is
in scope, and the verified scale ceiling. They are recorded in the spec's
Clarifications section and applied to FR-008 and FR-034 through FR-042.

Open items that belong to `/speckit.plan`, not to the spec:

- The reader inventory required by FR-009 is a deliverable of planning; the spec
  requires that it exist and be complete, not that it be enumerated here.
- The routed-table naming derivation (FR-012) needs IRIS's identifier length
  limit checked against a hashed `(graph, model)` key during planning.
- Whether the re-key in FR-018 permits an ANN index on the current enterprise
  build is a measurement for Phase 0 research; the spec deliberately promises
  the attempt and the honest report rather than the index.
