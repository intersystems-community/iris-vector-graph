"""4.9.0 plan item 8, live: every row of tests/unit/test_490_list_slices.py's table run on IRIS, its answer asserted.

Three callers read each answer: the engine on both Cypher routes (Python), and an ObjectScript process that prepares the
translator's SQL with %SQL.Statement and binds its parameters in order, which is what an ObjectScript caller of the SQL
gets with no Python between it and IRIS (AGENTS.md, IRIS SQL design constraints 1 and 4).

    RETURN $l[$s..$e]                     the list was bound to the start bound's marker
    WITH range(0, 5) AS l, -3 AS s
    RETURN l[s..5]                        answered [0, 1, 2, 3, 4]; openCypher answers [3, 4]
    WITH $items AS items
    RETURN items[0..$e]   (e = -1)        answered []; openCypher answers ['a', 'b']

Needs IVG_NAMESPACE: a scratch namespace with IVG set up (scripts/dev/make_scratch_namespace.py IVG470SL1).
"""

from __future__ import annotations

import json

import pytest

from tests.e2e import ns463
from tests.unit.test_490_list_slices import ALL_CASES, _ids

pytestmark = [pytest.mark.e2e, *ns463.requires_namespace]

CLEAN = "MATCH (n:SLC490) DETACH DELETE n"
SEED = "CREATE (:SLC490 {xs: [0, 1, 2, 3, 4, 5], i: -3, j: -1})"


@pytest.fixture(scope="module")
def engines():
    conn = ns463.connect()
    engs = ns463.engines(conn)
    engs["sql"].execute_cypher(CLEAN, {}, raise_on_error=True)
    engs["sql"].execute_cypher(SEED, {}, raise_on_error=True)
    yield engs
    engs["sql"].execute_cypher(CLEAN, {}, raise_on_error=True)
    conn.close()


@pytest.mark.parametrize("route", ns463.ROUTES)
@pytest.mark.parametrize("cid, query, params, expected, oracle", ALL_CASES, ids=_ids(ALL_CASES))
def test_490_slice_answers_on_each_route(engines, route, cid, query, params, expected, oracle):
    rows = ns463.rows(engines[route], query, params)
    assert ns463.typed(rows) == ns463.typed([[expected]]), (route, query, params, rows)


def _os_value(v) -> str:
    """A parameter value as an ObjectScript literal; null binds as "" (SQL NULL)."""
    if v is None:
        return '""'
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    return '"' + str(v).replace('"', '""') + '"'


def _objectscript_answers(engine, cases) -> dict:
    """Each case's first column, as the ObjectScript caller of the translator's SQL reads it (JSON text, or "" for
    NULL), keyed by case id."""
    from iris_vector_graph.cypher.parser import parse_query
    from iris_vector_graph.cypher.translator import translate_to_sql
    from tests.helpers.iris_lines import session

    lines = []
    for cid, query, params, _expected, _oracle in cases:
        r = translate_to_sql(parse_query(query), dict(params), engine=engine)
        sql = r.sql if isinstance(r.sql, str) else "\n".join(r.sql)
        bound = r.parameters[0] if r.parameters and isinstance(r.parameters[0], list) else list(r.parameters or [])
        q = " ".join(sql.split("\n")).replace('"', '""')
        args = ",".join(_os_value(v) for v in bound)
        lines.append(
            f'set st=##class(%SQL.Statement).%New(), sc=st.%Prepare("{q}") '
            f'if \'sc {{ write "<<{cid}:PREPARE ",$system.Status.GetErrorText(sc),":{cid}>>",! }} '
            f'else {{ set rs=st.%Execute({args}) '
            f'if rs.%SQLCODE<0 {{ write "<<{cid}:SQLCODE ",rs.%SQLCODE," ",rs.%Message,":{cid}>>",! }} '
            f'else {{ do rs.%Next() write "<<{cid}:",rs.%GetData(1),":{cid}>>",! }} }}'
        )
    out = session(lines, ns463.NS, timeout=300)
    answers = {}
    for cid, *_ in cases:
        start, end = out.find(f"<<{cid}:"), out.find(f":{cid}>>")
        assert start >= 0 and end > start, (cid, out)
        answers[cid] = out[start + len(cid) + 3:end]
    return answers


