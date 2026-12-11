"""The typed-state probe (tests/typed_probe.py): after each live test it reads the namespace's typed state and records
the test after which the state changed, and the state at each failed test, so a test that turns typed storage off (or
leaves the fingerprints apart) is named in the log instead of the tests after it failing with untyped answers."""

from __future__ import annotations

from tests import typed_probe as tp


class _Native:
    def __init__(self, values):
        self.values = dict(values)

    def get(self, *ref):
        v = self.values.get(ref)
        if isinstance(v, Exception):
            raise v
        return v


def _good():
    return _Native({("^IVG.Typed", "on"): 1, ("^IVG.Typed", "fingerprint"): "fp1", ("^IVG.Deploy", "fingerprint"): "fp1"})


def test_a_typed_namespace_reads_good():
    s = tp.read_state(_good())
    assert s.good and s.on == "1" and s.text() == "on=1 typed_fp=fp1 deploy_fp=fp1"


def test_off_or_fingerprints_apart_is_not_good():
    off = _good()
    off.values[("^IVG.Typed", "on")] = None
    assert not tp.read_state(off).good
    apart = _good()
    apart.values[("^IVG.Deploy", "fingerprint")] = "fp2"
    assert not tp.read_state(apart).good


def test_a_read_that_fails_is_recorded_not_hidden():
    bad = _good()
    bad.values[("^IVG.Typed", "on")] = RuntimeError("<PROTECT>")
    s = tp.read_state(bad)
    assert not s.good and "RuntimeError: <PROTECT>" in s.text()


def test_the_probe_names_the_test_after_which_the_state_changed(tmp_path):
    lines = []
    p = tp.Probe(lines.append)
    good, off = tp.read_state(_good()), tp.State("", "fp1", "fp1", None)
    p.after_test("t1", good)  # the first reading only sets the baseline
    p.after_test("t2", good)
    p.after_test("t3", off)
    p.after_test("t4", off)
    p.after_test("t5", good)
    assert len(lines) == 2
    assert "CHANGED after t3" in lines[0] and "on=1" in lines[0] and "on= " in lines[0]
    assert "CHANGED after t5" in lines[1]


def test_a_failed_test_records_the_state_it_failed_in():
    lines = []
    p = tp.Probe(lines.append)
    p.failed("t9", tp.State("", "fp1", "fp1", None))
    assert lines == ["FAILED t9 in on= typed_fp=fp1 deploy_fp=fp1"]
