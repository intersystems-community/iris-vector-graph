<!-- markdownlint-disable MD013 -->

# IVG Pre-Release Checklist

Run this checklist before every merge to main, version bump, and PyPI publish.
Check items off as completed (`[x]`). Items marked **GATE** must pass before proceeding.

---

## 1. Branch & History

- [ ] Feature branch is up to date with main (`git fetch && git merge main --ff-only`)
- [ ] No unintended files staged (secrets, `.env`, large binaries)
- [ ] Commit messages are clean (no "WIP", no "fixup", no AI attribution)
- [ ] Release branch cut: `git checkout -b release-<version>` from the feature branch; the version bump, release notes
      and fixes found by the gates land there
- [ ] CI runs on the release branch, before anything reaches main. GitHub's CI (`ci.yml`, `quickstart.yml`) runs only on
      a push or a pull request, so after `scripts/ci-parity.sh` passes locally (its local stand-in), push the release
      branch with Tom's word (`git push -u origin release-<version>`; optionally open a PR into main) and watch it
      (`gh run list --branch release-<version>`). A red run is fixed on the branch and pushed again
- [ ] main is fast-forwarded to the release branch only once its CI is green and the other gates pass
      (`git checkout main && git merge --ff-only release-<version>`); then `git push origin main` (Tom's word), and CI
      on main is checked green before §9

---

## 2. Test Suite — **GATE**

Run against `ivg-iris-enterprise` (port 31972). **Do not use `ivg-iris` (community, port 21972) — MaxServerConn=1 causes spurious license failures under concurrent test processes.**

```bash
IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 pytest --tb=short -q
```

- [ ] Zero failures in `tests/unit/`
- [ ] Zero unexpected failures in `tests/integration/` (pre-existing skips documented in `KNOWN_ISSUES.md` are OK)
- [ ] Zero regressions vs. the prior release baseline (`tests/benchmarks/results/`)
- [ ] Arno/enterprise tests pass on `ivg-iris-enterprise` (port 31972) — `TestBFSArnoE2E` and related
- [ ] Arno reader gate (spec 236): `IVG_REQUIRE_ARNO=1 python scripts/arno_reader_gate.py --check` exits 0 and `IVG_REQUIRE_ARNO=1 pytest tests/e2e/test_236_reader_gate.py` passes on the enterprise container with the pinned library installed (`scripts/enterprise-container.sh install-arno <path>`); after a library change, re-run `scripts/arno_reader_gate.py --write-proof` and commit `docs/dev/arno-reader-proof.json`
- [ ] CI green on the branch head and on main (`gh run list --limit 3`), on every matrix version
- [ ] `scripts/ci-parity.sh` passes (fresh venvs 3.12 + 3.13, container hidden, wheel installed and imported with `-W error`)
- [ ] No skip in the unit run caused by a missing file or package (`pytest tests/unit -rs`)
- [ ] Doc tests (4.6.0 R042–R044): `RELEASE_GATE=1 pytest tests/unit/test_ci_parity_gates.py` passes (both known-failure lists, `tests/docs/consistency_known_failures.txt` and `tests/docs/run_known_failures.txt`, are empty), then `pytest tests/docs/test_docs_consistent.py -rx` and `IVG_NAMESPACE=IVG460DOC pytest tests/docs/test_docs_run.py -rxs` pass with no XFAIL and skips only for stated reasons; ci-parity runs both (the second when the container is up)
- [ ] `scripts/quickstart_e2e.py --isolated` passes all five stages (readme, quickstart, examples, setup-iris, upgrade), and the `quickstart` workflow is green
- [ ] Any change to class deployment: fresh-namespace deploy from the installed wheel passes
- [ ] Any change to a migration: `tests/e2e/test_upgrade_dry_run_2x.py` passes (dry run on 2.16, 2.20, 3.2 writes nothing)
- [ ] Rules in `docs/dev/TESTING_POLICY.md` § Coverage That Counts hold for the new tests

---

## 2b. ObjectScript Line Coverage — **GATE: adjusted ≥ 91%**

The Python gate in §3 does not see the ObjectScript classes in `iris_src/`. This gate does: it
runs the suite under IRIS's own line monitor (`%Monitor.System.LineByLine`) and checks the union of
the dumps against `docs/dev/objectscript-coverage-floor.json`. Enterprise tier, like the Arno reader
gate; CI stays library-free (CI does run the unit tests of the gate's own logic and the check that
the floor file names every shipped class).

```bash
scripts/line_coverage/run_gate.sh            # hours: restarts the container every 25 test files
scripts/line_coverage/check_gate.py --report DUMPS...   # per-class table from existing dumps
```

- [ ] `scripts/line_coverage/run_gate.sh` exits 0 on the enterprise container (nothing else running on it)
- [ ] A class added to `iris_src/` has tests, or an `allow_zero` entry with a reason in `docs/dev/objectscript-coverage-floor.json`
- [ ] If coverage rose, raise `adjusted_percent_min` in the floor file; never lower it without a written reason in the commit

Method and the measurement traps (per-namespace routines, pooled jobs, recompiles):
`docs/dev/notes/research/objectscript-line-coverage.md`.

---

## 3. Test Coverage — **GATE: ≥ 89%**

Coverage is measured across **unit + integration** together against `ivg-iris-enterprise`
(port 31972). Run in two phases with `--append` so the `.coverage` file accumulates both.
Never use the community container — see §2 note.

```bash
# Phase 1: unit tests
.venv/bin/python -m coverage run --source=iris_vector_graph \
    -m pytest tests/unit/ \
    --ignore=tests/unit/test_api_security.py \
    --ignore=tests/unit/test_bolt_relationship_encoding.py \
    --ignore=tests/unit/test_bolt_server.py \
    --ignore=tests/unit/test_fhir_event_sidecar.py \
    --ignore=tests/unit/test_module_coverage.py \
    --ignore=tests/unit/tck/ \
    -q -p no:warnings

# Phase 2: integration tests (appends to same .coverage file)
.venv/bin/python -m coverage run --append --source=iris_vector_graph \
    -m pytest tests/integration/ \
    -q -p no:warnings

.venv/bin/python -m coverage report --fail-under=89 --sort=cover
```

- [ ] Overall coverage ≥ 89% (`coverage report --fail-under=89`)
- [ ] No public-API module below 80%: `engine.py`, `_engine/query.py`, `_engine/nodes_edges.py`, `sdk.py`, `cypher_api.py`
- [ ] New code in this release has ≥ 90% coverage in its own test file

**Baseline (2026-09-03, unit+integration):** 89% combined — `gql/engine.py` (59%) and
`text_search.py` (79%) are the known gaps below 80%; Bolt/FastAPI modules excluded from
suite (missing deps). `cypher/algorithms/paths.py` 97%.

---

## 4. Performance Benchmarks — **GATE**

Run the full benchmark suite before merge. Compare p50 to the prior release baseline.
No regression > 10% p50 on any Q1–Q6 query at dataset M.

```bash
cd tests/benchmarks
# Community container
IRIS_PORT=21972 python bench.py --datasets S M --runs 20 --warmup 5

# Enterprise container (Arno acceleration)
IRIS_PORT=31972 python bench.py --datasets S M --runs 20 --warmup 5

# Neo4j comparison (if neo4j-ivg-bench container is running)
python benchmark_neo4j.py --uri bolt://localhost:7688 --user neo4j --password password
```

- [ ] Q1 (1-hop COUNT) p50 within 10% of baseline
- [ ] Q2 (2-hop BFS) p50 within 10% of baseline
- [ ] Q3 (3-hop BFS) p50 within 10% of baseline
- [ ] Q4 (4-hop BFS) p50 within 10% of baseline
- [ ] Q5 (shortest path) p50 within 10% of baseline
- [ ] Q6 (weighted shortest path) p50 within 10% of baseline
- [ ] Arno speedup ratios consistent with `docs/BENCHMARKS.md`
- [ ] `BFSFastJsonDirect` p50 ≤ `BFSFastJson` p50 at hops 1–3 (Spec 193)
- [ ] NKG fast-path (`[*1..N]` Cypher) ≥ 2x speedup vs SQL path when `^NKG` populated (Spec 193)
- [ ] Results written to `tests/benchmarks/results/bench_<timestamp>.json`

---

## 5. Linting & Type Checks

```bash
ruff check .
```

- [ ] `ruff check .` — zero errors
- [ ] No new `type: ignore` comments added without justification

---

## 6. ObjectScript Compilation

- [ ] All `.cls` files in `iris_src/src/` compile cleanly on `ivg-iris-enterprise` (port 31972)
- [ ] Enterprise-only classes compile without errors if changed
- [ ] No compilation errors or warnings in `Graph.KG.*` namespace

---

## 7. KNOWN_ISSUES.md

- [ ] Any pre-existing test failures are documented in `KNOWN_ISSUES.md`
- [ ] No new unexpected failures are silently accepted

---

## 8. Version Bump (for PyPI publishes only)

- [ ] `pyproject.toml` version incremented (semver: patch for bugfix, minor for feature, major for breaking)
- [ ] `CHANGELOG.md` updated with release notes (if it exists)
- [ ] Git tag created: `git tag v<version>`

---

## 8b. Documentation Parity — **GATE** (blocks §9)

Every spec delivered since the last release MUST have corresponding user-facing documentation
before publishing. A PyPI release without docs leaves consumers on their own.

- [ ] `README.md` version string matches `pyproject.toml`
- [ ] Every new public API introduced since the last tag has a usage example in `README.md`
      or `docs/USER_GUIDE.md`
- [ ] `docs/demos/` has at least one runnable demo for any new major feature
- [ ] `grep -r "v[0-9]\+\.[0-9]\+" README.md` — no hardcoded version older than current

```bash
# Quick check — should print current version only
grep -E "v[0-9]+\.[0-9]+\.[0-9]+" README.md | grep -v "$(grep '^version' pyproject.toml | grep -o '[0-9.]*')"
```

---

## 8c. Documentation Review and Repair — **GATE** (blocks §9)

§8b checks that docs exist; this checks that they are true, current and usable. A release changes behaviour the docs
describe, and nothing else catches a page that still describes the old one (4.3.0 reached this gate with spec 256
missing from the CHANGELOG and 10 of 11 new APIs undocumented).

1. **Inventory.** List the docs the release could have made wrong: map
   `git diff --name-only v<prev>..HEAD -- iris_vector_graph iris_src scripts` to the pages that describe those
   modules (`README.md`, `docs/USER_GUIDE.md`, `docs/ADMIN_GUIDE.md`, `docs/dev/notes/for-opsreview/`,
   `docs/dev/TCK.md`, `docs/performance/`, `docs/KNOWN_ISSUES.md`, `CONTEXT.md`, `docs/adr/`, `docs/notebooks/`,
   `docs/demos/`).
2. **CHANGELOG complete.** Every spec and user-visible change since the tag has an entry (compare
   `git log v<prev>..HEAD --format=%s` with the release section). A behaviour change is under **Changed** with the old
   behaviour, the new one, and what a caller must do (redeploy the classes, run a migration, catch a new error).
3. **Accurate.** Every code sample on an inventoried page is run, or checked line by line against the code: names,
   parameters, defaults, return shapes, error types. Every number (timings, ratios, test counts) traces to a result
   file or a sign-off, or is removed.
4. **Current.** No page names a removed or renamed API, an old default, a superseded workaround, a stale version
   string, or "TODO" / "coming soon" (`grep` the old names). `KNOWN_ISSUES.md` entries the release fixed are marked
   fixed with the version; issues the release found are added; a failing test the release accepts is listed.
5. **Runnable.** `scripts/quickstart_e2e.py --stages readme` passes; each notebook in `docs/notebooks/` with a builder
   is rebuilt and executed (`build_ivg_walkthrough.py --execute`) with no error cells; each demo the release touches
   in `docs/demos/` and `examples/` runs.
6. **Read cold.** Someone who did not write the change (a colleague, or a review agent given only the docs) reads the
   release's pages as a new user and reports where they could not install, connect, or use a new feature from the
   docs alone. Each finding is fixed, or filed with a reason.
7. **Hygiene.** `markdownlint-cli2` and `prettier` on every changed `.md`; internal links resolve (for example
   `lychee --offline README.md docs/`); new domain terms are in `CONTEXT.md`; a hard-to-reverse decision the release
   made has an ADR.
8. **Recorded.** The sign-off lists the pages reviewed, the fixes made, and anything left with its reason.

---

## 9. PyPI Publish + GitHub Release (explicit permission required)

**Do not run without explicit "publish it" / "push to PyPI" instruction.**

```bash
# main already fast-forwarded and green (§1); the tag on the release commit
git tag v<version> && git push origin v<version>
python -m build
twine upload dist/*
# The section ends at the next `### v` heading; only some sections end in `---`.
# A relative link resolves under /releases/tag/ on the release page and 404s, so
# perl points each one at the file at the tag (links to http(s), mailto and # stay).
V=<version>
awk -v v="$V" '/^### v/ { if (on) exit; if (index($0, "### v" v " ") == 1) on = 1 } on && !/^---$/' CHANGELOG.md |
  perl -pe "s#\]\((?!https?:|mailto:|\\#)(?:\./)?([^)\s]+)\)#](https://github.com/intersystems-community/iris-vector-graph/blob/v$V/\$1)#g" \
  > ~/ivg-notes-$V.md
grep -oE '\]\([^)]+\)' ~/ivg-notes-$V.md | grep -vE '\]\((https?:|mailto:|#)'   # prints nothing
gh release create v$V --title "v$V" --notes-file ~/ivg-notes-$V.md
```

- [ ] Explicit publish instruction received from Tom
- [ ] `dist/` contains only the intended release artifacts
- [ ] Test install from PyPI in a clean venv: `pip install iris-vector-graph==<version>`
- [ ] main fast-forwarded and pushed (§1), tag `v<version>` pushed to origin
- [ ] GitHub release created with CHANGELOG section as notes
- [ ] Every link in the release notes opens from the release page (no relative links; each target exists at the tag)

---

## Sign-off

### 4.9.0 — typed storage, a Snapshot class with no server-file access, iFind opt-in, vector search filters (2026-12-12)

Minor release on local branch `release-4.9.0`, 410 commits after 4.8.0's tag (`cebdc3c6`). `origin/main` (`3b25a146`)
is an ancestor, so main fast-forwards. Scope, from Tom: spec 266 typed storage (2026-12-06), the 4.9.0 short list and
regressions with performance accepted (scope freeze, 2026-12-10), and the `Graph.KG.Snapshot` security fix as an
exception (2026-12-12). Twenty-two `.cls` files changed, eleven of them new (`Cypher.TypedCmp`, `TypedProps`,
`TypedSet`, `TypedAdmin`, `TypedLedger`, `TypedLedgerApply`, `TypedLedgerGenesis`, `TypedLedgerRedact`,
`TypedNodeWrite`, `TypedPropWrite`, `TypedStore`); every namespace needs `initialize_schema()` once after upgrading.

| Gate                                                    | Commit     | Result                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| ------------------------------------------------------- | ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `scripts/ci-parity.sh` (Mac Studio)                     | `63aa2a84` | passed: unit 32,251 passed, 0 failed on each of the three Python/driver pairings (3.12 + 5.4.0, 3.12 + 5.4.1, 3.13 fresh install), docs 196, doc runs 16, installed inventory 21, xdist namespace check, driver matrix, wheel (75 `Graph.KG` classes). `5cf20230` after it changes only `pyproject.toml` and `CHANGELOG.md`                                                                                                                                                                                      |
| Full E2E, `IVG_GATE=1`, no `IVG_NAMESPACE` (Mac Studio) | `5cf20230` | 62,884 passed, 0 failed, 242 errors in one run of 1 h 47 min (parallel phase 61,686 passed, 44 skipped, 2,281 xfailed; crosstype 4 slices × 35 passed, none of 3,084 case runs disagrees; serial phase 1,058 passed, 16 skipped). The errors are the five environment-dependent files of the 4.8.0 sign-off, same counts: `test_460_r314_call_yield_values_e2e` 211, `test_460_f84_failed_read_surfaces_e2e` 4, `test_embedded_wgproto_e2e` 17, `test_262_alt_schema_fhir` 6, `test_470_ppr_old_namespace_e2e` 4 |
| TCK, both drivers (5.4.0, 5.4.1)                        | `5cf20230` | 3896 / 3896 eligible on each (1 ignored upstream), 0 failed, 0 skipped by the harness                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Snapshot fix, live (Mac Studio)                         | `68d07a49` | before: `FileExists("/etc/hosts")` answered 1 on a namespace with 4.8.0's classes; after: `<METHOD DOES NOT EXIST>` for all seven removed methods, `NodeValueJSON` answers and refuses `^IVG.Ledger` (9 passed); snapshot e2e files and the vector-values unit test 172 passed                                                                                                                                                                                                                                   |
| Benchmark SQL hashes                                    | `68d07a49` | identical to the spec 266 baseline (`hash-e9909719`); performance accepted by Tom on 2026-12-10                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `ruff check`, files changed since 4.8.0                 | `5cf20230` | modified files (136): 152 findings against 154 on the same files at 4.8.0; added files (212): 2 unused imports, both in spec contract stubs                                                                                                                                                                                                                                                                                                                                                                      |

The doc-run harness's namespace `IVG460DOC` held 4.8.0's classes, so the first ci-parity run refused it ("not an
install of this checkout"); it was reinstalled in place and its baseline recorded again from an empty graph (the old
baseline is kept beside it). The same run lacked `uv` on PATH for the wheel tests.

Not run for 4.9.0: §2b ObjectScript line coverage (22 classes changed), §3 Python coverage, §4 benchmarks A/B against
4.8.0 (the SQL hash check stands in for the read path), §8c cold read of the user docs, the integration tests.

Decisions: typed storage ships in 4.9.0 (Tom, 2026-12-06); scope freeze with performance accepted, spec 266 US6
deferred (2026-12-10); the Snapshot server-file methods are removed in 4.9.0 as a security exception (2026-12-12).

§9: Tom (2026-12-12): version bump and CHANGELOG, sign-off, gate 3 again, then push and check CI. CHANGELOG dated
2026-12-12 (`5cf20230`). Pushed as branch `release-4.9.0` for GitHub CI and Quickstart. Tag, PyPI and GitHub release wait for Tom.

### 4.8.0 — version control for graphs, and every tier of the Cypher findings (2026-12-05)

Minor release on local branch `release-4.8.0`, 260 commits after 4.7.2's tag (`dffe4fe7`). `origin/main` (`fd9a0bd4`)
is an ancestor, so main fast-forwards. Scope, from Tom (2026-11-29): spec 265 (all eight stories and FR-009), spec 263
(byte-stable ledger export), and every tier of the Cypher findings. Eleven `.cls` files changed, four of them new (`LedgerChain`, `LedgerShapeLog`, `LedgerState`, `TableTune`); every namespace needs `initialize_schema()` once after upgrading.

| Gate                                                    | Commit     | Result                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| ------------------------------------------------------- | ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Unit suite (Mac Studio)                                 | `6cd2142d` | 28,714 passed, 0 failed, 357 skipped, 17 xfailed (7 min 53 s). At `d2ca2370`: 28,567 passed. The run on `c6e0753a` failed one test (`test_460_r310_unwind_json_typed`), fixed in `a99e136a`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| TCK, both drivers (5.4.0, 5.4.1)                        | `a99e136a` | 3896 / 3896 eligible on each (1 ignored upstream); not rerun on `d2ca2370`, which changes no translator or `.cls` file                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `scripts/ci-parity.sh`                                  | `6cd2142d` | passed (also at `d2ca2370` and `a99e136a`): unit on each of the three Python/driver pairings, docs, doc runs, installed inventory, driver matrix, wheel (67 `Graph.KG` classes)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| Full E2E, `IVG_GATE=1`, no `IVG_NAMESPACE` (Mac Studio) | `6cd2142d` | 18,164 passed, 0 failed, 59 skipped, 32 xfailed, 242 errors, in one run of 3 h 9 min. The errors are the five environment-dependent files of the 4.7.2 sign-off, same counts: `test_460_r314_call_yield_values_e2e` 211 and `test_460_f84_failed_read_surfaces_e2e` 4 (`IVG_R314_*` namespace), `test_embedded_wgproto_e2e` 17 (a second container), `test_262_alt_schema_fhir` 6 (FHIR namespace), `test_470_ppr_old_namespace_e2e` 4 (`IVG_OLD_NAMESPACE`). At `6f13a656` the same run failed one test, `test_stress_ingest::test_bulk_ingest_throughput_10k` (6,463 edges/s against 10,000), fixed and re-floored in `6cd2142d` (below). At `d2ca2370`: 18,087 passed, 0 failed, 242 errors |
| Ledger e2e on driver 5.4.2 (Mac Studio)                 | `6cd2142d` | the 41 e2e files that use the ledger, with `intersystems-irispython` 5.4.2 (latest on PyPI, not in the driver matrix): 561 passed, 0 failed (14 min). Checked because another lab reported `<LIST ERROR>` and `<PARAMETER ERROR>` on plain SELECTs with 5.4.2 against IRIS 2026.3 build 212U; not reproduced on `irishealth:2026.3.0AI.113.0`                                                                                                                                                                                                                                                                                                                                                  |
| §3 Python coverage                                      | `a99e136a` | 92% (49,325 statements, 4,189 missed), over the 89% gate. `engine.py` 93%, `_engine/query.py` 87%, `_engine/nodes_edges.py` 92%, `sdk.py` 95%, `cypher_api.py` 96%. The integration phase stopped at 60%: a segfault inside the driver's `close()` in `test_nodepk_constraints`'s teardown, so the figure counts the unit suite and the integration tests before it                                                                                                                                                                                                                                                                                                                            |
| §4 benchmarks, A/B against 4.7.2 (Mac Studio)           | `24317a98` | Q1–Q6 on datasets S and M, six alternating rounds, 4.7.2's library and classes in one scratch namespace, 4.8.0's in another, one harness. Q2–Q4 (12–215 ms) within ±3% in every round. Q1, Q5, Q6 (1.4–4 ms) moved ±30% either way between rounds; a direct profile of Q6 (300 calls each) gave 1.48 ms on 4.7.2 and 1.36 ms on 4.8.0 with the same three Native calls per statement. No regression found                                                                                                                                                                                                                                                                                      |
| `ruff check`, files changed since 4.7.2                 | `01173d57` | modified files: 101 findings against 93 on the same files at 4.7.2; added files: 59 (34 `F811` fixture re-imports, 21 unused imports, 2 unused variables); the one repeated dict key was a test expectation, fixed in `01173d57`                                                                                                                                                                                                                                                                                                                                                                                                                                                               |

The benchmark harness had not measured anything since 4.6.0: its loader wrote `SQLUser.rdf_edges`, gone since the
tables moved into the IVG Schema, so a load failed (SQLCODE -30) and a `--skip-load` run timed an empty graph. Fixed in
`24317a98`. The script's own absolute targets (for example Q2 Arno p50 under 5 ms) fail on both releases alike.

Commits after `a99e136a`: `5c3fdf49` (a KNOWN_ISSUES entry), `24317a98` (the benchmark loader and its unit test),
`01173d57` (one test expectation), `71072a27` and `d2ca2370` (a SHACL shape on a class checks the nodes of its
subclasses, in `validate_shacl` with `node_ids` and in the shape gate). Unit, ci-parity and e2e ran again on
`d2ca2370`; coverage and benchmarks were not rerun.

Commits after `d2ca2370` (47), each test first and reviewed before merge: `initialize_schema()` seals a
ledger written before 4.8.0 (`9e614038`); four gaps found by a graph store adapter, Python lookups and schema
procedures that read the graph asked about (`71f5f398`), `close()`, an `id` property on the endpoints an edge write
creates, and `initialize_schema()` with no width keeping the namespace's (`a2773a01`); commits and
`bulk_create_nodes` take the statistics of the tables they grow, past 10,000 rows and at each tenfold, through
`GatherTableStats`, so no `%ALTER_TABLE` grant is needed (`53fe4be5`); the default-graph label lookup in both
spellings (`aa3a39cf`); the upgrade tests for the seal (`6f13a656`); and the bulk ingest fix (`6cd2142d`): the `id` row
an endpoint gets was written behind a `NOT EXISTS` read that, on near-empty statistics, read every `id` row (779, 289,
175 edges/s on three loads in a row), now a plain insert. The optional iFind index on property values files that row,
so a load that creates its endpoints runs at about half 4.7.2's rate (6,200–7,700 edges/s on a first load, 10,300
without the index). Tom (2026-12-04) set the floor to 5,000 edges/s, kept a check that the second load costs no
more per row than 1.5 times the first, and queued the index as opt-in for 4.9.0. Coverage, benchmarks and the TCK
were not rerun after `d2ca2370`; the TCK at `a99e136a` stands, and no translator file changed after it.

Not run for 4.8.0: §2b ObjectScript line coverage (eleven classes changed), the integration tests past the driver crash,
the five environment-dependent e2e files, §8c cold read of the user docs.

Decisions (Tom, 2026-12-03): the "could not look" detail stays inside the chain (USER_GUIDE warns against secrets
in it); a pre-4.8.0 ledger is sealed by `initialize_schema()`, with the first-commit seal kept as a fallback
(`fix-480-seal-init`, in progress); revision ids stay outside the chain (USER_GUIDE: cite seq and chain hash); the
SHACL class hierarchy is read from every graph in 4.8.0 (USER_GUIDE, KNOWN_ISSUES), with per-graph hierarchy queued
first for the next release (`specs/release-4.9.0/plan.md`); §2b ObjectScript line coverage is not run for 4.8.0 and
is queued to run in the background after the release.

§9: Tom authorized the chain on 2026-12-03 (once the pending fixes are merged and the Studio gates are green) and
confirmed on 2026-12-04 that it may run unattended. CHANGELOG dated 2026-12-05 (`cebdc3c6`); ci-parity passed on
`cebdc3c6`. GitHub CI (27 min) and Quickstart green on `cebdc3c6`; main fast-forwarded from `fd9a0bd4` to
`cebdc3c6`; tag `v4.8.0`; built at the tag (73 classes in the wheel), `twine check` passed; PyPI
(<https://pypi.org/project/iris-vector-graph/4.8.0/>); GitHub release with the CHANGELOG section, its two relative
links pointed at the files at the tag; clean venv (Python 3.13, `intersystems-irispython` 5.4.2) installs 4.8.0 and
imports with `-I -W error`.

### 4.7.2 — setup in a shared schema, erase reaches BM25, Bolt transactions, a ledger verify that reads by graph, a failed `kg_RRF_FUSE` leg raises (2026-11-29)

Patch release on branch `release-4.7.2`, 37 commits after 4.7.1's tag (`0c451a4d`), tagged at `dffe4fe7`; `origin/main`
(`6768c109`) is an ancestor, so main fast-forwards. Tom, 2026-11-29: "once ci is green let's do the rest". Scope: the
CHANGELOG section for v4.7.2 (setup, erasure, retrieval, ledger, Bolt, temporal edges, bulk writes, Cypher, test
infrastructure). Seven `.cls` files changed.

| Gate                                                      | Commit                                    | Result                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| --------------------------------------------------------- | ----------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Unit suite (Mac Studio)                                   | `16126671`                                | 25,151 passed, 0 failed; 10 errors, all `test_wheel_*`, because `uv` was not on the Studio shell's PATH                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Full E2E, `IVG_GATE=1` (Mac Studio, ivg-iris-enterprise)  | `62c52214`                                | 15,891 passed, 59 skipped (reviewed), 5 xfailed, 2 failed, 263 errors. The 2 failures were real and are fixed: `test_biomedical_demo::test_hybrid_search_rrf_fusion` (an empty query vector failed the vector leg; fixed in `16126671`) and `test_setup_logging_e2e::test_setup_logs_no_warning` (an optional index logged at WARNING; fixed in `811e5c8a`). 21 of the errors were two files outside the primary group (`62c52214`). The other 242 are files that need an environment this run did not set: `test_460_r314_call_yield_values_e2e` and `test_460_f84_failed_read_surfaces_e2e` (`IVG_R314_*` namespace), `test_embedded_wgproto_e2e` (`IVG_ENTERPRISE_CONTAINER`), `test_470_ppr_old_namespace_e2e` (`IVG_OLD_NAMESPACE`), `test_262_alt_schema_fhir` (`IVG470FHA`) |
| Targeted rerun after the fixes                            | `16126671`                                | 28 passed (the two fixed tests and the moved files)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| `scripts/ci-parity.sh`, TCK (3896 / 3896 on both drivers) | before `811e5c8a`, `62c52214`, `16126671` | passed; not rerun on the final tree (Tom: no)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| GitHub CI and Quickstart                                  | `dffe4fe7`                                | both green on the release commit. A first CI run on `001e4c82` failed `test_api_reference_fresh`: `docs/API_REFERENCE.md` is generated from docstrings and the hand edits made it stale; the text moved into the docstrings (`4ae1af77`)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `ruff check` on the files changed since 4.7.1             | `16126671`                                | 152 findings against 155 on the same files at 4.7.1; none in the 38 added files. The repo has 2,340 older findings and CI does not run ruff                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| Docs (§8b, §8c)                                           | `dffe4fe7`                                | markdownlint and prettier clean on the changed `.md` files, 0 broken relative links, doc consistency tests pass; a cold read by an agent given only the user docs found `kg_RRF_FUSE`, the upgrade path, the Bolt sample and `colliding_classes` undocumented, and the four were written (`18a16c47`, `001e4c82`). Bolt sample run against a live 4.7.2 server (`['kept']`)                                                                                                                                                                                                                                                                                                                                                                                                        |

Not run for 4.7.2: §2b ObjectScript line coverage, §3 Python coverage, §4 benchmarks, `tests/integration`. The 242
environment-dependent e2e errors were explained but those five files were not rerun to green on this tip. A cold read
by a person who did not write the change is not done.

Found and queued for 4.8.0: the ledger genesis does not see edges written by `BulkLoader.load_edges` (`%NOINDEX`), so an
untouched ledger reports `'diverges'` after a bulk load; `SET n += row.props` after `UNWIND`; reserved words as
property keys after a dot; a relationship variable carried through `WITH` after `CREATE`; `ORDER BY` on a map alias
in `WITH`.

§9: Tom: "once ci is green let's do the rest" (2026-11-29). CHANGELOG dated 2026-11-29 (`dffe4fe7`). GitHub CI and
Quickstart green on `dffe4fe7`; main fast-forwarded to `dffe4fe7`; tag `v4.7.2`; built at the tag (69 classes in the
wheel), `twine check` passed; PyPI (<https://pypi.org/project/iris-vector-graph/4.7.2/>); GitHub release with the
CHANGELOG section, its one relative link pointed at the file at the tag; clean venv (Python 3.13) installs 4.7.2 and
imports with `-I -W error`.

### 4.7.1 — hotfix: four findings of the 4.7.0 code review (2026-11-14)

Patch release on branch `release-4.7.1`, 6 commits after 4.7.0's tag (`fabf4fae`), from `81a02bd9`; `origin/main`
(`3eaa79cf`) is an ancestor, so main fast-forwards. Tom, 2026-11-14: "yes on 4.7.1". Scope is the four findings in
specs/release-4.7.1/plan.md, each test first on 4.7.0; the rest of the review goes to the 4.7.1 queue in
specs/release-4.7.0. No `.cls` changed.

- H1 (`057095a8`): a number `MERGE (n:M {v: 6})` with the string `'6'` stored answered no rows and wrote nothing; its
  existence check now compares by row 24's rule, as its binding join does. Live at 4.7.1: a new node, two `:M` in all.
- H2 (`76c548b2`): PPR with `return_top_k` above 1000 padded every node past the route's 1000-row cap with 0.0; a
  star of 2000 rows now gives the 1999 leaves their score, none at 0.0 (live). The clinical pipeline leaves out
  unreached nodes.
- H3 (`b77aba9c`): with the driver's autocommit off, each migration refused its own writes; `commit_step` now only
  commits, and the docs migration's public steps refuse a caller's transaction at entry
  (`test_471_migration_autocommit_off_e2e`, 8 / 8 in the full E2E).
- H4 (`de34371c`): the 4.7.0 CHANGELOG line on a SET of null now says computed nulls; a literal `SET n.p = null`
  leaves `p` in `keys(n)` (live), as KNOWN_ISSUES says.

| Gate                                                                                                 | Commit     | Result                                                                                                                                                                                                                                                                                                                                |
| ---------------------------------------------------------------------------------------------------- | ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `scripts/ci-parity.sh` (Mac Studio)                                                                  | `2e04388f` | exit 0; unit suite 24,598 passed, 0 failed on each of Python 3.12 with driver 5.4.0, 3.12 with 5.4.1 and 3.13 fresh; docs layers, inventory, driver matrix, wheel                                                                                                                                                                     |
| Full E2E, `IVG_GATE=1` (Mac Studio, ivg-iris-enterprise, driver 5.4.0, IVG470OLD rebuilt from 4.6.5) | `2e04388f` | 15,916 passed, 59 skipped (reviewed, tests/e2e/gate_skips.txt), 5 xfailed, 0 failed; 8 errors, both the environment: IVG470FHA had been dropped after 4.7.0 (rebuilt with CONTRIBUTING.md's recipe: `test_262_alt_schema_fhir` 6 / 6) and ivg-iris was stopped (`test_embedded_wgproto_e2e` 16 passed, 17 skipped, 0 errors on rerun) |
| TCK, enterprise 2026.3 and Community 2026.1, drivers 5.4.0 and 5.4.1                                 | `2e04388f` | 3896 / 3896 eligible on each of the four, 0 skipped by the harness. The first Community pair ran with ivg-iris stopped and reported 0 / 3896 with exit 0 (rerun after a connect check; `run_all.sh`'s exit status queued)                                                                                                             |
| Quickstart (`quickstart_e2e.py --isolated`)                                                          | `2e04388f` | 5 / 5, the upgrade stage from 4.7.0 on PyPI                                                                                                                                                                                                                                                                                           |

Not run for 4.7.1: `tests/integration`, speed and the walkthroughs (no `.cls` changed; the Python changes are the
MERGE existence check, the PPR route choice above 1000 rows, the pipeline's filter and the migrations' commit).

§9: Tom: "push it" (2026-11-14). CHANGELOG dated 2026-11-14 (`0c451a4d`). GitHub CI and Quickstart green on
`0c451a4d`; main fast-forwarded to `0c451a4d`; tag `v4.7.1`; built at the tag (69 classes in the wheel), `twine check`
passed; PyPI (<https://pypi.org/project/iris-vector-graph/4.7.1/>); GitHub release with the CHANGELOG section, its one
link (docs/KNOWN_ISSUES.md) pointed at the file at the tag; clean venv (Python 3.12) installs 4.7.1 and imports with
`-I -W error`.

### 4.7.0 — 29 of the 55 open defects closed: reported first, then silent wrong answers, regressions and loud errors (2026-11-12)

Minor release on branch `release-4.7.0`, 162 commits after 4.6.5 (`dd7528fa`); `origin/main` (`bc851871`) is an
ancestor, so main fast-forwards. Ranked list of the 55 defects open on 4.6.5 (Tom, 2026-11-10: reported, silent wrong,
regressions, loud); cut rows 1-29 and 33-35. Each fix is in the CHANGELOG with its upgrade note:
`initialize_schema()` once per namespace, outside a transaction; a namespace set up at another width needs
`rewidth=True`.

Opened against closed (CHANGELOG, "Opened against closed"; specs/release-4.7.0/tasks.md):

- Closed: 29 of 55 (rows 1-6, 8-22, 24-26, 28, 29, 33-35). Open from the cut: row 7 (waits on the reporter's rerun),
  rows 23 and 27 (typed storage and parallel relationships, 4.8.0, Tom 2026-11-11).
- Found during 4.7.0 and fixed: 39, also in earlier releases; the gate caught five faults in 4.7.0's own changes.
- Queued for 4.7.1: 23 defects and five documentation papercuts. The list froze on 2026-11-12 (Tom: "Freeze; to
  4.7.1"). The silent wrong answers among them, each in KNOWN_ISSUES with a workaround: `kg_RRF_FUSE` answers `[]`
  when an index search fails; a map's boolean in `CASE WHEN` reads false; a subscript of a collected boolean answers
  `1` / `0`; `RETURN r.p` past 64 bits answers an integer; `SET n.p = null` leaves `p` in `keys(n)`; a whole-number
  `SET` result reads back as an integer.

Walkthroughs (Sonnet, the round-10 rule sheet, on the wheel built at `b9d779bc`):

- Python developer: reported 0 blocker, 2 wrong, 3 papercut. W2 (`MERGE ... ON MATCH SET n.count = n.count + 1`
  failed, -23) is fixed (`7588e75e`, with the computed-value type fix it led to); W1 rejected (USER_GUIDE.md:176
  documents `YIELD node`'s columns); W5 rejected (parallel relationships, USER_GUIDE.md:470, 4.8.0); W3, W4 (no
  embedding or transaction example in README / QUICKSTART) on the 4.7.1 list.
- Expert, rounds a to c: round a 1 blocker, 2 papercut (ADMIN_GUIDE §1 creates a namespace only through
  `iris session`, which this host's endpoint protection kills; the upgrade note's from-versions; `reify_edge`'s
  TypeError), all on the 4.7.1 list; round b 0 / 0 / 0 (tasks 2, 4 and 5 partly done); round c 1 wrong, W10:
  API_REFERENCE said a refused write comes back in `IVGResult.error`, and it raises `GraphWriteError`, as the code
  intends; the docstring is fixed (`ebb3205f`).

| Gate                                                                                                                              | Commit     | Result                                                                                                                                                                                                                                                                              |
| --------------------------------------------------------------------------------------------------------------------------------- | ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `scripts/ci-parity.sh` (Mac Studio)                                                                                               | `724dbd0b` | exit 0; unit suite 24,564 passed, 0 failed on each of Python 3.12 with driver 5.4.0, 3.12 with 5.4.1 and 3.13 fresh; docs layers, inventory, driver matrix, wheel                                                                                                                   |
| Full E2E, `IVG_GATE=1` (Mac Studio, ivg-iris-enterprise, driver 5.4.0)                                                            | `724dbd0b` | 15,871 passed, 60 skipped (reviewed, tests/e2e/gate_skips.txt), 5 xfailed; 2 failed, `test_470_ppr_old_namespace_e2e`: its last test upgrades the old namespace, so a second run finds it new. 4 / 4 on IVG470OLD rebuilt from 4.6.5. FHA 6 / 6, the reader gate 10 / 10            |
| `tests/integration` (Mac Studio)                                                                                                  | `724dbd0b` | the driver crashed (SIGSEGV in `iris/dbapi` `close()`, a fixture's teardown in `test_nodepk_constraints.py`) after 156 files with no failure; that file 3 / 3 alone; the 63 files from it on: 1,189 passed, 76 skipped, 0 failed                                                    |
| TCK, enterprise 2026.3 and Community 2026.1, drivers 5.4.0 and 5.4.1                                                              | `724dbd0b` | 3896 / 3896 eligible on each of the four, 0 skipped by the harness                                                                                                                                                                                                                  |
| Quickstart (`quickstart_e2e.py --isolated`, Community pinned to 8 cores)                                                          | `724dbd0b` | 5 / 5                                                                                                                                                                                                                                                                               |
| Arno reader gate (`--check`)                                                                                                      | `4e441022` | ok, 1 proof; `test_236_reader_gate.py` 10 / 10 again in the full E2E at `724dbd0b`                                                                                                                                                                                                  |
| Speed, paired and interleaved with 4.6.5 (4.4.1 for the load) after `TUNE TABLE`, cache off (laptop, Enterprise key, load 6 to 9) | `b9d779bc` | load best 5.78 s (4.6.5 5.86 s, 4.4.1 6.32 s); `create_node`, `CREATE`, `MATCH ... SET`, PageRank within 4%; `MERGE ... SET` -48%; `UNWIND CREATE` -62%; `ivg.ppr` 15x per call, explained: row 9's answer holds the zero-score nodes up to its 1,000 cap (IRIS returning the rows) |
| Speed, Cypher writes again after the MERGE SET fix (laptop)                                                                       | `724dbd0b` | `MERGE ... SET` 1.21 s against 4.6.5's 2.57 s; `CREATE` 0.61 / 0.63 s; `MATCH ... SET` +6% on the minimum and +10% on the median over 7 rounds (+2% in the first run), the same SQL as at `b9d779bc`: row 35's typed write (`Prop_Set`)                                             |

Not run at `724dbd0b`: the speed of load, ppr and PageRank (the commits after `b9d779bc` change only the Cypher
translator's MERGE SET and a docstring), and the walkthroughs (wheel at `b9d779bc`). Docs since then: `3653ce88`,
KNOWN_ISSUES entries for `kg_RRF_FUSE` and `RETURN r.p`, and the final count.

§9: Tom: "push it" (2026-11-12). CHANGELOG dated 2026-11-12 (`fabf4fae`). GitHub CI and Quickstart green on `fabf4fae`; main fast-forwarded to `fabf4fae`; tag `v4.7.0`; built at the tag (69 classes in the wheel, the new one `Graph.KG.PropWrite`), `twine check` passed; PyPI (<https://pypi.org/project/iris-vector-graph/4.7.0/>); GitHub release with the CHANGELOG section; clean venv (Python 3.12) installs 4.7.0 and imports with `-I -W error`. On 2026-11-13 (Tom: "we should have good release notes links from the release page") the two relative links in the v4.7.0 notes, and 16 in v4.6.4, v4.6.3, v4.6.0, v3.2.0, v3.1.0 and v2.4.8, were pointed at the file at each release's tag; every target and anchor exists there, and §9's command now writes them that way.

### 4.6.5 — the round 8 to 10 walkthrough fixes: Cypher write literals, procedure arguments, the HTTP API's lock (2026-11-09)

Patch release from the round 8 walkthroughs of the 4.6.4 wheel and the rounds after. Branch `release-4.6.5` from main
`933f7b4a`. Four groups, each in the CHANGELOG:

- Cypher writes: a `$param` in a list or map literal is stored as its value (it raised `KeyError` or `TypeError`);
  `0.0 / 0.0` and `1.0 / 0.0` store NaN and infinity, as SET does; a failing value names its cause.
- Procedures: the options-map procedures take only what their method takes (`ivg.closeness({formula: 'classic'})`
  answered harmonic scores); the procedures read by position refuse a map (`CALL ivg.ppr(['a'], {alpha: 0.5})`
  answered alpha 0.85's scores, and `ivg.shortestPath.weighted` without from and to answered no rows and no error).
- Errors: a write on a namespace older than 4.6.4 raises `IVGSchemaError`; a refused write's message carries only its
  own failure.
- The HTTP API: every `cypher_api` endpoint takes the engine lock (only the Cypher ones did; the driver's
  `threadsafety` is 1). Reported from a 4.2.2 deployment on IRIS 2026.3.0AI.154 (147 of 250 queries empty under a
  `/health` probe every 0.2 s); two threads on one 4.6.5 engine did not reproduce it on AI.113 with drivers 5.4.0 and
  5.4.1.

Walkthroughs (Sonnet, each on a wheel built from a `git archive` of the commit):

- Round 9 (`e8e16f4a`): Python 0 blocker, 2 wrong, 3 papercut; expert 1 blocker, 1 wrong, 5 papercut. On review one
  finding held: `ivg.ppr`'s messages named `seed_ids` and `max_iter`, which led to the options-map fix above. The rest
  quoted docs that say otherwise (KNOWN_ISSUES:383 on NaN, USER_GUIDE:776 on `gds.*` and ORDER BY, ADMIN_GUIDE:869 on
  `status()`), or asserted columns (`Sub`, `Pred`) that do not exist; the missing column list became an ADMIN_GUIDE
  passage.
- Round 10 (`d29ec2be`), with a rule sheet (quote file:line, paste output, every task): Python 0 / 0 / 0, every task
  done; expert 1 blocker, which was IRIS administration (`Config.Namespaces.Create()` through the Native API); ADMIN_GUIDE
  §1 now shows the `%SYS` lines (`686c3a47`), checked on ivg-iris-enterprise.
- Round 10b (`38cc273b`), the expert's unfinished tasks: 0 blocker, 0 wrong, 1 papercut (the docs do not say how to
  build a pre-4.6.4 namespace; `test_465_write_schema_error_e2e` covers that case).

| Gate                                                                   | Commit     | Result                                                                                                                                                                                                                                        |
| ---------------------------------------------------------------------- | ---------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Unit suite (laptop)                                                    | `2f654e02` | 23,704 passed, 0 failed                                                                                                                                                                                                                       |
| Full E2E, two shards and driver 5.4.1 (dpgenai1)                       | `c2f2f191` | 3,927 + 11,135 + 191 passed; 1 failed, the demo browser's fraud card on `net::ERR_NETWORK_CHANGED` (the host's network), 11 / 11 on a rerun of the file; 2 errors, `test_embedded_wgproto_e2e` TestEmbeddedCommunityIRIS needs `ivg-gate-com` |
| Affected E2E: 44 files (laptop, ivg-iris-enterprise, driver 5.4.0)     | `2f654e02` | 8,347 passed, 0 failed: every file calling a procedure read by position or the HTTP API; with the other three 4.6.5 E2E files, 106 passed                                                                                                     |
| R314 CALL-yield E2E (laptop, a width-8 namespace)                      | `2f654e02` | 211 passed, 0 failed (the gate kit's own setup, which the affected run lacks)                                                                                                                                                                 |
| TCK, enterprise 2026.3, drivers 5.4.0 and 5.4.1 (dpgenai1)             | `c2f2f191` | 3895 / 3896 each; only Temporal2 [6], environment-dependent. The commits after it change `CALL ivg.*` arguments and `cypher_api`; no TCK scenario calls an `ivg.*` or `gds.*` procedure                                                       |
| `scripts/ci-parity.sh` (dpgenai1)                                      | `2f654e02` | exit 0 (the commits after it, `4fa524d6`, change only the CHANGELOG and a test docstring)                                                                                                                                                     |
| Speed: Cypher writes, 300 each, 3 interleaved rounds, medians (laptop) | 4.6.5      | 4.6.4 / 4.6.5: `CREATE` 0.75 s / 0.67 s; `MERGE … SET` 1.13 s / 1.23 s (4.6.5's range 1.05 to 1.25); `CREATE` of a list literal 0.60 s / 0.61 s; `MATCH … SET` 0.96 s / 0.97 s. After `TUNE TABLE` on 2,000 seeded nodes                      |

Not run: the Community TCK, and the full E2E after `c2f2f191` (the code after it is the procedure-argument checks and
`cypher_api`'s lock, whose callers the affected rows run). A first speed run read 4.6.5's `MERGE` as 40 times slower:
the same SQL, in a namespace whose statistics IRIS had gathered with the tables nearly empty; after `TUNE TABLE` the
statement took 5 ms.

Found during 4.6.5 and listed for 4.7.0: `ivg.ppr` and `ppr()` take any `alpha` and `maxIter` (2.0 and -1 run);
`scripts/dev/make_scratch_namespace.py --drop` leaves an empty database directory; a variable-length
`RETURN DISTINCT b.id AS dst` reported empty on 4.2.2 against a 305-edge node did not reproduce on a small graph on
4.6.5 (the reporter reruns it on 4.6.5); the 4.6.4 list above.

§9: Tom: "Push and publish" (2026-11-09). GitHub CI and Quickstart green on `dd7528fa`; main fast-forwarded to `dd7528fa`; tag `v4.6.5`; built at the tag (68 classes in the wheel), `twine check` passed; PyPI (<https://pypi.org/project/iris-vector-graph/4.6.5/>); GitHub release with the CHANGELOG section; clean venv (Python 3.12) installs 4.6.5 and imports with `-I -W error`.

### 4.6.4 — Python-API numbers keep their type; IVG writes stay inside the caller's transaction (2026-11-09)

Patch release (Tom 2026-11-08: "Ship 4.6.3, then 4.6.4", for the two python-devx defects). Branch `release-4.6.4` from
main `b4d9f446`. Two items: the Python writers (`create_node`, `store_node`, both `bulk_create_nodes` paths,
`reify_edge`, `import_graph_ndjson`, both `load_networkx`, `BulkLoader.load_nodes`, `IRISGraphStore.write_nodes`) bind
a number as a Cypher write does, so it reads back as a number, with NaN and the infinities kept as their text; and every
IVG write runs as a nested level of its own (`Graph.KG.Txn`, `Txn_Begin` / `Txn_End` / `Txn_Undo`), so it never
commits or rolls back a transaction its caller opened (autocommit off counts as one).

The first full gate (`b5b6dabf`) failed six E2E tests, fixed in `3b98cdf0` and `34b5bf31`:

- `test_460_r310` and `test_460_r307` (`any_beside`, two routes): a real regression. Stored as `$DOUBLE`s, an
  API-written NaN or infinity failed every read of a list holding it (SQLCODE -400 `Parsing error`, IRIS's JSON has
  no NaN), which 4.6.3's text did not. The API stores them as text again (`'nan'`, `'inf'`, `'-inf'`); CHANGELOG,
  KNOWN_ISSUES and the oracle spec say so.
- `test_411` (asserted every bulk-written value is text) and `test_460_r235` (the procedure table lacked the three
  `Txn_*` procedures): the tests asserted 4.6.3.
- `test_460_r202` (no WARNING from betweenness at R): test isolation. `test_460_r192` leaves its named graph, and with
  a named graph holding edges betweenness skips its ObjectScript tier by design and logs nothing; the two files had
  not shared a shard before. `reading_role460.seed` erases every graph; ADMIN_GUIDE §3 names the case.

| Gate                                                       | Commit     | Result                                                                                                                                                                  |
| ---------------------------------------------------------- | ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Unit suite (laptop)                                        | `34b5bf31` | 23,487 passed, 0 failed                                                                                                                                                 |
| Full E2E, two shards and driver 5.4.1 (dpgenai1)           | `b5b6dabf` | 3,448 + 11,481 + 191 passed; 6 failed (above, fixed); 2 errors, `test_embedded_wgproto_e2e` TestEmbeddedCommunityIRIS needs `ivg-gate-com`, which an e2e-only run lacks |
| Affected E2E: 30 files, one shard (dpgenai1, driver 5.4.0) | `34b5bf31` | 706 passed, 0 failed: the six, every 4.6.4 E2E file, every `reading_role460.seed` user, and the primary-namespace files, `test_460_r192` before `test_460_r202`         |
| Typed-read E2E, 7 files (dpgenai1, driver 5.4.1)           | `34b5bf31` | 301 passed, 0 failed                                                                                                                                                    |
| TCK, enterprise 2026.3, drivers 5.4.0 and 5.4.1 (dpgenai1) | `b5b6dabf` | 3895 / 3896 each; only Temporal2 [6], environment-dependent. The fixes after it change no Cypher write or read                                                          |
| `scripts/ci-parity.sh` (dpgenai1)                          | `34b5bf31` | exit 0 (also on `b5b6dabf`)                                                                                                                                             |
| Speed (laptop, before/after, in the CHANGELOG)             | 4.6.4      | `bulk_create_nodes` 2,000 nodes 0.262 s / 0.265 s; mixed types 0.393 s / 0.418 s; 2,000 `create_node` 1.70 s / 1.86 s                                                   |

Not run: the Community TCK and the walkthroughs (reader-facing changes are the CHANGELOG, KNOWN_ISSUES, the upgrade notes and passages of USER_GUIDE, ADMIN_GUIDE, API_REFERENCE, DATA_FORMATS and iris-sql-quirks, whose code blocks ci-parity's docs run executes), the full E2E on `34b5bf31` (the files after
`b5b6dabf` are tests, docs and `prop_value`'s non-finite branch, whose readers the rows above cover).

Found during 4.6.4 and listed for 4.7.0: `bulk_create_nodes`'s batch path adds `"id"` to the caller's own properties
dict (4.6.3 too); `bulk_load_session`, `embed_nodes` and setup still commit the caller's work; the ledger cannot join a
caller's transaction; the 4.6.3 list above.

§9: Tom: "Push and publish" (2026-11-09). GitHub CI and Quickstart green on `5489424e`; main fast-forwarded to `5489424e`; tag `v4.6.4`; built at the tag (68 classes in the wheel), `twine check` passed; PyPI (<https://pypi.org/project/iris-vector-graph/4.6.4/>); GitHub release with the CHANGELOG section; clean venv (Python 3.12) installs 4.6.4 and imports with `-I -W error`.

### 4.6.3 — wrong answers and silent failures from the deferred list (2026-11-08)

Patch release (Tom 2026-11-08: "yes to all" for the deferred list; the lead's cutoff, wrong answers and silent failures
only, the rest to 4.7.0). Branch `release-4.6.3` from main `1b48c8cc`; product code final at `407777a8`, then the
version (`4f8c4e09`) and this record. Twelve items: the Cypher fixes (an `UNWIND` of a known list keeps `''`, `$l1 + $l2`
concatenates, duration fields read directly, a temporal list element at a literal position compares as its value),
algorithm fixes (weighted path costs are floats, `kg_EdgeEmbeddings` registry rows say `edge`, ids with `"` or `\`
escaped in five classes' JSON), writes and errors (an edge write whose `^KG` part fails raises and writes no row; a
privilege refusal logs at WARNING; `kg_PAGERANK` and `delete_node` raise IVG's errors; the sample API's `/health`
checks the database), and `remove_legacy_objects` keeping a same-named function whose body IVG never shipped (with the
python-devx docs note on 4.5.x overwriting `SQLUser` functions). Two items were already fixed in 4.6.0 (tests added);
personalized PageRank's missing zero-score nodes stays as documented in USER_GUIDE. Tom: "Push and publish 4.6.3" (2026-11-08).

