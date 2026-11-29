# Local network ID format decision

**Scope: local experimental configuration and test fixtures only. This is not a frozen protocol identity, authenticated pin, database binding, testnet launch approval, or Mainnet identity.**

## Owner-selected representation

The selected representation for a network ID value is exactly 32 bytes. Text configuration encodes those bytes as exactly 64 lowercase hexadecimal characters.

A human-readable network name is a separate display label. It is not hashed, truncated, normalized, or otherwise converted into the 32-byte identifier.

## Compatibility rules

- Do not silently reinterpret existing free-form `TestnetConfig.network_id` strings.
- Do not derive a network ID from a display label.
- Do not treat the current P2P manager's SHA-256 of the display label as an approved canonical identity.
- A future config migration must be explicit and versioned; legacy configs must fail closed or use a separately approved migration path.
- Any local test fixture identifier must be visibly marked as test-only and must never be reused as a production or external trust pin.

## Test fixture policy

Tests may use a fixed, deterministic 32-byte fixture value so independent test nodes can prove exact equality and mismatch rejection. The fixture is test data, not a generated network identity and not a secret. No runtime-generated or persisted network identity is introduced by this decision.

## Work deliberately not authorized by this decision

This decision does not approve:
- a complete canonical identity document or digest/canonicalization algorithm;
- network role, Genesis, consensus, P2P magic, protocol compatibility, address, script, or storage-compatibility values;
- external trust-pin authority, keys, freshness, anti-rollback, rotation, revocation, or recovery;
- first-use database initialization, persistent identity metadata, or legacy database migration;
- public testnet, public listener, Mainnet, issuance, founder allocation, or release.

Persistent binding remains blocked until the complete identity schema, external authentication/pinning model, atomic storage lifecycle, migration behavior, and independent review are approved. Existing Genesis and proof-of-work metadata checks remain unchanged.
