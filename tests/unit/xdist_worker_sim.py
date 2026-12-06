"""A pytest plugin (`-p tests.unit.xdist_worker_sim`): collect with the gate's namespaces on and no IRIS reached.

IVG_SIM_ROLE=worker collects as pytest-xdist worker gw0 would (PYTEST_XDIST_WORKER and IVG_XDIST_NAMESPACES=1 set by
the caller); IVG_SIM_ROLE=solo as the serial gate does. tests/unit/test_490_worker_namespaces_pass_skip_checks.py runs
`pytest --collect-only tests/e2e` both ways and compares what this writes to IVG_SIM_OUT: one JSON line per collected
item whose skip mark is in force (its condition evaluated true at import, under the namespace variables the gate gave
its module), and per module skipped at import.
"""

from __future__ import annotations

import json
import os

import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    if os.environ.get("IVG_SIM_ROLE") != "worker":
        return
    config.workerinput = {"workerid": os.environ.get("PYTEST_XDIST_WORKER", "gw0")}  # what xdist gives a worker


def pytest_sessionstart(session):
    plan = session.config.pluginmanager.get_plugin("ivg-gate-namespaces")
    want = os.environ.get("IVG_SIM_ROLE")
    assert plan is not None and plan.role == want, (want, plan and plan.role)
    plan._on = True  # the container is out of reach here; the names the gate hands out are what is checked


def _write(rec):
    with open(os.environ["IVG_SIM_OUT"], "a") as fh:
        fh.write(json.dumps(rec) + "\n")


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(session, config, items):
    for item in items:
        for mark in item.iter_markers("skipif"):
            cond = mark.args[0] if mark.args else mark.kwargs.get("condition")
            if isinstance(cond, bool) and cond:
                _write({"nodeid": item.nodeid, "reason": str(mark.kwargs.get("reason", ""))})
        for mark in item.iter_markers("skip"):
            _write({"nodeid": item.nodeid, "reason": str(mark.kwargs.get("reason", mark.args[0] if mark.args else ""))})


def pytest_collectreport(report):
    if report.skipped:
        _write({"nodeid": report.nodeid, "reason": str(report.longrepr)})
