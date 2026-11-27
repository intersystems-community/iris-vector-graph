"""4.8.0: two xdist workers cannot see each other's data.

Run serially (no xdist, or `-n 1`) each case checks the connection is in the namespace the run names. Run under
scripts/dev/e2e_parallel.sh (`-n N`, per-worker namespaces) every case, one per work unit and scheduled first
(tests/xdist_ivg.py, `_SPLIT`), writes a node of its own into its worker's namespace, publishes where it did so, waits
for another worker's, and then proves both directions over live SQL:

- its own node is in its namespace and the other worker's is not;
- the other worker's node is in the other worker's namespace (a positive control: absence here means something) and
  this worker's node is not.

A run with two or more workers where no case ever met another worker's namespace fails: it would pass for the
wrong reason, with the isolation unproven.
"""

from __future__ import annotations

import json
import os
import time
import uuid

import pytest

from tests import xdist_ivg

pytestmark = pytest.mark.e2e

CASES = [f"w{i}" for i in range(12)]
WAIT_SECONDS = int(os.environ.get("IVG_ISOLATION_WAIT", "300"))  # a known-bad run shortens it


def _count(conn, node_id: str) -> int:
    cur = conn.cursor()
    try:
        cur.execute("SELECT COUNT(*) FROM Graph_KG.nodes WHERE node_id = ?", [node_id])
        return int(cur.fetchone()[0])
    finally:
        cur.close()


def _connect(like, namespace: str):
    import iris

    return iris.connect(hostname=like.hostname, port=like.port, namespace=namespace, username="_SYSTEM", password="SYS")


@pytest.fixture(scope="session")
def rendezvous(tmp_path_factory):
    # the run's directory, shared by every worker and by no other run (xdist's run uid names it)
    run = os.environ.get("PYTEST_XDIST_TESTRUNUID", "serial")
    d = tmp_path_factory.getbasetemp().parent / f"ivg480_isolation_{run}"
    d.mkdir(exist_ok=True)
    return d


@pytest.mark.parametrize("case", CASES)
def test_a_worker_sees_only_its_own_namespace(case, iris_connection, rendezvous):
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if not worker:  # a run without xdist: the connection is in the namespace the run names, and nothing else to prove
        assert iris_connection.namespace.upper() == os.environ.get("IVG_NAMESPACE", "USER").upper()
        return
    own = xdist_ivg.worker_namespace(os.environ)
    assert own is not None, "an xdist worker without per-worker namespaces must have been refused at connect"
    assert iris_connection.namespace.upper() == own, (iris_connection.namespace, own)

    from iris_vector_graph import IRISGraphEngine

    node = f"iso480:{worker}:{case}:{uuid.uuid4().hex[:8]}"
    IRISGraphEngine(iris_connection).create_node(node, labels=["Iso480"])
    iris_connection.commit()
    assert _count(iris_connection, node) == 1
    (rendezvous / f"{worker}-{case}.json").write_text(json.dumps({"worker": worker, "namespace": own, "node": node}))

    deadline = time.monotonic() + WAIT_SECONDS
    others = []
    while time.monotonic() < deadline:
        others = [json.loads(p.read_text()) for p in rendezvous.glob("*.json")]
        others = [o for o in others if o["namespace"] != own]
        if others:
            break
        time.sleep(1)
    if not others:
        count = int(os.environ.get("PYTEST_XDIST_WORKER_COUNT", "1"))
        assert count < 2, (f"{worker} ({own}) never met another worker's namespace in {WAIT_SECONDS}s with {count} "
                           "workers: the isolation is unproven")
        return  # one worker: nothing to isolate from

    for other in others:
        assert other["namespace"] != own
        witness = _connect(iris_connection, other["namespace"])
        try:
            assert _count(witness, other["node"]) == 1, f"{other['node']} is not in its own namespace {other['namespace']}"
            assert _count(witness, node) == 0, f"{node} (written in {own}) is visible in {other['namespace']}"
        finally:
            witness.close()
        assert _count(iris_connection, other["node"]) == 0, f"{other['node']} (written in {other['namespace']}) is visible in {own}"
        assert _count(iris_connection, node) == 1
