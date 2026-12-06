# Implementation Plan: Two-Tier IRIS Test Environment

**Branch**: `190-enterprise-test-container` | **Date**: 2026-06-01
**Spec**: `specs/190-enterprise-test-container/spec.md`

## Summary

Wire the already-committed `docker/enterprise/` infrastructure into the test suite, registry, constitution, and skill documentation. Everything needed already exists on disk — this is integration and documentation work, not new feature development.

**Immediate blocker fixed by T001**: `TestBFSArnoE2E` changes from `pytest.fail` to `pytest.skip` on Community Edition. Unblocks v2.0.0.

## Technical Context

| Item | Value | Verified From |
|------|-------|--------------|
| Community container | `ivg-iris` | registry yaml + conftest |
| Community port | 21972 | registry yaml |
| Enterprise container | `ivg-iris-enterprise` | docker-compose.yml (to update) |
| Enterprise port | 31972 | new (replaces 2972) |
| `.so` location | `docker/enterprise/libarno_callout.so` | `ls docker/enterprise/` |
| Load path inside container | `/tmp/libarno_callout.so` | NKGAccelLoader.Load default |
| Arno capability key | `rust_callout` | test_bfs_arno.py line 136 |

## Phasing

- **Phase 1 (T001-T003)**: Fix immediate blocker — Community run clean, no enterprise container needed
- **Phase 2 (T004-T007)**: Enterprise wiring — docker-compose, scripts, registry, fixture
- **Phase 3 (T008-T012)**: Documentation — constitution, AGENTS.md, skills
- **Phase 4 (T013-T014)**: Validation
