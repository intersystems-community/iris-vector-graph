"""GraphLedger — thin Python client over Graph.KG.Ledger (spec 213, R3/R6).

The server method owns the transaction; this module serializes changesets,
stages large payloads, maps wire errors to exceptions, logs outcomes, and
exposes history/diff/reconstruction/verification built on ``replay``.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from .changeset import Changeset
from .shapes import SHAPE_LABEL
from .observation import Observation, from_columns
from .errors import (
    LedgerError,
    LedgerNotSealedError,
    LedgerTransactionOpenError,
    LedgerVerificationReadError,
    RedactionInProgressError,
    ShapesRegisteredError,
    UnknownRevisionError,
    from_commit_error,
)

logger = logging.getLogger("iris_vector_graph.ledger")

LEDGER_CLASS = "Graph.KG.Ledger"
#: Spec 266: the entry a changeset commits at on a namespace with typed storage on. Graph.KG.Ledger keeps 4.8.0's
#: bodies (FR-026), so this class, new in 4.9.0, applies the typed ops (Graph.KG.TypedLedgerApply).
TYPED_LEDGER_CLASS = "Graph.KG.TypedLedger"
REDACT_CLASS = "Graph.KG.LedgerRedact"
#: Spec 266: the redaction a namespace with typed storage on runs; its tombstones drop the type flags, and
#: Graph.KG.LedgerRedact keeps its 4.8.0 body (FR-026).
TYPED_REDACT_CLASS = "Graph.KG.TypedLedgerRedact"
CHAIN_CLASS = "Graph.KG.LedgerChain"
SHAPELOG_CLASS = "Graph.KG.LedgerShapeLog"
CHAIN_PAGE = 200
CHUNK_CHARS = 1_000_000
RECORD_PAGE = 5_000


# --------------------------------------------------------------------------- #
# value objects
# --------------------------------------------------------------------------- #


@dataclass
class RevisionInfo:
    seq: int
    revision_id: str
    parent_id: Optional[str]
    kind: str
    actor: str
    actor_type: str
    conn_user: str
    committed_ms: int
    message: Optional[str] = None
    source: Optional[Dict[str, Any]] = None
    correlation_id: Optional[str] = None
    idempotency_key: Optional[str] = None
    op_count: int = 0
    #: Spec 265: the revision's hash in the chain; None for a revision of a ledger not yet sealed, and for a revision
    #: read through SQL (history, get_revision), which does not carry it. ``ledger.anchor()`` and ``verify()`` read it.
    chain_hash: Optional[str] = None
    #: Spec 265 FR-009: the state root recorded with the revision (docs/ledger-state-root.md); None when none was
    #: recorded, and for a revision read through SQL, which does not carry it.
    state_root: Optional[str] = None
    #: Spec 265 story 8: where the recorded state was read from; None when none was recorded (never defaulted from
    #: the committing connection) and after a redaction cleared the revision's metadata.
    observation: Optional[Observation] = None

    @classmethod
    def from_wire(cls, d: Dict[str, Any]) -> "RevisionInfo":
        src = d.get("source")
        if isinstance(src, str) and src:
            try:
                src = json.loads(src)
            except Exception:
                src = {"raw": src}
        return cls(
            seq=int(d["seq"]),
            revision_id=str(d["revision_id"]),
            parent_id=(d.get("parent_id") or None),
            kind=str(d.get("kind", "changeset")),
            actor=str(d.get("actor", "")),
            actor_type=str(d.get("actor_type", "")),
            conn_user=str(d.get("conn_user", "")),
            committed_ms=int(d.get("committed_ms") or 0),
            message=d.get("message") or None,
            source=src or None,
            correlation_id=d.get("correlation_id") or None,
            idempotency_key=d.get("idempotency_key") or None,
            op_count=int(d.get("op_count") or 0),
            chain_hash=(d.get("chain_hash") or None),
            state_root=(d.get("state_root") or None),
            observation=_observation_of(d),
        )


def _observation_of(d: Dict[str, Any]) -> Optional[Observation]:
    """The observation of a revision as the server (``observation`` object) or SQL (``obs_*`` columns) gave it."""
    if "observation" in d:
        wire = d["observation"]
        return Observation.from_wire(wire) if wire else None
    return from_columns(d.get("obs_instance"), d.get("obs_connection"), d.get("obs_read_ms"))


@dataclass
class SealResult:
    """What :meth:`GraphLedger.seal` did (spec 265 FR-006).

    ``created`` is False when the ledger needed no seal: it was enabled on 4.8.0 or later, or was sealed before.
    ``sealed_through`` is the last revision whose hash was computed after the fact; the chain is original from
    ``seal_seq`` on. Both are None for a ledger that never needed one.
    """

    created: bool
    sealed_through: Optional[int]
    seal_seq: Optional[int]
    revision: Optional[RevisionInfo]


@dataclass
class CommitResult:
    """Result of a successful :meth:`GraphLedger.commit` call.

    Attributes:
        revision: The assigned or replayed :class:`RevisionInfo`.
        replayed: ``True`` when this commit was a replay of an earlier identical
            changeset (same ``actor``, ``actor_type``, and ``ops`` fingerprint).
            **Note**: ``replayed=True`` can occur even when ``expected_head`` differs
            from the original commit — the fingerprint does *not* include
            ``expected_head``.  See :meth:`Changeset.fingerprint` for the exact
            scope of the idempotency hash.
        stmt_ids: Mapping of op index → assigned statement identity for new
            relationship operations.
        post_commit_applied: ``True`` when post_commit_properties were applied
            successfully after the main commit.
        post_commit_error: Set to an error string if post_commit_properties
            writes failed; the main commit is unaffected.
        unchanged: ``True`` when the changeset changed nothing (spec 265 story 6): no revision was created, the
            head did not move, and ``revision`` is the current head. It is not a replay: a replay answers a request
            seen before, this answers a new one whose state is already the head state. No idempotency key was
            bound, and ``post_commit_properties`` were not written (they belong to a revision, and there is none).
    """

    revision: RevisionInfo
    replayed: bool = False
    stmt_ids: Dict[int, str] = field(default_factory=dict)
    post_commit_applied: bool = False
    post_commit_error: Optional[str] = None
    #: Spec 265 story 5: what the shape gate found (a :class:`~iris_vector_graph.ledger.shape_gate.CommitReport`: no
    #: violations, since one rejects the commit, and any warnings). None when no shape is registered.
    validation: Optional[Any] = None
    unchanged: bool = False


@dataclass
class _CommitWireResult:
    """Raw result from the transport layer — no exceptions, no side effects.

    ``_send_changeset`` populates this and returns it to ``commit()``, which
    then maps it to exceptions (on failure) or ``CommitResult`` (on success).
    Keeping transport (chunking, ObjectScript call, JSON parsing) separate from
    semantics (NKG dirty, post_commit SQL, metrics) makes each independently
    testable with a simple mock.
    """

    ok: bool
    revision_id: Optional[str]
    replayed: bool
    stmt_ids: dict
    error_code: Optional[str]
    reason: Optional[str]
    raw_resp: dict
    unchanged: bool = False


@dataclass
class HistoryPage:
    revisions: List[RevisionInfo]
    next_after_seq: Optional[int]


@dataclass
class Revision:
    info: RevisionInfo
    records: list  # List[MutationRecord]


@dataclass
class RedactionReceipt:
    """What one :meth:`GraphLedger.redact` call did (spec 256 FR-008).

    The counts cover the whole redaction of the target, across resumed runs.
    ``complete`` is False when ``max_batches`` stopped it early; ``redaction`` is the
    content-free audit revision, None until the run completes or when nothing matched.
    """

    complete: bool
    target_sha256: str
    revision_seqs: List[int] = field(default_factory=list)
    records_tombstoned: int = 0
    metadata_cleared: int = 0
    idempotency_keys_removed: int = 0
    statements_removed: int = 0
    unattributed_records: int = 0
    batches: int = 0
    max_batch_ms: int = 0
    redaction: Optional[RevisionInfo] = None
    out_of_reach: List[str] = field(default_factory=list)

    @property
    def revisions_touched(self) -> int:
        return len(self.revision_seqs)

    @classmethod
    def from_wire(cls, d: Dict[str, Any]) -> "RedactionReceipt":
        rev = d.get("redaction")
        return cls(
            complete=bool(d.get("complete", False)),
            target_sha256=str(d.get("target_sha256") or ""),
            revision_seqs=[int(s) for s in d.get("revision_seqs") or []],
            records_tombstoned=int(d.get("records_tombstoned") or 0),
            metadata_cleared=int(d.get("metadata_cleared") or 0),
            idempotency_keys_removed=int(d.get("idempotency_keys_removed") or 0),
            statements_removed=int(d.get("statements_removed") or 0),
            unattributed_records=int(d.get("unattributed_records") or 0),
            batches=int(d.get("batches") or 0),
            max_batch_ms=int(d.get("max_batch_ms") or 0),
            redaction=RevisionInfo.from_wire(rev) if rev else None,
            out_of_reach=[str(x) for x in d.get("out_of_reach") or []],
        )


@dataclass
class LedgerCounters:
    state: str = "never-enabled"
    strict: bool = False
    head_seq: int = 0
    commits_ok: int = 0
    rejections: Dict[str, int] = field(default_factory=dict)
    replays_idem: int = 0
    #: Spec 265 FR-038: commits that changed nothing and so created no revision (not in ``commits_ok``).
    unchanged_commits: int = 0
    last_verify_ms: Optional[int] = None
    last_verify_result: Optional[str] = None
    enabled_ms: Optional[int] = None
    disabled_ms: Optional[int] = None


_REJECTION_COLUMNS = (
    "rej_stale_head",
    "rej_unknown_head",
    "rej_idem_conflict",
    "rej_failed_op",
    "rej_strict_block",
    "rej_size_limit",
    "rej_disabled",
    "rej_lock_timeout",
)


def _typed_on(iris_obj) -> bool:
    """Whether the namespace has typed storage on (spec 266, ``^IVG.Typed("on")``)."""
    from iris_vector_graph.schema_name import TYPED_STATE

    return str(iris_obj.get(TYPED_STATE, "on") or "") == "1"


def _class_value(iris_obj, cls: str, method: str, *args):
    """``classMethodValue`` on a Native API object, or ``call`` on a host (iris_vector_graph.host)."""
    from iris_vector_graph.host import Host

    if isinstance(iris_obj, Host):
        return iris_obj.call(cls, method, *args)
    return iris_obj.classMethodValue(cls, method, *args)


# --------------------------------------------------------------------------- #
# client
# --------------------------------------------------------------------------- #


class GraphLedger:
    """Per-engine ledger client. Obtain via ``engine.ledger``."""

    def __init__(self, engine):
        self._engine = engine
        self._hooks: List[Callable[[Dict[str, Any]], None]] = []
        #: Most nodes the shape gate reads for one commit; over it the commit is refused (could not validate).
        self.shape_scope_limit: int = 20_000
        #: Most rdfs:subClassOf edges the shape gate reads as the class hierarchy; over it the commit is refused.
        self.shape_hierarchy_limit: int = 10_000

    # -- transport -------------------------------------------------------------

    def _iris(self):
        return self._engine._iris_obj()

    def _schema(self) -> str:
        return getattr(self._engine, "_schema_prefix", "Graph_KG") or "Graph_KG"

    def _call(self, method: str, *args, cls: str = LEDGER_CLASS, via=None) -> str:
        """``cls.method(*args)`` through the engine's Native API, or through ``via`` (a host on the caller's own
        server process, inside the caller's transaction: :meth:`commit`)."""
        iris_obj = self._iris() if via is None else via
        raw = str(_class_value(iris_obj, cls, method, *args))
        # Large answers are staged by Graph.KG.Ledger.LargeOut whichever class answered.
        if raw.startswith("CHUNKED:"):
            _, tag, n_str = raw.split(":", 2)
            n = int(n_str)
            raw = "".join(
                str(_class_value(iris_obj, LEDGER_CLASS, "ReadLargeOutChunk", tag, i))
                for i in range(1, n + 1)
            )
        return raw

    def _call_json(self, method: str, *args, cls: str = LEDGER_CLASS) -> Dict[str, Any]:
        raw = self._call(method, *args, cls=cls)
        try:
            return json.loads(raw) if raw else {}
        except json.JSONDecodeError as e:
            raise LedgerError(f"{cls}.{method} returned non-JSON: {raw[:200]!r}") from e

    def _refresh_guard(self) -> None:
        guard = getattr(self._engine, "_ledger_guard", None)
        if guard is not None and hasattr(guard, "refresh"):
            guard.refresh()

    # -- lifecycle -------------------------------------------------------------

    def _refuse_in_caller_transaction(self, operation: str) -> None:
        """4.7.0: ``enable`` and ``redact`` commit on their own (Graph.KG.Ledger refuses an open transaction on its
        own process); over the engine's Native API connection (``from_connect``), another process, they ran outside
        the caller's transaction instead. Refused here when the caller has one open (``$TLEVEL`` above 0)."""
        from iris_vector_graph._write_txn import caller_transaction_level

        level = caller_transaction_level(self._engine.conn)
        if level:
            raise LedgerTransactionOpenError(
                f"{operation} cannot run inside the caller's open transaction ($TLEVEL {level}) on the engine's "
                "connection; nothing was done. Commit or roll it back, then call it again"
            )

    def enable(
        self, *, strict: bool = False, max_ops: int = 50_000, recon_bound: int = 250_000
    ) -> RevisionInfo:
        self._refuse_in_caller_transaction("ledger.enable()")
        # The schema whose tables the genesis reads, named as commit names it (4.6.0 R106): it came from
        # Enable's compiled default, right only because the deploy rewrites that default too. A typed namespace's
        # genesis records each value's kind (spec 266 T055b, Graph.KG.TypedLedgerGenesis).
        cls = TYPED_LEDGER_CLASS if _typed_on(self._iris()) else LEDGER_CLASS
        resp = self._call_json("Enable", 1 if strict else 0, int(max_ops), int(recon_bound), self._schema(), cls=cls)
        self._refresh_guard()
        if not resp.get("ok", False):
            raise from_commit_error(resp)
        info = RevisionInfo.from_wire(resp["revision"])
        if resp.get("adoption_needed"):
            report = self.verify(adopt=True)
            adopted = getattr(report, "adoption_revision", None)
            if adopted is not None:
                info = adopted
        return info

    def disable(self) -> None:
        resp = self._call_json("Disable")
        self._refresh_guard()
        if not resp.get("ok", True):
            raise from_commit_error(resp)

    def set_strict(self, flag: bool) -> None:
        resp = self._call_json("SetStrict", 1 if flag else 0)
        self._refresh_guard()
        if not resp.get("ok", False):
            raise from_commit_error(resp)

    def meta(self) -> Dict[str, Any]:
        resp = self._call_json("Meta")
        if not resp.get("ok", False):
            # a Meta that was refused is not a ledger that was never enabled (spec 265 FR-014)
            raise LedgerVerificationReadError(
                f"could not read the ledger's state (Meta): {resp.get('error')}: {resp.get('reason')}"
            )
        return resp

    def head(self) -> RevisionInfo:
        resp = self._call_json("Head")
        if not resp.get("ok", False):
            raise from_commit_error(resp)
        return RevisionInfo.from_wire(resp["revision"])

    # -- commit ----------------------------------------------------------------

    def _send_changeset(
        self, changeset: Changeset, *, kind: str = "changeset", via=None, unshaped: bool = False
    ) -> "_CommitWireResult":
        """Transport layer: chunk, call ObjectScript, parse JSON → _CommitWireResult.

        Never raises. All errors are encoded in the result's ``ok=False`` path.
        Has no side effects on the engine or store — purely I/O. ``via``: as :meth:`_call`'s.

        ``kind="adoption"`` goes to ``CommitAdoption``, the one entry point that writes it (``Graph.KG.TypedLedger``'s on
        a typed namespace, whose adoption records each value's kind: spec 266 T055b); ``Commit``
        writes a changeset and refuses every other kind. ``unshaped=True`` says the caller found no shape registered:
        the server, holding the head lock, refuses with ``shapes_registered`` when one has been registered since
        (spec 265 FR-030).
        """
        iris_obj = self._iris() if via is None else via
        try:
            typed = _typed_on(iris_obj)
        except Exception as exc:
            return _CommitWireResult(
                ok=False, revision_id=None, replayed=False, stmt_ids={},
                error_code="inconsistent", reason=str(exc),
                raw_resp={"ok": False, "error": "inconsistent", "reason": str(exc)},
            )
        if typed or kind == "adoption":
            payload = changeset.canonical_json()
        else:
            payload, refused = changeset.untyped_json()
            if refused is not None:
                resp = {"ok": False, "error": "failed_op", "op_index": refused[0], "reason": refused[1]}
                return _CommitWireResult(
                    ok=False, revision_id=None, replayed=False, stmt_ids={},
                    error_code="failed_op", reason=refused[1], raw_resp=resp,
                )
        meta = {
            "fingerprint": changeset.fingerprint(),
            "expected_head": changeset.expected_head,
            "idempotency_key": changeset.idempotency_key,
            "kind": kind,
            "schema": self._schema(),
            "staged": False,
        }
        if unshaped:
            meta["unshaped"] = True
        entry = "CommitAdoption" if kind == "adoption" else "Commit"
        # an untyped namespace is called as 4.8.0 called it (Graph.KG.Ledger, _call's default class)
        entry_kw = {"cls": TYPED_LEDGER_CLASS} if typed else {}
        try:
            if len(payload) <= CHUNK_CHARS:
                raw = self._call(entry, payload, json.dumps(meta), via=iris_obj, **entry_kw)
            else:
                token = uuid.uuid4().hex
                # the stage is process-private (^||IVG.LedgerStage): on the process that commits
                idx = 0
                for start in range(0, len(payload), CHUNK_CHARS):
                    idx += 1
                    _class_value(
                        iris_obj, LEDGER_CLASS, "StageChunk", token, idx, payload[start : start + CHUNK_CHARS]
                    )
                meta["staged"] = True
                raw = self._call(entry, token, json.dumps(meta), via=iris_obj, **entry_kw)
        except Exception as exc:
            return _CommitWireResult(
                ok=False, revision_id=None, replayed=False, stmt_ids={},
                error_code="inconsistent", reason=str(exc),
                raw_resp={"ok": False, "error": "inconsistent", "reason": str(exc)},
            )
        try:
            resp = (
                json.loads(raw)
                if raw
                else {"ok": False, "error": "inconsistent", "reason": "empty response"}
            )
        except json.JSONDecodeError:
            resp = {
                "ok": False,
                "error": "inconsistent",
                "reason": f"non-JSON response: {raw[:200]!r}",
            }
        # 4.8.0: a commit that grew a graph table past the size its statistics were taken at tuned it, after TCOMMIT
        # (Graph.KG.TableTune); a failed tune is a warning here, the commit stands
        from iris_vector_graph import table_tune

        table_tune.report(resp.get("table_stats"), "ledger commit")
        revision = resp.get("revision") or {}
        return _CommitWireResult(
            ok=bool(resp.get("ok", False)),
            revision_id=revision.get("revision_id") if revision else None,
            replayed=bool(resp.get("replayed", False)),
            stmt_ids=resp.get("stmt_ids") or {},
            error_code=resp.get("error") if not resp.get("ok", False) else None,
            reason=resp.get("reason"),
            raw_resp=resp,
            unchanged=bool(resp.get("ok", False) and resp.get("unchanged", False)),
        )

    def commit(self, changeset: Changeset, *, kind: str = "changeset") -> CommitResult:
        """Commit ``changeset`` as one revision (Graph.KG.Ledger.Commit).

        4.7.0: inside a transaction the caller opened on the engine's connection (SQL ``START TRANSACTION``, or the
        driver's autocommit off) the revision and its writes, ``post_commit_properties`` included, are part of it:
        the caller's commit keeps them and the caller's rollback takes them back. The commit then runs on that
        connection's own server process, where the caller's transaction is, nested in it; the engine's Native API
        connection (``from_connect``) is another process, where it used to run, committed whatever the caller did. On
        the caller's own connection Graph.KG.Ledger.Commit refused (``LedgerTransactionOpenError``). The ledger head
        stays locked until the caller's transaction ends, so another commit waits for it (up to the lock timeout).
        """
        changeset.validate()
        if kind != "changeset":
            # genesis, adoption, seal and redaction are the system's own revisions (FR-032 exempts them from the
            # shapes, not a caller's changeset that names one of them): the system paths write them, not this call
            raise LedgerError(
                f"commit() writes a changeset: kind={kind!r} is not a kind a caller can ask for "
                "(genesis, adoption, seal and redaction are written by the ledger itself)"
            )
        return self._commit_checked(changeset)

    def _commit_adoption(self, changeset: Changeset) -> CommitResult:
        """The system's own adoption revision (``verify(adopt=True)``): never rejected by shapes (FR-032), and the one
        kind besides a changeset the server writes, through its own entry point."""
        changeset.validate()
        return self._commit_plain(changeset, "adoption")

    def _commit_checked(self, changeset: Changeset) -> CommitResult:
        """:meth:`commit` for a caller's changeset: with no shape registered it is sent as built, after one indexed
        probe; with shapes it is checked first and pinned to the head it was checked against (spec 265 story 5)."""
        from .errors import CouldNotValidateError

        try:
            shaped = self._shape_reader().has_shapes()
        except Exception as e:
            # a probe that fails is not "no shapes": the commit could be one the shapes would have refused
            raise CouldNotValidateError(
                f"could not tell whether shapes are registered ({type(e).__name__}: {e}); nothing was recorded",
                reason="read_failed",
            ) from e
        if not shaped:
            # the probe is not the check: a shape registered since it answered is caught by the server, which holds the
            # head lock and refuses the unchecked commit (FR-030); the changeset is then checked like any other
            try:
                return self._commit_plain(changeset, "changeset", unshaped=True)
            except ShapesRegisteredError:
                pass
        from .shape_gate import commit_checked

        return commit_checked(self, changeset)

    def _scope_reader(self):
        from .shape_gate import LiveScopeReader

        return LiveScopeReader(self._engine.conn, self._schema())

    def validated_against(self, revision_id: str) -> Optional[str]:
        """The digest of the shape set ``revision_id`` was validated against (spec 265 FR-034), or None when no shape
        was in force for it (or it is a revision the system made: genesis, adoption, seal, redaction, a shape's own
        registration). It is the digest ``shapes(at=...).digest`` gives for the revision before it."""
        out = _class_value(self._iris(), SHAPELOG_CLASS, "Get", str(revision_id))
        return str(out) if out else None

    def _commit_plain(self, changeset: Changeset, kind: str, *, unshaped: bool = False) -> CommitResult:
        """:meth:`commit` without the shape gate: the transport, in the caller's transaction when it has one."""
        from iris_vector_graph._write_txn import caller_transaction_level, write_txn

        if caller_transaction_level(self._engine.conn) is None:
            return self._commit(changeset, kind, None, unshaped=unshaped)
        # IVG's own level: its commit goes back to the caller's level and its rollback takes back IVG's level alone,
        # so the caller's commit or rollback decides
        with write_txn(self._engine.conn, self._schema()) as txn:
            return self._commit(changeset, kind, txn, unshaped=unshaped)

    def _commit(self, changeset: Changeset, kind: str, txn, *, unshaped: bool = False) -> CommitResult:
        via = txn.native() if txn is not None else None
        t0 = time.perf_counter()
        extra = {"unshaped": True} if unshaped else {}
        wire = self._send_changeset(changeset, kind=kind, via=via, **extra)
        duration_ms = (time.perf_counter() - t0) * 1000.0

        if not wire.ok:
            resp = wire.raw_resp
            self._emit(
                resp.get("error", "error"), None, changeset, duration_ms, reason=resp.get("reason")
            )
            # `from_commit_error` owns every wire code, including narrowing a
            # `failed_op` whose reason names a missing node to NodeNotFoundError.
            # Parsing it a second time here is how the op index got dropped.
            raise from_commit_error(resp)

        resp = wire.raw_resp
        info = RevisionInfo.from_wire(resp["revision"])
        replayed = wire.replayed
        if wire.unchanged:
            # spec 265 story 6: nothing was created, so there is nothing to mark stale and no revision for
            # post_commit_properties to name; the answer is the head
            self._emit("unchanged", info, changeset, duration_ms)
            return CommitResult(revision=info, unchanged=True)
        stmt_ids = {int(k): str(v) for k, v in (wire.stmt_ids or {}).items()}
        self._emit("replayed" if replayed else "success", info, changeset, duration_ms)

        if not replayed and any(
            op["op"] in ("create_rel", "upsert_rel", "delete_rel", "delete_node")
            for op in changeset.ops
        ):
            self._mark_nkg_dirty_if_needed()

        # Apply post_commit_properties (Approach A — direct SQL, no new revision)
        pcp = getattr(changeset, "post_commit_properties", {})
        post_applied = False
        post_error: Optional[str] = None
        if pcp:
            post_applied, post_error = self._apply_post_commit_properties(pcp, info.revision_id)

        return CommitResult(
            revision=info,
            replayed=replayed,
            stmt_ids=stmt_ids,
            post_commit_applied=post_applied,
            post_commit_error=post_error,
        )

    def _apply_post_commit_properties(self, pcp: Dict[str, Dict[str, Any]], revision_id) -> Tuple[bool, Optional[str]]:
        """Write ``post_commit_properties`` (Approach A: direct SQL, no new revision): ``(applied, error)``.

        Each property is a DELETE then an INSERT, committed together. Any refusal, the DELETE's included, rolls back
        and is the error returned; the DELETE's was passed over, so the INSERT ran after it (4.6.0 R276).

        Both are scoped to the revision's graph, the default graph, where the ledger keeps nodes (see :meth:`redact`).
        Unscoped, the DELETE took the property from every graph holding a node of that id (4.6.0 R281).
        """
        from iris_vector_graph.constants import DEFAULT_GRAPH
        from iris_vector_graph.routing import graph_scope_predicate

        from .changeset import REVISION_ID_SENTINEL

        from iris_vector_graph._write_txn import WriteTxn
        from iris_vector_graph.typed_kinds import _kind_of, node_marker, node_stored

        schema = self._schema()
        graph = DEFAULT_GRAPH
        cur = self._engine.conn.cursor()
        # 4.7.0: IVG's own level, nested in the caller's transaction (and in commit's) when there is one; it called
        # conn.commit(), which committed the caller's work, and conn.rollback(), which took it back
        ptxn = WriteTxn(self._engine.conn, schema, cur)
        try:
            ptxn.begin()
            typed = _typed_on(self._iris())
            for nid, props in pcp.items():
                for k, v in props.items():
                    actual_v = revision_id if v == REVISION_ID_SENTINEL else v
                    cur.execute(
                        f'DELETE FROM {schema}.rdf_props WHERE {graph_scope_predicate("graph_id")} AND s = ? '
                        f'AND "key" = ?',
                        [graph, nid, k],
                    )
                    marker = None
                    if typed:
                        # spec 266: bound as a 4.9.0 node writer binds it, its marker set beside the INSERT on the
                        # same cursor, in the same transaction; a null is no row
                        value_kind = _kind_of(actual_v)
                        marker = node_marker(value_kind, actual_v)
                        actual_v = node_stored(value_kind, actual_v)
                        if actual_v is None:
                            continue
                    cur.execute(
                        f'INSERT INTO {schema}.rdf_props (graph_id, s, "key", val) VALUES (?, ?, ?, ?)',
                        [graph, nid, k, actual_v],
                    )
                    if marker:
                        cur.execute(f"SELECT {schema}.CY_SET_PROP_T(?, ?, ?, ?)", [graph, nid, k, marker])
            ptxn.commit()
            return True, None
        except Exception as pcp_err:
            post_error = str(pcp_err)[:500]
            logger.error("post_commit_properties write failed: %s", post_error)
            ptxn.rollback()  # logs its own failure
            return False, post_error

    def _mark_nkg_dirty_if_needed(self) -> None:
        """R15: when the incremental ^NKG skeleton is absent, flag staleness."""
        try:
            present = str(
                self._iris().classMethodValue("Graph.KG.Meta", "GetNKG", "$meta", "nodeCount")
            )
        except Exception as e:
            # a skeleton that could not be read is flagged stale, the safe side; the cause is not lost
            logger.warning("ledger: could not read the ^NKG skeleton (%s: %s); flagging it stale", type(e).__name__, e)
            present = ""
        if present == "":
            try:
                self._engine._nkg_dirty = True
            except Exception as e:
                logger.warning("ledger: could not flag the ^NKG skeleton stale (%s: %s)", type(e).__name__, e)

    # -- observability ---------------------------------------------------------

    def register_metrics_hook(self, fn: Callable[[Dict[str, Any]], None]) -> None:
        self._hooks.append(fn)

    def _emit(
        self,
        outcome: str,
        info: Optional[RevisionInfo],
        changeset: Changeset,
        duration_ms: float,
        reason: Optional[str] = None,
    ) -> None:
        event = {
            "outcome": outcome,
            "revision_id": info.revision_id if info else None,
            "seq": info.seq if info else None,
            "actor": changeset.actor,
            "actor_type": changeset.actor_type,
            "op_count": len(changeset.ops),
            "duration_ms": round(duration_ms, 3),
            "reason": reason,
        }
        logger.info(
            "ledger.commit outcome=%s revision_id=%s actor=%s op_count=%d duration_ms=%.3f%s",
            outcome,
            event["revision_id"],
            changeset.actor,
            len(changeset.ops),
            duration_ms,
            f" reason={reason}" if reason else "",
            extra={"ledger_event": event},
        )
        for hook in list(self._hooks):
            try:
                hook(dict(event))
            except Exception as e:  # hooks must never break commits
                logger.warning("ledger metrics hook failed: %s", e)

    def stats(self) -> LedgerCounters:
        m = self.meta()
        counters = LedgerCounters(
            state=str(m.get("state", "never-enabled")),
            strict=bool(m.get("strict", False)),
            head_seq=int(m.get("head_seq") or 0),
        )
        try:
            cur = self._engine.conn.cursor()
            try:
                cur.execute(
                    f"SELECT commits_ok, replays_idem, {', '.join(_REJECTION_COLUMNS)}, "
                    f"last_verify_ms, last_verify_result, enabled_ms, disabled_ms, unchanged_commits "
                    f"FROM {self._schema()}.ledger_stats"
                )
                fetched = cur.fetchone()
                # materialize: the IRIS DB-API DataRow is lazy and dies with the cursor
                row = tuple(fetched) if fetched is not None else None
            finally:
                cur.close()
        except Exception as e:
            # 4.7.2 answered zero counters here: a failed read of the statistics read as a ledger that had done nothing
            raise LedgerVerificationReadError(
                f"could not read the ledger's statistics: {type(e).__name__}: {e}"
            ) from e
        if row is None and counters.state != "never-enabled":
            raise LedgerVerificationReadError(
                f"could not read the ledger's statistics: the ledger is {counters.state} and has no statistics record"
            )
        if row:
            counters.commits_ok = int(row[0] or 0)
            counters.replays_idem = int(row[1] or 0)
            counters.rejections = {
                col: int(row[2 + i] or 0) for i, col in enumerate(_REJECTION_COLUMNS)
            }
            base = 2 + len(_REJECTION_COLUMNS)
            counters.last_verify_ms = int(row[base]) if row[base] not in (None, "") else None
            counters.last_verify_result = row[base + 1] or None
            counters.enabled_ms = int(row[base + 2]) if row[base + 2] not in (None, "") else None
            counters.disabled_ms = int(row[base + 3]) if row[base + 3] not in (None, "") else None
            counters.unchanged_commits = int(row[base + 4] or 0)  # NULL: a row from before the counter, never bumped
        return counters

    # -- read side (US6–US9) ---------------------------------------------------

    def _seq_of(self, revision_id: str) -> int:
        resp = self._call_json("SeqOf", str(revision_id))
        if not resp.get("ok", False):
            raise UnknownRevisionError(f"unknown revision {revision_id}")
        return int(resp["seq"])

    def history(
        self,
        *,
        after_seq: int = 0,
        limit: int = 100,
        actor: Optional[str] = None,
        actor_type: Optional[str] = None,
        since_ms: Optional[int] = None,
        until_ms: Optional[int] = None,
        descending: bool = False,
        correlation_id: Optional[str] = None,
        source: Optional[str] = None,
        instance: Optional[str] = None,
    ) -> HistoryPage:
        """Return a page of ledger revisions, newest or oldest first.

        All filter parameters are pushed to SQL (not applied in Python).

        Args:
            after_seq: Pagination cursor — return revisions after this seq.
            limit: Maximum revisions to return.
            actor: Filter to revisions by a specific actor string.
            actor_type: Filter to revisions by actor type (e.g. "ingest").
            since_ms: Only revisions committed at or after this epoch-ms.
            until_ms: Only revisions committed at or before this epoch-ms.
            descending: Return newest-first when True.
            correlation_id: Filter to revisions with this exact correlation_id.
                Useful for per-tenant history in multi-tenant graphs where
                correlation_id is set to e.g. "acme-health|iris-acme-health".
            source: Filter to revisions tagged with this source string.
            instance: Filter to revisions whose observation names this instance label (spec 265 story 8).
        """
        from .replay import fetch_history

        return fetch_history(
            self._engine.conn,
            self._schema(),
            after_seq=after_seq,
            limit=limit,
            actor=actor,
            actor_type=actor_type,
            since_ms=since_ms,
            until_ms=until_ms,
            descending=descending,
            correlation_id=correlation_id,
            source=source,
            instance=instance,
        )

    # -- redaction (spec 256, ADR-0013) ----------------------------------------

    def redact(
        self,
        graph: Optional[str] = None,
        prefix: Optional[str] = None,
        *,
        separator: str = "|",
        actor: str = "system:ledger-redact",
        batch_size: int = 2_000,
        max_batches: int = 0,
    ) -> "RedactionReceipt":
        """Remove an erased target's content from the ledger's history.

        Every record of the target becomes a tombstone that keeps its seq, ordinal and op
        and holds the SHA-256 of the record it replaced. Each revision with a tombstone
        loses its message, source, correlation id and idempotency key. The run ends with
        a content-free revision of kind ``redaction`` naming the redacted revisions by
        seq. Afterwards ``verify()`` is ``equal`` again.

        The target is ``graph`` (``None`` is the default graph), narrowed by ``prefix``
        to the ids that start with ``prefix + separator`` (``"acme"`` does not match
        ``"acme-health|..."``). A ledger commit writes nodes in the default graph, and
        the genesis of a ledger enabled before 4.7.2 recorded every node there, so a tenant
        whose relationships live in its own graph is two calls: ``redact(tenant_graph)``
        and ``redact(None, prefix=tenant)``. (Since 4.7.2 the genesis and an adoption
        record a named graph's nodes with that graph, which ``redact(tenant_graph)`` takes.)

        Erase first: a target with live rows is refused (``RedactionTargetLiveError``)
        and nothing changes. Each batch of ``batch_size`` tombstones is one transaction
        under the ledger head lock. ``max_batches > 0`` stops early and leaves the run in
        progress; calling again with the same target resumes it. Running a finished
        redaction again changes nothing and returns a receipt of zeros.

        Exports written before the redaction, journals and backups still hold the
        content; the receipt's ``out_of_reach`` says so.
        """
        self._refuse_in_caller_transaction("ledger.redact()")
        redact_cls = TYPED_REDACT_CLASS if _typed_on(self._iris()) else REDACT_CLASS
        resp = self._call_json(
            "Redact",
            "" if graph is None else str(graph),
            "" if prefix is None else str(prefix),
            str(separator),
            str(actor),
            int(batch_size),
            int(max_batches),
            self._schema(),
            cls=redact_cls,
        )
        if not resp.get("ok", False):
            raise from_commit_error(resp)
        return RedactionReceipt.from_wire(resp)

    def redaction_in_progress(self) -> Optional[Dict[str, Any]]:
        """The marker of an unfinished redaction (``target_sha256``, ``started_ms``), or None."""
        resp = self._call_json("InProgress", cls=REDACT_CLASS)
        if not resp.get("ok", False):
            # "no marker" is an answer; a read that was refused is not one (spec 265 FR-014)
            raise LedgerVerificationReadError(
                f"could not read the redaction marker (InProgress): {resp.get('error')}: {resp.get('reason')}"
            )
        return resp if resp.get("in_progress") else None

    def _refuse_while_redacting(self) -> None:
        mark = self.redaction_in_progress()
        if mark is not None:
            raise RedactionInProgressError(
                f"a redaction (target_sha256 {mark.get('target_sha256')}) has not finished; "
                "record readers would see it half done. Run it again to finish it."
            )

    def get_revision(self, revision_id: str) -> Revision:
        from .replay import fetch_revision_info, iter_records_sql

        self._refuse_while_redacting()
        seq = self._seq_of(revision_id)
        info = fetch_revision_info(self._engine.conn, self._schema(), seq)
        if info is None:
            # the ledger knows the revision's seq, so its row is missing: a failed read, not an unknown revision
            raise LedgerVerificationReadError(
                f"could not read the revision row of {revision_id} (seq {seq}): the ledger knows the revision and the "
                "table has no row for it"
            )
        records = list(iter_records_sql(self._engine.conn, self._schema(), seq, seq))
        return Revision(info=info, records=records)

    def diff(self, from_id: str, to_id: str):
        from .replay import compute_diff, iter_records_sql

        self._refuse_while_redacting()
        a = self._seq_of(from_id)
        b = self._seq_of(to_id)
        lo, hi = (a, b) if a <= b else (b, a)
        forward = (
            compute_diff(iter_records_sql(self._engine.conn, self._schema(), lo + 1, hi))
            if hi > lo
            else compute_diff([])
        )
        return forward if a <= b else forward.inverse()

    def diff_report(self, from_id: str, to_id: str):
        """What changed between two revisions, in review terms (spec 265 story 4): a
        :class:`~iris_vector_graph.ledger.diff_report.DiffReport` with the net changes in five groups, ``added``,
        ``changed``, ``missing``, ``unreadable`` (it could not be read at ``to_id``) and ``resolved`` (it could not be
        read at ``from_id``), each entry a ``DiffEntry``, in :meth:`diff`'s order. ``report.redacted`` counts the
        records in the range that a redaction removed. The report for ``(to_id, from_id)`` is ``report.inverse()``.
        Raises ``UnknownRevisionError`` naming a revision the ledger does not hold."""
        from .diff_report import DiffReport

        return DiffReport.from_diff(self.diff(from_id, to_id), str(from_id), str(to_id))

    def reconstruct(self, revision_id: str, *, stream: bool = False):
        from .replay import iter_records_sql, reconstruct

        self._refuse_while_redacting()
        seq = self._seq_of(revision_id)
        bound = int(self.meta().get("recon_bound") or 250_000)
        return reconstruct(
            iter_records_sql(self._engine.conn, self._schema(), 1, seq), bound=bound, stream=stream
        )

    def export_reconstruction(self, revision_id: str, path: str):
        from .export import export_ndjson
        from .replay import iter_records_sql, reconstruct

        self._refuse_while_redacting()
        seq = self._seq_of(revision_id)
        state = reconstruct(
            iter_records_sql(self._engine.conn, self._schema(), 1, seq), bound=None, stream=False
        )
        return export_ndjson(state, path)

    def resolve_as_of(self, at):
        """The revision that serves a read as of ``at`` (spec 265 story 3), as an
        :class:`~iris_vector_graph.ledger.asof.AsOfServed`. ``at`` is a revision id (``str``), a ``seq`` (``int``), a
        timezone-aware ``datetime`` or an :class:`~iris_vector_graph.ledger.asof.AsOf` (the form that takes an ISO
        time as text). A time is served by the revision just before the first revision, in sequence order, committed
        later than it. A time before the genesis commit raises ``NoGraphYetError``; a revision id or ``seq`` the
        ledger does not hold raises ``UnknownRevisionError``. Reads only."""
        from .asof import resolve

        self._refuse_while_redacting()
        return resolve(self, at)

    def prepare_as_of(self) -> None:
        """Make the scratch tables an as-of read loads a reconstruction into (spec 265 story 3), if they are not there.

        It writes: it creates four SQL global temporary tables in the schema ``IVGASOF1`` of this namespace, once. The
        rows of a read are private to its connection and never reach the live tables, so nothing else is written and
        nothing is ever left behind. An as-of read makes them itself the first time; run this as a user who may create
        tables when the users who read may not."""
        from .asof_scratch import AsOfScratch

        AsOfScratch(self._engine.conn).ensure()

    def read_as_of(self, at):
        """The graph as it stood at ``at`` (spec 265 story 3): ``(GraphState, AsOfServed)``. ``at`` is as in
        :meth:`resolve_as_of`. The state is the reconstruction at the revision that serves the read, bounded by the
        reconstruction bound (``AsOfTooLargeError`` over it, never a truncated graph); ``AsOfServed`` says which
        revision served it, which revisions a redaction touched at or before it, and which items could not be read."""
        from .asof import read_state

        self._refuse_while_redacting()
        return read_state(self, at)

    def unreadable_items(self) -> List[Dict[str, Any]]:
        """What the ledger holds as unreadable now (spec 265): one dict per item, ``kind`` (``node`` or ``rel``), ``id``
        (the node id, or the relationship's tuple as canonical JSON), ``attr`` (``""`` the node or relationship,
        ``"labels"``, ``"prop:<key>"``, ``"qual:<key>"``), ``seq`` (the revision that marked it) and the ``reason`` and
        ``detail`` of that mark. The live tables show these items as absent; this is where to look for them."""
        try:
            raw = self._call("UnreadableItems")
            items = json.loads(raw)
        except Exception as e:
            raise LedgerVerificationReadError(f"could not read the unreadable items: {type(e).__name__}: {e}") from e
        if not isinstance(items, list):
            raise LedgerVerificationReadError(f"could not read the unreadable items: the server answered {raw[:200]!r}")
        return items

    def _range_seq(self, argument: str, revision_id: Optional[str]) -> Optional[int]:
        if revision_id is None:
            return None
        try:
            return self._seq_of(revision_id)
        except UnknownRevisionError as e:
            raise ValueError(f"{argument}: unknown revision {revision_id!r}") from e

    def export_prov(
        self,
        path: str,
        *,
        nodes=None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        format: str = "nt",
    ):
        """Write the ledger's history as W3C PROV-O to ``path`` (spec 264): read-only, and returns the counts.

        Each revision is a ``prov:Activity`` with its ``prov:Agent`` (its commit time, kind, message, source,
        correlation id and idempotency key; the connection user never). Each node or relationship it created
        or deleted is linked to it (``prov:wasGeneratedBy``, ``prov:wasInvalidatedBy``), and one whose label,
        property or qualifier it changed is linked with ``prov:wasInfluencedBy``. No value, label or qualifier
        value is exported. A revision whose records a redaction removed stays, marked ``ivg:redacted true``,
        without its free text.

        Args:
            path: The file to write.
            nodes: One node id or a list. Keeps the revisions that created, deleted or changed one of them or a
                relationship with one of them as an endpoint, and exports those entities from them.
            since, until: Revision ids that bound the range, both inclusive. ``None`` is the start or the head.
            format: ``"nt"`` (default), sorted N-Triples, byte-stable, no extra needed; or ``"turtle"``, a readable
                copy that needs the ``[rdf]`` extra and promises no layout.

        Returns:
            :class:`iris_vector_graph.ledger.prov.ProvExportSummary` (``path``, ``revisions``, ``entities``,
            ``triples``).

        Raises:
            ValueError: ``since`` or ``until`` is not a revision, ``since`` is after ``until``, ``nodes`` is an empty
                list, or ``format`` is not known. Nothing is written.
            RedactionInProgressError: a redaction has not finished.
        """
        from . import prov as _prov
        from .replay import iter_records_sql

        _prov.check_format(format)
        _prov.normalize_nodes(nodes)
        self._refuse_while_redacting()
        lo = self._range_seq("since", since)
        hi = self._range_seq("until", until)
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(f"since: revision {since!r} (seq {lo}) comes after until {until!r} (seq {hi})")

        revisions: List[RevisionInfo] = []
        after = (lo - 1) if lo else 0
        while True:
            page = self.history(after_seq=after, limit=_prov.HISTORY_PAGE)
            past_until = False
            for rev in page.revisions:
                if hi is not None and rev.seq > hi:
                    past_until = True
                    break
                revisions.append(rev)
            if past_until or page.next_after_seq is None:
                break
            after = page.next_after_seq

        conn, schema = self._engine.conn, self._schema()
        records: list = []
        stmt_tuples: Dict[str, Any] = {}
        if revisions:
            first, last = revisions[0].seq, revisions[-1].seq
            records = list(iter_records_sql(conn, schema, first, last))
            # a qualifier changed here names a relationship created before the range: its create_rel is read from
            # the history before it, one pass that stops at the last statement wanted (no state is rebuilt)
            wanted = _prov.unresolved_stmt_ids(records)
            if wanted and first > 1:
                stmt_tuples = _prov.collect_stmt_tuples(iter_records_sql(conn, schema, 1, first - 1), wanted)
        return _prov.export_prov_file(
            path, revisions, records, nodes=nodes, stmt_tuples=stmt_tuples, format=format
        )

    def verify(self, *, adopt: bool = False, actor: str = "system:ledger-verify", anchor=None):
        """Check the history against itself (the hash chain) and the store against the history (the replay).

        The two are separate findings on the report: ``report.chain`` (intact, broken or unsealed, with each failure
        naming its revision and, for a record, its ordinal) and ``report.result`` (``equal`` or ``diverges``).
        ``report.ok`` is both. ``anchor`` (an :class:`~iris_vector_graph.ledger.chain.Anchor` taken earlier with
        :meth:`anchor`) also proves the history was not cut short or rewritten since. ``report.redactions`` holds each
        tombstone to the redaction revision that accounts for it (a tombstone no redaction wrote keeps the chain intact
        and fails here), and ``report.ok`` needs it. A read that fails raises
        :class:`LedgerVerificationReadError`; it never reads as ``equal``.
        """
        from .replay import verify as _verify

        return _verify(self, adopt=adopt, actor=actor, anchor=anchor)

    # -- shapes (spec 265 story 5) ------------------------------------------------

    def _shape_reader(self):
        from .shapes import LiveShapeReader

        return LiveShapeReader(self._engine.conn, self._schema())

    def shapes(self, at=None):
        """The shapes registered on this ledger: a :class:`~iris_vector_graph.ledger.shapes.ShapeSet`.

        ``at=None`` is the head. ``at`` may also be anything :meth:`resolve_as_of` takes (a revision id, a ``seq``, a
        time): the set in force then, read from the reconstruction of that revision, because a shape is a record of the
        ledger's own state. ``shapes().digest`` is the digest a commit records as the set it was validated against
        (``RevisionInfo.validated_against``); it is None when no shape is registered. Reads only."""
        from .shapes import ShapeSet

        if at is None:
            return self._shape_reader().read()
        from .asof import read_state

        self._refuse_while_redacting()
        state, _served = read_state(self, at)
        return ShapeSet.from_state(state)

    def register_shape(
        self,
        name: str,
        shapes,
        *,
        allow_unreadable: bool = False,
        actor: str = "system:ledger-shapes",
        message: Optional[str] = None,
        check_existing: bool = True,
        hierarchy_graphs: Optional[List[str]] = None,
    ) -> "ShapeRegistration":
        """Register (or replace) the shape ``name`` on this ledger. From the next commit on, every changeset is
        validated against the shapes in force before it is recorded (spec 265 FR-028).

        ``shapes`` is SHACL Core as Turtle or JSON-LD text, the path of a file of either, or an ``rdflib.Graph``. The
        validator is the optional ``pyshacl`` (``pip install 'iris-vector-graph[rdf]'``); without it registering is
        refused with :class:`~iris_vector_graph.ledger.errors.ValidatorNotInstalledError`, because a ledger with shapes
        and no validator would refuse every commit. Text that is not valid, or that the validator cannot load, is
        :class:`~iris_vector_graph.ledger.errors.ShapeMalformedError`; nothing is recorded.

        The shape is recorded as one revision (a node ``ivg:shape:<name>`` of the ledger's own state), so the shapes in
        force at any revision can be read back and an as-of read sees them. The registering revision itself is not
        validated. Content that already violates the shape does not stop the registration (FR-033):
        ``result.existing_violations`` is the validator's report over the whole live graph, and None when
        ``check_existing=False`` (it was not looked at; None is not "no violations"). A look that fails refuses the
        registration (:class:`~iris_vector_graph.ledger.errors.CouldNotValidateError`).

        ``allow_unreadable=True`` lets commits through when an item this shape needs is recorded as unreadable
        (default: they are refused, story 2). Registering the text that is already registered records nothing.

        ``hierarchy_graphs`` names the graphs this shape's class hierarchy (the ``rdfs:subClassOf`` edges that
        ``sh:targetClass`` and ``sh:class`` follow) is read from: graph ids, ``""`` for the default graph. None (the
        default) is every graph. The gate leaves the ``rdfs:subClassOf`` edges of other graphs, and the changeset's
        own operations on them, out of this shape's check, and ``shape_hierarchy_limit`` counts the named graphs only.
        They are recorded with the shape, so they are part of the shape set's digest; registering the same text with
        other graphs is a change. The look at existing content reads the same graphs.
        """
        from .errors import CouldNotValidateError
        from .shapes import PROP_HIERARCHY, Shape, ShapeRegistration, check_shape_loads, normalize_shapes_source

        if not isinstance(name, str) or not name.strip() or name != name.strip() or len(name) > 200:
            raise ValueError(f"a shape name is a non-empty text of at most 200 characters without edge spaces, got {name!r}")
        text, fmt = normalize_shapes_source(name, shapes)
        shape = Shape(name, text, fmt, bool(allow_unreadable), hierarchy_graphs)
        check_shape_loads(shape)
        current = self._shape_reader().read()
        if current.get(name) == shape:
            return ShapeRegistration(name=name, changed=False, revision=None, shape_set_digest=current.digest,
                                     existing_violations=None)
        existing = None
        if check_existing:
            try:
                existing = self._engine.validate_shacl(shape.graph(), hierarchy_graphs=shape.hierarchy_graphs)
            except Exception as e:
                raise CouldNotValidateError(
                    f"could not look at the content that is already there to report what it violates "
                    f"({type(e).__name__}: {e}); the shape was not registered",
                    reason="validator_error",
                ) from e
        cs = Changeset(actor=actor, actor_type="system", message=message or f"register shape {name}")
        cs.upsert_node(shape.node_id, labels=[SHAPE_LABEL], properties=shape.props())
        old = current.get(name)
        if shape.hierarchy_graphs is None and old is not None and old.hierarchy_graphs is not None:
            # upsert_node merges properties: the old graphs would stay on the node and the shape would keep them
            cs.remove_property(shape.node_id, PROP_HIERARCHY)
        cs.validate()
        result = self._commit_plain(cs, "changeset")
        return ShapeRegistration(
            name=name,
            changed=True,
            revision=result.revision,
            shape_set_digest=current.with_shape(shape).digest,
            existing_violations=existing,
        )

    def remove_shape(self, name: str, *, actor: str = "system:ledger-shapes", message: Optional[str] = None):
        """Remove the shape ``name``: one revision. The commits after it are no longer checked against it, and the
        revisions before it keep the digest they were validated against. Returns the revision;
        :class:`~iris_vector_graph.ledger.errors.UnknownShapeError` when no shape has that name (nothing recorded)."""
        from .errors import UnknownShapeError
        from .shapes import SHAPE_ID_PREFIX

        current = self._shape_reader().read()
        if current.get(name) is None:
            raise UnknownShapeError(f"no shape named {name!r} is registered (registered: {current.names})")
        cs = Changeset(actor=actor, actor_type="system", message=message or f"remove shape {name}")
        cs.delete_node(SHAPE_ID_PREFIX + name, mode="detach")
        cs.validate()
        return self._commit_plain(cs, "changeset").revision

    # -- the hash chain (spec 265) ----------------------------------------------

    def _chain_call(self, method: str, *args) -> Dict[str, Any]:
        """A ``Graph.KG.LedgerChain`` read. A failure is a failure to read, not an empty answer (FR-014)."""
        try:
            resp = self._call_json(method, *args, cls=CHAIN_CLASS)
        except Exception as e:
            raise LedgerVerificationReadError(f"could not read the chain ({method}): {e}") from e
        if not resp.get("ok", False):
            raise LedgerVerificationReadError(
                f"could not read the chain ({method}): {resp.get('error')}: {resp.get('reason')}"
            )
        return resp

    def seal(self, *, actor: str = "system:ledger-seal") -> SealResult:
        """Give a ledger written before 4.8.0 its hash chain, once.

        One revision of kind ``seal`` computes the record digests and chain hashes of the revisions the ledger already
        holds and records the chain hash of the last of them. Nothing an earlier revision holds is edited. The chain is
        original from the seal on; ``verify()`` reports which span was sealed after the fact. The seal also replays
        every record once to build the state the root is kept from, and records the root of the result. Idempotent: a
        ledger that has a chain and a tree at its head is left as it is. A ledger that has a chain but no tree (sealed by
        a build that recorded no roots) gets a ``seal`` revision that builds the tree and records the root; its chain is
        kept as it is. A first commit (or redaction) on such a ledger seals it too.
        """
        self._refuse_in_caller_transaction("ledger.seal()")
        resp = self._call_json("Seal", str(actor), cls=CHAIN_CLASS)
        if not resp.get("ok", False):
            raise from_commit_error(resp)
        rev = resp.get("revision")
        return SealResult(
            created=bool(resp.get("created")),
            sealed_through=None if resp.get("sealed_through") is None else int(resp["sealed_through"]),
            seal_seq=None if resp.get("seal_seq") is None else int(resp["seal_seq"]),
            revision=RevisionInfo.from_wire(rev) if rev else None,
        )

    def anchor(self):
        """The head's ``seq`` and chain hash. Keep it outside IVG: ``verify(anchor=...)`` later proves the history
        was not rewritten or cut short."""
        from .chain import Anchor

        resp = self._chain_call("Anchor")
        if not resp.get("hash"):
            raise LedgerNotSealedError(
                "the ledger has no hash chain yet (it was written before 4.8.0): call ledger.seal() first"
            )
        return Anchor(seq=int(resp["seq"]), hash=str(resp["hash"]))

    def verify_chain(self, *, anchor=None, through: Optional[int] = None):
        """Only the chain half of :meth:`verify`: a :class:`~iris_vector_graph.ledger.chain.ChainReport`.

        ``through``: judge the chain as it stood at that seq, the head the caller read. A commit that lands while the
        chain is being read (its revision row, chain entry and recorded root exist before the head pointer moves, or
        after the caller read the head) is then not a revision beyond the head, and is not read."""
        from .chain import check_chain

        summary = self._chain_call("Summary")
        if through is not None:
            summary = self._summary_through(summary, int(through))

        def revisions():
            start = 1
            while start:
                resp = self._chain_call("Inspect", start, CHAIN_PAGE)
                page = resp.get("revisions") or []
                nxt = resp.get("next")
                if nxt is not None and (not page or int(nxt) <= start):
                    raise LedgerVerificationReadError(f"the chain read did not advance past revision {start}")
                for entry in page:
                    if through is not None and int(entry["seq"]) > through:
                        return
                    yield entry
                start = int(nxt) if nxt is not None else 0

        return check_chain(summary, revisions(), anchor=anchor)

    def _summary_through(self, summary: Dict[str, Any], through: int) -> Dict[str, Any]:
        """``summary`` as of the head ``through``, which the caller read before the summary was: a head that has moved
        on is ``through`` and nothing is beyond it; a revision row stored past ``through`` while the head is still
        there is an extra revision only if the head stays where it is (a commit in flight has written its row before it
        moves the pointer; a row nothing names is there when the pointer never moves)."""
        head = int(summary.get("head") or 0)
        summary = dict(summary)
        if head > through:
            summary["head"], summary["extra"] = through, None
        elif head == through and summary.get("extra") and self.head().seq > through:
            summary["extra"] = None
        return summary

    def state_root(self, revision_id: str) -> str:
        """The state root (docs/ledger-state-root.md) of the graph as it stood after ``revision_id``, computed from its
        reconstruction. After a redaction it is the root of what remains, not of the state as first committed."""
        from .replay import iter_records_sql, reconstruct
        from .state_root import state_root_of

        self._refuse_while_redacting()
        seq = self._seq_of(revision_id)
        state = reconstruct(iter_records_sql(self._engine.conn, self._schema(), 1, seq), bound=None, stream=False)
        return state_root_of(state)


__all__ = [
    "GraphLedger",
    "RevisionInfo",
    "SealResult",
    "CHAIN_CLASS",
    "CommitResult",
    "HistoryPage",
    "Revision",
    "LedgerCounters",
    "RedactionReceipt",
    "CHUNK_CHARS",
    "LEDGER_CLASS",
    "REDACT_CLASS",
    "TYPED_REDACT_CLASS",
]
