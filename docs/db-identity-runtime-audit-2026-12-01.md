# Database identity runtime audit — 2026-12-01

## Scope and evidence

This audit was performed against `main` at the time this document was prepared. It is an implementation inventory for Issue #28, not a claim that identity binding is implemented.

Files inspected:
- `src/blackroot_data_dir_lock.py`
- `src/blackroot_sqlite.py`
- `src/blackroot_header_store.py`
- `src/blackroot_node_state.py`
- `src/blackroot_storage_migration.py`
- `src/blackroot_node_config.py`
- `src/blackroot_node.py`

## Confirmed runtime gaps

### 1. SQLite coordinator changes journal mode before identity validation

`SQLiteTransactionCoordinator.__enter__()` opens the database with a writable `sqlite3.connect()`, then enables WAL and synchronous settings. There is no read-only identity preflight in this layer. A future identity check performed only after entering the coordinator would therefore be too late to meet the requirement that a mismatch rejection leave the database and its sidecars untouched.

**Required change:** perform a strictly read-only preflight before any writable SQLite open or PRAGMA that can mutate persistent state. For a missing/empty database, reserve and initialize it atomically while holding the data-directory lock; then revalidate the identity under that same lock before schema initialization.

### 2. `PersistentHeaderStore` has a standalone writable path

When no coordinator connection is supplied, `PersistentHeaderStore._connect()` calls `sqlite3.connect()`. Its initialization path sets `PRAGMA journal_mode = WAL`, creates tables, and only then checks its existing metadata (`schema_version`, `pow_limit`, `genesis_hash`). This is a direct bypass of any identity gate placed only in the node runner.

**Required change:** make the standalone writable path explicitly non-production/test-only or route it through a single locked lifecycle that validates the full database identity before any write-capable open. Audit all callers before changing compatibility behavior.

### 3. `PersistentNodeState.open_coordinated()` does not acquire the data-directory lock

`open_locked()` acquires `DataDirectoryLock` and retains it for the node-state lifetime. In contrast, `open_coordinated()` constructs coordinated state without a lock. The legacy constructor also supports separate writable stores without a process-ownership lock.

**Required change:** classify every caller. Production-capable entrypoints must require the locked lifecycle and a validated identity binding. Compatibility/test paths must be explicit and must not be reachable from the public node runner or production CLI.

### 4. Migration and snapshot code has independent SQLite opens

The migration module intentionally has read-only source inspection/snapshot paths, but the import/staging path creates a writable target connection directly and later reopens the staged database through `PersistentNodeState.open_coordinated()`. The latter currently does not acquire the data-directory lock or enforce the proposed identity tuple.

**Required change:** keep read-only source inspection separate from writable staging. Give staging a distinct, explicit temporary identity and locked lifecycle, or make the importer require a reviewed source-to-target identity mapping. Do not let migration silently bless an old database as belonging to a network.

### 5. The current node config and database metadata do not share a canonical identity object

On `main`, `TestnetConfig.network_id` is printable text. P2P identity is derived from its UTF-8 bytes in `create_peer_manager()`. The persistent header metadata currently records only schema version, PoW limit, and genesis hash; it does not persist network ID, message magic, or protocol version.

**Required change:** after the canonical 32-byte `NetworkIdentity` API is integrated, define one immutable database binding containing exactly:
- schema version
- 32-byte network ID
- 4-byte message magic
- positive int32 protocol version
- 32-byte genesis hash
- 32-byte unsigned big-endian PoW limit

Do not silently hash, normalize, or convert a legacy text network name into the new identity during database open.

## Required acceptance tests

1. A database with an exact matching identity opens successfully.
2. Each identity field mismatch is rejected independently.
3. Missing or malformed identity metadata is rejected for every non-empty database.
4. Rejection preserves the database and applicable WAL/SHM/journal sidecars byte-for-byte; the test must snapshot all relevant files before and after.
5. A missing/empty database is initialized atomically under the exact parent-directory lock.
6. Two concurrent processes cannot race first initialization.
7. Every CLI, replay, migration, node, and standalone store entrypoint is inventoried and either enforces the locked identity lifecycle or is explicitly restricted to tests.
8. A pair of local nodes with one shared test identity interoperate; different network IDs or genesis hashes are rejected.
9. Identity mismatch is checked before WAL mode changes, DDL, or any writable database open.
10. Existing schema-v6 monetary issuance state remains intact; this work must not alter issuance policy or UTXO accounting.

## Scope and release gate

This audit does not authorize changes to network ID values, message magic, protocol version, ports, genesis, consensus, or monetary policy. It does not authorize Mainnet activation. Local loopback testnet behavior remains the only permitted network scope until the implementation, focused tests, full CI, and independent review pass.
