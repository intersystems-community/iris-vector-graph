"""The openCypher grammar walker (scripts/dev/cypher_grammar_gen.py): deterministic, wide, and every query it writes is
either taken by IVG or explained by a documented gap (scripts/dev/cypher_grammar_gaps.json).

Translate-level only: no database, no container.
"""

import importlib.util
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "dev"))

import cypher_grammar_gen as gen  # noqa: E402

from iris_vector_graph.cypher.parser import parse_query  # noqa: E402
from iris_vector_graph.cypher.translator import translate_to_sql  # noqa: E402

HERE = os.path.dirname(__file__)


@pytest.fixture(scope="module")
def small():
    return gen.generate(480, "small")


@pytest.fixture(scope="module")
def gaps():
    return gen.load_gaps()


def _stage(query, params):
    """("OK", "") when IVG parses and translates ``query``; else the stage that refused it and the message."""
    try:
        ast = parse_query(query)
    except Exception as exc:  # the refusal is the data here; it is matched against a documented gap below
        return "PARSE", str(exc)
    try:
        translate_to_sql(ast, dict(params))
    except Exception as exc:
        return "TRANS", str(exc)
    return "OK", ""


# ---------------------------------------------------------------------------------------------------------------------
# the generator


def test_same_seed_gives_the_same_queries(small):
    again = gen.generate(480, "small")
    assert [q.text for q in again] == [q.text for q in small]
    assert [q.params for q in again] == [q.params for q in small]


def test_another_seed_samples_other_queries(small):
    other = gen.generate(7, "small")
    assert {q.text for q in other} != {q.text for q in small}
    # the tiers that are written out whole do not depend on the seed
    whole = {q.text for q in small if q.tier in ("call", "ext", "misc")}
    assert whole <= {q.text for q in other}


def test_at_least_five_thousand_distinct_queries(small):
    texts = [q.text for q in small]
    assert len(texts) == len(set(texts))
    assert len(texts) >= 5000


def test_every_query_is_one_line_of_text(small):
    for q in small:
        assert q.text.strip() == q.text and "\n" not in q.text


def test_the_full_scale_is_larger_and_contains_the_small_one(small):
    full = gen.generate(480, "full")
    assert len(full) > 100_000
    assert {q.text for q in small} <= {q.text for q in full}


def test_reserved_words_are_used_as_property_keys_map_keys_labels_types_and_parameters(small):
    texts = "\n".join(q.text for q in gen.generate(480, "full"))
    assert re.search(r"\bn\.(order|match|where|end)\b", texts)  # dotted property key
    assert re.search(r"\{(order|match|where|end): 1\}", texts)  # map key
    assert re.search(r"\(n:(order|match|where|end|ORDER|MATCH)\)", texts)  # label
    assert re.search(r"\[:(order|match|where|end|ORDER|MATCH)\]", texts)  # relationship type
    assert re.search(r"\$(order|match|where|end|ORDER|MATCH)\b", texts)  # parameter
    assert "`a b`" in texts and "名前" in texts  # backticked and unicode names


def test_every_variable_kind_meets_every_clause_family(small):
    texts = [q.text for q in small]
    assert any(re.search(r"\bUNWIND\b.*\bMERGE\b", t) for t in texts)
    assert any(re.search(r"\bOPTIONAL MATCH\b.*\bWITH\b", t) for t in texts)
    assert any(re.search(r"\bWITH\b.*\bSET\b", t) for t in texts)
    assert any(re.search(r"\bWITH\b.*\bDETACH DELETE\b", t) for t in texts)
    assert any(re.search(r"\bWITH p\b", t) for t in texts)  # a path carried forward
    assert any(re.search(r"-\[\w*:?\w*\*", t) for t in texts)  # variable-length
    assert any("shortestPath" in t for t in texts)
    assert any(re.search(r"\bUNION\b", t) for t in texts)
    assert any(re.search(r"\bCALL\b.*\bYIELD\b", t) for t in texts)


def test_every_tier_is_present(small):
    tiers = {q.tier for q in small}
    assert {"ident", "expr", "seq1", "seq2", "seq3", "vlp", "path", "union", "call", "misc"} <= tiers


# ---------------------------------------------------------------------------------------------------------------------
# the documented gaps


def test_every_query_is_taken_or_explained_by_a_documented_gap(small, gaps):
    unexplained = []
    for q in small:
        if q.parse_only:
            stage, message = _stage_parse_only(q.text)
        else:
            stage, message = _stage(q.text, q.params)
        if stage == "OK":
            continue
        if gen.gap_for(q, stage, message, gaps) is None:
            unexplained.append((stage, q.text, message[:120]))
    assert not unexplained, f"{len(unexplained)} queries fail and no documented gap explains them: {unexplained[:5]}"


def _stage_parse_only(query):
    try:
        parse_query(query)
    except Exception as exc:
        return "PARSE", str(exc)
    return "OK", ""


def test_every_rule_names_a_witness_that_still_fails_the_way_the_rule_says(gaps):
    stale = []
    for rule in gaps:
        q = gen.Q(text=rule["witness"], params=dict(gen.DEFAULT_PARAMS), tier=rule["tier"] or "misc", ext=rule["ext"])
        stage, message = _stage(q.text, q.params)
        got = gen.gap_for(q, stage, message, gaps) if stage != "OK" else None
        if got != rule["id"]:
            stale.append((rule["id"], stage, got, message[:100]))
    assert not stale, stale


def test_rule_ids_are_unique_and_every_field_is_present(gaps):
    ids = [r["id"] for r in gaps]
    assert len(ids) == len(set(ids))
    fields = {"id", "kind", "classification", "rank", "stage", "message", "query", "tier", "ext", "title", "witness", "note"}
    for r in gaps:
        assert fields == set(r), r["id"]
        assert r["kind"] in ("root-cause", "intentional", "unknown-semantics", "ext")
        assert r["stage"] in ("PARSE", "TRANS")
        for key in ("message", "query"):
            if r[key] is not None:
                re.compile(r[key])


def test_every_root_cause_has_a_strict_xfail_test(gaps):
    spec = importlib.util.spec_from_file_location("hunt480", os.path.join(HERE, "test_480_hunt_grammar.py"))
    hunt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hunt)
    tested = {rc: (cls, query) for rc, cls, query in hunt.ROOT_CAUSES}
    wanted = {r["id"]: (r["classification"], r["witness"]) for r in gaps if r["kind"] == "root-cause"}
    assert tested == wanted


def test_a_root_cause_is_never_listed_for_a_query_that_translates(gaps):
    # a gap rule is a claim that the query fails: a witness that translates means the bug is fixed and the rule is stale
    for rule in gaps:
        if rule["kind"] == "root-cause":
            stage, _ = _stage(rule["witness"], gen.DEFAULT_PARAMS)
            assert stage != "OK", f"{rule['id']} is fixed: remove its rule and its xfail"
