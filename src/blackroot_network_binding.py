"""Exact local network-identity binding for coordinated node storage.

This is a local consistency guard, not an authenticated network pin. It does
not make a database or network suitable for public/Mainnet operation.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote


_TABLE = "blackroot_network_binding"
_COLUMNS = (
    ("singleton", "INTEGER", 0, 1),
    ("schema_version", "INTEGER", 1, 0),
    ("network_id", "BLOB", 1, 0),
    ("message_magic", "BLOB", 1, 0),
    ("protocol_version", "INTEGER", 1, 0),
    ("genesis_hash", "BLOB", 1, 0),
    ("pow_limit_be", "BLOB", 1, 0),
)


@dataclass(frozen=True, slots=True)
class PersistentNetworkBinding:
    """The exact local network fields persisted with a coordinated node DB."""

    network_id: bytes
    message_magic: bytes
    protocol_version: int
    genesis_hash: bytes
    pow_limit_be: bytes
    schema_version: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.network_id, bytes) or len(self.network_id) != 32:
            raise ValueError("binding network_id must be exactly 32 raw bytes")
        if not isinstance(self.message_magic, bytes) or len(self.message_magic) != 4:
            raise ValueError("binding message_magic must be exactly 4 raw bytes")
        if type(self.protocol_version) is not int or self.protocol_version <= 0:
            raise ValueError("binding protocol_version must be a positive integer")
        if not isinstance(self.genesis_hash, bytes) or len(self.genesis_hash) != 32:
            raise ValueError("binding genesis_hash must be exactly 32 raw bytes")
        if not isinstance(self.pow_limit_be, bytes) or len(self.pow_limit_be) != 32:
            raise ValueError("binding pow_limit_be must be exactly 32 raw bytes")
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("unsupported network binding schema_version")

    @classmethod
    def from_config(cls, config) -> "PersistentNetworkBinding":
        """Build the binding from the already validated local TestnetConfig."""
        from .blackroot_node_config import TestnetConfig
        from .blackroot_network_identity import NetworkIdentity

        if not isinstance(config, TestnetConfig):
            raise TypeError("config must be a validated TestnetConfig")
        if not isinstance(config.network_id, NetworkIdentity):
            raise TypeError("config must use canonical NetworkIdentity")
        return cls(
            network_id=config.network_id.value,
            message_magic=config.message_magic,
            protocol_version=config.protocol_version,
            genesis_hash=config.genesis_hash,
            pow_limit_be=config.pow_limit.to_bytes(32, "big"),
        )

    def _expected_row(self):
        return (
            1,
            self.schema_version,
            self.network_id,
            self.message_magic,
            self.protocol_version,
            self.genesis_hash,
            self.pow_limit_be,
        )

    @staticmethod
    def _user_tables(db) -> set[str]:
        return {
            row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }

    @staticmethod
    def _validate_table(db) -> None:
        info = db.execute(f"PRAGMA table_info({_TABLE})").fetchall()
        actual = tuple((row[1], row[2].upper(), row[3], row[5]) for row in info)
        if actual != _COLUMNS:
            raise RuntimeError("network binding table schema is malformed or has unknown fields")

    def _validate_existing(self, db) -> None:
        self._validate_table(db)
        rows = db.execute(
            f"SELECT singleton, schema_version, network_id, message_magic, "
            f"protocol_version, genesis_hash, pow_limit_be FROM {_TABLE}"
        ).fetchall()
        if len(rows) != 1:
            raise RuntimeError("network binding must contain exactly one complete record")
        row = rows[0]
        if row != self._expected_row():
            raise RuntimeError("persistent database network binding does not match configured identity")

    def preflight_read_only(self, database_path: str | Path) -> None:
        """Validate binding before SQLite is ever opened writable or WAL is changed."""
        path = Path(database_path).expanduser().absolute()
        if not path.exists() or path.stat().st_size == 0:
            return
        # SQLite's normal read-only open may create -shm/-wal sidecars for
        # a WAL database. Refuse pre-existing sidecars and use immutable mode
        # so a rejected preflight cannot create or rewrite them.
        for suffix in ("-wal", "-shm", "-journal"):
            if Path(str(path) + suffix).exists():
                raise RuntimeError(
                    "read-only network binding preflight refuses existing SQLite sidecars"
                )
        uri = "file:" + quote(str(path), safe="/") + "?mode=ro&immutable=1"
        try:
            db = sqlite3.connect(uri, uri=True, timeout=5.0)
        except sqlite3.DatabaseError as exc:
            raise RuntimeError(f"read-only network binding preflight failed: {exc}") from exc
        try:
            tables = self._user_tables(db)
            if _TABLE not in tables:
                if tables:
                    raise RuntimeError(
                        "non-empty legacy database has no complete network identity binding"
                    )
                return
            self._validate_existing(db)
        except sqlite3.DatabaseError as exc:
            raise RuntimeError(f"read-only network binding preflight failed: {exc}") from exc
        finally:
            db.close()

    def bind_startup_transaction(self, db) -> None:
        """Revalidate and initialize the binding inside the locked startup transaction."""
        tables = self._user_tables(db)
        if _TABLE in tables:
            self._validate_existing(db)
            return
        if tables:
            raise RuntimeError(
                "non-empty legacy database has no complete network identity binding"
            )
        db.execute(
            f"CREATE TABLE {_TABLE} ("
            "singleton INTEGER PRIMARY KEY CHECK(singleton = 1), "
            "schema_version INTEGER NOT NULL, "
            "network_id BLOB NOT NULL CHECK(length(network_id) = 32), "
            "message_magic BLOB NOT NULL CHECK(length(message_magic) = 4), "
            "protocol_version INTEGER NOT NULL CHECK(protocol_version > 0), "
            "genesis_hash BLOB NOT NULL CHECK(length(genesis_hash) = 32), "
            "pow_limit_be BLOB NOT NULL CHECK(length(pow_limit_be) = 32)"
            ")"
        )
        db.execute(
            f"INSERT INTO {_TABLE} (singleton, schema_version, network_id, message_magic, "
            "protocol_version, genesis_hash, pow_limit_be) VALUES (?, ?, ?, ?, ?, ?, ?)",
            self._expected_row(),
        )
        self._validate_existing(db)
