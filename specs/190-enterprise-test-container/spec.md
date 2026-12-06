# Two-Tier IRIS Test Environment

**Feature Branch**: `190-enterprise-test-container`  
**Version**: 1.0  
**Date**: 2026-06-01  

---

## Overview

iris-vector-graph runs on two distinct IRIS configurations:

| Tier | Container | Edition | Key Capability |
|------|-----------|---------|----------------|
| Community | `ivg-iris` | Community 2026.x | Core engine, SQL, Cypher, embeddings |
| Enterprise | `ivg-iris-enterprise` | Enterprise 2026.x AI | + Arno Rust callout (`libarno_callout.so`), rzf BFS acceleration |

Today only the Community tier is wired to the test suite. The Enterprise tier has everything it needs already committed (`docker/enterprise/`) but is not registered, not scripted, and not connected to any fixture. As a result, `tests/unit/test_bfs_arno.py` **hard-fails** (`pytest.fail`, not `pytest.skip`) on every Community-only run — blocking a clean v2.0.0 release.

This spec wires up the Enterprise tier completely: container lifecycle, fixture, test behaviour, registry, constitution, and skill documentation.

---

## User Stories

### US1 — Developer runs the full test suite on a Community-only machine (P1)

A developer with only `ivg-iris` running types `pytest tests/unit -q`. All Arno tests appear as **SKIPPED** with a clear message explaining how to start the enterprise container. Zero failures, zero errors from the arno suite.

**Acceptance**: `pytest tests/unit -q` exit code 0. Arno E2E tests show `SKIPPED` in output.

### US2 — Developer runs the full test suite with both containers (P1)

A developer with both `ivg-iris` and `ivg-iris-enterprise` running types `pytest tests/unit -q`. All tests run, including the 5 Arno E2E tests. Those 5 tests pass (BFS correctness, performance, predicate filter, fallback, max_results).

**Acceptance**: `pytest tests/unit -q` exit code 0. Arno E2E tests show `PASSED`.

### US3 — Developer starts the enterprise container for the first time (P1)

A developer runs `scripts/enterprise-container.sh up`. The container starts, the schema initialises, ObjectScript classes compile, and `libarno_callout.so` is deployed and loaded. The command exits cleanly with a success message.

**Acceptance**: `scripts/enterprise-container.sh status` shows healthy. `NKGAccelLoader.Load()` returns True.

### US4 — AI agent reads infrastructure docs and gets correct container facts (P2)

An AI agent loading the `ivg-operations` or `ivg-libarno` skill sees current, accurate container names and ports. No stale `gqs-ivg-test`, `iris-enterprise-2026`, or port `2972` references.

**Acceptance**: Skills reference `ivg-iris` (21972) and `ivg-iris-enterprise` (31972) only.

---

## Functional Requirements

**Container lifecycle**

- FR-1: A script `scripts/enterprise-container.sh` MUST exist with commands `up`, `down`, `status`, `deploy`. `up` MUST: start `ivg-iris-enterprise`, wait for health, deploy ObjectScript source, call `initialize_schema()`, compile all classes, deploy `libarno_callout.so` to `/tmp/` inside the container, and call `NKGAccelLoader.Load("/tmp/libarno_callout.so")`.
- FR-2: `docker/enterprise/docker-compose.yml` MUST use container name `ivg-iris-enterprise` and host port `31972` (not the old `iris-vector-graph-enterprise` / `2972`).

**Registry**

- FR-3: The container registry (`<ConsumerC-repo>/tools/lab_manager/config/iris-container-registry.yaml`) MUST have an entry for `iris-vector-graph-enterprise` mapping to container `ivg-iris-enterprise` at host port `31972`, status `active`.

**Test fixtures**

