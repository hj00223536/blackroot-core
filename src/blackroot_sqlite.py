"""Node-owned SQLite connection and explicit transaction boundary.

The coordinator exposes a guarded connection facade to stores. Participating
stores may execute SQL but cannot independently commit, roll back, or close
the node-owned connection.
"""
from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from urllib.parse import quote

from .blackroot_database_identity import DatabaseIdentityBinding
from .blackroot_data_dir_lock import DataDirectoryLock


class SQLiteTransactionCursor:
    """Cursor facade that does not expose its owning raw connection."""

    def __init__(self, cursor: sqlite3.Cursor):
        self._cursor = cursor

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchmany(self, size=None):
        return self._cursor.fetchmany() if size is None else self._cursor.fetchmany(size)

    def fetchall(self):
        return self._cursor.fetchall()

    @property
    def rowcount(self):
        return self._cursor.rowcount

    @property
    def lastrowid(self):
        return self._cursor.lastrowid

    @property
    def description(self):
        return self._cursor.description

    def __iter__(self):
        return iter(self._cursor)

    def close(self):
        self._cursor.close()


class SQLiteTransactionConnection:
    """Restricted view of a coordinator-owned SQLite connection."""

    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection

    def execute(self, *args, **kwargs):
        return SQLiteTransactionCursor(self._connection.execute(*args, **kwargs))

    def executemany(self, *args, **kwargs):
        return SQLiteTransactionCursor(self._connection.executemany(*args, **kwargs))

    def executescript(self, *args, **kwargs):
        raise RuntimeError(
            "executescript is disabled on a coordinator-owned connection; "
            "it may implicitly commit the outer transaction"
        )

    def cursor(self, *args, **kwargs):
        return SQLiteTransactionCursor(self._connection.cursor(*args, **kwargs))

    @property
    def in_transaction(self) -> bool:
        return self._connection.in_transaction

    def commit(self) -> None:
        raise RuntimeError("store cannot commit a coordinator-owned transaction")

    def rollback(self) -> None:
        raise RuntimeError("store cannot roll back a coordinator-owned transaction")

    def close(self) -> None:
        raise RuntimeError("store cannot close a coordinator-owned connection")

    def __enter__(self) -> "SQLiteTransactionConnection":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        # Deliberately do not commit or roll back: the coordinator owns that.
        return None


