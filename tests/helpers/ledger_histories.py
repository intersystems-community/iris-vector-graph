"""Random ledger histories for the state-root tests (spec 265 FR-009).

A history is a list of revisions, each a list of mutation records, loosely shaped like what the ledger writes and
loosely enough that a share of the records are ones the server would refuse (an operation on a node that is not there,
a qualifier on an unknown statement, a statement id used twice, a tombstone in the middle). The replay has a rule for
each of them, and the Python tracker (``iris_vector_graph.ledger.state_root.StateRootTracker``) is the oracle the
ObjectScript replay is held to: both read the same records and must end in the same root after every revision.

Ids, keys, values and graph names include text that sorts differently as a number than as a string ("10" and "9"),
text outside the Basic Multilingual Plane, the empty string and a newline, because the construction sorts by UTF-8 bytes
and the storage must not sort by anything else.
"""

from __future__ import annotations

import json
import random
from typing import Any, Dict, List, Optional, Tuple

from iris_vector_graph.ledger.replay import MutationRecord

NODES = ["a", "b", "c", "10", "9", "é", "n 1", "x\ny", "\U0001f600", "～", ""]
GRAPHS: List[Optional[str]] = [None, None, None, "g1", "g2", "10", "é"]
KEYS = ["k", "w", "10", "9", "ünï", "～", "\U0001f600", "a b"]
VALUES = ["", "v", "1", "x\ny", "ç", "\U0001f600", "10"]
LABELS = ["L", "M", "10", "é", "\U0001f600"]
PREDICATES = ["R", "10", "é", "KNOWS"]
REASONS = ["error", "timeout", "refused", "unavailable"]


def tuple_json(s: str, p: str, o: str, g: Optional[str], ascii_only: bool) -> str:
    return json.dumps({"graph": g, "o": o, "p": p, "s": s}, sort_keys=True, separators=(",", ":"), ensure_ascii=ascii_only)


