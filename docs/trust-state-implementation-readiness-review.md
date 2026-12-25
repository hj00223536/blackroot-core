# BLACKROOT trust-state persistence implementation-readiness review

**Status: BOUNDED SOURCE REVIEW. A local SQLite checkpoint primitive exists, but it is not integrated with node startup or authenticated external policy. No external pin authority is selected. No trust activation, Genesis issuance, public Testnet, or Mainnet is authorized.**

## 1. Scope

This review checks the current source paths for data-directory ownership, SQLite transaction ownership, trust checkpoint persistence, Genesis authorization composition, and Genesis initialization. It is not an independent security audit or a claim of production readiness.

## 2. Current source findings

### Node data-directory lifecycle

`src/blackroot_node_state.py` provides `PersistentNodeState.open_locked(...)`. It acquires `DataDirectoryLock` before opening the coordinated SQLite database, requires the database to be directly inside the resolved data directory, checks the database and SQLite sidecars for unsafe file types/ownership/hard links, requires an explicit database identity binding, and retains the lock until `close()`.

The coordinated constructor requires a held lock and an identity binding. `open_coordinated(...)` delegates to `open_locked(...)`; it is not an unlocked bypass. The loopback-only local CLI in `src/blackroot_node.py` calls `open_locked(...)` and requests authenticated-bootstrap enforcement.

This is meaningful process-ownership hardening, not a complete production lifecycle proof. The lock is POSIX advisory `flock`; legacy standalone compatibility remains available only through an explicit opt-in path. All future production entry points must use the locked lifecycle, and each new entry point needs a bypass test.

### SQLite transaction coordinator

`src/blackroot_sqlite.py` supplies the node-owned SQLite transaction boundary, including a restricted connection facade, explicit `BEGIN IMMEDIATE`, one commit on success, rollback on failure, WAL handling, foreign-key enforcement, busy timeout, and `synchronous=FULL`.

These properties do not authenticate a release policy, prevent restoration of an old complete database snapshot, establish owner identity, or prove physical power-loss behavior on every filesystem/device.

### Local trust checkpoint

`src/blackroot_trust_checkpoint.py` implements `TrustCheckpointStore` using its own SQLite connection. It checks local network/sequence/digest/predecessor transitions, rejects stale concurrent writers, and can compare the stored row with expected sequence/digest values supplied by its caller.

The module documentation correctly states that this is not rollback-resistant against an attacker able to restore or replace its database/filesystem snapshot. The store is not wired into `PersistentNodeState` or the node startup path, does not use the node-owned transaction connection, and does not authenticate the expected values. It must not be treated as the external anti-rollback mechanism.

### Genesis authorization composition

`src/blackroot_genesis_authorization.py` composes manifest validation, trust-configuration validation, and detached Ed25519 approval verification. Its expected network/constants and trust pins are caller-supplied parameters. The module explicitly says it does not establish the provenance of those pins, write persistent state, or authorize issuance.

A successful `VerifiedGenesisAuthorization` result means only that the supplied documents agree with the supplied expected values. It is not an issuance capability and does not prove that the caller's pins came from an authenticated, current release authority.

### Genesis initialization record

`src/blackroot_genesis_initialization_record.py` builds and validates a deterministic integrity snapshot. It performs no database writes, does not prove atomicity or immutability, and is not an issuance authorization. No one-time atomic production initializer is established by this module.

## 3. Remaining blocking gaps

1. **External authority:** select and independently review who controls release-policy pins, signer identity, quorum, key custody, rotation, revocation, emergency suspension, and recovery. No owner trust anchor or witness membership may be invented in code.
2. **Freshness and anti-rollback:** define how a node independently learns the current policy sequence/digest and detects a restored local snapshot. A local SQLite row, signed stale policy, or peer response is insufficient by itself.
3. **Witness protocol:** if witnesses are selected, specify fresh challenge binding, canonical signed bytes, witness identity/version, monotonic durable state, quorum, equivocation evidence, outage behavior, and recovery. No quorum threshold is approved.
4. **Node lifecycle integration:** only after the external protocol is approved, integrate verification into a mandatory locked startup lifecycle. Fail closed before trust-dependent functionality if external evidence is absent, stale, conflicting, or unverifiable.
5. **Transaction boundary:** design trust-state persistence to use the node-owned SQLite transaction boundary or a separately justified atomic protocol. Do not bolt the current standalone `TrustCheckpointStore` onto coordinated state without redesign.
6. **Genesis activation:** require an integrated semantic package verifier, authenticated policy result, independent consensus evidence, human release approval, and a reviewed one-time atomic initializer. Current composition helpers do not provide this end-to-end boundary.
7. **Adversarial tests:** cover restored old node and witness backups while external evidence remains newer, nonce replay/reuse, signature mutation, stale signed policy, equivocation, quorum loss, split brain, crash boundaries, corruption, disk-full/permission failures, key rotation/revocation, and cross-language signed-byte vectors.
8. **Operational review:** define backup/restore controls, incident response, monitoring, trusted time, privacy, and deployment ownership. Passing process tests is not physical power-loss certification or an independent audit.

## 4. Safe implementation sequence

Do not add production trust-state tables, network witness endpoints, owner keys, Genesis issuance, or public listeners until governance has approved the external authority and protocol.

After that decision:

1. Publish and independently pin the policy schema, trust root, witness membership, and protocol test vectors.
2. Implement a verifier that authenticates and freshness-checks policy evidence before it can produce a typed verified-policy result.
3. Integrate that result into the locked node lifecycle and node-owned transaction boundary.
4. Add restore, rollback, equivocation, concurrency, crash, and fail-closed tests.
5. Independently review the implementation and operational recovery process.
6. Separately approve any Genesis initialization and release; trust-policy acceptance is not launch authorization.

The type boundary alone is not cryptographic authentication. Its constructor must be reachable only from the verified external-policy layer, whose trust root must itself be independently established.

## 5. Release boundary

The repository has useful local locking, SQLite coordination, trust-validation, and test primitives. They do not yet form an authenticated external trust lifecycle or production Genesis activation pipeline.

Keep the existing local-only network boundary in force. Do not create founder keys or outputs, initialize production issuance, solicit deposits, publish public endpoints, or claim Testnet/Mainnet readiness on the basis of these primitives or green CI. CI is regression evidence, not an independent security audit.
