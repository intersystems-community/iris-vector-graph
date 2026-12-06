# Spec 197: CI/CD Pipeline + SDK Coverage Gaps

## Overview

Add GitHub Actions CI/CD so every push and PR runs the full unit test suite automatically.
Close the remaining 9% coverage gap in `iris_vector_graph/sdk.py` (error paths, optional-import guard,
async helpers). Document the integration-only nature of `iris_sql_store.py` / `arno_bridge.py`
coverage so the assessment finding is formally closed.

## User Stories

### US1: Automated CI (P1)
As a contributor, when I push to any branch or open a PR, I want the unit test suite to run
automatically so regressions are caught before merge.

**Acceptance criteria:**
- `.github/workflows/ci.yml` exists and is valid
- Workflow runs `pytest tests/unit/` on push and PR
- Installs Python 3.11 + `pip install -e ".[dev]"` (no live IRIS needed for unit tests)
- Reports pass/fail to GitHub checks
- Runs on `ubuntu-latest`

### US2: SDK coverage ≥ 95% (P2)
As a maintainer, I want `sdk.py` covered at ≥ 95% in unit tests so the HTTP client error paths
(retry logic, auth errors, async helpers) are verified without a live server.

**Acceptance criteria:**
- `tests/unit/test_sdk.py` or `tests/unit/test_sdk_coverage.py` covers:
  - `httpx` not installed guard (lines 9-10) 
  - `IVGRecord.get()` TypeError/IndexError fallback (lines 53-54)
  - `_post()` retry loop: 401, 403, 500 (retryable), non-retryable 4xx (lines 195-196)
  - `AsyncIVGClient.execute_aql()` with bound vars (line 225)
  - `AsyncIVGClient.aclose()` with and without open client (lines 244, 254, 257-259)
- Coverage report shows `sdk.py` ≥ 95%

### US3: Coverage policy documented (P3)
As a contributor, I want the README or a coverage note to explain which modules require a live
IRIS container (integration tests) and which are covered by unit tests, so the low unit-only
numbers for `iris_sql_store.py` and `arno_bridge.py` don't mislead.

**Acceptance criteria:**
- `pyproject.toml` `[tool.coverage.run]` omit list updated to clarify intent (comment)
- A `CONTRIBUTING.md` section or `docs/coverage.md` explains: unit vs integration split

## Out of Scope

- Adding unit mocks for `iris_sql_store.py` (1,162 lines, 95% IRIS-native — wrong tool)
- Adding unit mocks for `arno_bridge.py` (needs `^%SYS.zf` callin — wrong tool)
- Any changes to test logic or production code beyond sdk.py test additions
- Deployment pipelines, release automation (that's post-197 version bump work)

## Functional Requirements

- FR1: `.github/workflows/ci.yml` runs unit tests on push and PR_target events
- FR2: CI installs `.[dev]` extras (no optional IRIS extras needed)
- FR3: CI uses Python 3.11 (matches `requires-python = ">=3.10"`)
- FR4: CI uploads coverage report as artifact or posts badge (optional, nice-to-have)
- FR5: `sdk.py` unit coverage ≥ 95% after new test additions
- FR6: All existing 3148+ unit tests continue to pass

## Non-Functional Requirements

- CI job completes in < 5 minutes (unit tests only, no IRIS container)
- No new runtime dependencies (test-only mocks only)
