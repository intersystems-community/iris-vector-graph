"""Immutable graph revision ledger and atomic changesets (spec 213).

Usage::

    from iris_vector_graph.ledger import Changeset
    engine.ledger.enable()
    cs = Changeset(actor="ingest:etl", actor_type="ingest")
    cs.create_node("pump-7", labels=["Equipment"])
    result = engine.ledger.commit(cs)
"""

from .asof import AsOf, AsOfServed
from .changeset import ACTOR_TYPES, RESERVED_PROPERTIES, UNREADABLE_REASONS, Changeset, OpRef, canonical_dumps
from .client import (
    CommitResult,
    GraphLedger,
    HistoryPage,
    LedgerCounters,
    RedactionReceipt,
    Revision,
    RevisionInfo,
)
from .diff_report import GROUPS as DIFF_GROUPS
from .diff_report import DiffReport
from .observation import Observation
from .errors import (
    AsOfTooLargeError,
    AsOfUnreadableError,
    AsOfUnsupportedError,
    AsOfWriteRefusedError,
    NoGraphYetError,
    ChangesetOperationError,
    ChangesetTooLargeError,
    EmptyChangesetError,
    IdempotencyConflictError,
    IdempotencyRedactedError,
    InvalidRedactionTargetError,
    LedgerDisabledError,
    LedgerError,
    LedgerHistoryExistsError,
    LedgerInconsistencyError,
    LedgerLockTimeoutError,
    LedgerNotEnabledError,
    LedgerNotSealedError,
    LedgerStrictModeError,
    LedgerTransactionOpenError,
    LedgerVerificationReadError,
    NodeNotFoundError,
    CouldNotValidateError,
    ObservationCredentialError,
    ObservationError,
    ReconstructionTooLargeError,
    RedactionInProgressError,
    RedactionTargetLiveError,
    ShapeMalformedError,
    ShapeViolationError,
    StaleHeadError,
    UnknownRevisionError,
    UnknownShapeError,
    ValidatorNotInstalledError,
)
from .shapes import Shape, ShapeRegistration, ShapeSet

__all__ = [
    "Changeset",
    "OpRef",
    "RESERVED_PROPERTIES",
    "ACTOR_TYPES",
    "UNREADABLE_REASONS",
    "canonical_dumps",
    "GraphLedger",
    "RevisionInfo",
    "CommitResult",
    "HistoryPage",
    "Revision",
    "DiffReport",
    "DIFF_GROUPS",
    "LedgerCounters",
    "RedactionReceipt",
    "IdempotencyRedactedError",
    "InvalidRedactionTargetError",
    "RedactionInProgressError",
    "RedactionTargetLiveError",
    "LedgerError",
    "LedgerHistoryExistsError",
    "NodeNotFoundError",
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
    "LedgerLockTimeoutError",
    "LedgerTransactionOpenError",
    "LedgerInconsistencyError",
    "LedgerNotSealedError",
    "LedgerVerificationReadError",
    "Shape",
    "ShapeSet",
    "ShapeRegistration",
    "ShapeViolationError",
    "CouldNotValidateError",
    "ValidatorNotInstalledError",
    "ShapeMalformedError",
    "UnknownShapeError",
    "AsOf",
    "AsOfServed",
    "AsOfTooLargeError",
    "AsOfUnreadableError",
    "AsOfUnsupportedError",
    "AsOfWriteRefusedError",
    "NoGraphYetError",
    "Observation",
    "ObservationError",
    "ObservationCredentialError",
]
