"""Local encrypted BLACKROOT founder-key utility.

This module is a key-management building block, not a production wallet.
It never uploads or prints private keys. Address version bytes must be
provided explicitly because BLACKROOT's network address prefix is not frozen.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

SECP256K1_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
KEY_BYTES = 32


def hash160(data: bytes) -> bytes:
    sha = hashlib.sha256(data).digest()
    try:
        return hashlib.new("ripemd160", sha).digest()
    except ValueError as exc:
        raise RuntimeError("RIPEMD160 is unavailable in this Python/OpenSSL build") from exc


def base58check(payload: bytes) -> str:
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    checksum = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    raw = payload + checksum
    zeros = len(raw) - len(raw.lstrip(b"\x00"))
    number = int.from_bytes(raw, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = alphabet[remainder] + encoded
    return "1" * zeros + (encoded or ("" if zeros else "1"))


def public_key_from_secret(secret: bytes) -> bytes:
    if len(secret) != 32:
        raise ValueError("private key must be 32 bytes")
    scalar = int.from_bytes(secret, "big")
    if not 1 <= scalar < SECP256K1_ORDER:
        raise ValueError("private key scalar is outside secp256k1 range")
    key = ec.derive_private_key(scalar, ec.SECP256K1())
    numbers = key.public_key().public_numbers()
    return bytes([2 | (numbers.y & 1)]) + numbers.x.to_bytes(32, "big")


def p2pkh_address(secret: bytes, version: int) -> str:
    if not isinstance(version, int) or isinstance(version, bool) or not 0 <= version <= 255:
        raise ValueError("address version must be one byte (0..255)")
    pubkey = public_key_from_secret(secret)
    return base58check(bytes([version]) + hash160(pubkey))


def _derive_key(password: str, salt: bytes) -> bytes:
    if len(password) < 12:
        raise ValueError("use a wallet password of at least 12 characters")
    return Scrypt(salt=salt, length=KEY_BYTES, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(password.encode("utf-8"))


def write_encrypted_keystore(path: Path, secret: bytes, password: str) -> None:
    # Reject malformed key material before it can be persisted as a wallet.
    public_key_from_secret(secret)
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    key = _derive_key(password, salt)
    ciphertext = AESGCM(key).encrypt(nonce, secret, b"BLACKROOT-FOUNDER-KEY-v1")
    document = {
        "format": "blackroot-encrypted-keystore-v1",
        "curve": "secp256k1",
        "kdf": {"name": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P,
                "salt": base64.b64encode(salt).decode("ascii")},
        "cipher": {"name": "aes-256-gcm", "nonce": base64.b64encode(nonce).decode("ascii"),
                   "ciphertext": base64.b64encode(ciphertext).decode("ascii")},
        "warning": "Prototype keystore. Keep offline backups. Never share this file or password.",
    }
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink():
        raise OSError("keystore directory must not be a symbolic link")
    # Never change permissions on a pre-existing caller-selected directory.
    # Require it to already be private; newly created directories use mode 0700.
    parent_stat = path.parent.stat()
    if parent_stat.st_mode & 0o077:
        raise PermissionError("keystore directory must already have private permissions (0700)")
    if hasattr(os, "getuid") and parent_stat.st_uid != os.getuid():
        raise PermissionError("keystore directory must be owned by the current user")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(document, stream, indent=2)
            stream.write("\n")
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        raise
    os.chmod(path, 0o600)
    if path.stat().st_mode & 0o077:
        raise PermissionError("keystore file permissions are not private")


def generate_wallet(path: Path, version: int | None) -> str | None:
    if path.exists():
        raise FileExistsError(f"{path} already exists; refusing to overwrite a wallet")
    password = getpass.getpass("Set a strong wallet password (min 12 characters): ")
    confirmation = getpass.getpass("Confirm wallet password: ")
    if password != confirmation:
        raise ValueError("passwords do not match")
    secret_int = secrets.randbelow(SECP256K1_ORDER - 1) + 1
    secret = secret_int.to_bytes(32, "big")
    address = p2pkh_address(secret, version) if version is not None else None
    write_encrypted_keystore(path, secret, password)
    return address


def main() -> int:
    parser = argparse.ArgumentParser(description="Create an encrypted local BLACKROOT founder key")
    parser.add_argument("--keystore", type=Path, default=Path.home() / ".blackroot" / "founder.keystore")
    parser.add_argument("--address-version", type=lambda x: int(x, 0), default=None,
                        help="one-byte network prefix (must be formally frozen before using address)")
    args = parser.parse_args()
    if args.address_version is not None and not 0 <= args.address_version <= 255:
        parser.error("--address-version must be 0..255")
    try:
        address = generate_wallet(args.keystore, args.address_version)
    except Exception as exc:
        print(f"Wallet creation failed: {exc}", file=sys.stderr)
        return 1
    print(f"Encrypted keystore created: {args.keystore}")
    print("Private key was not displayed or uploaded.")
    if address:
        print(f"Candidate P2PKH address: {address}")
        print("WARNING: candidate only; not a valid BLACKROOT mainnet address until the prefix and address rules are frozen.")
    else:
        print("No address printed: BLACKROOT's network address prefix is not yet frozen.")
    print("Back up the encrypted keystore offline. Losing the password means losing access.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
