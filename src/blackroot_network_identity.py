"""Explicit 32-byte network identity value.

This value is a local protocol primitive only. It does not authenticate a
network, define Genesis, or provide persistent trust/pinning by itself.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class NetworkIdentity:
    """An explicitly supplied, immutable 32-byte network identifier."""

    value: bytes

    def __post_init__(self) -> None:
        if not isinstance(self.value, bytes) or len(self.value) != 32:
            raise ValueError("network identity must be exactly 32 bytes")

    @classmethod
    def from_hex(cls, encoded: str) -> "NetworkIdentity":
        """Parse exactly 64 lowercase hexadecimal characters."""
        if (
            not isinstance(encoded, str)
            or len(encoded) != 64
            or any(char not in "0123456789abcdef" for char in encoded)
        ):
            raise ValueError(
                "network identity must be exactly 64 lowercase hexadecimal characters"
            )
        return cls(bytes.fromhex(encoded))

    def to_hex(self) -> str:
        """Return the canonical lowercase hexadecimal representation."""
        return self.value.hex()