def mark_json(rng: random.Random) -> str:
    detail = rng.choice([None, "no route", "é"])
    return json.dumps({"detail": detail, "reason": rng.choice(REASONS)}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def random_history(
    seed: int, revisions: int = 40, max_records: int = 6, weird: float = 0.12, tombstones: bool = True
) -> List[List[MutationRecord]]:
    """``revisions`` revisions of 1 to ``max_records`` records each, from ``seed``. ``weird``: the chance a record is one
    the server would not write."""
    rng = random.Random(seed)
    ascii_only = rng.random() < 0.5
    next_stmt = [1]
    live: Dict[str, Tuple[str, str, str, Optional[str]]] = {}
    ever: List[str] = []
    out: List[List[MutationRecord]] = []

    def node() -> str:
        return rng.choice(NODES)

    def graph() -> Optional[str]:
        return rng.choice(GRAPHS)

    def stmt_id(weird_ok: bool = True) -> str:
        if live and not (weird_ok and rng.random() < weird):
            return rng.choice(sorted(live))
        if ever and rng.random() < 0.5:
            return rng.choice(ever)
        return str(next_stmt[0] + 1000)

    for seq in range(1, revisions + 1):
        recs: List[MutationRecord] = []
        for _ in range(rng.randint(1, max_records)):
            ordinal = len(recs) + 1

            def add(op, kind, eid, attr="", prior=None, new=None, g=None, flags=None):
                recs.append(
                    MutationRecord(seq, ordinal, op, kind, eid, attr, prior, new, g, list(flags or []))
                )

            roll = rng.random()
            g = graph()
            nid = node()
            if roll < 0.10:
                add("create_node", "node", nid, "", None, "", g)
            elif roll < 0.15:
                add("delete_node", "node", nid, "", "{}", None, g)
            elif roll < 0.25:
                add("add_label", "node", nid, rng.choice(LABELS), None, "", g)
            elif roll < 0.29:
                add("remove_label", "node", nid, rng.choice(LABELS), "", None, g)
            elif roll < 0.42:
                add("set_prop", "node", nid, rng.choice(KEYS), None, rng.choice(VALUES), g)
            elif roll < 0.46:
                add("remove_prop", "node", nid, rng.choice(KEYS), "x", None, g)
            elif roll < 0.51:
                # a node, its label set or one property could not be read
                attr = rng.choice(["", "labels", "prop:" + rng.choice(KEYS)])
                add("mark_unreadable", "node", nid, attr, None, mark_json(rng), g)
            elif roll < 0.63:
                s, p, o, rg = node(), rng.choice(PREDICATES), node(), graph()
                if live and rng.random() < 0.3:
                    # a second statement at the tuple of a live one (parallel edges, spec 234; qualifiers told them apart)
                    s, p, o, rg = live[rng.choice(sorted(live))]
                sid = str(next_stmt[0])
                next_stmt[0] += 1
                if rng.random() < weird:
                    sid = stmt_id()
                live[sid] = (s, p, o, rg)
                ever.append(sid)
                add("create_rel", "rel", sid, "", None, tuple_json(s, p, o, rg, ascii_only), rg)
            elif roll < 0.68:
                sid = stmt_id()
                if rng.random() < 0.25 and live:
                    t = live[rng.choice(sorted(live))]
                    add("delete_rel", "rel", tuple_json(*t, ascii_only), "", None, None, t[3])
                else:
                    t = live.pop(sid, None)
                    add("delete_rel", "rel", sid, "", "{}", None, t[3] if t else None)
            elif roll < 0.76:
                add("set_qual", "rel", stmt_id(), rng.choice(KEYS), None, rng.choice(VALUES))
            elif roll < 0.79:
                add("remove_qual", "rel", stmt_id(), rng.choice(KEYS), "x", None)
            elif roll < 0.86:
                # a relationship, or one qualifier, could not be read
                form = rng.random()
                if form < 0.35:
                    add("mark_unreadable", "rel", stmt_id(), "qual:" + rng.choice(KEYS), None, mark_json(rng))
                elif form < 0.65:
                    sid = stmt_id(weird_ok=False)
                    t = live.pop(sid, None)
                    prior = tuple_json(*t, ascii_only) if t else None
                    add("mark_unreadable", "rel", sid, "", prior, mark_json(rng), t[3] if t else None)
                else:
                    t = (node(), rng.choice(PREDICATES), node(), graph())
                    add("mark_unreadable", "rel", tuple_json(*t, ascii_only), "", None, mark_json(rng), t[3])
            elif roll < 0.90:
                # a write to a temporal edge is no state of this model
                add("create_temporal_edge", "temporal_edge", "a|R|b@1", "", None, tuple_json("a", "R", "b", None, True))
            elif roll < 0.93:
                add("redact", "revision", str(rng.randint(1, seq)), "", None, "3", None, ["redaction"])
            elif tombstones and seq > 1 and roll < 0.99:
                recs.append(
                    MutationRecord(
                        seq, ordinal, "redacted", "node", "", "", None, None, None, [],
                        digest="%064x" % rng.getrandbits(256), redacted_op="set_prop",
                    )
                )
            else:
                add("set_prop", "node", nid, rng.choice(KEYS), None, rng.choice(VALUES), g)
        out.append(recs)
    return out


def flat(history: List[List[MutationRecord]]) -> List[MutationRecord]:
    return [r for rev in history for r in rev]


def os_fields(r: MutationRecord) -> Dict[str, Any]:
    """A record as the ledger stores it: ``^IVG.Ledger("rec", seq, ordinal) = $LB(op, kind, id, attr, priorEnc, newEnc,
    graph, flags)`` (a null is ``"N"``, a string ``"S"`` and its text); a tombstone ``$LB("redacted", digest, flags, op,
    kind)``."""
    if r.redacted:
        return {"list": ["redacted", r.digest or "", ",".join(r.flags), r.redacted_op or "", r.entity_kind]}
    enc = lambda v: "N" if v is None else "S" + v  # noqa: E731
    return {
        "list": [r.op, r.entity_kind, r.entity_id, r.attr, enc(r.prior), enc(r.new), r.graph or "", ",".join(r.flags)]
    }
