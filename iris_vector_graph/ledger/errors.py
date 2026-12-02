"""Exception hierarchy for the revision ledger (spec 213, data-model.md "Error kinds").

Every ledger error descends from :class:`LedgerError`, which descends from
:class:`iris_vector_graph.sdk.IVGError`, so callers can catch the package root.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from ..sdk import IVGError


class LedgerError(IVGError):
    """Base class for all revision-ledger errors."""


class LedgerNotEnabledError(LedgerError):
    """The operation requires an enabled ledger and none exists."""


class LedgerDisabledError(LedgerError):
    """The ledger exists but is disabled; commits are rejected (FR-001a)."""


class LedgerStrictModeError(LedgerError):
    """A non-ledger structural mutation was attempted while strict mode is on (FR-042)."""


class StaleHeadError(LedgerError):
    """``expected_head`` did not match the head at serialization (FR-015)."""

    def __init__(self, message: str = "stale head", current_head: Optional[str] = None):
        self.current_head = current_head
        super().__init__(f"{message} (current head: {current_head})")


class UnknownRevisionError(LedgerError):
    """A revision identifier does not exist in this ledger (FR-016, FR-026)."""


class IdempotencyConflictError(LedgerError):
    """Idempotency key reused with a different payload fingerprint (FR-020)."""


class ChangesetOperationError(LedgerError):
    """One operation in the changeset failed; nothing was applied (FR-008)."""

    def __init__(self, op_index: int, reason: str = ""):
        self.op_index = op_index
        self.reason = reason
        super().__init__(f"changeset operation {op_index} failed: {reason}")


class ChangesetTooLargeError(LedgerError):
    """Changeset exceeds the ledger's maximum operation count (FR-013)."""

    def __init__(self, limit: Optional[int] = None, message: str = ""):
        self.limit = limit
        super().__init__(message or f"changeset exceeds max_ops={limit}")


class EmptyChangesetError(LedgerError):
    """A changeset with zero operations was submitted (FR-013)."""


class ReconstructionTooLargeError(LedgerError):
    """Reconstruction exceeds the configured entity bound (FR-036)."""

    def __init__(self, bound: int, estimate: int):
        self.bound = bound
        self.estimate = estimate
        super().__init__(
            f"reconstruction of ~{estimate} entities exceeds bound {bound}; request stream=True"
        )


class ObservationError(LedgerError, ValueError):
    """An observation (instance label, connection descriptor, read time) is malformed (spec 265 story 8). Raised
    before anything is sent: a ValueError too, as the other client-side checks of a changeset are. The server holds the
    same rule (``invalid_observation``) for a commit that did not come through the library."""


class ObservationCredentialError(ObservationError):
    """A connection descriptor or instance label holds a credential (spec 265 FR-048). It is refused, never stored
    and never exported; the message names the field and the kind of credential, not the value."""


class NoGraphYetError(LedgerError):
    """An as-of read named a time before the genesis revision's commit time: there was no graph yet (spec 265
    FR-018). It is an error, not an empty answer."""


class AsOfWriteRefusedError(LedgerError, PermissionError):
    """A statement with a write clause was run as of a revision or a time (spec 265 FR-019). Refused before anything
    was written. A ``PermissionError``, as ``read_only=True``'s refusal is."""


class AsOfUnsupportedError(LedgerError):
    """A statement uses something an as-of read cannot answer from a reconstruction: temporal edges (spec 265
    FR-022), a variable-length or shortest-path pattern, a procedure call, a vector or full-text search. Refused
    with the name of the construct; never answered from the live graph."""


class AsOfTooLargeError(ReconstructionTooLargeError):
    """The graph at the revision is larger than the reconstruction bound, so it is not read (spec 265 FR-020). It is
    never answered from a truncated graph."""

    def __init__(self, bound: int, estimate: int):
        self.bound = bound
        self.estimate = estimate
        LedgerError.__init__(
            self,
            f"rebuilding the graph at that revision held {estimate} entities at its largest, over the reconstruction "
            f"bound of {bound} (spec 213 FR-036); an as-of read is never answered from a truncated graph",
        )


class AsOfUnreadableError(LedgerError):
    """An as-of read whose answer depends on items that were recorded as unreadable (spec 265 story 2, scenario 6).

    ``items`` is a list of ``(kind, id, attr)``: the same triples ``GraphState.unreadable_items()`` and
    ``ledger.unreadable_items()`` give. Pass ``unreadable="marker"`` to receive the marker in the rows instead.
    """

    def __init__(self, items, *, total: int = 0, limit: int = 20):
        self.items = list(items)
        self.total = total or len(self.items)
        shown = ", ".join(f"{k} {i!r} {a!r}".rstrip() if a else f"{k} {i!r}" for k, i, a in self.items[:limit])
        more = f" and {self.total - limit} more" if self.total > limit else ""
        super().__init__(
            "the answer depends on items that could not be read when the revision was recorded: "
            f"{shown}{more}. Pass unreadable='marker' to receive the marker where one would be, or read around them."
        )


