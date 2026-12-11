"""A test-only probe of a namespace's spec 266 typed state, for finding a test that turns typed storage off.

After each live test, ``tests/conftest.py`` reads ``^IVG.Typed("on")``, ``^IVG.Typed("fingerprint")`` and
``^IVG.Deploy("fingerprint")`` on the session's dedicated Native API connection. The probe writes a line when the state
differs from the one after the test before ("CHANGED after <test>": that test, or something running beside it, changed
it) and a line for each failed test with the state it failed in. It only observes: it fails nothing.

Lines go to ``$IVG_TYPED_PROBE_LOG`` (a directory; default ``~/.cache/ivg-bench/typed-probe``), one file per xdist
worker (``<worker>.log``, ``main.log`` outside xdist). The probe is off unless ``IVG_TYPED_PROBE=1``.
"""

from __future__ import annotations

import datetime
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional


def enabled() -> bool:
    return os.environ.get("IVG_TYPED_PROBE", "") == "1"


@dataclass(frozen=True)
class State:
    on: str
    typed_fp: str
    deploy_fp: str
    error: Optional[str]

    @property
    def good(self) -> bool:
        """Typed storage on for the classes deployed (Graph.KG.TypedStore.Deployed)."""
        return self.error is None and self.on == "1" and self.typed_fp == self.deploy_fp

    def text(self) -> str:
        out = f"on={self.on} typed_fp={self.typed_fp} deploy_fp={self.deploy_fp}"
        return out if self.error is None else f"{out} read_error={self.error}"


def read_state(native) -> State:
    """The typed state the Native API handle ``native`` sees; a failed read is in ``error``, never dropped."""
    try:
        on = native.get("^IVG.Typed", "on")
        typed_fp = native.get("^IVG.Typed", "fingerprint")
        deploy_fp = native.get("^IVG.Deploy", "fingerprint")
    except Exception as exc:  # recorded in the probe's line
        return State("?", "?", "?", f"{type(exc).__name__}: {exc}")
    return State("" if on is None else str(on), "" if typed_fp is None else str(typed_fp),
                 "" if deploy_fp is None else str(deploy_fp), None)


class Probe:
    """Remembers the state after the last test; ``write`` takes one line."""

    def __init__(self, write: Callable[[str], None]):
        self._write = write
        self._last: Optional[State] = None

    def after_test(self, nodeid: str, state: State) -> None:
        if self._last is not None and state != self._last:
            self._write(f"CHANGED after {nodeid}: {self._last.text()} -> {state.text()}")
        self._last = state

    def failed(self, nodeid: str, state: State) -> None:
        self._write(f"FAILED {nodeid} in {state.text()}")


def file_writer() -> Callable[[str], None]:
    """Append timestamped lines to this worker's probe log."""
    folder = Path(os.environ.get("IVG_TYPED_PROBE_LOG", "") or Path.home() / ".cache" / "ivg-bench" / "typed-probe")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{os.environ.get('PYTEST_XDIST_WORKER', 'main')}.log"

    def write(line: str) -> None:
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {line}\n")

    return write
