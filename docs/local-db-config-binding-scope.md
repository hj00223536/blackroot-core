# Local database configuration binding — implementation scope

**Status: PROPOSED FOR REVIEW ONLY. Not implemented. Not an authenticated network identity, trust pin, or launch approval.**

## Goal

Add a narrowly scoped, local-only consistency check so that a node database initialized with one local candidate configuration cannot later be reopened with a different candidate configuration that happens to share the same Genesis header and proof-of-work limit.

This is a storage safety feature only. It does not prove that a configuration is authentic, approved, safe, or authoritative. It does not replace the full identity specification or external trust-pin system described in `persistent-network-identity-binding-design.md`.

## Dependency and deployment boundary

- This proposal depends on PR #19's explicit `NetworkIdentity` type and canonical local configuration.
- The only intended use is the existing local candidate/test configuration.
- No Mainnet, public testnet, production, issuance, consensus, Genesis, P2P message-magic, protocol-version, port, or address-format values are selected or changed here.
- No listener or network exposure is added.
- The binding must be described in logs and documentation as a **local database configuration binding**, never as authenticated identity.

## Exact values to bind

Persist the following values from the validated `TestnetConfig`:

| Field | Stored representation | Purpose |
|---|---|---|
| binding schema version | fixed integer | version the local metadata record |
| network ID | exactly 32 raw bytes | distinguish local candidate IDs |
| P2P message magic | exactly 4 raw bytes | detect local transport configuration changes |
| protocol version | positive integer already validated by config | detect local protocol changes |
| Genesis header hash | exactly 32 raw bytes | independently bind the configured Genesis |
| proof-of-work limit | exactly 32-byte unsigned big-endian integer | bind the configured work limit without SQLite signed-integer ambiguity |

The human-readable `network_name` is display-only and must not be used as an identity input. Do not hash or derive any value from the name. Do not add mutable values such as ports, bind addresses, peer count, timestamps, or data-directory paths to this binding.

This deliberately binds only the currently available local configuration fields. It is not a complete protocol identity: retarget policy, timestamp rules, transaction/script semantics, serialization versions, address formats, and future consensus parameters remain outside this scoped record and must be specified separately before any production use.

## Metadata record shape (proposed)

Use one dedicated table named `node_config_binding`, with exactly one permitted row:

- `singleton_id`: integer primary key constrained to the literal value `1`.
- `schema_version`: positive integer.
- `network_id`: BLOB of exactly 32 bytes.
- `message_magic`: BLOB of exactly 4 bytes.
- `protocol_version`: positive integer.
- `genesis_hash`: BLOB of exactly 32 bytes.
- `pow_limit_be`: BLOB of exactly 32 bytes, unsigned big-endian.

All fields are NOT NULL. The table definition must enforce the singleton key and fixed BLOB lengths with constraints; opening code must independently verify the expected table definition, exact column set, and exactly one row with `singleton_id=1`. Do not use a free-form key/value table for this record. A missing row, extra row, duplicate key, extra/unknown column, malformed type/length, or unsupported schema version fails closed. No “pick the first” or “last value wins” behavior is permitted.

## Definition of an empty database

A database is eligible for first initialization only when it has no user-defined SQLite schema objects (tables, indexes, views, or triggers) and no application data. SQLite's own internal `sqlite_*` objects are not counted as user-defined objects. An existing user-defined object—even an empty table unrelated to the expected node schema—means the database is not empty. If such a database lacks a valid binding, fail closed; do not infer that it is new because expected node tables are absent.

The binding table and all coordinated node schema objects must be created in the same outer transaction. After that transaction commits, a valid initialized database must contain the complete expected schema and exactly one valid binding row. A database containing only a binding row or only a partial node schema is invalid and must fail closed.

## First initialization and reopen rules

1. Construct the expected binding only from a successfully validated `TestnetConfig`.
2. For a genuinely empty/new database as defined above, create the binding metadata as part of the same outer SQLite transaction that creates the coordinated node schema. Commit both together.
3. On reopen, read and validate the existing binding before header replay, UTXO reconciliation, journal recovery, networking, or any other state mutation.
4. Compare every field exactly. Any mismatch must abort startup without changing database rows, metadata, active tip, UTXOs, journal entries, or schema.
5. If a database already contains any user-defined application schema object or state but has no valid binding record, fail closed. Do not silently adopt it, even if Genesis and proof-of-work parameters match.
6. If the binding record is malformed, duplicated, has an unsupported schema version, has an unexpected table/column shape, or contains unknown required values, fail closed.
7. Never provide an automatic reset, rewrite, or in-place migration path. A future legacy migration requires a separate backup-first specification and explicit operator authorization.
8. The data-directory process lock must be held for the complete inspect/initialize/verify/open lifecycle. Do not create a second nested lock owner.
9. This lock and validation requirement applies to every coordinated database entry point, not only `open_locked`: direct construction with `database_path` and `open_coordinated` must not bypass the lock, read-only preflight, or binding validation.
10. Before implementation, either require a verifiably held `DataDirectoryLock` for every bound coordinated open and reject calls without it, or remove/restrict unguarded coordinated entry points. Do not silently acquire a second nested lock when a caller already owns the lifecycle lock.
11. A supplied held lock must be the lock for the exact resolved parent data directory of the database being opened; checking only `is_held` is insufficient. Reject a lock for another directory, a released lock, or a path alias that fails the repository's existing directory/path checks.

