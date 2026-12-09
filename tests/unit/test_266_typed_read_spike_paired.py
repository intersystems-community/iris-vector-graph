"""Spec 266 SC-005: the typed-read gate's paired statistic.

Each run index executes the off arm and the on arm next to each other (off first on even runs, on first on odd ones),
so a slow minute on the host slows both. The paired statistic divides each run's on time by its own off time and
bootstraps the median of those ratios; drift across runs that moves both arms alike leaves it unchanged, where it
widens the two arms' separate spreads. The gate stores every execution in order with the host's 1-minute load
average before and after it, and marks a run noisy when the load passes the limit.
"""

from __future__ import annotations

import pytest

from scripts.bench import typed_read_spike as spike


def _sequence(pairs):
    """(off seconds, on seconds) per run index -> the execution-order records the gate stores."""
    seq = []
    for k, (off, on) in enumerate(pairs):
        arms = [("off", off), ("on", on)]
        for arm, s in arms[::-1] if k % 2 else arms:
            seq.append({"arm": arm, "s": s, "run": k, "load_before": 1.0, "load_after": 1.0, "noisy": False})
    return seq


def test_pairs_are_taken_per_run_index_whatever_the_order():
    seq = _sequence([(1.0, 1.1), (2.0, 1.8), (0.5, 0.5)])
    assert [r["arm"] for r in seq] == ["off", "on", "on", "off", "off", "on"]
    assert spike.paired_ratios(seq) == pytest.approx([1.1, 0.9, 1.0])


def test_drift_that_moves_both_arms_alike_leaves_the_paired_answer_exact():
    # each pair costs 5% more on; the host slows 3x across the runs
    pairs = [(1.0 * f, 1.05 * f) for f in (1, 3, 1.5, 2.7, 1.2, 2.2, 1.1, 3, 1.4, 2.5)]
    got = spike.paired_bootstrap(spike.paired_ratios(_sequence(pairs)), seed=266)
    assert got["median"] == pytest.approx(0.05)
    assert got["ci"] == pytest.approx([0.05, 0.05])
    assert got["n"] == 10


def test_the_bootstrap_ci_is_fixed_by_its_seed_and_brackets_the_median():
    ratios = [1.00, 1.02, 1.04, 1.06, 1.08, 1.10, 1.03, 1.05, 1.07, 1.01, 1.09]
    a = spike.paired_bootstrap(ratios, seed=266)
    assert a == spike.paired_bootstrap(ratios, seed=266)
    assert a["median"] == pytest.approx(0.05)
    lo, hi = a["ci"]
    assert 0.0 <= lo < 0.05 < hi <= 0.10
    # a median of 11 resampled ratios is one of the ratios, so each bound is one of them
    assert {round(lo + 1, 6), round(hi + 1, 6)} <= {round(r, 6) for r in ratios}


def test_noisy_pairs_can_be_left_out():
    seq = _sequence([(1.0, 1.5), (1.0, 1.0), (1.0, 1.0)])
    for r in seq:
        if r["run"] == 0:
            r["noisy"] = True
    assert spike.paired_ratios(seq) == pytest.approx([1.5, 1.0, 1.0])
    assert spike.paired_ratios(seq, quiet_only=True) == pytest.approx([1.0, 1.0])


@pytest.mark.parametrize("before, after, noisy", [(3.0, 4.0, False), (16.0, 16.0, False), (17.0, 2.0, True),
                                                  (2.0, 16.5, True)])
def test_a_run_is_noisy_when_the_load_passes_the_limit_before_or_after_it(before, after, noisy):
    assert spike.is_noisy(before, after, 16.0) is noisy


def test_the_command_line_takes_a_noisy_load_limit():
    assert spike.parse_args([]).noisy_load == 16.0
    assert spike.parse_args(["--noisy-load", "12"]).noisy_load == 12.0
