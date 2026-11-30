"""Observation: where a recorded state was read from (spec 265 story 8, FR-044 to FR-049).

An application that stores its state in IVG may record a state it read from another instance. The revision then says
which instance, over which connection, and when the caller read it. All three are asserted by the caller. They are
metadata of the revision, like its message and source: they are not chained (a redaction clears them without changing
a chain hash), they are not graph state (no diff entry, no state root), and the commit time stays the only time that
orders history or serves as-of reads.

The connection descriptor is a short flat object: ``{"kind": "native-api", "endpoint": "plant-a-primary",
"namespace": "PROD"}``. It names how the state was reached. It never holds a secret, and this module is where that is
enforced: a descriptor or an instance label that looks like it holds a credential is refused (:func:`check_text`,
:func:`check_connection`) before it is sent anywhere, so a credential is never stored, and the PROV-O export writes
only the descriptor's ``kind`` and ``endpoint``.

The credential rule, in full. A descriptor or label is refused when

* a name in the descriptor is a credential name: after lower-casing and removing ``_ - .`` and spaces, it is one of
  ``key pass pwd sig sas cred creds``, or contains one of ``password passwd passphrase secret token apikey accesskey
  privatekey credential authorization bearer cookie sessionid signature``;
* a value (or the instance label) has the shape of a credential: ``user:password@host`` (with or without a scheme), a
  ``password=``, ``pwd=``, ``secret=``, ``token=``, ``apikey=``, ``accesskey=`` or ``authorization=`` assignment (a
  connection string or a query string), a ``Bearer`` or ``Basic`` header value, a JSON web token, an AWS access key
  id, a private key block, a GitHub, Slack or OpenAI style token prefix, or an opaque run of 32 or more base64
  characters that holds a letter and a digit (a key, a hash).

The rule is deliberately a little broad: a refused label is renamed, a stored secret cannot be taken back. A refusal
names the field and the kind of credential, never the value.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional

from .errors import ObservationCredentialError, ObservationError

INSTANCE_MAX = 256
CONNECTION_KEYS_MAX = 16
CONNECTION_NAME_MAX = 64
CONNECTION_VALUE_MAX = 256
CONNECTION_TOTAL_MAX = 1024

_NAME_OK = re.compile(r"^[A-Za-z0-9_.-]+$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

_CRED_NAME_EXACT = frozenset({"key", "pass", "pwd", "sig", "sas", "cred", "creds"})
_CRED_NAME_PART = (
    "password", "passwd", "passphrase", "secret", "token", "apikey", "accesskey", "privatekey", "credential",
    "authorization", "bearer", "cookie", "sessionid", "signature",
)

_ASSIGN = (
    r"(?:pwd|password|passwd|passphrase|secret|token|api[_-]?key|access[_-]?key|authorization|credentials?)"
)
_VALUE_SHAPES = (
    ("a user and password before the host", re.compile(r"[^/\s:@]+:[^/\s@]+@[^/\s@]")),
    ("a password or token assignment", re.compile(rf"(?i)(?:^|[^a-z0-9])[a-z0-9_.-]*{_ASSIGN}\s*=\s*\S")),
    ("a signature assignment", re.compile(r"(?i)(?:^|[?&;\s])(?:sig|signature)\s*=\s*\S")),
    ("a Bearer or Basic header value", re.compile(r"(?i)^\s*(?:bearer|basic)\s+[A-Za-z0-9+/=._~-]{8,}")),
    ("a JSON web token", re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")),
    ("an AWS access key id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("a private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("a service token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|sk-[A-Za-z0-9_-]{20,})")),
)
_OPAQUE = re.compile(r"^[A-Za-z0-9+/=]{32,}$")


def connection_json(connection: Mapping[str, Any]) -> str:
    """The text of the descriptor as the ledger stores it (``obs_connection``): compact JSON, names in order."""
    return json.dumps(dict(sorted(connection.items())), separators=(",", ":"), ensure_ascii=False)


def connection_json_length(connection: Mapping[str, Any]) -> int:
    """Its length as the column counts it: UTF-16 code units (a character outside the BMP is two)."""
    return len(connection_json(connection).encode("utf-16-le")) // 2


def _credential_kind_of_text(text: str) -> Optional[str]:
    for kind, pattern in _VALUE_SHAPES:
        if pattern.search(text):
            return kind
    if _OPAQUE.match(text) and re.search(r"[A-Za-z]", text) and re.search(r"[0-9]", text):
        return "an opaque secret-shaped string"
    return None


def _credential_kind_of_name(name: str) -> Optional[str]:
    norm = re.sub(r"[ _.\-]", "", name.lower())
    if norm in _CRED_NAME_EXACT or any(part in norm for part in _CRED_NAME_PART):
        return "a credential name"
    return None


def check_text(text: str, where: str) -> None:
    """Raise :class:`ObservationCredentialError` when ``text`` has the shape of a credential. ``where`` names the field."""
    kind = _credential_kind_of_text(text)
    if kind:
        raise ObservationCredentialError(f"{where} looks like it holds a credential ({kind}); it is not stored")


def check_connection(connection: Mapping[str, Any]) -> None:
    """Raise when a name or a value of the descriptor is a credential."""
    for name, value in connection.items():
        if _credential_kind_of_name(name):
            raise ObservationCredentialError(
                f"connection name {name!r} is a credential name; a descriptor names how a state was reached, "
                "never how to authenticate, and nothing is stored"
            )
        if isinstance(value, str):
            check_text(value, f"connection[{name!r}]")


def _check_instance(instance: Any) -> None:
    if not isinstance(instance, str) or not 1 <= len(instance) <= INSTANCE_MAX:
        raise ObservationError(f"instance must be a string of 1 to {INSTANCE_MAX} characters")
    if _CONTROL.search(instance):
        raise ObservationError("instance holds a control character")
    check_text(instance, "instance")


def _check_read_ms(read_ms: Any) -> None:
    if isinstance(read_ms, bool) or not isinstance(read_ms, int) or read_ms < 0:
        raise ObservationError("read_ms must be a non-negative integer (epoch milliseconds)")


def _check_shape(connection: Any) -> None:
    if not isinstance(connection, dict) or not connection:
        raise ObservationError("connection must be a non-empty object of names and values")
    if len(connection) > CONNECTION_KEYS_MAX:
        raise ObservationError(f"connection has more than {CONNECTION_KEYS_MAX} names")
    for name, value in connection.items():
        if not isinstance(name, str) or not _NAME_OK.match(name) or len(name) > CONNECTION_NAME_MAX:
            raise ObservationError(
                f"connection name {name!r} is not 1 to {CONNECTION_NAME_MAX} letters, digits, underscore, dot or dash"
            )
        if isinstance(value, bool) or isinstance(value, (int, float)):
            continue
        if not isinstance(value, str):
            raise ObservationError(f"connection must be flat: {name!r} is a {type(value).__name__}, not text or a number")
        if len(value) > CONNECTION_VALUE_MAX:
            raise ObservationError(f"connection value {name!r} is longer than {CONNECTION_VALUE_MAX} characters (256)")
        if _CONTROL.search(value):
            raise ObservationError(f"connection value {name!r} holds a control character")
    # the bound is the text the column holds (obs_connection, %String(MAXLEN=1024)), quotes and separators included
    if connection_json_length(connection) > CONNECTION_TOTAL_MAX:
        raise ObservationError(
            f"connection is longer than {CONNECTION_TOTAL_MAX} characters as JSON text (1024): "
            "fewer or shorter names and values"
        )


@dataclass(frozen=True)
class Observation:
    """Instance label, connection descriptor and read time of a recorded state. Each is optional; at least one is given.

    ``read_ms`` is when the caller read the state, in epoch milliseconds, as the caller says it. It orders nothing.
    Construction validates, and refuses a credential (:class:`~iris_vector_graph.ledger.errors.ObservationCredentialError`).
    """

    instance: Optional[str] = None
    connection: Optional[Dict[str, Any]] = None
    read_ms: Optional[int] = None

    def __post_init__(self) -> None:
        if self.instance is None and self.connection is None and self.read_ms is None:
            raise ObservationError("an observation names at least one of instance, connection and read_ms")
        if self.instance is not None:
            _check_instance(self.instance)
        if self.connection is not None:
            _check_shape(self.connection)
            check_connection(self.connection)
        if self.read_ms is not None:
            _check_read_ms(self.read_ms)

    @classmethod
    def coerce(cls, value: Any) -> "Observation":
        """``value`` as an Observation: one is returned as it is, a dict is validated into one."""
        if isinstance(value, Observation):
            return value
        if isinstance(value, dict):
            extra = set(value) - {"instance", "connection", "read_ms"}
            if extra:
                raise ObservationError(f"an observation has instance, connection and read_ms, not {sorted(extra)}")
            return cls(**value)
        raise ObservationError(f"an observation is an Observation or a dict, not {type(value).__name__}")

    def to_wire(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        if self.connection is not None:
            out["connection"] = dict(sorted(self.connection.items()))
        if self.instance is not None:
            out["instance"] = self.instance
        if self.read_ms is not None:
            out["read_ms"] = int(self.read_ms)
        return out

    @classmethod
    def from_wire(cls, d: Mapping[str, Any]) -> "Observation":
        """What a ledger holds, read back as it is: not re-checked, so a stored value is never hidden or refused on
        reading (the export still withholds what is not safe, see :func:`prov_lines`)."""
        obs = object.__new__(cls)
        object.__setattr__(obs, "instance", d.get("instance") or None)
        conn = d.get("connection")
        object.__setattr__(obs, "connection", dict(conn) if conn else None)
        read_ms = d.get("read_ms")
        object.__setattr__(obs, "read_ms", None if read_ms in (None, "") else int(read_ms))
        return obs


def from_columns(instance: Any, connection_json: Any, read_ms: Any) -> Optional[Observation]:
    """The observation held by a revision row's three columns, or None when all three are empty (none recorded, or
    cleared by a redaction)."""
    import json

    conn = None
    if connection_json not in (None, ""):
        try:
            conn = json.loads(connection_json)
        except ValueError as e:
            raise ObservationError(f"obs_connection holds text that is not JSON ({e})") from e
        if not isinstance(conn, dict):
            raise ObservationError("obs_connection holds JSON that is not an object")
    if instance in (None, "") and not conn and read_ms in (None, ""):
        return None
    return Observation.from_wire({"instance": instance, "connection": conn, "read_ms": read_ms})


# --------------------------------------------------------------------------- #
# the PROV-O amendment (spec 264)
# --------------------------------------------------------------------------- #

_IVG_NS = "urn:ivg:vocab/"
_XSD_NS = "http://www.w3.org/2001/XMLSchema#"


def _escape_literal(text: str) -> str:
    out: List[str] = []
    for ch in text:
        o = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif o < 0x20 or o in (0x7F, 0x85, 0x2028, 0x2029) or 0xD800 <= o <= 0xDFFF:
            out.append(f"\\u{o:04X}")
        else:
            out.append(ch)
    return "".join(out)


def _datetime(ms: int) -> str:
    from datetime import datetime, timedelta, timezone

    m = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=int(ms))
    return f"{m:%Y-%m-%dT%H:%M:%S}.{m.microsecond // 1000:03d}Z"


def prov_lines(revision_iri: str, obs: Optional[Observation]) -> List[str]:
    """The N-Triples lines the PROV-O export (spec 264) adds for one revision's observation, sorted.

    ``ivg:instance`` (the label), ``ivg:readAtTime`` (``xsd:dateTime``, UTC, milliseconds), ``ivg:connectionKind`` and
    ``ivg:connectionEndpoint`` (the descriptor's ``kind`` and ``endpoint``): nothing else of the descriptor is exported.
    A part that is absent, or that a stored value makes unsafe to write (it passes the credential rule only if it
    is not a credential), is left out. A revision with no observation, or one whose observation a redaction cleared,
    has none. The caller adds these lines to the revision's other triples, after the redaction check.
    """
    if obs is None:
        return []
    out: List[str] = []

    def lit(predicate: str, text: Any) -> None:
        if isinstance(text, str) and text and _credential_kind_of_text(text) is None:
            out.append(f'<{revision_iri}> <{_IVG_NS}{predicate}> "{_escape_literal(text)}" .')

    lit("instance", obs.instance)
    if obs.read_ms is not None:
        out.append(f'<{revision_iri}> <{_IVG_NS}readAtTime> "{_datetime(obs.read_ms)}"^^<{_XSD_NS}dateTime> .')
    conn = obs.connection or {}
    lit("connectionKind", conn.get("kind"))
    lit("connectionEndpoint", conn.get("endpoint"))
    return sorted(out)


__all__ = [
    "Observation",
    "check_connection",
    "check_text",
    "from_columns",
    "prov_lines",
]
