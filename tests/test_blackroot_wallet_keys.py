import base64
import json
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from src.blackroot_wallet_keys import (
    SCRYPT_N, SCRYPT_P, SCRYPT_R, base58check, p2pkh_address,
    public_key_from_secret, write_encrypted_keystore,
)


class FounderWalletKeyTests(unittest.TestCase):
    def test_known_compressed_secp256k1_p2pkh_vector(self):
        secret = (1).to_bytes(32, "big")
        self.assertEqual(
            p2pkh_address(secret, 0),
            "1BgGZ9tcN4rm9KBzDn7KprQz87SZ26SAMH",
        )

    def test_public_key_is_compressed(self):
        public_key = public_key_from_secret((1).to_bytes(32, "big"))
        self.assertEqual(len(public_key), 33)
        self.assertIn(public_key[0], (2, 3))

    def test_rejects_invalid_secret_and_version(self):
        with self.assertRaises(ValueError):
            public_key_from_secret(bytes(32))
        with self.assertRaises(ValueError):
            p2pkh_address((1).to_bytes(32, "big"), 256)

    def test_encrypted_keystore_round_trip_and_no_plaintext_secret(self):
        secret = (7).to_bytes(32, "big")
        password = "a-long-test-password-123"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "founder.keystore"
            write_encrypted_keystore(path, secret, password)
            document = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(document["format"], "blackroot-encrypted-keystore-v1")
            self.assertNotIn(secret.hex(), path.read_text(encoding="utf-8"))
            salt = base64.b64decode(document["kdf"]["salt"])
            nonce = base64.b64decode(document["cipher"]["nonce"])
            ciphertext = base64.b64decode(document["cipher"]["ciphertext"])
            key = Scrypt(salt=salt, length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(password.encode())
            recovered = AESGCM(key).decrypt(nonce, ciphertext, b"BLACKROOT-FOUNDER-KEY-v1")
            self.assertEqual(recovered, secret)

    def test_keystore_refuses_overwrite(self):
        secret = (9).to_bytes(32, "big")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "founder.keystore"
            write_encrypted_keystore(path, secret, "another-long-password")
            before = path.read_bytes()
            with self.assertRaises(FileExistsError):
                # O_EXCL makes the write fail rather than replacing an existing file.
                write_encrypted_keystore(path, secret, "another-long-password")
            self.assertEqual(path.read_bytes(), before)

    def test_keystore_rejects_invalid_private_key_material(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "founder.keystore"
            with self.assertRaises(ValueError):
                write_encrypted_keystore(path, bytes(32), "another-long-password")
            self.assertFalse(path.exists())

    def test_keystore_creates_private_parent_directory(self):
        secret = (11).to_bytes(32, "big")
        with tempfile.TemporaryDirectory() as directory:
            private_dir = Path(directory) / "new-wallet-dir"
            path = private_dir / "founder.keystore"
            write_encrypted_keystore(path, secret, "another-long-password")
            self.assertEqual(private_dir.stat().st_mode & 0o777, 0o700)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_keystore_refuses_permissive_existing_parent_without_chmod(self):
        secret = (13).to_bytes(32, "big")
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory) / "existing"
            parent.mkdir(mode=0o700)
            parent.chmod(0o755)
            with self.assertRaises(PermissionError):
                write_encrypted_keystore(parent / "founder.keystore", secret, "another-long-password")
            self.assertEqual(parent.stat().st_mode & 0o777, 0o755)
            self.assertFalse((parent / "founder.keystore").exists())

    def test_keystore_rejects_symlink_directory(self):
        secret = (12).to_bytes(32, "big")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            actual = root / "actual"
            actual.mkdir()
            linked = root / "linked"
            linked.symlink_to(actual, target_is_directory=True)
            with self.assertRaises(OSError):
                write_encrypted_keystore(linked / "founder.keystore", secret, "another-long-password")
            self.assertFalse((actual / "founder.keystore").exists())


if __name__ == "__main__":
    unittest.main()