@pytest.fixture(scope="module")
def objectscript_answers(engines):
    return _objectscript_answers(engines["sql"], ALL_CASES)


@pytest.mark.parametrize("cid, query, params, expected, oracle", ALL_CASES, ids=_ids(ALL_CASES))
def test_490_slice_answers_from_objectscript(objectscript_answers, cid, query, params, expected, oracle):
    text = objectscript_answers[cid]
    assert not text.startswith(("PREPARE ", "SQLCODE ")), (cid, text)
    got = None if text == "" else json.loads(text)
    assert got == expected, (cid, query, params, text)


@pytest.fixture(scope="module")
def checkout_in_iris_python():
    """This checkout's `iris_vector_graph` copied into the container, for IVG.CypherEngine's embedded Python (the
    pattern of tests/e2e/test_execution_contexts_new.py: nothing installs the package inside IRIS)."""
    import subprocess
    import uuid
    from pathlib import Path

    dest = f"/tmp/ivg_slc_{uuid.uuid4().hex[:8]}"
    root = Path(__file__).resolve().parents[2]

    def docker(*args):
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=300)

    docker("exec", "-u", "root", ns463.CONTAINER, "mkdir", "-p", dest).check_returncode()
    docker("cp", str(root / "iris_vector_graph"), f"{ns463.CONTAINER}:{dest}/iris_vector_graph").check_returncode()
    docker("exec", "-u", "root", ns463.CONTAINER, "chmod", "-R", "a+rwX", dest).check_returncode()
    yield dest
    docker("exec", "-u", "root", ns463.CONTAINER, "rm", "-r", "-f", dest)


@pytest.fixture(scope="module")
def cypher_engine_answers(engines, checkout_in_iris_python):
    """Each case's IVG.CypherEngine.Local().Query answer ({columns, rows, error}), keyed by case id. QueryJson writes a
    list cell as Python's str() of it."""
    from tests.helpers.iris_lines import session

    lines = [
        'set sys=##class(%SYS.Python).Import("sys")',
        f'do sys.path.insert(0,"{checkout_in_iris_python}")',
        'set ivg=##class(%SYS.Python).Import("iris_vector_graph")',
        'write "<<FROM:",ivg."__file__",":FROM>>",!',
        "set ce=##class(IVG.CypherEngine).Local()",
    ]
    for cid, query, params, _expected, _oracle in ALL_CASES:
        q = query.replace('"', '""')
        p = json.dumps(params).replace('"', '""')
        lines.append(f'set r=ce.Query("{q}","{p}") write "<<{cid}:",r.%ToJSON(),":{cid}>>",!')
    out = session(lines, ns463.NS, timeout=300)
    assert f"<<FROM:{checkout_in_iris_python}/" in out, out
    answers = {}
    for cid, *_ in ALL_CASES:
        start, end = out.find(f"<<{cid}:"), out.find(f":{cid}>>")
        assert start >= 0 and end > start, (cid, out)
        answers[cid] = json.loads(out[start + len(cid) + 3:end])
    return answers


# IVG.CypherEngine's embedded route reads SQL NULL as '' (`RETURN null` answers ''), and binds a null parameter as
# something other than NULL (`RETURN $x IS NULL` with x = null answers false): both are the embedded connection's, seen
# with no slice in the query, and outside the translator. The slice SQL answers NULL for these on the other three routes.
_EMBEDDED_NULL = pytest.mark.xfail(strict=True, reason="embedded route: NULL reads as '', a null parameter binds non-null")
_ENGINE_CASES = [pytest.param(*c, id=c[0], marks=_EMBEDDED_NULL) if c[3] is None else pytest.param(*c, id=c[0])
                 for c in ALL_CASES]


@pytest.mark.parametrize("cid, query, params, expected, oracle", _ENGINE_CASES)
def test_490_slice_answers_from_the_objectscript_cypher_engine(cypher_engine_answers, cid, query, params, expected,
                                                               oracle):
    r = cypher_engine_answers[cid]
    assert r["error"] == "" and len(r["rows"]) == 1, (cid, r)
    assert r["rows"][0][0] == (None if expected is None else str(expected)), (cid, query, params, r)
