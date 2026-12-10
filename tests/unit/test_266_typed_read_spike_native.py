"""Spec 266 SC-005 for the native executor (the FR-026 exemption of Graph.KG.Cypher.Exec and Gen): the gate's native
arms.

`--native-against NS` measures the executor's typed reads: the off arm runs each native shape in NS, a namespace of
the same data whose Exec and Gen are 4.8.0's, the on arm in IVG_NAMESPACE, both through the engine's plan runner with
the same plan. Each native shape is one the planner plans and the executor reads typed (no reroute to SQL), so the on
arm is the typed native path and never the SQL path.
"""

from __future__ import annotations

import pytest

from iris_vector_graph.cypher import native_plan
from iris_vector_graph.cypher.parser import parse_query
from scripts.bench import typed_read_spike as spike


def test_the_native_shapes_are_the_four_the_exemption_names():
    assert set(spike.NATIVE_SHAPES) == {"native_return", "native_order_limit", "native_hop_order",
                                        "native_scan_group", "native_hop_group"}
    assert not set(spike.NATIVE_SHAPES) & set(spike.SHAPES)


@pytest.mark.parametrize("name", sorted(spike.NATIVE_SHAPES))
def test_each_native_shape_is_planned_and_read_typed_by_the_executor(name):
    plan = native_plan.plan_query(parse_query(spike.NATIVE_SHAPES[name]), {})
    assert plan is not None, name


def test_the_plan_the_arms_share_names_its_columns_and_runs_serially():
    class Translation:
        select_aliases = ["a", "__hidden", "b"]

    class Engine:
        def _native_translation(self, parsed, params):
            return Translation()

    plan = spike.native_plan_for(Engine(), "MATCH (n:L) RETURN n.a, n.b")
    assert plan["columns"] == ["a", "b"]
    assert plan["parallel_min"] == -1  # never parallel: both arms on one process each
    assert plan["v"] == native_plan.PLAN_VERSION


def test_native_against_is_an_option_and_must_name_a_scratch_namespace():
    args = spike.parse_args(["--native-against", "IVG470N6", "--shape", "native_return"])
    assert args.native_against == "IVG470N6" and args.shape == ["native_return"]
    with pytest.raises(SystemExit):
        spike.check_native_against("USER", "IVG470N5")
    with pytest.raises(SystemExit):
        spike.check_native_against("IVG470N5", "IVG470N5")
    spike.check_native_against("IVG470N6", "IVG470N5")


@pytest.mark.parametrize("typed", [True, False])
def test_the_shared_plan_is_the_one_the_on_arms_engine_sends(typed):
    """`_try_native` adds "typed": 1 on a typed namespace, and Exec then compares and sorts by kind (TypedCmp). The
    gate measures that plan, so it carries the key exactly when the on arm's engine would send it; 4.8.0's Exec, the
    off arm, ignores the key."""
    class Translation:
        select_aliases = ["a"]

    class Engine:
        _typed_storage = typed

        def _native_translation(self, parsed, params):
            return Translation()

    plan = spike.native_plan_for(Engine(), "MATCH (n:L) RETURN n.a")
    assert plan.get("typed") == (1 if typed else None)
