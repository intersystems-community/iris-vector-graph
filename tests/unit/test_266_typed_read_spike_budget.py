"""Spec 266 SC-005: the typed-read gate's budget depends on who runs it.

A caller holding %All passes each typed reader's privilege check at once, so its typed reads must stay within 5% of
the untyped ones; any other caller pays the check's cached pass on every value and gets 15% (spec.md SC-005). The
budget comes from the caller's own $Roles, which the gate records with the result, unless `--budget` names one.
"""

from __future__ import annotations

import pytest

from scripts.bench import typed_read_spike as spike


@pytest.mark.parametrize("roles, budget", [
    ("%All", 0.05),
    ("%All,%Developer", 0.05),
    ("%Developer,%All", 0.05),
    ("IVG470R1_T266B_ROLE", 0.15),
    ("", 0.15),
    ("%AllX,%All_Readers", 0.15),  # a role named like %All is not %All
])
def test_the_budget_follows_the_callers_roles(roles, budget):
    assert spike.budget_for(roles) == budget


def test_an_override_wins_whatever_the_roles():
    assert spike.budget_for("%All", 0.1) == 0.1
    assert spike.budget_for("R", 0.02) == 0.02


def test_a_shape_passes_at_its_budget_and_fails_past_it():
    assert spike.passes(0.149, 0.15) and spike.passes(0.15, 0.15) and not spike.passes(0.1501, 0.15)
    assert spike.passes(-0.2, 0.05) and not spike.passes(0.051, 0.05)


def test_the_command_line_takes_a_budget():
    args = spike.parse_args(["--budget", "0.15", "--runs", "3"])
    assert args.budget == 0.15 and args.runs == 3
    assert spike.parse_args([]).budget is None


class _OldBuild:
    """A namespace deployed from a build before CallerRoles (the 9ebdb544 floor)."""

    def classMethodValue(self, cls, method):
        raise RuntimeError("<METHOD DOES NOT EXIST> *CallerRoles,Graph.KG.Cypher.TypedProps")


class _NewBuild:
    def classMethodValue(self, cls, method):
        assert (cls, method) == ("Graph.KG.Cypher.TypedProps", "CallerRoles")
        return "%All"


def test_roles_are_unknown_on_a_build_without_caller_roles_and_then_the_budget_must_be_given():
    assert spike.caller_roles(_NewBuild()) == "%All"
    assert spike.caller_roles(_OldBuild()) is None
    assert spike.budget_for(None, 0.05) == 0.05
    with pytest.raises(SystemExit, match="--budget"):
        spike.budget_for(None)


def test_any_other_error_reading_the_roles_is_raised():
    class Broken:
        def classMethodValue(self, cls, method):
            raise RuntimeError("<PROTECT>")

    with pytest.raises(RuntimeError, match="PROTECT"):
        spike.caller_roles(Broken())
