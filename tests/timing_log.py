"""4.8.0: IVG_TIMING_LOG=<file>: one JSON line per test phase, appended as each finishes (readable mid-run, xdist-safe).

    {"t": <epoch seconds at the end of the phase>, "nodeid": ..., "when": "setup|call|teardown", "outcome": ...,
     "duration": <seconds>, "worker": "gw0"|"master", "pid": ...}

`--durations` and `--junitxml` are written at the end of a run; this is written during it. scripts/dev/timing_report.py
sums it per file. Each line is one `os.write` on an O_APPEND descriptor, so workers do not interleave within a line.
"""

from __future__ import annotations

import json
import os
import time


class TimingLog:
    def __init__(self, path: str):
        self.fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        self.worker = os.environ.get("PYTEST_XDIST_WORKER", "master")

    def pytest_runtest_logreport(self, report):
        row = {"t": round(time.time(), 3), "nodeid": report.nodeid, "when": report.when, "outcome": report.outcome,
               "duration": round(report.duration, 4), "worker": self.worker, "pid": os.getpid()}
        os.write(self.fd, (json.dumps(row) + "\n").encode())

    def pytest_unconfigure(self, config):
        os.close(self.fd)


def register(config) -> None:
    path = os.environ.get("IVG_TIMING_LOG")
    # the xdist controller re-fires every worker report; the worker already logged it, so log in workers and solo runs
    if getattr(config.option, "numprocesses", None) and "PYTEST_XDIST_WORKER" not in os.environ:
        return
    if path and not config.pluginmanager.has_plugin("ivg-timing-log"):
        config.pluginmanager.register(TimingLog(path), "ivg-timing-log")