class LedgerLockTimeoutError(LedgerError):
    """Could not acquire the head lock within the timeout; retryable (R5)."""


class LedgerTransactionOpenError(LedgerError):
    """A transaction was already open in the server process; ``enable`` or a redaction refused (FR-047). ``commit``
    no longer raises it: since 4.7.0 it joins the open transaction."""


class LedgerInconsistencyError(LedgerError):
    """The ledger's own structures disagree with each other."""


class LedgerHistoryExistsError(LedgerError):
    """A restore would lay an archive's ledger over a ledger that already has revisions (spec 265 story 7): the archive's
    records and head would overwrite the ones there. Nothing was erased or written."""


class NodeNotFoundError(ChangesetOperationError):
    """A relationship operation references a node that does not exist (FR-008, spec 217).

    A `ChangesetOperationError`, because it *is* one: the server rejected a single
    operation and said which. Spec 217 originally made it a sibling, which meant the
    most common authoring mistake was the one rejection that would not tell you which
    of your operations was at fault.

    The base's `__init__` is deliberately not inherited — it would replace the
    actionable message below with "changeset operation 4 failed".

    Attributes:
        missing_node: The node ID that was not found.
        op_index: Zero-based index of the operation that failed, or -1 if the server
            did not say.
        reason: The server's raw reason string.
    """

    def __init__(
        self,
        message: str = "",
        *,
        missing_node: str = "",
        op_index: int = -1,
        reason: str = "",
    ):
        self.missing_node = missing_node
        self.op_index = op_index
        self.reason = reason
        if not message:
            message = (
                f"create_relationship failed: node '{missing_node}' does not exist. "
                f"Add upsert_node('{missing_node}') to the changeset, or set "
                f"auto_stub_missing_nodes=True on the Changeset."
            )
        LedgerError.__init__(self, message)


class IdempotencyRedactedError(IdempotencyConflictError):
    """The idempotency key was bound to a revision that has since been redacted (spec 256).

    A retry is refused rather than replayed or applied again: replaying would answer with a
    revision whose content is gone, and applying would re-create an erased tenant.
    """


class RedactionTargetLiveError(LedgerError):
    """Redaction refused: the target still holds live rows (spec 256 FR-005). Erase it first."""


class RedactionInProgressError(LedgerError):
    """A redaction has not finished (spec 256 Decision 3).

    Raised by the record readers while the marker exists, by a commit that would write into
    the running redaction's target, and by a redaction of a different target.
    """


class InvalidRedactionTargetError(LedgerError):
    """The redaction target cannot be addressed (bad graph name, empty separator)."""


class LedgerVerificationReadError(LedgerError):
    """``verify()`` could not read something it needs, so it cannot say the ledger is intact (spec 265 FR-014).

    A read that failed is not a read that found nothing: the statement-identity lookup, a qualifier it cannot parse, the
    chain. The message names what could not be read; the original error is the ``__cause__``.
    """


class LedgerNotSealedError(LedgerError):
    """The ledger was written before 4.8.0 and has no hash chain yet. ``ledger.seal()`` gives it one (spec 265 FR-006)."""


class ShapeViolationError(LedgerError):
    """A changeset would leave a registered shape violated, so it was not recorded (spec 265 FR-028).

    ``report`` is a :class:`~iris_vector_graph.ledger.shape_gate.CommitReport`: each violation names the shape, the focus
    entity, the constraint and the message, and ``operation_index`` where one operation can be named. The head, the
    history, the live tables and the derived-index staleness signal are as they were.
    """

    def __init__(self, report, message: str = ""):
        self.report = report
        self.violations = list(report.violations)
        shown = "; ".join(
            f"{v.focus} violates {v.shape} ({v.constraint}): {v.message}"
            + (f" [operation {v.operation_index}]" if v.operation_index is not None else "")
            for v in self.violations[:5]
        )
        more = f" and {len(self.violations) - 5} more" if len(self.violations) > 5 else ""
        super().__init__(message or f"the changeset breaks {len(self.violations)} shape constraint(s): {shown}{more}")


class CouldNotValidateError(LedgerError):
    """Shapes are registered and the changeset could not be checked against them (spec 265 FR-031), so it was not
    recorded. Not a violation: "could not look" is never "conforms" (story 2).

    ``reason`` is one of ``validator_not_installed``, ``validator_error``, ``malformed_shape``, ``unreadable``,
    ``scope_too_large``, ``hierarchy_too_large``, ``read_failed``, ``unresolved_reference``. ``items`` names what the check needed and could not
    get (for ``unreadable``, the ``(kind, id, attr)`` triples ``ledger.unreadable_items()`` gives).
    """

    def __init__(self, message: str, *, reason: str = "validator_error", items=()):
        self.reason = reason
        self.items = list(items)
        super().__init__(message)


