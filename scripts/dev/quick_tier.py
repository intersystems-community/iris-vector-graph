#!/usr/bin/env python3
"""The quick tier's E2E selection (4.9.0): which tests/e2e files can a change reach?

    scripts/dev/quick_tier.py [--base REV]          the files, one per line (stdout); the reasons on stderr

A heuristic for fast feedback, not a proof: it finds the E2E files that import a changed module (or name a changed
ObjectScript class, directly or through a Python module that names it) and always adds the SMOKE files. A file that
reaches a changed helper only through the engine is not found; ci-parity and the full E2E are the proof
(docs/dev/TESTING_POLICY.md, "Tiers"). A module most E2E files import is *central*: the smoke set only, since its
importers are the whole suite. A change to what every test runs through (pyproject.toml, the conftests, the gate)
sets `needs_full`.

    changed code     -> its importers          + SMOKE
    changed .cls     -> files naming the class + SMOKE
    changed e2e file -> itself
    docs, scripts    -> nothing (the unit suite is the check)
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set

REPO = Path(__file__).resolve().parents[2]

#: Small, fast E2E files across the main flows: nodes and edges, Cypher, graph scope, erase, vectors, algorithms,
#: setup in a fresh namespace. Run on every quick tier, whatever changed (tests/unit/test_480_quick_tier.py: they exist,
#: and stay a few hundred tests).
SMOKE = [
    "tests/e2e/test_227_read_isolation.py",
    "tests/e2e/test_227_two_models.py",
    "tests/e2e/test_234_multigraph_cypher_e2e.py",
    "tests/e2e/test_252_fresh_namespace_e2e.py",
    "tests/e2e/test_254_rebuild_e2e.py",
    "tests/e2e/test_centrality_e2e.py",
    "tests/e2e/test_communities_e2e.py",
    "tests/e2e/test_create_edge_atomic_e2e.py",
    "tests/e2e/test_cypher_coerce_e2e.py",
    "tests/e2e/test_cypher_gaps_e2e.py",
    "tests/e2e/test_cypher_sprints_e2e.py",
    "tests/e2e/test_delete_graph_scope_e2e.py",
    "tests/e2e/test_edge_weights.py",
    "tests/e2e/test_erase_graph_nkg_e2e.py",
]
#: A module more than this many E2E files import is central.
CENTRAL_OVER = 60
#: What every test runs through: a change here asks for the full tier.
_SHARED = re.compile(r"^(pyproject\.toml|uv\.lock|tests/conftest\.py|tests/xdist_ivg\.py|tests/e2e/(?!test_)[^/]+\.py)$")
_CODE = re.compile(r"^(iris_vector_graph|api|src/iris_demo_server)/.*\.py$")
_CLS = re.compile(r"^iris_src/[^/]+/(.*)\.cls$")


@dataclass
class Selection:
    files: List[str] = field(default_factory=list)
    unmapped: List[str] = field(default_factory=list)
    central: List[str] = field(default_factory=list)
    needs_full: bool = False
    reasons: Dict[str, List[str]] = field(default_factory=dict)


def imports_of(source: str) -> Set[str]:
    """Dotted module names a source imports (a `from a import b` gives `a` and `a.b`, which may or may not be one)."""
    out: Set[str] = set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return out
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            out.add(node.module)
            out.update(f"{node.module}.{a.name}" for a in node.names)
    return {m for m in out if m.split(".")[0] in ("iris_vector_graph", "api", "iris_demo_server")}


def _module_of(rel: str) -> str:
    parts = rel[:-3].split("/")
    if parts[0] == "src":
        parts = parts[1:]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


_CACHE: Dict[str, tuple] = {}


def _scan(root: Path) -> tuple:
    """(e2e sources, their imports, source of each package module): read once per root and process."""
    key = str(root)
    if key not in _CACHE:
        e2e = {p.relative_to(root).as_posix(): p.read_text(errors="replace")
               for p in sorted((root / "tests" / "e2e").glob("test_*.py"))}
        pkg = {p.relative_to(root).as_posix(): p.read_text(errors="replace")
               for p in sorted((root / "iris_vector_graph").rglob("*.py"))}
        _CACHE[key] = (e2e, {rel: imports_of(src) for rel, src in e2e.items()}, pkg)
    return _CACHE[key]


def select(changed: Iterable[str], root: Path = REPO, smoke: Optional[List[str]] = None,
           central_over: int = CENTRAL_OVER) -> Selection:
    root = Path(root)
    smoke = SMOKE if smoke is None else smoke
    e2e, imports, pkg = _scan(root)
    sel = Selection()
    chosen: Set[str] = set()
    wants_smoke = False

    def importers(module: str) -> Set[str]:
        return {rel for rel, imp in imports.items() if module in imp}

    def note(path: str, why: str) -> None:
        sel.reasons.setdefault(path, []).append(why)

    def keep(path: str, hits: Set[str]) -> Set[str]:
        if not hits:
            sel.unmapped.append(path)
        elif len(hits) > central_over:
            sel.central.append(path)
            return set()
        return hits

    for path in sorted(set(changed)):
        if path.startswith("tests/e2e/test_") and path in e2e:
            chosen.add(path)
            note(path, "changed")
            continue
        if _SHARED.match(path):
            sel.needs_full = True
            wants_smoke = True
            note(path, "everything runs through it: full tier")
            continue
        m = _CLS.match(path)
        if m:
            dotted = m.group(1).replace("/", ".")
            hits = {rel for rel, src in e2e.items() if dotted in src}
            via = set()
            for rel, src in pkg.items():
                if dotted in src:
                    imp = importers(_module_of(rel))
                    if len(imp) <= central_over:  # a central module names half the classes: it says nothing here
                        via |= imp
            hits = keep(path, hits | via)
            wants_smoke = True
            chosen |= hits
            note(path, f"class {dotted}: {len(hits)} file(s) name it")
            continue
        if _CODE.match(path):
            wants_smoke = True
            hits = keep(path, importers(_module_of(path)))
            chosen |= hits
            note(path, f"module {_module_of(path)}: {len(hits)} importer(s)")
    if wants_smoke:
        chosen.update(smoke)
    sel.files = sorted(chosen)
    return sel


def changed_paths(base: str, root: Path = REPO) -> List[str]:
    def run(*args: str) -> List[str]:
        out = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout
        return [ln for ln in out.splitlines() if ln]

    return sorted(set(run("diff", "--name-only", base) + run("ls-files", "--others", "--exclude-standard")))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", default="HEAD", help="diff against this revision (default HEAD: the uncommitted work)")
    args = ap.parse_args(argv)
    changed = changed_paths(args.base)
    sel = select(changed)
    for path, why in sel.reasons.items():
        print(f"quick tier: {path}: {'; '.join(why)}", file=sys.stderr)
    for path in sel.unmapped:
        print(f"quick tier: {path}: nothing imports or names it; smoke set only", file=sys.stderr)
    for path in sel.central:
        print(f"quick tier: {path}: central (imported by most E2E files); smoke set only. Run the full E2E before a "
              "release.", file=sys.stderr)
    if sel.needs_full:
        print("quick tier: a change to shared test infrastructure: run the full tier before a push", file=sys.stderr)
    print("\n".join(sel.files))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