class SQLiteTransactionCoordinator:
    """Own one SQLite connection and serialize caller-owned write transactions."""

    def __init__(self, path: str | Path, *, timeout: float = 10.0, identity_binding: DatabaseIdentityBinding | None = None, data_directory_lock: DataDirectoryLock | None = None):
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.path = str(Path(path).expanduser())
        self.timeout = float(timeout)
        self._connection: sqlite3.Connection | None = None
        self._transaction_active = False
        self._facade: SQLiteTransactionConnection | None = None
        self.identity_binding = identity_binding
        self.data_directory_lock = data_directory_lock
        if identity_binding is not None and not isinstance(identity_binding, DatabaseIdentityBinding):
            raise TypeError("identity_binding must be a DatabaseIdentityBinding")
        if identity_binding is not None and (data_directory_lock is None or not data_directory_lock.is_held):
            raise RuntimeError("database identity enforcement requires the held data-directory lock")

    def _validate_identity_connection(self, connection: sqlite3.Connection) -> None:
        """Validate identity using an already-open connection without writing."""
        if self.identity_binding is None:
            return
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        if "blackroot_database_identity" not in tables:
            if tables:
                raise RuntimeError(
                    "existing database has no BLACKROOT identity; refusing to modify it"
                )
            return
        rows = connection.execute(
            "SELECT key, value FROM blackroot_database_identity"
        ).fetchall()
        actual = DatabaseIdentityBinding.from_metadata(dict(rows))
        self.identity_binding.require_match(actual)

    def _preflight_identity_readonly(self) -> None:
        """Validate an existing database without creating or changing it."""
        if self.identity_binding is None:
            return
        if self.data_directory_lock is None or not self.data_directory_lock.is_held:
            raise RuntimeError("database identity check requires the held data-directory lock")
        path = Path(self.path)
        wal_path = Path(str(path) + "-wal")
        shm_path = Path(str(path) + "-shm")
        rollback_journal = Path(str(path) + "-journal")
        sidecars_exist = wal_path.exists() or shm_path.exists() or rollback_journal.exists()
        if not path.exists():
            if sidecars_exist:
                raise RuntimeError(
                    "database sidecars exist without the main database; refusing unsafe initialization"
                )
            return
        if not path.is_file():
            raise RuntimeError("database path must be a regular file")
        database_size = path.stat().st_size
        if rollback_journal.exists():
            raise RuntimeError(
                "database has a rollback journal; refusing preflight that could trigger recovery"
            )
        if wal_path.exists() and not shm_path.exists():
            raise RuntimeError(
                "database has a WAL without its shared-memory sidecar; refusing unsafe read-only preflight"
            )
        if database_size == 0:
            if sidecars_exist:
                raise RuntimeError(
                    "empty database has SQLite sidecars; refusing unsafe initialization"
                )
            return
        # immutable=1 prevents SQLite from creating a missing -shm file for
        # a clean, checkpointed database. If a WAL is present, use ordinary
        # read-only mode only when its existing -shm companion is available.
        query = "mode=ro" if wal_path.exists() else "mode=ro&immutable=1"
        uri = "file:" + quote(str(path.resolve()), safe="/") + "?" + query
        connection = sqlite3.connect(uri, uri=True, timeout=self.timeout)
        try:
            self._validate_identity_connection(connection)
        finally:
            connection.close()

    def _persist_identity(self, connection: sqlite3.Connection) -> None:
        if self.identity_binding is None:
            return
        if self.data_directory_lock is None or not self.data_directory_lock.is_held:
            raise RuntimeError("database identity write requires the held data-directory lock")
        connection.execute("CREATE TABLE IF NOT EXISTS blackroot_database_identity (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID")
        rows = connection.execute("SELECT key, value FROM blackroot_database_identity").fetchall()
        if rows:
            self.identity_binding.require_match(DatabaseIdentityBinding.from_metadata(dict(rows)))
            return
        existing = connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name != 'blackroot_database_identity'").fetchall()
        if existing:
            raise RuntimeError("refusing to bind identity to a pre-existing unbound database")
        connection.executemany("INSERT INTO blackroot_database_identity(key, value) VALUES(?, ?)", self.identity_binding.to_metadata().items())

    def _ensure_wal_mode(self, connection: sqlite3.Connection) -> None:
        """Enable WAL only after the identity and initial schema transaction commits."""
        deadline = time.monotonic() + self.timeout
        while True:
            mode = connection.execute("PRAGMA journal_mode").fetchone()[0].lower()
            if mode == "wal":
                break
            try:
                connection.execute("PRAGMA journal_mode = WAL")
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
        connection.execute("PRAGMA synchronous = FULL")

    def __enter__(self) -> "SQLiteTransactionCoordinator":
        if self._connection is not None:
            raise RuntimeError("SQLite coordinator is already open")
        self._preflight_identity_readonly()
        connection = sqlite3.connect(self.path, timeout=self.timeout)
        try:
            # Revalidate after acquiring the writable handle but before any
            # PRAGMA or journal-mode transition can mutate database state.
            self._validate_identity_connection(connection)
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(f"PRAGMA busy_timeout = {int(self.timeout * 1000)}")
        except BaseException:
            connection.close()
            raise
        self._connection = connection
        self._facade = SQLiteTransactionConnection(connection)
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        connection = self._connection
        if connection is None:
            return
        try:
            if connection.in_transaction:
                connection.rollback()
        finally:
            connection.close()
            self._connection = None
            self._facade = None
            self._transaction_active = False

    @property
    def is_open(self) -> bool:
        """Whether the coordinator currently owns an open SQLite connection."""
        return self._connection is not None

    @property
    def connection(self) -> SQLiteTransactionConnection:
        if self._facade is None:
            raise RuntimeError("SQLite coordinator is not open")
        return self._facade

    @contextmanager
    def transaction(self) -> Iterator[SQLiteTransactionConnection]:
        """Commit once on success; roll back on every exceptional exit."""
        connection = self._connection
        facade = self.connection
        if connection is None:
            raise RuntimeError("SQLite coordinator is not open")
        if self._transaction_active or connection.in_transaction:
            raise RuntimeError("nested or externally-started transactions are not supported")
        self._transaction_active = True
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._persist_identity(connection)
            yield facade
            connection.commit()
            self._ensure_wal_mode(connection)
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            self._transaction_active = False
