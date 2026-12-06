# Spec 194 — README Rewrite

## Overview

Replace the current 1,766-line README.md with a ~300-line document that serves as a professional first impression for the library: clear, accurate, and complete without being exhaustive. The full changelog moves to `CHANGELOG.md`. Tone is understated and professional — no hype, no filler.

## Problem Statement

The current README:
- 1,766 lines with 80+ version changelog entries inline
- Two separate "Getting Started" / "Quick Start" sections from different rewrites, never reconciled
- Stale performance numbers (pre-NKG collation fix, pre-Spec 193)
- Missing NKG fast-path and BFSFastJsonDirect results
- Compliance boilerplate (HIPAA/GDPR) without context
- No clear structure for a first-time reader

## Goals

1. A reader landing from PyPI or GitHub understands what the library does in 30 seconds
2. A developer can go from zero to a running graph query in 5 minutes
3. Performance claims are accurate and current (post-Spec 193)
4. The changelog is maintained in `CHANGELOG.md`, not the README
5. No duplicate sections, no stale content

## Out of Scope

- API reference documentation (lives in `docs/`)
- Full benchmark methodology details (lives in `docs/performance/BENCHMARKS.md`)
- Internal architecture deep-dives (lives in `docs/architecture/`)

## Target Audience

- **Primary**: Python developers evaluating a graph database library
- **Secondary**: IRIS/InterSystems developers looking for a Cypher/graph layer
- **Not targeted**: Non-technical stakeholders

## Functional Requirements

### Structure (target ~300 lines)

1. **Header** — badges (PyPI, Python version, IRIS version, license) + one-line description
2. **Getting Started** — single, canonical 5-minute path: Docker → pip install → first query
3. **What It Does** — feature matrix table (capabilities, not marketing copy)
4. **Performance** — headline numbers only, current (post-Spec 193), linked to full benchmark doc
5. **Architecture** — one concise diagram or table showing the layer stack
6. **Documentation** — links to full docs (API ref, user guide, admin guide, benchmarks)
7. **License**

### Changelog

- All version entries (v1.17.0 through v2.0.0) move to `CHANGELOG.md`
- README references `CHANGELOG.md` with a single link
- `CHANGELOG.md` preserves all existing content verbatim

### Performance Numbers to Include

Current accurate numbers (post-Spec 192/193, post-NKG collation fix):
- NKG fast-path: 4.9–13.4x faster than SQL translation for `[*1..N]` Cypher (hops 2–5)
- 1-hop neighbor lookup: ~0.4ms (dataset S)
- 2-hop with LIMIT (IC3): 1.2ms, 3.5x faster than GES
- Shortest path (IC13 SF10): 2.1–3.2ms
- BFSFastJsonDirect: 1.51x faster at hops=1

### Tone Guidelines

- State facts, not superlatives ("4.9x faster" not "blazing fast")
- Short sentences
- No "robust", "intuitive", "seamless", "powerful"
- Code examples are minimal and runnable

## Non-Functional Requirements

- README renders correctly on GitHub and PyPI (no raw HTML, no unsupported extensions)
- All links are valid (internal docs links use relative paths)
- Getting Started example is tested and known to work against current `ivg-iris` container

## Clarifications

### Session 2026-06-06

- Q: Should the CHANGELOG move to a separate file or stay in README with a collapsible section? → A: Separate `CHANGELOG.md` file; README has one link only
- Q: What is the target line count ceiling? → A: ~300 lines (hard cap 350)
- Q: Should the "Interactive Demo" and "Compliance" sections be dropped entirely? → A: Yes — drop both
- Q: Should FHIR Bridge get a section in the README? → A: No — link to docs only
- Q: Should the Getting Started use `docker compose up` or `scripts/test-container.sh`? → A: `docker compose up` (standard, accessible to first-time users)

## Acceptance Criteria

- [ ] README.md ≤ 350 lines
- [ ] Single Getting Started section, working against current container
- [ ] `CHANGELOG.md` exists with all prior version history
- [ ] Zero stale performance numbers (all figures post-Spec 193)
- [ ] No mention of removed/deprecated features (Interactive Demo, Compliance boilerplate)
- [ ] Renders correctly on GitHub and PyPI
- [ ] All internal doc links resolve
