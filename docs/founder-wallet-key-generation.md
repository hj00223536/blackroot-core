# Founder wallet key generation

**Status: local prototype utility only. It does not create a funded wallet or issue BRT.**

The repository has a limited P2PKH/secp256k1 verification prototype. The network address version byte and final address rules remain open in the protocol-freeze register. Do not treat a Bitcoin-style address with an arbitrary prefix as a BLACKROOT mainnet address.

The `src.blackroot_wallet_keys` module supplies:
- local secp256k1 private-key generation using the operating system CSPRNG;
- compressed public-key derivation and HASH160;
- Base58Check P2PKH address encoding when an explicitly supplied one-byte version is available;
- an encrypted local keystore using scrypt and AES-256-GCM;
- exclusive file creation, a newly created mode-0700 keystore directory (or rejection of a permissive pre-existing directory without changing its permissions), a mode-0600 keystore file, final-directory symlink rejection, and key-material validation before storage; no overwrite, private-key printing, or network upload.

Run locally:

```sh
python -m src.blackroot_wallet_keys
```

This creates `~/.blackroot/founder.keystore` and asks for a strong password. Since the BLACKROOT address prefix is not frozen, it does not print an address by default. Do not pass an arbitrary prefix to manufacture an apparent mainnet address.

This utility has not been independently audited and is not a production wallet. The keystore must be backed up offline. A successful key generation does not create the 20,000,000 BRT founder genesis output; that output remains absent and requires protocol review, a frozen genesis definition, and chain validation before any balance can be claimed.