## Transaction and ordering requirements

- Use the existing node-owned SQLite coordinator and one explicit outer transaction.
- Do not use `executescript` on the coordinator-owned connection.
- The binding check must run before constructors perform replay/reconciliation that can write.
- **Existing database preflight:** before entering a coordinator path that can change journal mode or otherwise write, inspect the existing database through a genuinely read-only SQLite connection. Validate the complete binding and expected schema there. The read-only preflight must not create or modify the main database, WAL/SHM/journal sidecars, or schema. If SQLite cannot safely inspect the database read-only (including a WAL database whose required sidecars are unavailable), fail closed; never fall back to a writable preflight.
- Refactor coordinator startup as needed so `PRAGMA journal_mode = WAL` is deferred until after a successful existing-database preflight. A mismatched existing database must be rejected before that PRAGMA can change its journal mode.
- After the preflight succeeds and the coordinator is opened under the held data-directory lock, revalidate the binding and schema before any store constructor, replay, integrity-repair, reconciliation, or other mutating startup path. The preflight is not a substitute for this in-coordinator check.
- For a genuinely new database, use a separate first-initialization path; create the binding and all coordinated node schema objects atomically in one explicit outer transaction.
- First-run binding and schema creation must be atomic: after a simulated interruption, the database must contain either neither initialization result or both, never a half-bound state.
- Do not use `executescript` on the coordinator-owned connection.
- Do not weaken the existing header metadata checks, header replay, UTXO/header cross-check, integrity checks, bootstrap policy, or directory-lock requirements.
- Do not interpret this local binding as protection against a malicious database writer or rollback to an older complete database snapshot.

## Required tests

1. New empty local DB initializes binding and schema atomically.
2. Reopen with byte-for-byte identical configuration succeeds.
3. Same Genesis and work limit but different network ID is rejected.
4. Same Genesis and network ID but different message magic is rejected.
5. Same Genesis and network ID but different protocol version is rejected.
6. Different Genesis hash is rejected.
7. Different proof-of-work limit is rejected.
8. Existing non-empty legacy DB without a binding is rejected without mutation.
9. A database with an unrelated empty user-defined table and no binding is rejected without mutation.
10. Missing, extra, duplicate, unsupported-version, malformed, or corrupted binding metadata is rejected without mutation.
11. A database with a binding row but partial/missing node schema is rejected without mutation.
12. Every mismatch test snapshots all relevant rows and metadata before open and proves exact equality after rejection.
13. Injected failure between metadata/schema writes rolls back both.
14. Concurrent first-open attempts serialize under the data-directory lock; only one valid initialization is committed.
15. A failed open releases the lock so a subsequent valid open can proceed.
16. An existing non-WAL database with a mismatched binding is rejected before any journal-mode transition; assert its original journal mode, schema, rows, and sidecar state remain unchanged.
17. Exercise every coordinated open entry point (`open_locked`, `open_coordinated`, and direct constructor use with `database_path`): all must perform the same preflight and binding check, and unguarded paths must fail closed rather than bypass lock ownership.
18. Verify a held lock cannot be bypassed or double-acquired and is released after every failed coordinated open path.
19. Pass a held lock from a different data directory and prove coordinated open rejects it before opening or mutating the database.
20. Pass a released lock and prove coordinated open rejects it before opening or mutating the database.
21. Create adversarial pre-existing databases whose `node_config_binding` table has a forged or incomplete definition (for example, missing required CHECK/NOT NULL/primary-key constraints or permitting multiple rows). Prove preflight validates the exact expected schema and rejects these databases—even when they contain duplicate or otherwise ambiguous binding records—before any write; do not rely only on constraints in a correctly created table to make the test pass.
22. For rejected existing-database preflights, snapshot the presence and exact bytes of each applicable SQLite sidecar (`-wal`, `-shm`, and rollback `-journal`) before opening. Prove the read-only preflight creates, modifies, and deletes none of them. Include cases where required WAL sidecars are unavailable or inconsistent and prove startup fails closed without a writable fallback.

## Acceptance criteria

- Tests pass on the repository's supported Python versions.
- Existing full test suite and P2P handshake tests remain green.
- Independent review confirms the binding check precedes all mutating startup paths.
- Documentation and CLI output explicitly say this is local consistency only, not an authenticated pin.
- No legacy database is silently adopted and no identity mismatch is auto-repaired.

## Explicitly deferred

- Normative full protocol identity schema and canonical digest vectors.
- External trust-anchor / pin authority, freshness, anti-rollback, rotation, revocation, and recovery.
- Full consensus and serialization parameter inventory.
- Authenticated bootstrap provenance and deterministic full UTXO replay.
- Mainnet specification, genesis, issuance, launch, and economic parameters.
