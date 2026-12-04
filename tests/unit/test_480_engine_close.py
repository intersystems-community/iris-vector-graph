"""4.8.0: ``IRISGraphEngine.close()`` and ``with IRISGraphEngine.from_connect(...) as engine``.

Found by a LlamaIndex property-graph store built on IVG: the engine had no public ``close()``, so the second
connection ``_iris_obj`` opens for Native API calls (``_native_conn``) stayed open until the process ended, holding a
licence unit on Community, and the store reached into ``engine._native_conn`` to close it. A connection the engine
opened itself (``from_connect``, ``from_wrapper``, a reconnect) was never closed either.

``close()`` closes the native connection and the connections the engine opened, and never one a caller handed it. A
closed engine raises ``EngineClosedError`` on use instead of reopening a connection: the reconnect probe reads
"closed" in a driver message as a dropped connection, and would otherwise open a new one without a word.
"""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from iris_vector_graph import EngineClosedError, IVGError
from iris_vector_graph.engine import IRISGraphEngine


def _conn():
    conn = MagicMock(name="conn")
    cursor = MagicMock(name="cursor")
    conn.cursor.return_value = cursor
    cursor.fetchall.return_value = []
    cursor.fetchone.return_value = (0,)
    cursor.description = []
    return conn


@contextmanager
def _patched_dbapi_connect(*conns):
    """``iris.dbapi`` as the engine reads it (an attribute of ``iris``); see test_engine_unit.py for why not
    ``patch("iris.dbapi.connect")``."""
    import iris

    connect = MagicMock(side_effect=list(conns))
    with patch.object(iris, "dbapi", MagicMock(connect=connect)):
        yield connect


def _from_connect(conn):
    with _patched_dbapi_connect(conn):
        return IRISGraphEngine.from_connect(
            hostname="h", port=1972, namespace="APP", username="u", password="p", embedding_dimension=4
        )


class TestWhatCloseCloses:
    def test_from_connect_closes_the_connection_it_opened(self):
        conn = _conn()
        eng = _from_connect(conn)
        eng.close()
        conn.close.assert_called_once_with()

    def test_a_callers_connection_is_never_closed(self):
        conn = _conn()
        eng = IRISGraphEngine(conn, embedding_dimension=4)
        eng.close()
        conn.close.assert_not_called()

    def test_the_native_connection_is_closed_and_dropped(self):
        conn = _conn()
        eng = IRISGraphEngine(conn, embedding_dimension=4)
        native = MagicMock(name="native_conn")
        eng._native_conn = native
        eng.close()
        native.close.assert_called_once_with()
        assert eng._native_conn is None
        conn.close.assert_not_called()  # the caller's, still

    def test_a_reconnected_connection_is_the_engines_own(self):
        first, second = _conn(), _conn()
        eng = _from_connect(first)
        first.cursor.return_value.execute.side_effect = Exception("broken pipe")
        with _patched_dbapi_connect(second):
            eng._reconnect_if_stale()
        assert eng.conn is second
        eng.close()
        first.close.assert_called_once_with()
        second.close.assert_called_once_with()

    def test_from_wrapper_owns_the_connection_it_opened(self):
        conn = _conn()
        wrapper = MagicMock(runtime=SimpleNamespace(state="external"))
        wrapper.dbapi.connect.return_value = conn
        with patch.dict("sys.modules", {"iris": wrapper}):
            eng = IRISGraphEngine.from_wrapper(hostname="h", namespace="APP", embedding_dimension=4)
        eng.close()
        conn.close.assert_called_once_with()

    def test_close_is_idempotent(self):
        conn = _conn()
        eng = _from_connect(conn)
        native = MagicMock(name="native_conn")
        eng._native_conn = native
        eng.close()
        eng.close()
        conn.close.assert_called_once_with()
        native.close.assert_called_once_with()

    def test_a_failing_close_still_closes_the_rest_and_says_so(self, caplog):
        conn = _conn()
        eng = _from_connect(conn)
        native = MagicMock(name="native_conn")
        native.close.side_effect = RuntimeError("EPIPE")
        eng._native_conn = native
        with caplog.at_level("WARNING", logger="iris_vector_graph.engine"):
            eng.close()
        conn.close.assert_called_once_with()
        assert "EPIPE" in caplog.text


class TestAClosedEngine:
    def test_a_public_call_raises(self):
        eng = IRISGraphEngine(_conn(), embedding_dimension=4)
        eng.close()
        with pytest.raises(EngineClosedError, match="closed"):
            eng.execute_cypher("MATCH (n) RETURN n")
        with pytest.raises(EngineClosedError):
            eng.create_node("a")
        with pytest.raises(EngineClosedError):
            eng.cypher.execute_cypher("MATCH (n) RETURN n")  # a sub-engine forwards to the engine's own method

    def test_it_is_an_ivg_error_and_a_runtime_error(self):
        assert issubclass(EngineClosedError, IVGError)
        assert issubclass(EngineClosedError, RuntimeError)

    def test_reading_the_connection_raises(self):
        eng = IRISGraphEngine(_conn(), embedding_dimension=4)
        eng.close()
        with pytest.raises(EngineClosedError):
            eng.conn

    def test_nothing_reopens_a_connection(self):
        conn = _conn()
        eng = _from_connect(conn)
        eng.close()
        with _patched_dbapi_connect() as connect:
            with pytest.raises(EngineClosedError):
                eng._reconnect_if_stale()
            with pytest.raises(EngineClosedError):
                eng._iris_obj()
        connect.assert_not_called()

    def test_close_again_is_allowed(self):
        eng = IRISGraphEngine(_conn(), embedding_dimension=4)
        eng.close()
        eng.close()


class TestContextManager:
    def test_with_closes_on_exit(self):
        conn = _conn()
        with _from_connect(conn) as eng:
            assert isinstance(eng, IRISGraphEngine)
            conn.close.assert_not_called()
        conn.close.assert_called_once_with()

    def test_with_closes_when_the_body_raises_and_the_error_propagates(self):
        conn = _conn()
        with pytest.raises(ValueError, match="body"):
            with _from_connect(conn):
                raise ValueError("body")
        conn.close.assert_called_once_with()

    def test_with_on_a_callers_connection_leaves_it_open(self):
        conn = _conn()
        with IRISGraphEngine(conn, embedding_dimension=4) as eng:
            pass
        conn.close.assert_not_called()
        with pytest.raises(EngineClosedError):
            eng.execute_cypher("MATCH (n) RETURN n")

    def test_entering_a_closed_engine_raises(self):
        eng = IRISGraphEngine(_conn(), embedding_dimension=4)
        eng.close()
        with pytest.raises(EngineClosedError):
            with eng:
                pass
