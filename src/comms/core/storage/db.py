"""Opening ``comms.db`` fail-closed, and the one write-transaction helper (design §2).

Measured on SQLCipher 4.12.0 community: ``PRAGMA key`` accepts a wrong key and
fails only at the first read, and a keyless open of a new file creates a
plaintext database. So the key is length-checked before ``connect``, proved by
a read before returning, and a fresh file's header is checked after its first
page is written.

``CommsConnection`` may be used from several threads, one at a time (R-TG6): every statement and
fetch takes the connection's ``Turn``, and a transaction keeps it from ``BEGIN`` to its end, so
no thread ever sees or joins another's open transaction.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import sqlcipher3

from comms.core.turn import Turn

__all__ = [
    "KEY_ERROR",
    "CommsConnection",
    "CommsDbKeyError",
    "TransactionIOError",
    "io_guard",
    "open_comms_db",
    "require_tx",
    "write_tx",
]

KEY_ERROR = "comms database key is invalid"
_KEY_ERROR = KEY_ERROR
_PLAINTEXT_HEADER = b"SQLite format 3\x00"


class CommsDbKeyError(Exception):
    """The key is malformed or does not open this database. The message is fixed."""


class TransactionIOError(RuntimeError):
    """An external side effect was attempted while a comms.db transaction is open (R18)."""


class _Cursor(sqlcipher3.dbapi2.Cursor):  # type: ignore[misc]
    """Rows are read under the turn too: SQLite steps them as they are fetched."""

    def fetchone(self) -> Any:
        with self.connection.turn.held():
            return super().fetchone()

    def fetchmany(self, *args: Any, **kwargs: Any) -> Any:
        with self.connection.turn.held():
            return super().fetchmany(*args, **kwargs)

    def fetchall(self) -> Any:
        with self.connection.turn.held():
            return super().fetchall()

    def __next__(self) -> Any:
        with self.connection.turn.held():
            return super().__next__()


class CommsConnection(sqlcipher3.dbapi2.Connection):  # type: ignore[misc]
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.turn = Turn()
        super().__init__(*args, **kwargs)

    def cursor(self, factory: Any = _Cursor) -> Any:
        return super().cursor(factory)

    @property
    def in_transaction(self) -> bool:
        """This thread's own transaction: another's is waited out, never reported."""
        with self.turn.held():
            return bool(super().in_transaction)

    def execute(self, *args: Any) -> Any:
        self.turn.acquire()
        before = self.turn.in_transaction
        try:
            return super().execute(*args)
        finally:
            after = bool(super().in_transaction)
            self.turn.in_transaction = after
            if before and not after:
                self.turn.release()  # the one BEGIN kept
            if before or not after:
                self.turn.release()  # a BEGIN keeps this one until its COMMIT or ROLLBACK

    def close(self) -> None:
        """Waits for the thread at work; one that is in a provider call can never write again."""
        with self.turn.held():
            self.turn.close()
            super().close()


def open_comms_db(path: Path, key: bytes) -> Any:
    """Open (or create) ``comms.db`` at ``path`` with a raw 256-bit key.

    ``key`` must be exactly 32 bytes of CSPRNG key material, supplied by the
    runtime (5e): never password-derived, never padded. It is used as a raw
    SQLCipher key (no KDF) and never appears in any error, repr or log.
    """
    if not isinstance(key, bytes) or len(key) != 32:
        raise CommsDbKeyError(_KEY_ERROR)
    fresh = not path.exists()
    conn = sqlcipher3.connect(
        str(path),
        isolation_level=None,
        timeout=5.0,
        factory=CommsConnection,
        check_same_thread=False,  # the turn serialises every use
    )
    try:
        conn.execute(f"PRAGMA key = \"x'{key.hex()}'\"")
        if not conn.execute("PRAGMA cipher_version").fetchone()[0]:
            raise CommsDbKeyError(_KEY_ERROR)
        try:
            conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlcipher3.dbapi2.DatabaseError:
            raise CommsDbKeyError(_KEY_ERROR) from None
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("PRAGMA secure_delete = ON")  # freed pages are zeroed (A15, B19)
        if fresh:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY)")
            if path.read_bytes()[:16] == _PLAINTEXT_HEADER:
                conn.close()
                path.unlink()
                raise CommsDbKeyError(_KEY_ERROR)
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def write_tx(conn: Any) -> Iterator[Any]:
    """``BEGIN IMMEDIATE`` … ``COMMIT``, or ``ROLLBACK`` on any exception. Never nested."""
    if conn.in_transaction:
        raise RuntimeError("nested comms.db transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute(
            "COMMIT"
        )  # inside the try: a failed COMMIT must not leave the transaction open
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def require_tx(conn: Any) -> None:
    """A ``*_in_tx`` write runs inside its caller's transaction, never on its own."""
    if not conn.in_transaction:
        raise RuntimeError("this write runs inside a comms.db transaction")


def io_guard(conn: Any) -> None:
    """Refuse an external side effect while a transaction is open (R18)."""
    if conn.in_transaction:
        raise TransactionIOError("external I/O inside a comms.db transaction")
