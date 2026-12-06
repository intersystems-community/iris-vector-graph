# Tasks: 197-ci-cd-coverage

## Phase 1: Unit Tests for SDK Coverage (test-first)

- [x] T001 [US2] Write tests covering IVGRecord.get() error paths, httpx ImportError guard, _post() 401/403/500/retry paths, AsyncIVGClient.execute_aql+aclose in tests/unit/test_sdk_coverage.py
- [x] T002 [US2] Run sdk coverage — verify ≥ 95%

## Phase 2: GitHub Actions CI

- [x] T003 [US1] Create .github/workflows/ci.yml — Python 3.11, pip install -e ".[dev]", pytest tests/unit/ on push+PR
- [x] T004 [US1] Verify workflow YAML is valid (yamllint or schema check)

## Phase 3: Coverage Documentation

- [x] T005 [US3] Add coverage split note to pyproject.toml [tool.coverage.run] section (comment)
- [x] T006 [US3] Add docs/coverage.md explaining unit vs integration coverage split

## Phase 4: Commit + Version Bump

- [x] T007 Bump version to 2.2.0 in pyproject.toml (CI/CD + coverage = minor feature)
- [x] T008 Commit all changes on 197-ci-cd-coverage branch
