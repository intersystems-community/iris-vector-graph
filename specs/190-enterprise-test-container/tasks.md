# Tasks: Two-Tier IRIS Test Environment (Spec 190)

---

## Phase 1 — Fix immediate blocker (no enterprise container needed)

- [ ] T001 [US1] `tests/conftest.py` — add `arno_iris_connection` session-scoped fixture. Logic: (1) check `docker ps` for `ivg-iris-enterprise`; (2) if absent → `pytest.skip("ivg-iris-enterprise not running — start with: scripts/enterprise-container.sh up")`; (3) connect on `IVG_ARNO_PORT` (default 31972); (4) canary check for `LOSBriefingJob`; (5) deploy ObjectScript + `initialize_schema()`. Wire teardown to close connection.
- [ ] T002 [US1] `tests/unit/test_bfs_arno.py` — change `TestBFSArnoE2E.setup` to use `arno_iris_connection` fixture instead of `iris_connection`. Change the `pytest.fail` for missing `rust_callout` to stay as `pytest.fail` (container is up but arno not loaded = real error). Remove the `pytest.fail` that fires when the container is simply not present (that is now handled by the fixture skip in T001).
- [ ] T003 Verify SC-1: `pytest tests/unit/test_bfs_arno.py -q` with only `ivg-iris` running → 0 failed, 5 skipped, exit code 0.

---

## Phase 2 — Enterprise container wiring

- [ ] T004 [US3] `docker/enterprise/docker-compose.yml` — change `container_name: iris-vector-graph-enterprise` → `ivg-iris-enterprise`; change `"2972:1972"` → `"31972:1972"`; add volume mount `./libarno_callout.so:/tmp/libarno_callout.so:ro`; change web port `"62773:52773"` → `"62773:52773"` (keep web port as-is); verify `merge.cpf` env var is set.
- [ ] T005 [US3] `scripts/enterprise-container.sh` — new script mirroring `test-container.sh`. Commands: `up` (start via `docker compose -f docker/enterprise/docker-compose.yml up -d`; wait for health; deploy; init-schema; compile-all; load libarno); `down`; `status`; `deploy` (cp iris_src/src/). The `up` command must call `NKGAccelLoader.Load("/tmp/libarno_callout.so")` after compile-all and verify it returns True.
- [ ] T006 [US4] Container registry — add to `<ConsumerC-repo>/tools/lab_manager/config/iris-container-registry.yaml`:
  ```yaml
  iris-vector-graph-enterprise:
    project_path: iris-vector-graph
    container: ivg-iris-enterprise
    host_port: 31972
    web_port: 62773
    status: active
    notes: "Enterprise IRIS with libarno_callout.so. Paired with ivg-iris (Community, 21972). Start: scripts/enterprise-container.sh up"
  ```
- [ ] T007 Verify SC-2 and SC-3: `scripts/enterprise-container.sh up`; then `pytest tests/unit/test_bfs_arno.py -q` → 5 passed.

---

## Phase 3 — Documentation

- [ ] T008 [US4] `.specify/memory/constitution.md` Principle IV — two changes: (1) fix `iris_vector_graph` → `ivg-iris`; (2) add rule: "Enterprise Arno tests MUST use the `arno_iris_connection` fixture (auto-skips when `ivg-iris-enterprise` not running). NEVER use `iris_connection` for tests requiring `libarno_callout.so`."
- [ ] T009 [US4] `AGENTS.md` — add enterprise container block to the IRIS Test Container section (after the `ivg-iris` block). Include: container name, port 31972, `scripts/enterprise-container.sh up`, "Arno/rzf tests only — auto-skipped when not running".
- [ ] T010 [US4] `<agent-skills>/ivg-operations/SKILL.md` — rewrite Container Map table. Keep only: `ivg-iris` (21972, Community) and `ivg-iris-enterprise` (31972, Enterprise+Arno). Remove: `gqs-ivg-test`, `iris-enterprise-2026`, `iris-vector-graph-enterprise`, `iris-community-2026`. Update any prose that references stale names or the old port 2972.
- [ ] T011 [US4] `<agent-skills>/ivg-libarno/SKILL.md` — replace all references to `iris-enterprise-2026` → `ivg-iris-enterprise`, port `2972` → `31972`, path `/usr/irissys/mgr/libarno_callout.so` → `/tmp/libarno_callout.so`. Update the connection example to use port 31972.
- [ ] T012 `CLAUDE.md` — it is a 45-line stub that predates AGENTS.md. Rewrite it to be a clean, accurate subset of AGENTS.md covering: external-action rules, container names (both), commands, code style. Remove all stale spec-number references and `[ONLY COMMANDS FOR ACTIVE TECHNOLOGIES]` noise.

---

## Phase 4 — Final validation

- [ ] T013 SC-1 final: `pytest tests/unit -q` with only `ivg-iris` → exit 0, 0 failures, 5 arno SKIPPED. Total suite ≤ 1 error (Arno Community infra only).
- [ ] T014 SC-4 + SC-5: Registry has `ivg-iris-enterprise` at 31972. Grep `gqs-ivg-test\|iris-enterprise-2026\|port.*2972` across constitution, AGENTS.md, skills → zero results.
- [ ] T015 Commit + changelog entry in AGENTS.md `## Recent Changes`. Merge to main.

---

## Acceptance gate

T003 green (SC-1 — immediate v2.0.0 blocker lifted). T007 green when enterprise container available (SC-2, SC-3). T014 green (SC-4, SC-5). T013 green (full suite).