class ValidatorNotInstalledError(CouldNotValidateError, ImportError):
    """A shape is registered, or a registration was attempted, and ``pyshacl`` (or ``rdflib``) is not installed. The
    commit is refused; it is never allowed to pass unvalidated (spec 265 story 5 scenario 5)."""

    def __init__(self, message: str):
        CouldNotValidateError.__init__(self, message, reason="validator_not_installed")


class ShapeMalformedError(LedgerError):
    """The text offered as a shape is not a shape graph the validator can load. Nothing was recorded."""


class UnknownShapeError(LedgerError):
    """The ledger holds no shape of that name."""


class ShapesRegisteredError(LedgerError):
    """A commit sent as made with no shape registered reached a ledger where one has been registered since (spec 265
    FR-030). Nothing was recorded; ``commit()`` checks the changeset against the shapes and sends it again, so a caller
    of ``commit()`` does not see this."""


# How Graph.KG.LedgerApply spells "the relationship pointed at a node that is not there".
_MISSING_NODE_PREFIX = "node_not_found: '"

_WIRE_MAP = {
    "not_enabled": LedgerNotEnabledError,
    "disabled": LedgerDisabledError,
    "empty": EmptyChangesetError,
    "too_large": ChangesetTooLargeError,
    "stale_head": StaleHeadError,
    "unknown_head": UnknownRevisionError,
    "idempotency_conflict": IdempotencyConflictError,
    "failed_op": ChangesetOperationError,
    "lock_timeout": LedgerLockTimeoutError,
    "transaction_open": LedgerTransactionOpenError,
    "inconsistent": LedgerInconsistencyError,
    "idempotency_redacted": IdempotencyRedactedError,
    "target_live": RedactionTargetLiveError,
    "redaction_in_progress": RedactionInProgressError,
    "invalid_target": InvalidRedactionTargetError,
    "shapes_registered": ShapesRegisteredError,
    "observation_credential": ObservationCredentialError,
    "invalid_observation": ObservationError,
}


def from_commit_error(payload: Dict[str, Any]) -> LedgerError:
    """Map a ``CommitError`` wire object (contracts/changeset.schema.json) to an exception."""
    code = str(payload.get("error", ""))
    reason = str(payload.get("reason", "") or "")
    cls = _WIRE_MAP.get(code)
    if cls is None:
        return LedgerError(f"{code or 'unknown'}: {reason}")
    if cls is StaleHeadError:
        return StaleHeadError(reason or "stale head", current_head=payload.get("head"))
    if cls is ChangesetOperationError:
        idx = payload.get("op_index")
        op_index = int(idx) if idx is not None else -1
        # The one rejection that names the node it could not find gets the narrower
        # type (spec 217) without losing the index and reason FR-008 requires.
        if reason.startswith(_MISSING_NODE_PREFIX):
            return NodeNotFoundError(
                missing_node=reason[len(_MISSING_NODE_PREFIX) : -1],
                op_index=op_index,
                reason=reason,
            )
        return ChangesetOperationError(op_index, reason)
    if cls is ChangesetTooLargeError:
        limit = payload.get("limit")
        return ChangesetTooLargeError(int(limit) if limit is not None else None, reason)
    return cls(reason or code)


__all__ = [
    "LedgerError",
    "LedgerNotEnabledError",
    "LedgerDisabledError",
    "LedgerStrictModeError",
    "StaleHeadError",
    "UnknownRevisionError",
    "IdempotencyConflictError",
    "ChangesetOperationError",
    "ChangesetTooLargeError",
    "EmptyChangesetError",
    "ReconstructionTooLargeError",
    "NoGraphYetError",
    "ObservationError",
    "ObservationCredentialError",
    "AsOfWriteRefusedError",
    "AsOfUnsupportedError",
    "AsOfTooLargeError",
    "AsOfUnreadableError",
    "LedgerLockTimeoutError",
    "LedgerTransactionOpenError",
    "LedgerInconsistencyError",
    "LedgerHistoryExistsError",
    "NodeNotFoundError",
    "IdempotencyRedactedError",
    "RedactionTargetLiveError",
    "RedactionInProgressError",
    "InvalidRedactionTargetError",
    "LedgerVerificationReadError",
    "LedgerNotSealedError",
    "ShapeViolationError",
    "CouldNotValidateError",
    "ValidatorNotInstalledError",
    "ShapeMalformedError",
    "UnknownShapeError",
    "ShapesRegisteredError",
    "from_commit_error",
]
