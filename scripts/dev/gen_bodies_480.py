#!/usr/bin/env python3
"""Fingerprint every SQL function and procedure and every Graph.KG.* method body IVG 4.8.0 shipped (spec 266, FR-026).

    python scripts/dev/gen_bodies_480.py            # print what tests/fixtures/bodies_480.json would hold
    python scripts/dev/gen_bodies_480.py --write    # write it
    python scripts/dev/gen_bodies_480.py --write --base <rev>   # after a rebase onto a newer release-4.9.0

A 4.8.0 ``initialize_schema()`` reinstalls 4.8.0's classes and ``CREATE OR REPLACE``s its functions under every name
they share with 4.9.0, so spec 266 puts its typed behaviour behind new names only and changes no existing one.
``tests/unit/test_266_old_names_unchanged.py`` holds the working tree to that against this file.

Two sets are recorded:

* ``bodies_480``: every name at the tag ``v4.8.0``, with the fingerprint of its text.
* ``changed_before_266``: the names whose text release-4.9.0 had already changed at ``--base`` (the commit spec 266
  branched from, by default :data:`BASE`), with their text there (``null``: gone there). Those changes are other 4.9.0
  items' (bug fixes in existing methods); spec 266 may not change them further.

What is read, from a git revision or from the working tree:

* each Python file under ``iris_vector_graph/``: every string constant, and every f-string with its placeholders
  written ``{}``, holding ``CREATE [OR REPLACE] FUNCTION|PROCEDURE <schema>.<name>(``; the key is ``sql:<name>``.
* each ``.cls`` under ``iris_src/src/Graph/KG/``: each ``ClassMethod``, ``Method``, ``Query`` and ``Trigger`` from its
  first line to the ``}`` that closes it in column 1; the key is ``method:<Class>.<Name>``.

A fingerprint is the SHA-256 of the text with each run of whitespace made one space and the ends trimmed.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "tests" / "fixtures" / "bodies_480.json"
TAG = "v4.8.0"
#: release-4.9.0 when spec 266 was rebased onto it (T001): item 11's trigger and loader merged.
BASE = "8a31ce62"
PY_ROOT = "iris_vector_graph"
CLS_ROOT = "iris_src/src/Graph/KG"

_DDL = re.compile(r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|PROCEDURE)\s+(?:[\w{}%]+\.)?(\w+)\s*\(", re.I)
_MEMBER = re.compile(r"^(ClassMethod|Method|Query|Trigger)\s+(\w+)")


def normalize(text: str) -> str:
    return " ".join(text.split())


def fingerprint(text: str) -> str:
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()


def _ddl_texts(source: str) -> Iterable[str]:
    """Each string constant or f-string in `source` (Python) that creates a SQL function or procedure."""
    tree = ast.parse(source)
    fstring_parts = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            for v in node.values:
                fstring_parts.add(id(v))
            text = "".join(v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "{}"
                           for v in node.values)
            if _DDL.search(text):
                yield text
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in fstring_parts
                and _DDL.search(node.value)):
            yield node.value


def _split_ddl(text: str) -> List[Tuple[str, str]]:
    """``[(name, statement text)]``: a constant may hold several statements."""
    starts = [(m.start(), m.group(1)) for m in _DDL.finditer(text)]
    out = []
    for i, (pos, name) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(text)
        out.append((name.upper(), text[pos:end]))
    return out


def sql_bodies(py_sources: Dict[str, str]) -> Dict[str, List[str]]:
    """``{"sql:<NAME>": [fingerprint, ...]}`` over the Python sources (a name made in two places has two)."""
    found: Dict[str, List[str]] = {}
    for path in sorted(py_sources):
        for text in _ddl_texts(py_sources[path]):
            for name, stmt in _split_ddl(text):
                found.setdefault(f"sql:{name}", []).append(fingerprint(stmt))
    return {k: sorted(v) for k, v in found.items()}


def class_name(path: str) -> str:
    rel = path.split("iris_src/src/", 1)[1]
    return rel[: -len(".cls")].replace("/", ".")


def method_bodies(cls_sources: Dict[str, str]) -> Dict[str, List[str]]:
    """``{"method:<Class>.<Name>": [fingerprint]}`` over the class sources."""
    found: Dict[str, List[str]] = {}
    for path in sorted(cls_sources):
        cls = class_name(path)
        lines = cls_sources[path].splitlines()
        i = 0
        while i < len(lines):
            m = _MEMBER.match(lines[i])
            if not m:
                i += 1
                continue
            j = i + 1
            while j < len(lines) and lines[j].rstrip() != "}":
                j += 1
            found.setdefault(f"method:{cls}.{m.group(2)}", []).append(fingerprint("\n".join(lines[i: j + 1])))
            i = j + 1
    return found


def bodies(py_sources: Dict[str, str], cls_sources: Dict[str, str]) -> Dict[str, List[str]]:
    out = sql_bodies(py_sources)
    out.update(method_bodies(cls_sources))
    return dict(sorted(out.items()))


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True).stdout


def revision_available(rev: str) -> bool:
    return subprocess.run(["git", "-C", str(REPO), "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"],
                          capture_output=True, text=True).returncode == 0


def sources_at(rev: str) -> Tuple[Dict[str, str], Dict[str, str]]:
    """The Python and class sources at a git revision."""
    listed = _git("ls-tree", "-r", "--name-only", rev, "--", PY_ROOT, CLS_ROOT).splitlines()
    paths = [p for p in listed if (p.endswith(".py") and p.startswith(PY_ROOT + "/"))
             or (p.endswith(".cls") and p.startswith(CLS_ROOT + "/"))]
    # one `git cat-file --batch` for every file: a `git show` each took seconds over two revisions
    wanted = "".join(f"{rev}:{p}\n" for p in paths).encode()
    out = subprocess.run(["git", "-C", str(REPO), "cat-file", "--batch"], input=wanted, capture_output=True,
                         check=True).stdout
    py, cls, pos = {}, {}, 0
    for path in paths:
        header_end = out.index(b"\n", pos)
        size = int(out[pos:header_end].split()[2])
        text = out[header_end + 1: header_end + 1 + size].decode("utf-8")
        pos = header_end + 1 + size + 1
        (py if path.endswith(".py") else cls)[path] = text
    return py, cls


def sources_in_tree(root: Path = REPO) -> Tuple[Dict[str, str], Dict[str, str]]:
    """The Python and class sources of a working tree."""
    py = {str(p.relative_to(root)): p.read_text(encoding="utf-8") for p in sorted((root / PY_ROOT).rglob("*.py"))}
    cls = {str(p.relative_to(root)): p.read_text(encoding="utf-8") for p in sorted((root / CLS_ROOT).rglob("*.cls"))}
    return py, cls


def changed(old: Dict[str, List[str]], new: Dict[str, List[str]]) -> Dict[str, Optional[List[str]]]:
    """The names of `old` whose fingerprints differ in `new` (None: not in `new`)."""
    return {k: new.get(k) for k in sorted(old) if new.get(k) != old[k]}


def generate(base: str = BASE) -> dict:
    at_tag = bodies(*sources_at(TAG))
    at_base = bodies(*sources_at(base))
    return {
        "about": ("Fingerprints of the SQL functions and procedures and the Graph.KG.* method bodies IVG 4.8.0 "
                  "shipped, and those release-4.9.0 had changed before spec 266. Generated by "
                  "scripts/dev/gen_bodies_480.py; read by tests/unit/test_266_old_names_unchanged.py."),
        "tag": TAG,
        "base": _git("rev-parse", base).strip(),
        "bodies_480": at_tag,
        "changed_before_266": changed(at_tag, at_base),
    }


def render(doc: dict) -> str:
    return json.dumps(doc, indent=1, sort_keys=True) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--base", default=BASE)
    args = ap.parse_args(argv)
    text = render(generate(args.base))
    if args.write:
        OUT.write_text(text, encoding="utf-8")
        print(f"wrote {OUT.relative_to(REPO)}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
