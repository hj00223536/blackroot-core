# Database identity follow-up audit — 2026-12-04

## Scope and result

This audit follows the locked database identity lifecycle work in PR #32. The latest PR head tested here is `8bbd3857d90caf73a187cce4355fdcf2d57b7a8d`.

The normal local node CLI path calls `PersistentNodeState.open_locked`, passes the explicit `DatabaseIdentityBinding` derived from its `TestnetConfig`, acquires the data-directory process lock, and opens the coordinated SQLite database. The coordinator performs the identity preflight and writable-connection revalidation.

The test suite on this head passes 859 tests on Python 3.12 and 859 tests on Python 3.13. Independent Node.js 22 genesis vectors, the static wallet security guard, and focused P2P v2 checks also pass.

## Writable SQLite entrypoint inventory

| Entry point | Current behavior | Launch disposition |
|---|---|---|
| `PersistentNodeState.open_locked` | Acquires the data-directory lock, requires explicit identity binding, and uses one coordinator-owned database connection | Intended local node entrypoint; continue review |
| `PersistentNodeState.open_coordinated` | Opens a coordinated database but does not acquire a data-directory process lock or require an identity binding at this wrapper | Compatibility/test API; not approved as a production entrypoint |
| Direct `PersistentNodeState(...)` with `database_path` | Can create a coordinator without the locked wrapper; private lock/binding arguments are optional at this constructor boundary | Bypass surface; must be gated or removed before production |
| `UTXOStore(path)` without injected connection | Opens its own writable SQLite connection and may enable WAL/create schema | Standalone prototype/test API; not a production node entrypoint |
| `PersistentHeaderStore(path, ...)` without injected connection | Opens its own writable SQLite connection and may enable WAL/create schema | Standalone prototype/test API; not a production node entrypoint |
| `NodeRecoveryJournal(path)` without injected connection | Opens its own writable SQLite connection and may enable WAL/create schema | Standalone prototype/test API; not a production node entrypoint |
| `blackroot_storage_migration.py` inspection | Source inspection is read-only; separate snapshot/target helpers contain writable connections | Offline tooling; each write path needs a separately reviewed locked/identity-bound contract before use |
| Normal node CLI | Uses `open_locked` and passes config-derived identity binding | Covered by the intended lifecycle path |

## Required follow-up before any production launch

1. Make the public API fail closed: prevent direct constructor and `open_coordinated` paths from creating writable production node state without a held data-directory lock and explicit identity binding. Preserve test-only compatibility only behind an explicit, unmistakable test/legacy opt-in, or refactor tests to inject a coordinator.
2. Decide and enforce whether standalone header/UTXO/recovery stores are strictly test-only. If they remain supported for offline tools, require explicit identity/lock policy or ensure they cannot be reached by production node startup.
3. Review every storage migration/replay/snapshot write path. Source read-only inspection is not equivalent to a safe target writer.
4. Add tests proving each unsupported entrypoint fails before creating/modifying the database, plus positive tests for the locked node path.
5. Obtain independent security review of the path/sidecar race assumptions, lock ownership, SQLite WAL behavior, and identity binding.
6. Keep Mainnet disabled until consensus, peer/network identity, mining/reward behavior, wallet/key management, operational monitoring, recovery, and independent review are separately signed off.

## Explicit non-claims

- Passing CI does not prove production security or full consensus correctness.
- This audit does not authorize a merge or Mainnet launch.
- The current local candidate remains a development/test network only.
