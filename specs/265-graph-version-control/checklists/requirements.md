# Specification Quality Checklist: Version control for graphs

**Purpose**: Check the spec for completeness and quality before planning
**Created**: 2026-11-29
**Feature**: [spec.md](../spec.md)

## Content Quality

- [x] No implementation details (languages, frameworks, APIs). Exceptions, kept on purpose: SHA-256 and the record digest function (ADR-0013 already fixes them), and the published construction's required properties (FR-008), which are the contract.
- [x] Focused on user value and the reason each story ranks where it does
- [x] Written so a maintainer who has not read spec 213 can follow the stories (213 is summarised in "What exists today")
- [x] All mandatory sections completed (stories, edge cases, requirements, success criteria, assumptions)

## Requirement Completeness

- [x] No `[NEEDS CLARIFICATION]` markers remain; the three decisions that are the maintainer's are written up as "Open questions" with a recommendation, and the spec follows the recommendations
- [x] Requirements are testable and unambiguous (each FR is exercised by a story scenario or an SC)
- [x] Success criteria are measurable (counts, trial numbers, 100% or 0 targets)
- [x] Success criteria avoid implementation detail where possible; SC-005 is a budget test on hash operations per commit, by design
- [x] All acceptance scenarios are defined for every story
- [x] Edge cases are identified (empty ledger, pre-4.8.0 ledger, missing rows, tombstones, clock skew, shapes versus unreadable, restore from backup)
- [x] Scope is clearly bounded (Out of Scope, with branches, tags and merge named as non-goals)
- [x] Dependencies and assumptions identified, including the bulk-load defect as a dependency and not as part of this spec

## Extends, does not duplicate

- [x] Each existing spec that delivers part of a theme is named with what it delivers (213, 215, 216, 256 and ADR-0013, 263, 264, the SHACL validator of spec 198)
- [x] No requirement restates a guarantee 213 already makes; 213 FR numbers are cited where this spec relies on them

## Feature Readiness

- [x] Every functional requirement maps to at least one acceptance scenario or success criterion
- [x] User scenarios cover the eight ranked themes
- [x] Measurable outcomes in Success Criteria match the stories
- [x] Test-first: each story has an independent test whose expected answer is worked out by hand, not taken from the system's output (SC-014)

## Public-repository hygiene

- [x] No colleague names, no company names other than InterSystems (none needed), no internal project names
- [x] Consumers are described as "applications that keep their state in IVG"; no third-party graph-store project or protocol is named

## Not yet verified

- [ ] The current behaviour of an all-no-op changeset (story 6) is stated as unknown and is the first test; it has not been run (no container was started for this draft)
- [ ] SC-005's 25% median-overhead ceiling is a starting value, to be replaced by a measured one
- [ ] The estimate in the spec is a judgement, not a measurement
