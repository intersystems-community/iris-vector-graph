"""The spec 266 e2e helpers name their gate group's namespace when called, not when first imported.

The gate sets a group's variable only while that group's files run. A file from another group (the as-of filter file,
group fm266, imports typed266_us4) can import a helper first, and a helper that kept the import-time value then
connected every later caller to the empty namespace (T080b: 603 errors, "invalid namespace: non-empty string required").
"""

import importlib
import sys
import types

import pytest

HELPERS = [
    ("tests.e2e.typed266_us2", "IVG_NS_IVG470U2"),
    ("tests.e2e.typed266_us4", "IVG_NS_IVG470U4"),
    ("tests.e2e.typed266_us5", "IVG_NS_IVG470U5"),
]


class _Recorder:
    def __init__(self):
        self.calls = []

    def connect(self, host, port, ns, user, password):
        self.calls.append(ns)
        return ("conn", ns)

    def createIRIS(self, conn):
        return ("native", conn)


class _Engine:
    def __init__(self, conn, **kw):
        self.conn = conn
        self.namespace = kw["namespace"]


@pytest.fixture
def fake_iris(monkeypatch):
    rec = _Recorder()
    mod = types.ModuleType("iris")
    mod.connect = rec.connect
    mod.createIRIS = rec.createIRIS
    monkeypatch.setitem(sys.modules, "iris", mod)
    import iris_vector_graph

    monkeypatch.setattr(iris_vector_graph, "IRISGraphEngine", _Engine)
    return rec


def _import_with_var_unset(monkeypatch, name, var):
    monkeypatch.delenv(var, raising=False)
    monkeypatch.delitem(sys.modules, name, raising=False)
    return importlib.import_module(name)


@pytest.mark.parametrize("name,var", HELPERS, ids=[h[0].rsplit(".", 1)[1] for h in HELPERS])
def test_imported_before_its_group_runs_it_connects_to_the_group_namespace(monkeypatch, fake_iris, name, var):
    helper = _import_with_var_unset(monkeypatch, name, var)
    monkeypatch.setenv(var, "IVG470ZZGROUP")

    assert helper.NS == "IVG470ZZGROUP"
    helper.connect()
    assert fake_iris.calls == ["IVG470ZZGROUP"]
    if hasattr(helper, "engine"):
        assert helper.engine("c").namespace == "IVG470ZZGROUP"


def test_us4_world_imported_before_its_group_runs_opens_the_group_namespace(monkeypatch, fake_iris):
    u4 = _import_with_var_unset(monkeypatch, "tests.e2e.typed266_us4", "IVG_NS_IVG470U4")
    monkeypatch.setenv("IVG_NS_IVG470U4", "IVG470ZZU4")

    world = u4.World("p")
    assert fake_iris.calls == ["IVG470ZZU4"]
    assert world.engine.namespace == "IVG470ZZU4"


def test_us4_an_explicit_namespace_still_wins(monkeypatch, fake_iris):
    u4 = _import_with_var_unset(monkeypatch, "tests.e2e.typed266_us4", "IVG_NS_IVG470U4")
    monkeypatch.setenv("IVG_NS_IVG470U4", "IVG470ZZU4")

    world = u4.World("p", ns="IVG470ZZTFM")
    u4.connect("IVG470ZZTFM")
    assert fake_iris.calls == ["IVG470ZZTFM", "IVG470ZZTFM"]
    assert world.engine.namespace == "IVG470ZZTFM"