- FR-4: `tests/conftest.py` MUST have a session-scoped `arno_iris_connection` fixture. It MUST:
  - Check whether `ivg-iris-enterprise` is running via `docker ps`.
  - **`pytest.skip` the session** (not fail) when the container is absent.
  - Connect to the container on port `IVG_ARNO_PORT` (env var, default `31972`).
  - Verify it is NOT `ConsumerC-iris` (canary check for `a ConsumerC class`).
  - Deploy ObjectScript and run `initialize_schema()` once per session.

- FR-5: `tests/unit/test_bfs_arno.py::TestBFSArnoE2E` MUST use `arno_iris_connection` (not `iris_connection`). The setup fixture MUST:
  - `pytest.skip` cleanly when `arno_iris_connection` is skipped (container absent).
  - `pytest.fail` with a clear message when the container IS running but `rust_callout` capability is not present (that is a real configuration failure, not an infrastructure absence).

**Documentation**

- FR-6: `.specify/memory/constitution.md` Principle IV MUST reference `ivg-iris` (not the stale `iris_vector_graph`). It MUST add a rule: "The Enterprise Arno callout tests MUST use the `arno_iris_connection` fixture, which auto-skips when `ivg-iris-enterprise` is not running."
- FR-7: `AGENTS.md` MUST document `ivg-iris-enterprise`: container name, port `31972`, start command, and the paired-container model.
- FR-8: `<agent-skills>/ivg-operations/SKILL.md` Container Map MUST show: `ivg-iris` (21972, Community), `ivg-iris-enterprise` (31972, Enterprise+Arno). Stale entries (`gqs-ivg-test`, `iris-enterprise-2026`, port `2972`) MUST be removed.
- FR-9: `<agent-skills>/ivg-libarno/SKILL.md` MUST reference `ivg-iris-enterprise` at port `31972`. Remove `iris-enterprise-2026` and port `2972`.

**Non-functional**

- NFR-1: `pytest tests/unit -q` on a Community-only machine MUST exit with code 0 and take no longer than it does today.
- NFR-2: No test that previously passed on Community MUST regress.
- NFR-3: The `IVG_ARNO_PORT` environment variable MUST allow overriding the enterprise port for CI environments.

---

## Success Criteria

- **SC-1**: `pytest tests/unit -q` with only `ivg-iris` running → exit 0, 5 arno tests shown as `SKIPPED`.
- **SC-2**: `pytest tests/unit -q` with both containers running → exit 0, 5 arno tests `PASSED`.  
- **SC-3**: `scripts/enterprise-container.sh up` completes without error on a fresh `ivg-iris-enterprise` container.
- **SC-4**: Container registry has `ivg-iris-enterprise` entry at port 31972.
- **SC-5**: Constitution, AGENTS.md, `ivg-operations` skill, `ivg-libarno` skill all reference `ivg-iris` and `ivg-iris-enterprise` — no stale names or ports.

---

## Edge Cases

- **Enterprise container running but `libarno_callout.so` not loaded**: `pytest.fail` (not skip) — this is a real configuration error, not infrastructure absence.
- **Wrong container on port 31972** (e.g. SSH tunnel contamination): Canary check catches `LOSBriefingJob` class and raises `RuntimeError` with a clear diagnostic, mirroring the Community fixture defence.
- **CI without enterprise container**: `SKIP_ARNO_TESTS=true` env var provides an explicit bypass. Default behaviour (no env var, no container) is graceful skip via fixture.
- **ARM64 vs x86_64**: `libarno_callout.so` in `docker/enterprise/` is ARM64 Linux (for Mac M-series Docker). An x86_64 CI machine needs the x86_64 build. Tracked separately — this spec does not build or cross-compile the `.so`.

---

## Out of Scope

- Building or cross-compiling `libarno_callout.so` for different architectures.
- CI/CD pipeline changes.
- Any change to how the Arno algorithms themselves work.
- Performance benchmark infrastructure (separate suite, separately gated).
- `tests/e2e/test_large_output_chunked.py` — already correctly `pytest.skip`-gated, no change needed.