| Gate                                                                   | Commit     | Result                                                                                                                                                                                                                                                                  |
| ---------------------------------------------------------------------- | ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Unit suite (laptop)                                                    | `407777a8` | 23,519 passed, 0 failed                                                                                                                                                                                                                                                 |
| 4.6.3 E2E files and every legacy-objects E2E file (laptop, enterprise) | `407777a8` | 145 passed, 0 failed (16 files)                                                                                                                                                                                                                                         |
| Full E2E, two shards and driver 5.4.1 (dpgenai1)                       | `10efb3cb` | 3,782 + 11,041 + 191 passed, 0 failed; 2 errors, `test_embedded_wgproto_e2e` TestEmbeddedCommunityIRIS needs `ivg-gate-com`, which an e2e-only run does not start. `10efb3cb` is `407777a8` without item 12 (`remove_legacy_objects`), whose files are in the row above |
| TCK, enterprise 2026.3, drivers 5.4.0 and 5.4.1 (dpgenai1)             | `407777a8` | 3895 / 3896 each; only Temporal2 [6], environment-dependent                                                                                                                                                                                                             |
| `scripts/ci-parity.sh` (dpgenai1)                                      | `407777a8` | exit 0 on the second run. The first failed one document in the docs run (`DATA_FORMATS.md` block 12: `create_edge` SQLCODE -400); it did not recur there, nor in three full 16-document runs on a fresh laptop namespace (two drivers, ci-parity's venv recipe)         |
| Speed (laptop, before/after)                                           | `407777a8` | `bulk_ingest_edges` 2,000 new: 0.32 s / 0.35 s; 2,000 repeated: 0.13 s / 0.16 s                                                                                                                                                                                         |

Not run: the Community TCK and the walkthroughs (no reader-facing change beyond the CHANGELOG, KNOWN_ISSUES and three
doc passages), the spec 262 speed gate (no change to the timed paths beyond the edge writers measured above).

Found during 4.6.3 and listed for 4.6.4 or 4.7.0: Python-API numbers stored as text and writes committing the caller's
transaction (4.6.4, branch `release-4.6.4`); `create_edge` answering True without `^KG` when the adjacency writer lock
is not granted; the driver's `executemany` skipping a refused row; `RETURN exists(n.id)` beside other columns (SQLCODE
-12); `VecIndex` cosine `score` is cos − 1; `properties(n)` reading the string `'30'` as 30; `SET n.p = toInteger(n.p)`
(SQLCODE -23); DETACH DELETE leaving an `rdf_reifications` row; the 36 `collect()`ed temporal cases.

