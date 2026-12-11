"""Spec 266: after ``initialize_schema()`` an engine's typed switch is the namespace's ``^IVG.Typed("on")``.

The setup step that installs typed storage (``_install_typed_storage``) can fail for a reason that passes: a lock
timeout on the trigger DDL, a class that does not run yet. Before, the engine took that step's answer as its switch, so
an engine on a namespace that already stores typed values read and wrote as 4.8.0 for the rest of its life: values
without their markers, numbers read back as text, and nothing said so. The engine now asks the namespace, and a typed
namespace whose install step failed is an ERROR naming the step's reason.
"""

from __future__ import annotations

import logging

import pytest

from iris_vector_graph.engine import IRISGraphEngine


class _Native:
    def __init__(self, on):
        self.on, self.gets = on, []

    def get(self, *ref):
        self.gets.append(ref)
        return self.on


def _engine(on, cached=None):
    eng = IRISGraphEngine.__new__(IRISGraphEngine)
    nat = _Native(on)
    eng.__dict__["_iris_obj"] = lambda: nat
    if cached is not None:
        eng.__dict__["_typed_on"] = cached
    return eng, nat


@pytest.mark.parametrize("on, typed", [("1", True), (1, True), ("", False), (None, False)])
def test_the_switch_after_a_good_install_is_the_namespaces(on, typed, caplog):
    eng, nat = _engine(on, cached=not typed)  # a stale answer from before setup is not kept
    with caplog.at_level(logging.WARNING, logger="iris_vector_graph"):
        eng._adopt_typed_state({"on": typed, "step": "installed" if typed else "not installed"})
    assert eng._typed_storage is typed
    assert nat.gets == [("^IVG.Typed", "on")]
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_a_failed_install_on_a_typed_namespace_keeps_it_typed_and_says_so(caplog):
    eng, _nat = _engine("1", cached=True)
    with caplog.at_level(logging.WARNING, logger="iris_vector_graph"):
        eng._adopt_typed_state({"on": False, "error": "[SQLCODE: <-110>:<Lock contention>]", "step": "not installed"})
    assert eng._typed_storage is True  # the namespace stores typed values: this engine reads and writes them
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1, caplog.records
    assert "-110" in errors[0].getMessage() and "initialize_schema()" in errors[0].getMessage()


def test_a_failed_install_on_an_untyped_namespace_is_untyped_and_no_error(caplog):
    eng, _nat = _engine("", cached=None)
    with caplog.at_level(logging.WARNING, logger="iris_vector_graph"):
        eng._adopt_typed_state({"on": False, "error": "TypedStore does not run", "step": "not installed"})
    assert eng._typed_storage is False
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_an_install_that_says_on_while_the_namespace_says_off_is_an_error(caplog):
    eng, _nat = _engine("", cached=None)
    with caplog.at_level(logging.WARNING, logger="iris_vector_graph"):
        eng._adopt_typed_state({"on": True, "step": "installed"})
    assert eng._typed_storage is False
    assert [r for r in caplog.records if r.levelno >= logging.ERROR]
