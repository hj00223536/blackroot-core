"""Canonical immutable identity binding for a persistent BLACKROOT database.

This module defines the identity tuple and its lossless metadata encoding.
It deliberately does not open SQLite or claim to enforce the locked lifecycle;
callers must perform read-only preflight and under-lock revalidation.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True, slots=True)
class DatabaseIdentityBinding:
    """Exact network/configuration identity persisted beside database state."""

    schema_version: int
    network_id: bytes
    message_magic: bytes
    protocol_version: int
    genesis_hash: bytes
    pow_limit: int

    def __post_init__(self) -> None:
        if (type(self.schema_version) is not int
                or not 1 <= self.schema_version <= 0x7FFFFFFF):
            raise ValueError("schema_version must be a positive int32")
        if not isinstance(self.network_id, bytes) or len(self.network_id) != 32:
            raise ValueError("network_id must be exactly 32 bytes")
        if not isinstance(self.message_magic, bytes) or len(self.message_magic) != 4:
            raise ValueError("message_magic must be exactly 4 bytes")
        if (type(self.protocol_version) is not int
                or not 1 <= self.protocol_version <= 0x7FFFFFFF):
            raise ValueError("protocol_version must be a positive int32")
        if not isinstance(self.genesis_hash, bytes) or len(self.genesis_hash) != 32:
            raise ValueError("genesis_hash must be exactly 32 bytes")
        if type(self.pow_limit) is not int or not 0 < self.pow_limit < 1 << 256:
            raise ValueError("pow_limit must be a positive uint256")

    def to_metadata(self) -> dict[str, str]:
        """Return canonical lowercase-hex metadata values without normalization."""
        return {
            "schema_version": str(self.schema_version),
            "network_id": self.network_id.hex(),
            "message_magic": self.message_magic.hex(),
            "protocol_version": str(self.protocol_version),
            "genesis_hash": self.genesis_hash.hex(),
            "pow_limit_be": self.pow_limit.to_bytes(32, "big").hex(),
        }

    @classmethod
    def from_metadata(cls, metadata: Mapping[str, str]) -> "DatabaseIdentityBinding":
        """Parse a complete canonical metadata mapping; reject omissions and aliases."""
        required = {
            "schema_version", "network_id", "message_magic",
            "protocol_version", "genesis_hash", "pow_limit_be",
        }
        if not isinstance(metadata, Mapping):
            raise TypeError("database identity metadata must be a mapping")
        if set(metadata) != required:
            missing = required - set(metadata)
            unknown = set(metadata) - required
            raise ValueError(
                f"database identity metadata keys mismatch; missing={sorted(missing)}, "
                f"unknown={sorted(unknown)}"
            )

        def canonical_hex(name: str, length: int) -> bytes:
            value = metadata[name]
            if (not isinstance(value, str) or len(value) != length
                    or any(char not in "0123456789abcdef" for char in value)):
                raise ValueError(f"{name} must be exactly {length} lowercase hexadecimal characters")
            return bytes.fromhex(value)

        def canonical_int(name: str) -> int:
            value = metadata[name]
            if (not isinstance(value, str) or not value.isascii()
                    or not value.isdigit() or (len(value) > 1 and value[0] == "0")):
                raise ValueError(f"{name} must be a canonical positive decimal integer")
            return int(value)

        return cls(
            schema_version=canonical_int("schema_version"),
            network_id=canonical_hex("network_id", 64),
            message_magic=canonical_hex("message_magic", 8),
            protocol_version=canonical_int("protocol_version"),
            genesis_hash=canonical_hex("genesis_hash", 64),
            pow_limit=int.from_bytes(canonical_hex("pow_limit_be", 64), "big"),
        )

    def require_match(self, actual: "DatabaseIdentityBinding") -> None:
        """Raise a fail-closed error unless every identity field matches exactly."""
        if not isinstance(actual, DatabaseIdentityBinding):
            raise TypeError("actual identity must be a DatabaseIdentityBinding")
        if self != actual:
            fields = (
                "schema_version", "network_id", "message_magic",
                "protocol_version", "genesis_hash", "pow_limit",
            )
            mismatches = [
                name for name in fields if getattr(self, name) != getattr(actual, name)
            ]
            raise RuntimeError(
                "persistent database identity mismatch: " + ", ".join(mismatches)
            )