§9: GitHub CI and Quickstart green on `cecc3778`; main fast-forwarded to `cecc3778`; tag `v4.6.3`; built at the tag, `twine check` passed; PyPI (<https://pypi.org/project/iris-vector-graph/4.6.3/>); GitHub release with the CHANGELOG section; clean venv (Python 3.12) installs 4.6.3 and imports with `-I -W error`.

### 4.6.2 — shortestPath walks the graph it reads (2026-11-08)

Hotfix (Tom: "yes a", "Push and publish 4.6.2"), found by both round 6 walkthroughs on the published 4.6.1. Commit
`0a89301f` (ShortestPathJson/ShortestLength take the graph; an all-graphs read answers each graph's own path; the store
gets `graph` as a keyword for a named graph) and `9e98f169` (the r306 oracle's shortestPath reads the default graph).

| Gate                                                          | Commit     | Result                                                                                                 |
| ------------------------------------------------------------- | ---------- | ------------------------------------------------------------------------------------------------------ |
| New E2E (default and SQL routes)                              | `0a89301f` | red on 4.6.1 (6 cases), 8/8 passed                                                                     |
| shortestPath E2E files (laptop enterprise 2026.3, `IVG460SZ`) | `9e98f169` | 7,821 passed; the 2 r306 failures were the test's default-graph reference, fixed in `9e98f169` (96/96) |
| Unit suite (laptop)                                           | `0a89301f` | 23,389 passed, 0 failed                                                                                |
| TCK, enterprise 2026.3, drivers 5.4.0 and 5.4.1 (dpgenai1)    | `0a89301f` | 3895 / 3896 each; only Temporal2 [6], environment-dependent                                            |
| Walkthroughs, round 7, on the 4.6.2 wheel (both)              | `0a89301f` | expert 0 blocker / 0 wrong / 0 papercut; python 0 / 0 / 0                                              |
| GitHub CI (unit 3.11/3.12/3.13, wheel, quickstart)            | `9e98f169` | green                                                                                                  |
| `twine check`, clean venv install from PyPI                   | `v4.6.2`   | passed; installs 4.6.2                                                                                 |

After publishing, a lean gate on dpgenai1 (`run_all.sh`, stages e2e, tckcom and ci, two E2E shards; Tom: "Run them
lean on dpgenai1"):

| Gate                                           | Commit     | Result                                                                                                                                                                                                                                                                                                                                                        |
| ---------------------------------------------- | ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Full E2E, shard 1 (heavy files)                | `9e98f169` | 3,723 passed, 0 failed                                                                                                                                                                                                                                                                                                                                        |
| Full E2E, shard 2 (237 files)                  | `9e98f169` | 11,000 passed, 0 failed. Rerun alone after the first run's shard 2 never started (the gate kit's Arno install raced shard 1's). 2 errors: `test_embedded_wgproto_e2e` TestEmbeddedCommunityIRIS needs `ivg-gate-com`, which an e2e-only run does not start; not run, code 4.6.2 did not change                                                                |
| E2E on driver 5.4.1 (driver matrix list)       | `9e98f169` | 191 passed, 0 failed                                                                                                                                                                                                                                                                                                                                          |
| TCK, Community 2026.1, drivers 5.4.0 and 5.4.1 | `9e98f169` | 3895 / 3896 each; only Temporal2 [6], environment-dependent                                                                                                                                                                                                                                                                                                   |
| `scripts/ci-parity.sh`                         | `9e98f169` | unit 23,295 passed on 3.12/5.4.0 and 3.13; docs, doc run (16/16), inventory (21), both drivers, wheel passed. 3.12/5.4.1: 1 failed, the bare `pytest` collection: `api.main` failed its import against a namespace recording another IVG Schema. Fixed in `1b48c8cc` (`api/` is not in the wheel); that test and the new one pass in the same venv (5 passed) |

4.6.1's dpgenai1 gate on `07262499` did not complete: the lead deleted that run's trees while freeing disk.

§9: main fast-forwarded to `9e98f169`, tag `v4.6.2`, PyPI, GitHub release, clean install.

### 4.6.1 — an all-graphs shortestPath answers its path once (2026-11-08)

Hotfix (Tom: "4.6.1 hotfix now", "Push and publish 4.6.1"). Found by the round 5c expert walkthrough on the published
4.6.0. Branch `release-4.6.1` from `5ee2859d`; commit `e30c1a45` (fix, E2E test red on 4.6.0, CHANGELOG, version).

| Gate                                                                      | Commit     | Result                                  |
| ------------------------------------------------------------------------- | ---------- | --------------------------------------- |
| New E2E (default and SQL routes)                                          | `e30c1a45` | red on 4.6.0 (`[[2], [2]]`), 4/4 passed |
| shortestPath E2E files (19, laptop enterprise 2026.3, scratch `IVG460SZ`) | `e30c1a45` | 7,815 passed, 0 failed                  |
| Unit suite (laptop)                                                       | `e30c1a45` | 23,387 passed, 0 failed                 |
| GitHub CI (unit 3.11/3.12/3.13, wheel, quickstart)                        | `e30c1a45` | green                                   |
| `twine check`, clean venv install from PyPI                               | `v4.6.1`   | passed; installs 4.6.1                  |

Not run: the TCK and the full E2E (dpgenai1 unreachable over the VPN); the change only stops the all-graphs route
from splitting a shortest path per graph. 4.6.0's last gate on `5ee2859d` (dpgenai1, unit + r308 differential and
R319 on both drivers) passed: unit 23,383, e2e 145 + 140, e2e-541 285, 0 failed.

§9: main fast-forwarded to `e30c1a45`, tag `v4.6.1`, PyPI, GitHub release, clean install.

### 4.6.0 — one IVG Schema per namespace, the read_only and Cypher-literal security fixes, typed results (2026-11-07)

Minor release with approved breaking changes (CHANGELOG "Changed (breaking)", docs/migration/v4.6.0.md). Branch
`release-4.6.0`, created from `262-ivg-owned-sql-schema` at `25ad7281`; product code final at `05226175` (R319's schema lookup, after `1ee67c4b`; later commits
change only docs, `specs/` and this checklist). Spec 262 (68 tasks) and the release plan's workstreams A-F land there. Tom:
"push it" (2026-11-07).

Tom's decisions that shape the gates (specs/release-4.6.0/plan.md, "Decisions"):

- Scope cut (2026-11-06, late): after the four branches in flight, a finding went into 4.6.0 only if it was security,
  data loss or a wrong answer in a basic query; else KNOWN_ISSUES with a workaround and the 4.6.1 list.
- Result lists and maps are Python values (2026-11-06, evening), a breaking change with its migration.
- Speed gate allowed paths, each failing past twice its cost: `collect_node_property` (+50%, R262), `pagerank`
  (R225/R306), `pagerank_cached` (+1.3 ms, R313) and `node_write_bulk` (+61%, R089's stored `id` property; R318 to
  4.6.1) (2026-11-06/07).
- The Cypher-literal SQL injection (4.0.0-4.5.1) is disclosed with 4.6.0: GHSA draft and opsreview heads-up for Tom to
  send at publish.
- The walkthrough gate closes with a targeted round 5 on the final wheel (2026-11-07).

Gates on dpgenai1 (x86, IRIS 2026.3.0AI build 113U and Community 2026.1, sharded `run_all.sh`, gate mode) unless noted:

| Gate                                                                                               | Commit                             | Result                                                                                                                                                                                                                                                                                                                                                                                                 |
| -------------------------------------------------------------------------------------------------- | ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Unit suite (frozen tree)                                                                           | `1ee67c4b`                         | 23,380 passed, 362 skipped, 0 failed                                                                                                                                                                                                                                                                                                                                                                   |
| Full E2E, both passes (shared namespaces and the `IVG460*` scratch files)                          | `833ba938` + `b3755618`            | no product failure. Every red result: gate setup (Bolt client, R314 and FHIR scratch namespaces; fixed in the gate kit, those files then pass), 3 tests that pass alone (4.6.1 list), a stale eigenvector test (fixed `3c1a85c7`), the r308 zero-hop row (fixed R319)                                                                                                                                  |
| Targeted E2E after R319 and fixes84 (var-length, shortestPath, GraphQL, Bolt, Neo4j HTTP, r308)    | `79468621`, `1ee67c4b`, `05226175` | 5.4.0: 9,150 + 124 + 979 + 16 passed; 5.4.1: 828 passed. The red: R319 failing -30 in a non-`Graph_KG` schema (fixed `05226175`: r319 3/3 both drivers, `test_262_alt_schema_paths` 31/31; f84, r311, both r314 files 558/558 on each driver), and the 5.4.1 r308 differential's dropped connections while a second run shared its container (gate fault; the differential passed on 5.4.0 after R319) |
| r308 cross-type family, all 1,542 cases x 2 graph modes                                            | `1ee67c4b`                         | 4 shards x 35 passed, 3,084 cases, 0 disagreements                                                                                                                                                                                                                                                                                                                                                     |
| `scripts/ci-parity.sh` (3.12 x both drivers, 3.13, docs, doc-run, inventory, driver matrix, wheel) | `833ba938`                         | exit 0                                                                                                                                                                                                                                                                                                                                                                                                 |
| `scripts/quickstart_e2e.py --isolated` (Community 2026.1, the built wheel)                         | `1ee67c4b`                         | readme, quickstart, examples, setup-iris, upgrade (4.5.1 from PyPI to the wheel): 5 / 5                                                                                                                                                                                                                                                                                                                |
| Reader gate (x86 Arno build)                                                                       | `833ba938`                         | `--check` exit 0, `test_236_reader_gate` 10 passed                                                                                                                                                                                                                                                                                                                                                     |
| TCK, enterprise 2026.3, drivers 5.4.0 and 5.4.1                                                    | `833ba938`, `79468621`             | 3895 / 3896 each; the one failure is Temporal2 [6], environment-dependent (the OS tz build), listed in tests/tck/environment_dependent.txt                                                                                                                                                                                                                                                             |
| TCK, Community 2026.1, drivers 5.4.0 and 5.4.1                                                     | `833ba938`                         | 3895 / 3896 each, the same scenario                                                                                                                                                                                                                                                                                                                                                                    |
| Spec 262 speed gate (`schema_gate.py --runs 7`, AWS m6id.4xlarge, against `a42db224`)              | `833ba938`                         | PASS. one_hop -29/-18%, var_length -30/-34%, pagerank -70%, every other path within 5% (node_write_row by its rerun: -0.1/+2.6%); allowed: node_write_bulk +60.5/+59.9%, collect_node_property +49.1/+47.4%, pagerank_cached +28.7/+24.9%                                                                                                                                                              |
| Inventory test (installed, T061)                                                                   | `833ba938`                         | 21 passed (in ci-parity)                                                                                                                                                                                                                                                                                                                                                                               |
| Doc tests, layer 1 (every block runs, shown answers checked; fresh `IVG460DC1`)                    | `1ee67c4b`                         | 16 / 16 documents, no skips                                                                                                                                                                                                                                                                                                                                                                            |
| Doc tests, layer 2 (links, names, ports, commands agree with the code)                             | `1ee67c4b`                         | in the unit run above (tests/docs/test_docs_consistent.py)                                                                                                                                                                                                                                                                                                                                             |
| HLA KG E2E (private data; laptop, enterprise 2026.3 ARM)                                           | `833ba938`                         | 34 / 34, with IVG's DeprecationWarning as an error                                                                                                                                                                                                                                                                                                                                                     |
| Walkthroughs                                                                                       | `b5cf1ac4`, `1ee67c4b`             | round 4: expert 0 blocker / 0 wrong / 8 papercut; python 0 / 2 (fixed after it: R317, fixes81) / 9. Round 5 (targeted, final wheel; Tom): python 0 / 0 / 3; expert 0 / 1 / 3, the wrong a KNOWN_ISSUES check written as `status()["schema"]`, fixed in `a5e973ce` with its three papercuts                                                                                                             |
| `markdownlint-cli2` and `prettier --check`, changed `.md`                                          | `1ee67c4b`                         | 0 errors                                                                                                                                                                                                                                                                                                                                                                                               |

Found and fixed during the final gates: R317 (`size()` of a string built with `+`), R319 (an all-graphs variable-length
match from 0 hops answered a null row per other graph), fixes84 (GraphQL and Bolt answered a failed read as no rows).
Deferred to 4.6.1 with KNOWN_ISSUES entries where a user can hit them: the translator's one `rdf_props` join per
property use (slow prepare; workaround: bind in a `WITH`), duration field reads, a date read by position from a list,
`ivg.vector.search` YIELD node on the handler route, R318, the papercuts both walkthroughs listed.

Not run: line coverage and the coverage gate (as at 4.5.1).

§9 (Tom: "push it", "Publish it", 2026-11-07): CI on `c487738d` green (unit 3.11/3.12/3.13 after adding `uv` to the
dev extra, which `test_wheel_contents` builds with; wheel; quickstart); main fast-forwarded to `c487738d`; tag `v4.6.0`;
built at the tag, `twine check` passed; uploaded to PyPI; GitHub release v4.6.0 with both artifacts; a clean venv
installs 4.6.0 from PyPI. Final unit run on `a5e973ce` (dpgenai1): 23,383 passed, 0 failed.

### 4.5.1 — a window read survives a string attribute out of numeric range (2026-11-01)

Patch release: one ObjectScript defect (`Graph.KG.TemporalWindow.Row`, present since 4.3.0, reported by opsreview); no
Python change. Branch `fix/temporalwindow-maxnumber`, cut from `0db37ac2` (main at 4.5.0's publish record): the fix
`de334565`, the version and CHANGELOG date `f5770ea3`, this sign-off on top. Tom: "yes ship it".

| Gate                                   | Result                                                                                                                                                                                                                                              |
| -------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| New test                               | `test_a_string_attribute_out_of_numeric_range_comes_back_as_written`: red on 4.5.0's class (`TemporalWindowError ... <THROW>`), green on the fix; covers `iter_edges_in_window`, `get_latest_edges` and `TemporalWindow.Open` as opsreview calls it |
| Unit, enterprise container             | `f5770ea3`: 14,505 passed, 33 skipped, 0 failed (IVGFIX)                                                                                                                                                                                            |
| E2E, enterprise container, full        | `f5770ea3`: 2,495 passed, 108 skipped, 1 xfailed, 0 failed (IVGFIX)                                                                                                                                                                                 |
| `scripts/ci-parity.sh`                 | pass on `f5770ea3`: 14,165 passed on both venvs (3.12 and 3.13); wheel installed and imported (55 `Graph.KG` classes)                                                                                                                               |
| `scripts/quickstart_e2e.py --isolated` | readme, quickstart, examples, setup-iris, upgrade (from PyPI 4.5.0 to the 4.5.1 wheel): all pass at `f5770ea3`                                                                                                                                      |
| ObjectScript compile                   | all 68 classes compile (`tcp-deploy` into IVGFIX, IVGSEC, USER)                                                                                                                                                                                     |
| Cost                                   | 16,994-row window read with four attributes a row: 56.2 ms before, 56.6 ms after (fastest of 5); within noise                                                                                                                                       |
| openCypher TCK                         | not re-run: no Cypher, planner or executor change since 4.5.0 (3896 / 3896 there)                                                                                                                                                                   |

A first unit run also took in `tests/integration`, which is not a release gate (4.5.0 did not run it): the process died
of a segfault in the driver's `close()` during `test_nodepk_constraints`' fixture teardown, after 6 errors in
`test_nodepk_advanced_benchmarks` whose cause the crash kept from printing. Neither touches the changed class; not
investigated here. Not run, as at 4.5.0: line coverage, the coverage gate, the Q1–Q6 suite, the Arno reader gate (no
Arno-facing change).

§9 (2026-11-01, on Tom's "yes ship it"): CI and Quickstart green on `release-4.5.1` and, after main fast-forwarded to
`f60b20c2`, on main; annotated tag `v4.5.1` on `f60b20c2` pushed. Wheel and sdist built from a clean worktree at the tag,
`twine check` (7.0.0) PASSED for both, the wheel's `TemporalWindow.cls` carries the fix; uploaded to PyPI (wheel 1.1 MB,
sdist 33.6 MB; 68 classes). GitHub release `v4.5.1` created; its first notes ran on into the 4.5.0 section, because the
4.5.1 CHANGELOG edit had dropped the `### v4.5.0` heading. The release notes were replaced with the 4.5.1 section alone,
and the heading is restored on main. The tagged CHANGELOG (and the sdist's copy) still lacks it; PyPI's page is the
README and is unaffected. `pip install iris-vector-graph==4.5.1` in a clean Python 3.12 venv (one retry while PyPI's index
caught up) imports with `-I -W error`; the installed `TemporalWindow.cls` has the fix.

### 4.5.0 — temporal-only predicates, bare-node retirement, `^NKG` rewritten in place, writes that raise (2026-10-31)

Minor release; CHANGELOG v4.5.0. Built on `integration/4.5.0`, cut from `a07ee8ab` (main at 4.4.2), by merging
`fix/temporal-bare-nodes` and `feat/temporal-structural-optout` (`e5bc172f`), then fast-forwarding to
`fix/nkg-live-rewrite` (`cb7bf742`), `fix/create-edge-raises` (`e52cacba`) and `fix/set-edge-weight-txn` (`a2183876`).
Tom held the release for the `^NKG` live-reader fix (2026-10-31). The code under test is `a2183876`; later commits are
the reader-gate proof and `install-arno` script (`9d7b368c`), the version and CHANGELOG (`4f245f3b`), and documentation
(`105d6e4c`, `38a0fa07`); ci-parity and the README stage were re-run on `38a0fa07`.

| Gate                                   | Result                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| -------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Unit, enterprise container             | `a2183876`: 14,505 passed, 33 skipped, 0 failed (IVGFIX). The first run at `e5bc172f` had 7 failures, all stale test doubles (the store protocol's `erase_bare_nodes`, `purge_raw_before`'s new argument, the backfill fake's registry call), fixed in `774ab206`                                                                                                                                                                                                                                                                 |
| E2E, enterprise container, full        | `a2183876`: 2,494 passed, 108 skipped, 1 xfailed, 0 failed (IVGFIX). The first run at `774ab206` stopped on 60 timeouts: the container had frozen (Write Daemon, 29 hours up); `docker restart`, then 2,461 passed                                                                                                                                                                                                                                                                                                                |
| openCypher TCK                         | 3896 / 3896 at `a2183876` (and at `774ab206`, `cb7bf742`, `e52cacba`), native, default mode, from a `git archive` extract with the classes redeployed to TCKB to TCKE                                                                                                                                                                                                                                                                                                                                                             |
| `scripts/ci-parity.sh`                 | pass on `38a0fa07`: 14,165 passed on both venvs (3.12 and 3.13); wheel installed and imported (55 `Graph.KG` classes). The run before `38a0fa07` failed one test: `test_readme_line_count` (403 lines against 400), fixed by folding a note into one paragraph                                                                                                                                                                                                                                                                    |
| `scripts/quickstart_e2e.py --isolated` | readme, quickstart, examples, setup-iris, upgrade (from PyPI 4.4.2 to the 4.5.0 wheel): all pass at `4f245f3b`; the readme stage re-run after each README edit (`105d6e4c`, `38a0fa07`): pass                                                                                                                                                                                                                                                                                                                                     |
| Arno reader gate                       | against `arno-callout 1.2.0+776741783c40` (arm64, sha256 `2eaf7a0f…857e`): `--write-proof` then `--check` ok, 0 proven (as on 1.1.0); `tests/e2e/test_236_reader_gate.py` 10 passed; the 28 E2E files that touch Arno 267 passed. A first run was invalid: `install-arno` from a worktree did not replace the file the container mounts, so 1.1.0 was tested under 1.2.0's sha256; the proof was restored, the mounted file replaced, the container restarted and the gate re-run. `install-arno` now writes the mount source too |
| New tests                              | temporal bare nodes (27 E2E, red 19 failed / 2 passed first), temporal-only predicates (38: 12 architecture, 26 E2E; red 33 failed / 2 passed first), `^NKG` rewrite (23 E2E with the D-NKG-EQUIV oracle, architecture pins; red 8 / 6 failed first; 0 bad reads during a rebuild where 1.9M edges gave about 35%), `create_edge` and siblings (11 unit, 8 E2E; red first), `set_edge_weight` (4 unit, 2 E2E; red first)                                                                                                          |
| §8b / §8c documentation                | CHANGELOG one v4.5.0 section with a summary for callers; a cold read by a review agent found 6 must-fix items (a wrong parameter name, `GraphWriteError` and `store_node` documented only in the CHANGELOG, two ADRs still "unreleased", two speed figures without their conditions, a stale Rust claim, accelerator claims against the gate's result), all fixed in `105d6e4c` and `38a0fa07`                                                                                                                                    |
| ObjectScript compile                   | all classes compile (`tcp-deploy` into IVGFIX, IVGSWAP, IVGSWAPB, TCKB to TCKE; 94 `Graph.KG.*` compiled per namespace)                                                                                                                                                                                                                                                                                                                                                                                                           |
| Lint                                   | `ruff check .`: not re-counted; none gating                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |

Not run, as at 4.4.x: line coverage, the coverage gate, the Q1–Q6 suite. Known and documented, not fixed here: with an
Arno library configured, an `^NKG` rebuild keeps removed nodes' dictionary entries until a library declares
`"nkg_dict_gaps": 1` (arno-callout 1.2.1, in review); the temporal mirror paths can record a temporal edge without its
`rdf_edges` row (4.6.0); per-id `^NKG` removal on erase (4.6.0, after arno 1.2.1). Scratch namespaces IVGSWAP and
IVGSWAPB remain on `ivg-iris-enterprise`.

§9 (2026-10-31, on Tom's "publish 4.5.0"): annotated tag `v4.5.0` on `601a543a` (main's tip, after CI and Quickstart were
green on `release-4.5.0` and on main) pushed. Wheel and sdist built from a clean worktree at the tag; twine 6.2.0 cannot
read Metadata-Version 2.5, so `twine check` ran with twine 7.0.0 and PASSED for both; uploaded to PyPI (wheel 1.1 MB,
sdist 33.6 MB; 68 classes). GitHub release `v4.5.0` created with the CHANGELOG v4.5.0 section. The recipe's `awk` range
ran past v4.5.0 into the 4.4.x sections (only some sections end in `---`); the notes were cut at the next `### v`
heading, and the recipe now does that. `pip install iris-vector-graph==4.5.0` in a clean Python 3.12 venv imports with
`-I -W error`; the installed package exports `GraphWriteError` (an `IVGError` and a `RuntimeError`), has `store_node`, and
carries `TemporalPolicy.cls`.

### 4.4.2 — `USE GRAPH` isolation, erase and `^NKG`, parser and index fixes (2026-10-25)

Patch release; CHANGELOG v4.4.2. Branch `release-4.4.2`, cut from `fb940fd7` (main at 4.4.1); main fast-forwards to it. The
fixes were written by parallel agents on separate branches and merged by hand on `integration/4.4.2`; the code under test is
`0d58115c`, and the sign-off commit on top changes only this file.

| Gate                                   | Result                                                                                                                                                                                                                                                                                                                                                             |
| -------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| openCypher TCK                         | 3896 / 3896 at `4c4a11da`, native, default mode (parser, translator and Eraser all changed). Later commits: a docs-only change, then `0d58115c`, a change to `rebuild_indexes` in `schema.py` only                                                                                                                                                                 |
| `scripts/ci-parity.sh`                 | pass on `0d58115c`: 14,112 passed on both venvs (3.12 and 3.13); wheel installed and imported                                                                                                                                                                                                                                                                      |
| Unit, enterprise container             | `0d58115c`: 14,452 passed, 0 failed (IVGFIX). The run at `4c4a11da` had 3 failures in `TestRebuildIndexes`: the new `val_key` column check could raise where `rebuild_indexes` never did; fixed in `0d58115c` with two tests                                                                                                                                       |
| `scripts/quickstart_e2e.py --isolated` | readme, quickstart, examples, setup-iris, upgrade (from PyPI 4.4.1): all pass, wheel built from the clean tree at `0d58115c`                                                                                                                                                                                                                                       |
| E2E, enterprise container, full        | IVGFIX: 2,407 passed, 1 failed; USER: 2,414 passed, 1 failed. Both failures pass alone on a quiet host: `test_230_ifind_helper_repair_e2e` (7 / 7; it reproduces an IRIS compiler quirk and did not fail in earlier runs) and `test_bulk_ingest_throughput_10k` (9,086 e/s against a 10,000 floor while the host was loaded; passes in USER and IVGFIX when quiet) |
| ObjectScript compile                   | all 67 classes compile (`tcp-deploy` into 10 namespaces)                                                                                                                                                                                                                                                                                                           |
| New tests                              | `test_use_graph_scope_shapes_e2e` (19 shapes x native / SQL / shadow, two graphs), `test_use_graph_scope_every_alias` (53 shapes, 217 cases), `test_parser_union_terminates` (41, under a memory and time watchdog), `test_erase_nkg_kept_e2e`, `test_erase_graph_nkg_e2e`, `test_props_value_key*`, `TestRebuildIndexes` additions                                |
| §8b / §8c documentation                | CHANGELOG written as one v4.4.2 section; KNOWN_ISSUES entries rewritten as fixed; README, ADMIN_GUIDE, BENCHMARKS state IRIS 2025.1+; ALT_VS_BASELINE regenerated; TCK.md recipe corrected for the relative features link                                                                                                                                          |
| Lint                                   | `ruff check .`: not re-counted; none gating                                                                                                                                                                                                                                                                                                                        |

Caveat on the E2E runs: during the USER run a teammate agent edited uncommitted files in this checkout (its L2 work for 4.5.0). The
only Python file it touched was `engine.py`, by a comment; the classes in the test namespaces had been deployed from the clean
tree beforehand, and `integration-442` was restored to clean (HEAD `0d58115c`) before the quickstart built the wheel.

Not run, as at 4.4.0: the Arno reader gate, line coverage, the coverage gate, the Q1-Q6 suite. The `USE GRAPH` gap this release closes is
a tenant-isolation defect present in every earlier release; opsreview (which reads each Tenant with `USE GRAPH`) is told after
publication.

§9 (2026-10-25, on Tom's "publish 4.4.2"): annotated tag `v4.4.2` on `06249cc7` (main's tip, after CI and Quickstart were green on
`release-4.4.2` and on main) pushed. Wheel and sdist built from a clean worktree at the tag, `twine check` PASSED for both,
uploaded to PyPI (wheel 1.1 MB, sdist 33.5 MB; 67 classes). GitHub release `v4.4.2` created with the CHANGELOG v4.4.2 section.
`pip install iris-vector-graph==4.4.2` in a clean Python 3.12 venv (after PyPI's index caught up, one retry) imports with `-W error`;
the installed package carries the translator, parser and Eraser changes.

### 4.4.1 — Arno library calls keep the caller's namespace (2026-10-25)

Patch release: one ObjectScript defect (`Graph.KG.ArnoAccel`, `Graph.KG.NKGAccelTraversal`) and a relative TCK
features symlink; no Python change. Branch `release-4.4.1`, cut from `fix/arno-namespace-restore` (`abfbd48f`, on main
after CI); main fast-forwards to it.

| Gate                                   | Result                                                                                                                                                                                                                       |
| -------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| CI on `fix/arno-namespace-restore`     | CI and Quickstart green on `abfbd48f`                                                                                                                                                                                        |
| E2E, enterprise container, full        | at `abfbd48f`: IVGFIX 2,211 passed and USER 2,218 passed, no failures or errors (before the fix, IVGFIX: 2,030 passed, 148 failed, 28 errors; the same ids failed at v4.3.0). `test_derived_oracle_property`'s xfail removed |
| Unit, enterprise container             | 14,170 passed, 0 failed (IVGFIX)                                                                                                                                                                                             |
| `scripts/ci-parity.sh`                 | pass on `c0148339` (13,830 passed on both venvs; wheel installed and imported)                                                                                                                                               |
| `scripts/quickstart_e2e.py --isolated` | readme, quickstart, examples, setup-iris, upgrade (from PyPI 4.4.0): all pass                                                                                                                                                |
| ObjectScript compile                   | all 67 classes compile (`tcp-deploy` into IVGFIX, USER, IVGPAROS)                                                                                                                                                            |
| Source archive                         | `git archive` of the release extracts with Python's tarfile `data` filter; behave finds the 381 `clauses/match` scenarios through the relative link                                                                          |
| openCypher TCK                         | not re-run: no Cypher, planner or executor change since 4.4.0 (3896 / 3896 there)                                                                                                                                            |

Not run, as at 4.4.0: the Arno reader gate, line coverage, the coverage gate, the Q1–Q6 suite.

§9 (2026-10-25, on Tom's "4.4.1 patch release"): annotated tag `v4.4.1` on `43dc2a14` pushed, after CI and Quickstart
were green on `release-4.4.1` and on main. Wheel and sdist built from a clean worktree at the tag, `twine check`
PASSED for both, uploaded to PyPI (wheel 1.1 MB, sdist 33.5 MB; 67 classes). GitHub release `v4.4.1` created with the
CHANGELOG v4.4.1 section. `pip install iris-vector-graph==4.4.1` in a clean Python 3.12 venv imports with `-W error`,
and its `ArnoAccel.cls` carries the fix.

### 4.4.0 — compiled native plans, and the correctness fixes found since 4.3.0 (2026-10-24)

Minor release: spec 257 and the fixes in CHANGELOG v4.4.0. Branch `release-4.4.0`, cut from
`257-compiled-native-plans` at `4b4eaa08` (main); main fast-forwards to it.

| Gate                                     | Result                                                                                                                                                                                                                                                                                                                                                |
| ---------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `scripts/ci-parity.sh`                   | pass on `0e69c125` (13,822 passed on both venvs; the wheel carries all 67 classes, `Gen` and `SortKey` included; its "54" counts `Graph/KG/*.cls` only), and again on the final commit                                                                                                                                                                |
| `scripts/quickstart_e2e.py --isolated`   | readme, quickstart, examples, setup-iris, upgrade (from PyPI 4.3.0): all pass                                                                                                                                                                                                                                                                         |
| openCypher TCK                           | 3896 / 3896 at `0e69c125`, native, default mode `job`; 3896 / 3896 again with `^IVG.CypherGen("mode") = "sync"`. Only 5 shapes compiled in that run: most TCK reads are shapes the planner leaves to SQL. The compiled walk is held to the interpreter by `test_257_compiled_plans_e2e` (150 cases)                                                   |
| ObjectScript compile                     | all 67 classes compile (`tcp-deploy` into TCKB-E, IVGFIX, IVGPAROS, IVGTEST)                                                                                                                                                                                                                                                                          |
| Unit, enterprise container               | 14,165 passed, 0 failed (IVGTEST), before the last two code commits; the files those commits touch re-run after them (below)                                                                                                                                                                                                                          |
| Unit + integration, enterprise container | 17,102 passed (`4b4eaa08`); the remaining failures are the `.orb.local` Arno fallback (32) and 8 that fail identically at `f06b5b0f`, before the release's commits                                                                                                                                                                                    |
| E2E, enterprise container                | 2,030 passed. 135 failures and the same ids fail identically at v4.3.0 (its Python and its classes deployed): reachable only because `IVG_ARNO_PORT=31972` lets the Arno fixtures connect this time (KNOWN_ISSUES, task left open). The 26 degree-cache errors pass with `IVG_NAMESPACE=IVGPAROS` (26 / 26)                                           |
| The release's own tests, after the fixes | 281 passed in IVGFIX with nothing else on the container: compiled plans, approx_count_distinct, WITH-stage scope, multigraph identity, duplicate edges, the SQL table bridge, ledger verify, `test_query_deep`                                                                                                                                        |
| §8b / §8c documentation                  | a cold review (22 findings) applied in `5d1e4768`. It found two code bugs, fixed test-first in `a01739f5`: `approx_count_distinct` without `AS` returned BFS rows, and a role that may not write `^IVG.CypherCompiled` lost the native path. New: ADMIN_GUIDE on run-time classes, ADR-0014, CONTEXT terms; the speed-ups now cite their result files |
| Lint                                     | `ruff check .`: 2237 findings, known (2,249 at 4.3.0); none gating                                                                                                                                                                                                                                                                                    |

Not run: the Arno reader gate (the container does not load the library), the ObjectScript line-coverage gate, the
coverage gate, the Q1–Q6 benchmark suite. Performance is measured instead by the SNB comparison after spec 257: SF1
on AWS median IVG/Neo4j 0.76 and IVG/Memgraph 0.54; SF10 on AWS IVG/Neo4j 0.90 (`REPORT_TEMPLATE.md`). The read-only
fallback is tested with a hook standing in for `<PROTECT>`, not with a real read-only role.

§9 (2026-10-25, on Tom's "publish"): annotated tag `v4.4.0` on `bbbac631` pushed, after CI and Quickstart were green
on `release-4.4.0` and on main. Wheel and sdist built from a clean worktree at the tag, `twine check` PASSED for both,
uploaded to PyPI (wheel 1.1 MB, sdist 33.6 MB; 67 classes packaged, `Gen` and `SortKey` included). GitHub release
`v4.4.0` created with the CHANGELOG v4.4.0 section. `pip install iris-vector-graph==4.4.0` in a clean Python 3.12 venv
imports with `-W error`.

### 4.3.0 — native Cypher, the adjacency functional index, opsreview's temporal and ledger specs (2026-10-22)

Minor release: specs 252 to 256 and the alt-parity performance work (CHANGELOG v4.3.0). Branch `release-4.3.0`,
cut from `alt-parity`; main fast-forwards to it. Gates (core scope, chosen for this release):

| Gate                                                           | Result                                                                                                                                                                                                                                                                      |
| -------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| CI on `release-4.3.0` (3.11, 3.12, 3.13, wheel) and Quickstart | green on `61f14ea8`, after one red run (a shallow-clone baseline lookup, a README test; fixed in `a5cf94bf`)                                                                                                                                                                |
| `scripts/ci-parity.sh`                                         | pass, 13,764 passed on both venvs; wheel carries 54 `Graph.KG` classes                                                                                                                                                                                                      |
| `scripts/quickstart_e2e.py --isolated`                         | readme, quickstart, examples, setup-iris, upgrade (from PyPI 4.2.x): all pass; readme re-run after the README edits                                                                                                                                                         |
| Unit, enterprise container                                     | 14,100 passed; `test_sql_table_bridge` x3 fail, pre-existing (KNOWN_ISSUES)                                                                                                                                                                                                 |
| Integration, enterprise container                              | 2,938 passed in the full run. Its 131 errors were connections lost while ci-parity and the quickstart container ran beside it: each failing file re-run alone passes (214 passed), apart from three tests held to behaviour 4.3.0 changes on purpose, updated in `61f14ea8` |
| E2E, enterprise container                                      | 2,002 passed. The 26 degree-cache errors need their scratch namespace: 26 passed with `IVG_NAMESPACE=IVGPAROS`                                                                                                                                                              |
| openCypher TCK                                                 | 3896 / 3896, native by default, at `f7a8c581` (no executor change since)                                                                                                                                                                                                    |
| ObjectScript compile                                           | all 65 classes compile (`tcp-deploy`)                                                                                                                                                                                                                                       |
| §8b / §8c documentation                                        | new APIs documented; a cold read and a changelog and staleness audit applied (`e2956cce`, `16dbf760`): 17 missing CHANGELOG entries, 36 doc fixes, KNOWN_ISSUES current                                                                                                     |
| Lint                                                           | `ruff check .` 2,249 findings, known (2,166 at 4.2.4); none gating                                                                                                                                                                                                          |

Not run: the Arno reader gate (this container does not load the library; `.orb.local` DNS was down, so the Arno
fixtures fall back to a port that is not IRIS), the ObjectScript line-coverage gate, the coverage gate, the Q1–Q6
benchmark suite. Performance is measured instead by the SNB comparison: SF10 on AWS, median IVG/Neo4j 1.13 and
IVG/Memgraph 0.73 over 39 queries at `338e6d5c` (`docs/performance/alt-bench/REPORT_TEMPLATE.md`). Left open: the
README badge says IRIS 2024.1+ and ADMIN_GUIDE says 2025.1 minimum; which is right is untested.

§9 (2026-10-23, on Tom's "publish"): annotated tag `v4.3.0` on `b80df559` pushed. Wheel and sdist built from a clean
worktree at the tag, `twine check` PASSED for both, uploaded to PyPI (wheel 1.1 MB, sdist 33.6 MB; 65 classes
packaged). GitHub release `v4.3.0` created with the CHANGELOG v4.3.0 section. `pip install iris-vector-graph==4.3.0`
in a clean Python 3.12 venv imports with `-W error`.

### 4.2.3 — a failed statement is an error; upgrade progress and resume (2026-10-11)

Patch release for Mindwalk's 4.2.2 findings: `/api/cypher` no longer answers OK with no rows for a failed
statement, a statement with no placeholders is sent with no parameter list, `upgrade_to_4_0_0` logs its
progress, and an edge-vector step left at the wrong width is rebuilt on resume. Gates: ci-parity pass
(12166 passed); CI and Quickstart green on `release-4.2.3`; migration unit tests 1134 passed. The live-container
unit run was unstable under machine load (11 setup errors on one run, more on another; the affected tests pass
alone), so it is not claimed. Not re-run: the full integration suite, coverage gates, benchmarks.

### 4.2.2 — a fast 4.0.0 upgrade, embedded-mode fixes (2026-10-11)

Patch release. The 3.2.0 to 4.0.0 upgrade was quadratic (a `DELETE ... NOT IN (subquery)` in the rekey) and
per-row; Mindwalk's 82 minute dry run and 9 hour apply are now 29 s and about 32 minutes on their copy of live
data (205,905 node vectors, 447,634 docs, 299,234 edge vectors). It also fixes the wgproto worker segfault
(4.2.1's `%` to `_` mapping) and, with it, `delete_node` returning False and Arno detection being off inside
IRIS. Gates: unit 12490 passed; real-irispython e2e 11 passed; migration live set 94 passed; ci-parity pass;
CI and Quickstart green on `d79bcae1`; Mindwalk ran the production-size upgrade and the worker tools on that
head. Not re-run for this patch: the full integration suite, the coverage gates and the benchmarks.

### 4.2.1 — embedded-mode fixes (2026-10-10)

Patch release for five defects Mindwalk found in 4.2.0 inside IRIS (irispython): the packaged-class
deploy, `%` method names, empty registry widths and recall, no-row UPDATE/DELETE, and the Native calls
migrations use. Gates: unit 12475 passed; 358 embedded-related integration/e2e passed;
`tests/e2e/test_embedded_irispython_e2e.py` 10 passed (fails on the 4.2.0 tag); ci-parity pass; CI and
Quickstart green on `release-4.2.1`. Not re-run for this patch: the full integration suite, the
coverage gates and the benchmarks (see 4.2.0).

### 4.2.0 — BM25 cutoff and schema 2, Arno callout adoption, ObjectScript coverage gate (2026-10-10)

Measured on branch `236-arno-callout-adoption` against `ivg-iris-enterprise` (port 31972). CI green
on `72faea11`; merged to `main` (`ef56705d`), tag `v4.2.0`, PyPI and GitHub release published 2026-10-10;
a clean 3.12 venv install from PyPI reports `4.2.0`.

Found during the gate run:

- `Graph.KG.FHIRGraph.SplitKeep` failed with `<SUBSCRIPT>` on a value the canonical split skips (fixed).
- `tests/unit/test_235_docs.py` forbade a `v4.2.0` changelog heading (updated).
- `tests/benchmarks/bench_utils.py` did not decode `SORTED:` replies, so the Arno rows timed a parse
  error (fixed).

| Gate                     | Status    | Notes                                                                                            |
| ------------------------ | --------- | ------------------------------------------------------------------------------------------------ |
| Branch and history       | pass      | Up to date with `main`; no WIP, fixup or attribution lines                                       |
| Unit tests               | pass      | 12454 passed / 0 failed / 15 skipped (explicit env and benchmark skips only)                     |
| Integration + E2E        | pass      | 3804 passed first run; 7 failed, 147 errors under load 140+; 26 files rerun, all pass            |
| ci-parity                | pass      | 12122 passed / 0 failed, wheel carries 48 `Graph.KG` classes                                     |
| Arno reader gate         | pass      | `--check` ok (0 proven); `test_236_reader_gate.py` 10 passed                                     |
| Quickstart harness       | pass      | `--isolated` 5/5                                                                                 |
| ObjectScript line cover  | deviation | 93.8% adjusted (floor 91%): last full run plus a measured delta; clean rerun stopped as too slow |
| Python coverage >= 89%   | not run   | Not re-measured this release; last measured 90% at 4.1.1                                         |
| No benchmark regressions | known     | OS path flat or faster; Arno path not faster on this build, unattributed (KNOWN_ISSUES)          |
| Lint clean               | known     | `ruff check .` 2166 on main; none added in touched files except F811 fixture redefinition        |
| Known issues logged      | pass      | KNOWN_ISSUES: Arno BFS speedup not met                                                           |
| Version bump             | pass      | `pyproject.toml` at `4.2.0`; CHANGELOG `### v4.2.0 (2026-10-10)`                                 |
| Documentation parity     | partial   | `max_df_fraction` and `bm25_upgrade` in USER_GUIDE; no new demo                                  |
| PyPI + GitHub release    | pass      | Published on Tom's "publish it"                                                                  |

### 4.1.1 — DEBT 10 fixes, Arno callout workarounds (2026-09-30)

The five 4.1.0 bugs in DEBT entry 10 and the test gaps behind them, the FHIR Rebuild
cost on deleted history, and workarounds for four Arno callout defects. Measured on
`4.1.1-debt10-fixes` against `ivg-iris-enterprise` (port 31972), before
the release commit.

Found and fixed during the gate run:

- Arno readers: the Rust `kg_*_global` readers for PageRank, PPR, WCC, CDLP and
  subgraph gave wrong answers; `ArnoAccel` now answers from ObjectScript.
- Arno betweenness: the Rust version is undirected and cached by
  `^NKG("$meta","version")`, which `Kill ^NKG` reset to 1, so the cache served a
  stale graph. `GraphIndex.DropNKG` keeps the version rising (snapshot restore
  too), and global betweenness is ObjectScript Brandes.
- Arno BFS: `BFSJson` passed the whole adjacency as one `$ZF` argument. 600 nodes
  raised `<OUT OF $ZF HEAP SPACE>`, 1,000 `<MAX $ZF STRING>`, and the error turned
  Arno off through the store probe. It now falls back to `BFSFastJsonSorted`.
  `tests/unit/test_411_bfs_zf_limit.py`, `tests/e2e/test_411_bfs_zf_limit_e2e.py`
  2 passed.
- Test pollution: tests that killed `^NKG` reset its version and left `^NKG` state
  for the next BFS or betweenness test. They call `DropNKG` now (a unit guard fails
  on any `.kill("^NKG")` under `tests/`), the BFS and karate fixtures `EraseAll`
  before and after, and `iris_master_cleanup` erases after each test as well as
  before.
- `test_235_indexed_token_params` found no Observations: the FHIR session fixture
  resets IVGFHIR, so the test relied on data another run left. It loads the
  genomics fixture for its module now; 5 passed.

| Gate                     | Status | Notes                                                                                                                                                    |
| ------------------------ | ------ | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Branch and history       | pass   | Committed on `4.1.1-debt10-fixes` (`04bf1c6`); merged into `main` with `--no-ff` (`0fdfae0`)                                                             |
| Unit tests               | pass   | 12199 passed / 0 failed / 15 skipped                                                                                                                     |
| Integration tests        | pass   | 2592 passed / 4 failed / 23 skipped / 1 xpassed. The 4 were `test_235_indexed_token_params` (above); rerun after the fix with 235 compartment: 11 passed |
| Story E2Es               | pass   | 1167 passed / 0 failed / 101 skipped (skips not classified this run). FHIR 231-235 and the 411 E2Es green                                                |
| Coverage >= 89%          | pass   | 90% (30216 statements, 3149 missed); `--fail-under=89` exit 0                                                                                            |
| ci-parity                | pass   | 3.12 and 3.13 each 11867 passed; wheel carries 47 `Graph.KG` classes                                                                                     |
| Quickstart harness       | pass   | `--isolated` 5/5, upgrade 4.1.0 → 4.1.1, against the 4.1.1 wheel                                                                                         |
| No benchmark regressions | waived | Same waiver as 4.0.0: `bench_utils.py` writes `SQLUser.*`                                                                                                |
| Lint clean               | known  | `ruff check .` = 2166 findings, fewer than 4.1.0 (2188)                                                                                                  |
| ObjectScript compiles    | 56/56  | `tcp-deploy` deployed and compiled 56 classes, 0 errors                                                                                                  |
| Known issues logged      | pass   | KNOWN_ISSUES: gate-run failures and their causes; Arno callout defects, with khop, random_walk, neighbor_agg and BetweennessNeighborhood unverified      |
| Version bump             | pass   | `pyproject.toml` at `4.1.1`; CHANGELOG `### v4.1.1 (2026-09-30)`; wheel rebuilt                                                                          |
| Documentation parity     | pass   | `docs/FHIR_GRAPH.md` § Sync, `docs/releases/v4.1.1.md` drafted                                                                                           |
| PyPI + GitHub release    | pass   | Run on Tom's "push it and publish it"; see below                                                                                                         |

The unit and integration coverage runs used `-p no:warnings`; the unit suite with
warnings on is the ci-parity run.

§9: `main` pushed (`a8e735f..9142335`), the `4.1.1-debt10-fixes` branch and annotated tag `v4.1.1` pushed. Wheel and sdist rebuilt from `9142335` into a fresh directory, `twine check` PASSED for both, uploaded to PyPI (sdist 33 MB). GitHub release `v4.1.1` created from `docs/releases/v4.1.1.md`, preamble stripped and relative links rewritten to `blob/v4.1.1`; no assets.

Verified after publishing: PyPI JSON reports `latest: 4.1.1` with both filenames. A clean 3.12 venv install from PyPI reports `4.1.1` from `importlib.metadata` and `__version__`, carries 47 `Graph.KG` classes, and imports `_engine.class_deploy`. `gh release view` reports `isDraft: false`, `isPrerelease: false`.

Date: **2026-09-30** Release: **4.1.1 published**

### 4.1.0 — FHIR repository as a graph, TCK strict/typed (2026-09-28)

Specs 231-235 (FHIR graph, canonical links, genomics, lazy `fhir_*` tables,
interpretation contract) plus the openCypher TCK strict/typed result already on
`main`. Measured on `235-fhir-graph-interpretation` against `ivg-iris-enterprise`
(port 31972). Nothing is committed, tagged or published: `pyproject.toml` is still
`4.0.0`.

Found and fixed during the gate run, before release: a Cypher node `DELETE` with no
`USE GRAPH` deleted by `node_id` alone, so it also removed labels and properties of
graphs its `MATCH` never bound (edges and vectors are protected by the
`(graph_id, node_id)` foreign keys). The capture now carries `graph_id` and each
statement runs once per captured graph. Separately, under `USE GRAPH` the
"node still has relationships" check was unscoped, so another graph's edges on the
same ID refused the delete. Tests: `tests/unit/test_delete_graph_pairs.py` 15
passed, `tests/e2e/test_delete_graph_scope_e2e.py` 4 passed; the E2E fails with the
graph token ignored (negative control).

| Gate                     | Status | Notes                                                                                                                                                                                                                                                                                                                                             |
| ------------------------ | ------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Branch and history       | pass   | Committed on `235-fhir-graph-interpretation` (`4f07c60`); merged into `main` with `--no-ff` (`a429f4a`), after 233 (`2d92da2`)                                                                                                                                                                                                                    |
| Unit tests               | pass   | Clean rerun: 12064 passed / 0 failed / 0 errors / 16 skipped. Two `test_vector_unit` threshold tests asserted the inlined literal; they now assert a bound `WHERE` term. The four `main` failures are fixed (234 `EdgeScan` pins repinned to `18feb40`, structural guard, v9a delete via `WITH`). The EPIPE errors were an idle drop, fixed below |
| Integration tests        | pass   | Clean rerun with `IVG_SECONDARY_NAMESPACE=IVGSEC`: 2583 passed / 0 failed / 0 errors / 23 skipped / 1 xpassed (was 64 skipped). Skip classification below                                                                                                                                                                                         |
| Integration (known)      | pass   | All fixed: `test_cypher_advanced` ×4 (fixture `execute_cypher` now delegates to `IRISGraphStore.execute_transaction`); `snapshot_inventory` (three `fhir_*` tables added to the snapshot plan); `<LIST ERROR>` in `bulk_loader_endpoints` / `nodepk_migration` (`utils.execute_decoded`, below)                                                   |
| Story E2Es               | pass   | Spec 235 E2E files green on 31972; 231/232/233 FHIR E2Es unchanged                                                                                                                                                                                                                                                                                |
| Demo E2Es                | pass   | Browser (Playwright, all three demos) 11/11; biomedical 11/11; demo units + E2E 39/39                                                                                                                                                                                                                                                             |
| Coverage >= 89%          | pass   | 90% (29916 statements, 3134 missed); `--fail-under=89` exit 0. Translator 85%, down from 92% in the 00:46 run; cause not found (temporal tests add no lines the full run misses)                                                                                                                                                                  |
| No benchmark regressions | waived | Same waiver as 4.0.0: `bench_utils.py` writes `SQLUser.*`                                                                                                                                                                                                                                                                                         |
| Lint clean               | known  | `ruff check .` = 2188 findings, fewer than `main` (2202); new files clean                                                                                                                                                                                                                                                                         |
| ObjectScript compiles    | 56/56  | `tcp-deploy` deployed and compiled 56 classes, 0 errors                                                                                                                                                                                                                                                                                           |
| Known issues logged      | pass   | KNOWN_ISSUES records the graph-less `DELETE` reach (by design, same as `delete_node`) and both fixes                                                                                                                                                                                                                                              |
| Version bump             | pass   | `pyproject.toml` at `4.1.0`; CHANGELOG `### v4.1.0 (2026-09-28)`                                                                                                                                                                                                                                                                                  |
| Documentation parity     | pass   | `docs/FHIR_GRAPH.md` user guide, README FHIR section, demo docs, `docs/releases/v4.1.0.md` drafted                                                                                                                                                                                                                                                |
| PyPI + GitHub release    | pass   | Run on Tom's "commit and merge to main; version bump, publish!"; see below                                                                                                                                                                                                                                                                        |

Integration skips, 64 → 23. The 41 that now run were hiding bugs or stale tests:

- Hidden bugs, fixed: `vector_search` / `edge_vector_search` `score_threshold` was a
  `HAVING` after `ORDER BY` (-25); it is a bound `WHERE` term now.
  `list_active_queries` and `/admin/queries` returned `[]` always (a
  `GetISCProduct()==4` guard, and `%SYS.ProcessQuery` has no `ClientName`/`Command`).
  Biomedical `createProtein` dropped its embedding.
- Stale tests, fixed: the advanced NodePK benchmarks (community-license skip on the
  enterprise container, `e.id` matched the RowID, FLOAT vectors -259, duplicate random
  edges -119); the embedding FK test (`<LIST ERROR>`, now `utils.execute_decoded`);
  `test_vector_paths` threshold tests asserted the old -25 and its fixture declared
  `emb` at 384, re-declaring the shared table every test (now the session width).
- Missing environment, provided: scratch namespaces `IVGTEST` (maps to `USER`'s
  database), `IVGREKEY` and `IVGSEC` (own databases; `IVGSEC` has `Graph.KG`
  deployed). The FR-048 ledger test now purges `IVGSEC`'s ledger before and after, so
  it passes on rerun.

The 23 left are by design or environment: Arno `wcc`/`cdlp` not in this build (2);
`sentence-transformers` absent path (1); embedded-Python only inside `irispython` (1);
`graph_id` already `NOT NULL`, so the second spelling cannot exist (3);
`rdf_props.s` FK removed for RDF 1.2 quoted triples (2); orphans cannot exist under
the FKs, and unqualified-name migration cases (3); Docker-network timing (2);
`RUN_PRODUCTION_SCALE` (4); the SQL PageRank benchmark is a test-local temp-table
algorithm, not IVG code (3); `Graph_KG` cannot be dropped in a shared namespace (2).
`test_233_arno_cache_stamp` skips when `PPRJson` falls back to `RunJson`, so the
count is 23 or 24 depending on Arno state.

`test_227_fresh_vs_migrated` fix (test-only). Since spec 234, `ensure_indexes` also
appends `rdf_edges.ekey`, so the fixture's 3.2.0 rebuild no longer produced a 3.2.0
table and setup failed. A setup error skips the teardown, which left `USER` half-3.2.0
for every later test. The rebuild now skips the unique-key half, the fixture restores
a fresh install when setup fails, and the migrated side runs the documented
4.0.0→4.1.0 `initialize_schema()` step before it is compared.
`test_227_fresh_vs_migrated` 25 passed, `test_227_migration` 13 passed.

Shared-connection fixes (test harness and write path):

- EPIPE: a host connection to `ivg-iris-enterprise` that has run a query dies after
  300–420 s idle (alive at 300 s, dead at 420 s, on both `:1972` and `:31972`).
  `arno_iris_connection` sat idle about 6 minutes between `test_bfs_arno` and
  `test_rrf_fuse_e2e`. `SessionHeartbeat` in `tests/conftest.py` sends `SELECT 1`
  between tests on session connections idle for 120 s or more.
  `tests/unit/test_session_heartbeat.py` 9 passed. Repro: `test_bfs_arno`, a 420 s
  sleep, then `test_rrf_fuse_e2e` fails; with the heartbeat, 23 passed.
- `<LIST ERROR> ... IRISList`: after another connection runs `%BuildIndices`, a
  `-119`/`-121` on a statement text the connection already used comes back as a list
  format error. `utils.execute_decoded` reruns under a fresh trailing comment to get
  the real SQLCODE; `BulkLoader` per-row fallback and `migrate_to_nodepk` use it.
  `tests/integration/test_list_error_decode_live.py` reproduces it live.

Coverage detail — no public-API module under 80%: `engine.py` 92, `_engine/query.py`
90, `cypher/translator.py` 85, `_engine/nodes_edges.py` 95, `sdk.py` 95,
`cypher_api.py` 97, `_engine/vector.py` 97, `_engine/embeddings.py` 94,
`_engine/schema.py` 89, `_engine/fhir_graph.py` 99. Under 80%: `api_auth.py` 70% and
`text_search.py` 79%, both unchanged, and `migrations/upgrade.py` 40%, the same
measurement gap as 4.0.0. With `test_230_migration.py` appended it is 84%.

Version bumped; §9 ran on Tom's "commit and merge to main; version bump, publish!".

§9: `235-fhir-graph-interpretation` merged into `main` with `--no-ff` (`a429f4a`), release
commit `477f9c3`, `main` pushed (`ec3a00d..477f9c3`, which also carries the unpushed 233
merge `2d92da2`), annotated tag `v4.1.0` pushed, and the 235 branch pushed. Both artifacts
passed `twine check` and were uploaded to PyPI. The sdist is 33 MB, against 32 MB for
4.0.0. GitHub release `v4.1.0` was created from `docs/releases/v4.1.0.md`, with the
preamble stripped and relative links rewritten to `blob/v4.1.0` URLs. No assets attached.

Verified after publishing: PyPI JSON reports `latest: 4.1.0` with both filenames. A clean
venv install of `iris-vector-graph==4.1.0` from PyPI reports `4.1.0` from both
`importlib.metadata` and `__version__`, and imports `_engine.admin.active_queries_sql`.
`gh release view` reports `isDraft: false`, `isPrerelease: false`.

Date: **2026-09-28** Release: **4.1.0 published**

### 4.0.0 — per-graph embeddings and the pre-4.0.0 correctness sweep (2026-09-22)

Spec 227 (embeddings become a graph-scoped, per-model resource) plus spec 230 (the
correctness sweep that found and fixed the graph-scope leaks around it). Breaking:
`Graph_KG.nodes` is keyed `(graph_id, node_id)`, so `UNIQUE (node_id)` is gone.
Measured on `227-per-graph-embeddings` against `ivg-iris-enterprise` (port 31972).
Status words are ASCII for the reason given in the 3.1.1 row.

`docker ps` first, and it mattered this round: the container had **exited** between
sessions, and the first integration chunk returned `2 passed, 5 skipped, 136 errors`
in 2.25s rather than reporting green against `localhost:1972`. That fail-closed
behaviour is itself a 4.0.0 fix (KNOWN_ISSUES §`conftest.py` cannot tell a stopped
container from a missing one). Every gate below was measured after
`docker start ivg-iris-enterprise` reported `Up (healthy)` on
`0.0.0.0:31972->1972/tcp`.

| Gate                     | Status | Notes                                                                                                                                                                  |
| ------------------------ | ------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Branch and history       | pass   | Linear history on `227-per-graph-embeddings`; five story commits (US1-US5), then one `fix:` commit per swept defect, then the version bump                             |
| Unit tests               | pass   | Clean run: 10083 passed / 0 failed / 15 skipped / 13 deselected in 342.14s                                                                                             |
| Unit after integration   | known  | Same suite straight after the integration chunks: 2 failed, 5 errors. All seven pass alone; shared-state pollution, see the paragraph below                            |
| Integration tests        | pass   | Eight chunks of 20 files: 143+442+321+255+167+344+458+322 = 2452 passed, 55 skipped, 5 deselected, 1 xpassed, 0 failed, no segfaults                                   |
| Integration (GraphQL)    | pass   | `tests/integration/gql`: 19 passed, 2 skipped                                                                                                                          |
| Story E2Es               | pass   | US1-US5: 5 + 16 + 3 + 4 + 3 = 31 passed. Spec 227's own E2E set: 62 passed in 145.35s across 8 files                                                                   |
| Success criteria         | pass   | SC-011 `test_spec_hygiene_gates.py` 17 passed; SC-009 `test_230_container_identity.py` 13 passed                                                                       |
| Coverage >= 89%          | pass   | 90% (25390 statements, 2435 missed); `--fail-under=89` exit 0. Per-module floors below                                                                                 |
| No benchmark regressions | waived | Same waiver as 3.2.0 and 2.17.0: `bench_utils.py` writes `SQLUser.*` (lines 11, 16, 22)                                                                                |
| Lint clean               | known  | `ruff check .` = 2039 findings, down from the 3.2.0 baseline of 2048; the files this release touched are clean                                                         |
| ObjectScript compiles    | 53/53  | `tcp-deploy` deployed and compiled 53 classes, 0 errors                                                                                                                |
| Known issues logged      | pass   | Every swept defect is recorded in `specs/230-.../tasks.md` and CHANGELOG; environmental entries stay in KNOWN_ISSUES permanently                                       |
| Version bump             | pass   | `pyproject.toml` at `4.0.0`; CHANGELOG `### v4.0.0 (2026-09-22)`, trailing `---`                                                                                       |
| Documentation parity     | pass   | `examples/demo_per_graph_embeddings.py` runs green 7/7 and `docs/demos/PER_GRAPH_EMBEDDINGS_DEMO.md` documents it; `docs/migration/v4.0.0.md` covers the 3.2.0 upgrade |
| Migration rehearsal      | pass   | Real `pip install iris-vector-graph==3.2.0` into a scratch venv, its own `initialize_schema` into a scratch namespace, populated, migrated                             |
| Artifact metadata        | pass   | `twine check dist/*` PASSED for `iris_vector_graph-4.0.0-py3-none-any.whl` and `.tar.gz`, rebuilt after the final doc and demo edits                                   |
| Bare-install E2E         | pass   | Wheel into an empty venv, no extras: reports version 4.0.0, engine imports, `rdflib`/`pyshacl`/`fastapi` absent                                                        |

Coverage detail — no public-API module under 80%: `engine.py` 93, `_engine/query.py`
91, `_engine/nodes_edges.py` 95, `sdk.py` 95, `cypher_api.py` 96,
`_engine/vector.py` 97, `_engine/embeddings.py` 94, `_engine/schema.py` 89. Under 80%
and unchanged: `api_auth.py` 70% (in this checklist's own ignore list) and
`text_search.py` 79%. `migrations/upgrade.py` first read 40% and
`migrations/docs_and_edge_vectors.py` similarly low — a measurement gap, not a
coverage hole, because coverage is collected over `tests/unit` + `tests/integration`
and the migration's exercise is a live E2E. Appending `tests/e2e/test_230_migration.py`
(3 passed) lifted them to 84% and 86%.

The post-integration unit failures are the documented shared-state class, not
regressions: `test_structural_guard_e2e.py` (2 failures), `test_rrf_fuse_e2e.py` (4
errors) and `test_weighted_shortest_path.py` (1 error). Run alone they are 11 passed
and 2 passed. The cause is in KNOWN_ISSUES §Two fixtures reshape shared state, and the
failure lands on another test — `tests/e2e/test_stress_ingest.py` builds an engine with
`embedding_dimension=4` and initializes, altering the column width for the whole
session, and a second fixture inserts nodes with raw SQL and omits the `id` property
row that `.id` resolves through. The clean re-run above is the number to read.

§9 ran on Tom's "ok let's release", scoped to the full path with the fast-forward. `main`
fast-forwarded from `5edcabc` to `441ed1a` (15 commits, linear) and pushed, annotated tag
`v4.0.0` pushed, both artifacts rebuilt after the last two doc commits (`twine check`
PASSED on each) and uploaded to PyPI, GitHub release `v4.0.0` created from
`docs/releases/v4.0.0.md` with its relative links rewritten to `blob/v4.0.0` URLs and the
draft preamble stripped. No release assets attached, matching 3.2.0 and 3.1.0.

Verified after publishing: PyPI JSON reports `latest: 4.0.0` with both filenames present,
with no index lag this time (3.2.0 lagged a minute or two). A clean venv install of
`iris-vector-graph==4.0.0` from PyPI reports version `4.0.0` from both
`importlib.metadata` and `__version__`, and imports
`migrations.migrate_to_graph_scoped_embeddings`. `gh release view` reports
`isDraft: false`, `isPrerelease: false`.

Date: **2026-09-22** Release: **4.0.0 published**

### 3.2.0 — embedding identity contract (2026-09-19)

Spec 226 plus the packaging fix that was prepared as `3.1.1` and never published, so
`3.1.1` has no tag and no PyPI release. Measured on `226-embedding-identity-contract`
against `ivg-iris-enterprise` (port 31972), `docker ps` confirmed healthy first. Status
words are ASCII for the reason given in the 3.1.1 row.

| Gate                     | Status | Notes                                                                                                                                         |
| ------------------------ | ------ | --------------------------------------------------------------------------------------------------------------------------------------------- |
| Branch and history       | pass   | Clean linear history on the feature branch; `main` fast-forwarded, no merge commit                                                            |
| Unit tests               | pass   | 8777 passed / 0 failed / 20 skipped / 13 deselected. k-hop fast path passed this run — container `^NKG` state, still not a gate               |
| Integration tests        | known  | Run as chunks (five files segfault alone and give no result). Every failure was replayed at HEAD; see the paragraph below for the single diff |
| Arno (enterprise)        | known  | Unchanged from 3.1.0 — the `_detect_arno` probe failures are in the chunk totals and reproduce at HEAD                                        |
| Coverage >= 89%          | pass   | 91% (22907 statements, 2173 missed). Unit phase then integration chunks with `--append`; `--fail-under=89` exit 0                             |
| No benchmark regressions | waived | Same waiver as v2.17.0: `bench_utils.py` writes `SQLUser.*` (lines 11, 16, 22)                                                                |
| Lint clean               | known  | `ruff check .` = 2048 findings, byte-identical to the 3.1.0 count; the new modules contribute none                                            |
| ObjectScript compiles    | 55/56  | `tcp-deploy` compiled 55 classes clean; `User.PageRankEmbedded` still fails #5559 (pre-existing)                                              |
| Known issues logged      | pass   | Added: a recorded width can go stale against its column; `test_embeddings_api.py` depends on leftover column width                            |
| Version bump             | pass   | `pyproject.toml` at `3.2.0`; CHANGELOG `### v3.2.0 (2026-09-19)`, trailing `---`; the 3.1.1 section folded in, not left dangling              |
| Documentation parity     | pass   | USER_GUIDE section 8 now documents `get_embedding_identity` / `set_embedding_identity` / `embedding_registry`; README has no version string   |
| Artifact metadata        | pass   | `twine check dist/*` PASSED for wheel and sdist under twine 7.0.0. The 3.1.1 artifacts were moved to `/tmp/ivg-dist-archive/`, not deleted    |
| Bare-install E2E         | pass   | Wheel into an empty 3.13 venv, no extras, `import iris_vector_graph` from a neutral cwd: imports. `rdflib`/`pyshacl`/`fastapi` still absent   |

Coverage detail — no public-API module under 80%: `engine.py` 92, `_engine/query.py` 91,
`_engine/nodes_edges.py` 95, `sdk.py` 95, `cypher_api.py` 96. New code in this release:
`embedding_identity.py` 100%, `exceptions.py` 100%, `_engine/schema.py` 89%. Under 80%
and unchanged: `api_auth.py` 70% (in this checklist's own ignore list) and
`text_search.py` 79%.

The integration diff is the number that matters, because the chunk totals move with
chunk boundaries and leftover container state. The 25 files not covered by the chunk
lists were run on the branch and again at HEAD with the tree stashed, and the failure
sets differ by exactly three cases. Two fail at HEAD and pass here —
`test_embed_queue_e2e.py::test_enqueue_process_search_roundtrip` and
`::test_pending_count_and_clear_done`, both of which 226 fixes. One passes at HEAD and
failed here: `test_embeddings_api.py::test_store_embedding_and_knn`, raising
`EmbeddingIdentityConflict: recorded dimension 384 but this writer declares 768`. That
is container state, not a regression: its fixture declares 768 and can only widen a
column whose table is empty, and a prior file had left five rows behind. From a cleared
state both tests in the file pass. Written up in KNOWN_ISSUES
§`test_embeddings_api.py` depends on the embedding column's leftover width.

Two measurement lessons from this round, both recorded in `specs/226-.../tasks.md`.
Chunk `ad` returned `6 passed, 547 errors` when it ran straight after chunk `ac`, and
`2 failed, 547 passed, 2 skipped, 2 errors` when run alone — chunk `ac`'s namespace
tests leave state behind, so a chunk total is only meaningful re-run in isolation. And
`git stash push -u` removes untracked test files, so a HEAD baseline that passes the
branch's file list to pytest reports a bare `collected 0 items` instead of erroring;
filter to files that exist at HEAD first.

§9 ran the same day with Tom's explicit instruction, all five items: `main`
fast-forwarded to `18dfe74` (no merge commit) and pushed, annotated tag `v3.2.0`
pushed, both artifacts uploaded to PyPI, GitHub release `v3.2.0` created from the
CHANGELOG section, and the clean-venv install verified —
`pip install iris-vector-graph==3.2.0` with no extras imports, and
`EmbeddingIdentity`, `EmbeddingIdentityConflict` and both engine identity methods are
present in the published wheel. That last item is the one that **failed** for 3.1.0;
the `requests` fix folded in here is what closed it.

PyPI's index lags its upload by a minute or two: the JSON API reported 3.2.0 while
`pip install` still resolved against a cached index page and said
`No matching distribution found`. Confirm with
`curl -s https://pypi.org/pypi/iris-vector-graph/json` and retry with
`--no-cache-dir` rather than concluding the upload failed.

Date: **2026-09-19** Release: **3.2.0 published**

### 3.1.1 — packaging fix (2026-09-19)

One-line dependency change plus its test. The gates that a `pyproject.toml`
`dependencies` entry cannot affect were not re-measured; they still stand at the
3.1.0 numbers below. Status words here are ASCII on purpose: `prettier` pads table
cells by display width and `markdownlint` MD060 checks them by code point, so a ✅ in
a column whose width it sets makes the two tools disagree permanently.

| Gate                 | Status  | Notes                                                                                                                    |
| -------------------- | ------- | ------------------------------------------------------------------------------------------------------------------------ |
| Unit tests           | pass    | 8709 passed / 0 failed / 20 skipped — the 8705 baseline plus 4 new in `test_core_dependencies_cover_eager_imports.py`    |
| Bare-install E2E     | pass    | `pip install dist/*.whl` into an empty 3.13 venv, no extras, then `import iris_vector_graph` from a neutral cwd: imports |
| Extras stay optional | pass    | That venv has `requests`, `numpy`, `pydantic` and none of `rdflib`, `pyshacl`, `fastapi` — core did not swallow a group  |
| Lint clean           | pass    | `ruff check` on the new test file: all checks passed. Repo-wide count unchanged, see the 3.1.0 row                       |
| Artifact metadata    | pass    | `twine check dist/*` PASSED for both wheel and sdist, under twine 7.0.0                                                  |
| Version bump         | pass    | `pyproject.toml` at `3.1.1`; CHANGELOG `### v3.1.1 (2026-09-19)`, trailing `---`                                         |
| Known issues logged  | pass    | KNOWN_ISSUES §Packaging now records the defect as fixed in 3.1.1 rather than open                                        |
| §9 publish           | not run | Artifacts built and checked; no tag cut, nothing pushed, nothing uploaded                                                |

The first unit run of this session returned 184 errors, and the cause was the
documented `conftest.py` fall-through, not the change under test:
`ivg-iris-enterprise` was `Exited (255)` and the suite silently dialled
`localhost:1972`. Starting the container took the same tree to 8709/0. That defect
has now cost two measurements — see KNOWN_ISSUES §`conftest.py` cannot tell a stopped
container from a missing one, and run `docker ps` first.

Startup also reported `Detected 2 errors during load` and aborted its own
compile-all, but the deployment is complete: 67 `Graph.KG.*` classes compiled, and the
only class defined-but-not-compiled is the stale `Graph.KG.TestEdge` leftover already
in §Loose ends. `User.PageRankEmbedded` is the other, per the 3.1.0 row.

### 3.1.0 gates

Re-measured 2026-09-18 on `225-upgrade-artifact-fidelity`, against
`ivg-iris-enterprise` (port 31972), after the embedding-dimension fixes. Supersedes
the 2026-09-16 measurement at `3c795e9` (kept below). §1–§8b are measured; §9 was
run on 2026-09-19. Every ⚠️ below is written up in
[docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md).

| Gate                     | Status    | Notes                                                                                                                                          |
| ------------------------ | --------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| Branch and history       | ✅        | `225-upgrade-artifact-fidelity`, clean linear history                                                                                          |
| Unit tests               | ✅        | 8705 passed / 0 failed / 20 skipped (8672 baseline + 33 new). k-hop fast path passed this run: container `^NKG` state, still not a gate        |
| Integration tests        | ⚠️        | Five files segfault alone on their first test and give no result. Remaining chunks: 70 failed / 26 errors, all pre-existing                    |
| Arno (enterprise)        | ⚠️        | 9 failed / 71 passed / 4 skipped. All 9 trace to `_detect_arno`'s probe using a node that does not exist                                       |
| Coverage ≥ 89%           | ✅ 91%    | `coverage run` for unit, `--append` per integration chunk, so a crashed chunk loses only its own data. `--fail-under=89` → 0                   |
| No benchmark regressions | ⬜ Waived | Same waiver as v2.17.0: `bench_utils.py` writes `SQLUser.*` (lines 11, 16, 22)                                                                 |
| Lint clean               | ⚠️        | `ruff check .` = 2048 findings, all pre-existing; no `[tool.ruff]` section exists, so this gate has never been meaningful                      |
| ObjectScript compiles    | ⚠️ 55/56  | Every `Graph.KG.*` class clean; `User.PageRankEmbedded` fails with #5559 (pre-existing, and only visible since the `%Status` fix)              |
| Known issues logged      | ✅        | Added: `conftest.py` cannot tell a stopped container from a missing one; no per-graph embedding model; inert `get_procedures_sql_list` param   |
| Version bump             | ✅        | `pyproject.toml` at `3.1.0`; CHANGELOG `### v3.1.0 (2026-09-19)`, trailing `---`. §9's `head -n -1` is GNU-only — use `sed '$d'` on macOS      |
| Documentation parity     | ✅        | `erase_graph`, `erase_all`, `verify_graph`, `delete_edge_temporal` now have usage examples; README and USER_GUIDE no longer teach `drop_graph` |

Coverage detail — no public-API module under 80%: `engine.py` 92, `_engine/query.py`
91, `nodes_edges.py` 94, `sdk.py` 95, `cypher_api.py` 96, `schema.py` 89,
`_engine/schema.py` 93, `constants.py` 100, and `admin.py` 95, `temporal.py` 94,
`_validate.py` 98. Under 80%: `api_auth.py` 70% (its test file is in this
checklist's own ignore list) and `text_search.py` 79% (known baseline gap).

Two notes on the deltas from 2026-09-16. The integration count moved from ~66 to 70
failures at the same 26 errors; the additional cases are chunk-boundary dependent and
all are pre-existing API drift — the only dimension-adjacent one,
`test_vector_engine_deep.py::TestValidateVectorTable::test_validate_kg_node_embeddings`,
fails on `ImportError: cannot import name '_table'`, and `_table` is absent from
`_engine/vector.py` at `3c795e9` too. And `ruff` reports the same 21 findings across
the six touched modules as it does at `3c795e9`, so the new code adds none.

The 2026-09-16 run of the unit gate was measured against the wrong instance and is
void, not merely different: `ivg-iris-enterprise` had been `Exited` for 12 hours,
`IRISContainer.attach` succeeded on it anyway, and the suite silently ran against
`irispython-dx-iris` on `localhost:1972`. See KNOWN_ISSUES §Test and build
environment. Confirm `docker ps` before trusting any number here.

§9 ran 2026-09-19 with Tom's explicit instruction: `main` fast-forwarded to `20725bd`
and pushed, annotated tag `v3.1.0` pushed, both artifacts uploaded to PyPI, GitHub
release `v3.1.0` created from the CHANGELOG section. `twine check` needed twine 7.0.0
— 6.2.0 with packaging 25.0 rejects the `Metadata-Version: 2.5` that the isolated
build env's hatchling emits, and the published 3.0.1 wheel is also 2.5, so PyPI
accepts it. The 3.0.1 artifacts were moved to `/tmp/ivg-dist-archive/`, not deleted.

The clean-venv install check is the one §9 item that failed, and it failed for a
reason that predates this release: `pip install iris-vector-graph==3.1.0` followed by
`import iris_vector_graph` raises `ModuleNotFoundError: No module named 'requests'`.
3.0.1 fails identically. With `requests` present the 3.1.0 wheel imports and the
embedding-dimension fix behaves as designed — `get_embedding_dimension(cursor,
table_name='Graph_KG.kg_NodeEmbeddings')`, `DEFAULT_EMBEDDING_DIMENSION == 768`,
`derive_class_name('Graph_KG.kg_EdgeEmbeddings') == 'Graph.KG.kgEdgeEmbeddings'`. See
KNOWN_ISSUES §Packaging; fixing it needs a `3.1.1`.

Date: **2026-09-18** (gates) / **2026-09-19** (§9) Release: **3.1.0 published**

### Earlier sign-offs

| Date       | Release | Result                                                                                     |
| ---------- | ------- | ------------------------------------------------------------------------------------------ |
| 2026-09-16 | 3.1.0   | Void — unit gate ran against `irispython-dx-iris`, not `ivg-iris-enterprise`. Coverage 90% |
| 2026-09-06 | v2.17.0 | All gates passed; benchmarks waived for the `bench_utils.py` `SQLUser.*` issue             |
