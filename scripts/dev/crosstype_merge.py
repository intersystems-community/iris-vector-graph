#!/usr/bin/env python3
"""Do the slices of tests/e2e/test_460_r308_crosstype_e2e.py add up to every case of every family and graph mode?

usage: crosstype_merge.py -n N [--mode M ...] [--family F ...] REPORT.json [REPORT.json ...]

Each slice k of N (IVG_R308_CT_SHARD=k/N) answers every N-th case and writes `crosstype-<family>-<mode>-<k>of<N>` to its
IVG_R308_REPORT with the number of cases it ran and what disagreed. A run is complete when, for every family and mode,
all N keys are there, their case counts sum to the cases the oracle has, and none holds a disagreement (or a known
wrong answer that now agrees). Prints each problem; exit 1 when there is one, 0 when there is none.
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path
from typing import Dict, List, Sequence

MODES = ("two", "one")


def problems(report: Dict[str, dict], n: int, family_counts: Dict[str, int], modes: Sequence[str] = MODES) -> List[str]:
    out: List[str] = []
    for mode in modes:
        for family, total in sorted(family_counts.items()):
            ran = 0
            for k in range(n):
                key = f"crosstype-{family}-{mode}-{k}of{n}"
                entry = report.get(key)
                if entry is None:
                    out.append(f"missing: {key} (that slice did not finish, or wrote to another report)")
                    continue
                ran += int(entry.get("cases", 0))
                if entry.get("disagreements"):
                    out.append(f"{key}: {len(entry['disagreements'])} case(s) disagree with the oracle")
                if entry.get("known_now_right"):
                    out.append(f"{key}: known-wrong cases now agree: {entry['known_now_right']}")
            if ran != total and all(f"crosstype-{family}-{mode}-{k}of{n}" in report for k in range(n)):
                out.append(f"{family}/{mode}: the {n} slices ran {ran} cases, the oracle has {total}")
    return out


def load(paths: Sequence[str]) -> Dict[str, dict]:
    merged: Dict[str, dict] = {}
    for p in paths:
        merged.update(json.loads(Path(p).read_text()))
    return merged


def main(argv: Sequence[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, required=True)
    ap.add_argument("--mode", action="append")
    ap.add_argument("--family", action="append")
    ap.add_argument("reports", nargs="+")
    args = ap.parse_args(argv)
    repo = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo))
    from tests.oracle import crosstype as ct

    counts = dict(collections.Counter(c.family for c in ct.all_cases()))
    if args.family:
        counts = {f: c for f, c in counts.items() if f in args.family}
    found = problems(load(args.reports), args.n, counts, tuple(args.mode or MODES))
    for p in found:
        print(p)
    if not found:
        total = sum(counts.values()) * len(args.mode or MODES)
        print(f"crosstype: {args.n} slices cover all {total} case runs ({sum(counts.values())} cases x "
              f"{len(args.mode or MODES)} graph modes), none disagrees")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
