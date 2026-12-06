"""4.9.0 item 6: `Graph.KG.BM25Index.Tokenize` calls nothing that does not exist.

It called `##class(%iFind.Utils).Analyze(...)`, which exists on neither IRIS 2026.1 nor 2026.3, inside a Try/Catch, so
every call threw `<METHOD DOES NOT EXIST>` (about 8 us) before the character loop ran. The live proof, `$ZERROR` empty
after 10,000 searches and a build, and the tokens and top answers worked out by hand, is
tests/e2e/test_490_bm25_tokenizer_e2e.py. This pins the source: the method's body names no `%iFind` class and traps
nothing, so a failing call cannot come back hidden.
"""

from __future__ import annotations

import re
from pathlib import Path

CLS = Path(__file__).resolve().parents[2] / "iris_src" / "src" / "Graph" / "KG" / "BM25Index.cls"


def _body(method: str) -> str:
    text = CLS.read_text(encoding="utf-8")
    m = re.search(rf"^ClassMethod {method}\(.*?$\n\{{\n(.*?)^\}}", text, re.S | re.M)
    assert m, f"no ClassMethod {method} in {CLS}"
    return m.group(1)


def _code(body: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in body.splitlines())


def test_tokenize_names_no_ifind_class():
    assert "%iFind" not in _code(_body("Tokenize"))


def test_tokenize_traps_nothing():
    code = _code(_body("Tokenize"))
    assert not re.search(r"\bTry\b|\bCatch\b", code), "a trapped failure inside Tokenize is a cost on every call"


def test_tokenize_is_the_alphanumeric_run_loop_with_stopwords():
    code = _code(_body("Tokenize"))
    assert '$ZCONVERT(pText, "L")' in code
    assert "?1AN" in code
    assert '^BM25Idx("__stop__"' in code
