"""4.8.0 (spec 265 story 3, SC-007): a long mixed history, each answer worked out from a hand-kept model. Live.

Needs a scratch namespace for IVG_NAMESPACE (see test_480_asof_e2e). A seeded run commits about sixty random changesets
(creates, updates, deletes of nodes and of relationships) and keeps beside the ledger what the graph holds after each,
made from the same random choices and never read back from the ledger. Five fixed statements are then run as of every
sixth revision and of eight random ones: each answer must equal the model's for that revision. The live tables and the
head must be what they were before.
"""

from __future__ import annotations

import copy
import random
import time

import pytest

from iris_vector_graph.ledger import Changeset
from tests.e2e import ns460alt as alt
from tests.e2e.test_472_ledger_verify_graph_e2e import world  # noqa: F401  (the module-scoped fixture)

pytestmark = [pytest.mark.e2e, *alt.requires_namespace]

P = "v472"


@pytest.fixture()
def w(world):  # noqa: F811
    world.reset()
    yield world
    world.reset()


def _model_history(w, seed=265, revisions=60):
    """Commit random changesets; returns [(revision, nodes, rels)] with the model's state after each."""
    rng = random.Random(seed)
    led = w.engine.ledger
    led.enable()
    # the changesets write each weight as its text: 4.8.0 reads a relationship's digit text back as the number, and a
    # typed namespace as the string it was written as (spec 266 US1: a string stays a string)
    typed = w.engine._typed_storage
    nodes, rels, out, serial = {}, {}, [], 0
    for _ in range(revisions):
        cs = Changeset(actor="user:ada", actor_type="human")
        for _op in range(rng.randint(1, 3)):
            roll = rng.random()
            if roll < 0.35 or len(nodes) < 3:
                nid = f"{P}{serial:03d}"
                serial += 1
                label = rng.choice(["Person", "Person", "Robot"])
                age = str(rng.randint(1, 9))
                cs.create_node(nid, [label], {"age": age})
                nodes[nid] = {"label": label, "age": age}
            elif roll < 0.55:
                nid = rng.choice(sorted(nodes))
                age = str(rng.randint(1, 9))
                cs.set_property(nid, "age", age)
                nodes[nid]["age"] = age
            elif roll < 0.8:
                a, b = rng.choice(sorted(nodes)), rng.choice(sorted(nodes))
                if (a, b) not in rels and a != b:
                    wv = rng.randint(1, 5)
                    cs.create_relationship(a, "KNOWS", b, {"w": str(wv)})
                    rels[(a, b)] = str(wv) if typed else wv
            elif roll < 0.9 and rels:
                a, b = rng.choice(sorted(rels))
                cs.delete_relationship((a, "KNOWS", b, None))
                del rels[(a, b)]
            elif len(nodes) > 4:
                nid = rng.choice(sorted(nodes))
                for a, b in [k for k in rels if nid in k]:
                    cs.delete_relationship((a, "KNOWS", b, None))
                    del rels[(a, b)]
                cs.delete_node(nid)
                del nodes[nid]
        if not cs.ops:
            continue
        rev = led.commit(cs).revision
        out.append((rev, copy.deepcopy(nodes), dict(rels)))
        time.sleep(0.002)
    return out


def _expected(nodes, rels):
    """The five fixed statements' answers, from the model alone."""
    persons = sorted((i, n["age"]) for i, n in nodes.items() if n["label"] == "Person")
    knows = sorted((a, b, wv) for (a, b), wv in rels.items())
    two = sorted((a, c) for (a, b) in rels for (b2, c) in rels if b == b2 and a != c)
    return [
        persons,
        [(sum(1 for n in nodes.values() if n["label"] == "Robot"),)],
        knows,
        two,
        sorted((i,) for i, n in nodes.items() if n["label"] == "Person" and n["age"] == "5"),
    ]


FIXED = [
    "MATCH (n:Person) WHERE id(n) STARTS WITH 'v472' RETURN id(n) AS i, n.age AS age ORDER BY i",
    "MATCH (n:Robot) WHERE id(n) STARTS WITH 'v472' RETURN count(n) AS c",
    "MATCH (a)-[r:KNOWS]->(b) WHERE id(a) STARTS WITH 'v472' RETURN id(a) AS a, id(b) AS b, r.w AS w ORDER BY a, b",
    "MATCH (a)-[:KNOWS]->(b)-[:KNOWS]->(c) WHERE id(a) STARTS WITH 'v472' AND id(a) <> id(c) "
    "RETURN id(a) AS a, id(c) AS c ORDER BY a, c",
    "MATCH (n:Person) WHERE id(n) STARTS WITH 'v472' AND n.age = '5' RETURN id(n) AS i ORDER BY i",
]


def _rows(res):
    assert res.error is None, res.error
    return [tuple(r) for r in res.rows]


def test_a_long_mixed_history_answers_every_fixed_statement_as_the_model_says_at_every_sampled_revision(w):
    history = _model_history(w)
    assert len(history) >= 50
    eng = w.engine
    before, head_before = w.tables(), eng.ledger.head().revision_id
    picks = sorted(set(range(0, len(history), 6)) | set(random.Random(7).sample(range(len(history)), 8)))
    checked = nonempty = 0
    for i in picks:
        rev, nodes, rels = history[i]
        for q, expect in zip(FIXED, _expected(nodes, rels)):
            got = _rows(eng.execute_cypher(q, as_of=rev.revision_id))
            assert got == expect, f"revision {rev.seq}: {q}"
            checked += 1
            nonempty += bool(expect)
    assert checked == len(picks) * len(FIXED) and len(picks) >= 12
    # the answers are not all empty ones, and they change from revision to revision
    assert nonempty >= checked // 2
    assert len({repr(_expected(history[i][1], history[i][2])) for i in picks}) >= 8
    # the head: the live graph says what the last model says
    _, nodes, rels = history[-1]
    for q, expect in zip(FIXED, _expected(nodes, rels)):
        assert _rows(eng.execute_cypher(q)) == expect
    assert w.tables() == before and eng.ledger.head().revision_id == head_before
