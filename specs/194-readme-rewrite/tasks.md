# Tasks: 194 — README Rewrite

## Phase 1 — Tests First

- [ ] T194-01 [US1] Write tests/unit/test_194_readme.py: assert README.md line count ≤ 350
- [ ] T194-02 [US1] Write tests/unit/test_194_readme.py: assert CHANGELOG.md exists and contains ≥ 50 "### v" entries
- [ ] T194-03 [US1] Write tests/unit/test_194_readme.py: assert README.md contains exactly one "## Getting Started" heading
- [ ] T194-04 [US1] Write tests/unit/test_194_readme.py: assert all relative doc links in README resolve to real files
- [ ] T194-05 [US1] Write tests/unit/test_194_readme.py: assert README.md contains none of "Interactive Demo", "Compliance", "HIPAA", "Quick Start" (dropped sections)
- [ ] T194-06 [US1] Write tests/unit/test_194_readme.py: assert README.md contains "NKG fast-path" (Spec 193 results present)
- [ ] T194-07 [US1] PHASE GATE — run pytest tests/unit/test_194_readme.py, confirm all tests FAIL (red before green)

## Phase 2 — Changelog Extraction

- [ ] T194-08 [US1] Extract all 104 "### v" version entries from README.md into CHANGELOG.md, newest-first, preserving all content verbatim
- [ ] T194-09 [US1] PHASE GATE — run T194-02 test, confirm CHANGELOG.md exists with ≥ 50 entries

## Phase 3 — README Rewrite

- [ ] T194-10 [US1] Write new README.md: Header section — badges (PyPI, Python 3.10+, IRIS 2024.1+, MIT) + one-line description
- [ ] T194-11 [US1] Write new README.md: Getting Started section — single canonical 3-step path (docker compose up / pip install / first query), preserve existing working code example verbatim
- [ ] T194-12 [US1] Write new README.md: Feature Matrix table — Cypher, temporal edges, vector search (HNSW/IVF/PLAID), BM25, graph analytics, shortest path, FHIR bridge, bulk loader, Bolt protocol, NKG fast-path
- [ ] T194-13 [US1] Write new README.md: Performance section — two tables: query latency (post-Spec 193 numbers) and algorithm comparison; link to docs/performance/BENCHMARKS.md
- [ ] T194-14 [US1] Write new README.md: Architecture section — verbatim diagram from current README
- [ ] T194-15 [US1] Write new README.md: Documentation links section — USER_GUIDE.md, ADMIN_GUIDE.md, ADMIN_API.md, BENCHMARKS.md, CHANGELOG.md
- [ ] T194-16 [US1] Write new README.md: License line + single CHANGELOG.md link

## Phase 4 — Acceptance

- [ ] T194-17 [US1] PHASE GATE — run full pytest tests/unit/test_194_readme.py, all tests must pass (green)
- [ ] T194-18 [US1] Manual check: README renders correctly (no broken tables, no raw HTML) — view in browser or GitHub preview
- [ ] T194-19 [US1] Commit CHANGELOG.md and README.md, merge to main
