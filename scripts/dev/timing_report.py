#!/usr/bin/env python3
"""Per-file table from an IVG_TIMING_LOG (tests/timing_log.py): seconds, share, outcomes. Safe to run mid-run.

usage: timing_report.py LOG [--top N]       exit 2 when the log is missing or holds no rows.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict


def load(path: str) -> list[dict]:
    rows = []
    with open(path) as fh:
        for line in fh:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue  # a line still being written when the log is read mid-run
    return rows


def summarize(rows: list[dict]) -> list[dict]:
    files: dict[str, dict] = defaultdict(lambda: {"seconds": 0.0, "passed": 0, "failed": 0, "skipped": 0})
    for r in rows:
        f = files[r["nodeid"].split("::", 1)[0]]
        f["seconds"] += r["duration"]
        # a test counts once: by its call phase, or by setup when setup failed or skipped it
        if r["when"] == "call" or (r["when"] == "setup" and r["outcome"] != "passed"):
            f[r["outcome"] if r["outcome"] in ("passed", "failed", "skipped") else "failed"] += 1
        elif r["when"] == "teardown" and r["outcome"] == "failed":
            f["failed"] += 1
    return sorted(({"file": k, **v} for k, v in files.items()), key=lambda d: -d["seconds"])


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--top", type=int, default=0)
    args = ap.parse_args(argv)
    try:
        rows = load(args.log)
    except OSError as exc:
        print(f"timing_report: {exc}", file=sys.stderr)
        return 2
    if not rows:
        print("timing_report: no rows in the log", file=sys.stderr)
        return 2
    table = summarize(rows)
    total = sum(d["seconds"] for d in table)
    for d in table[: args.top or None]:
        share = 100.0 * d["seconds"] / total if total else 0.0
        print(f"{d['file']:<70} {d['seconds']:>9.1f}s {share:>5.0f}%  "
              f"{d['passed']} passed {d['failed']} failed {d['skipped']} skipped")
    print(f"{'TOTAL (sum of phases, not wall time under xdist)':<70} {total:>9.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
