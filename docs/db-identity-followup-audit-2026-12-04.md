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


## Follow-up implementation — current PR head

The original inventory above records the state at its stated historical commit. The following changes have since been implemented on PR #32:

- The direct coordinated `PersistentNodeState(..., database_path=...)` constructor now rejects a missing held data-directory lock or missing identity binding before opening SQLite.
- `open_coordinated` now requires both `data_dir` and `identity_binding` and delegates to `open_locked`; the old unlocked wrapper is no longer available.
- `import_snapshot_set_to_coordinated_database` now requires an explicit `DatabaseIdentityBinding`, acquires the destination `DataDirectoryLock` before creating the target, and persists the canonical identity record in the initial target transaction.
- `validate_coordinated_staging_database` now requires the caller's expected identity binding and validates/reopens the staging database through the locked lifecycle.
- Migration test fixtures were changed to use the locked identity-bound open path. The importer retains failure cleanup for incomplete targets and SQLite sidecars.

The first CI run after tightening `open_coordinated` exposed four staging tests that still depended on the old unlocked wrapper. Those call sites were migrated rather than restoring the bypass. CI for head `69d3627194708877cbc8e8527550c816affcdd9c` is currently running; no passing result is claimed yet.

## Remaining unclosed items

- Standalone `UTXOStore(path)`, `PersistentHeaderStore(path, ...)`, and `NodeRecoveryJournal(path)` still have writable standalone constructors for compatibility/tests. Their production exclusion must be enforced or the APIs must be gated before production.
- Review any additional offline replay, snapshot, and migration writers not covered by the newly locked coordinated importer.
- Add focused tests for missing identity binding on import, concurrent destination initialization, and preservation of all database/sidecar bytes on rejected identity.
- Independent security review remains mandatory.

No network identity, genesis, magic, protocol, ports, consensus, or monetary policy was changed. No merge or Mainnet launch is authorized by this follow-up.


A subsequent CI run found one import-manifest inventory mismatch because the newly managed identity table was being counted as a copied source table. The validator now excludes both the import receipt and the separately managed identity table from the source-table inventory comparison. This fix is at commit `fee8ce9fe8423de7efe9cfef743b016d8461efb7`; a fresh full CI run against the updated branch head is still required.

## Follow-up implementation and CI — 2026-12-04

The current PR head after the snapshot lifecycle changes is `134724650dc8eebb9ee0189f170fa2a06895b4e6`.

- `create_consistent_sqlite_snapshot` now acquires the destination directory's `DataDirectoryLock` before reserving/opening the snapshot file and holds it through connection close and failure cleanup.
- The reserved destination is checked as a regular file owned by the current user with exactly one hard link; unsafe parent-directory permissions fail closed.
- Snapshot test fixtures now explicitly use private mode-0700 directories. Negative tests prove group/world-accessible destination directories are rejected before a snapshot or lock file is created.
- Failure-path tests assert that no partial SQLite snapshot remains while the persistent lock file remains in place. The lock file is intentionally not unlinked after use because unlinking a live/persistent lock can create split-lock races.

CI on this head:
- Python 3.12 reference suite: 862 tests passed; SQLite resource-warning check exit code 0.
- Python 3.13 reference suite: 862 tests passed; SQLite resource-warning check exit code 0.
- P2P v2 focused tests: passed on Python 3.12 and 3.13.
- Independent Node.js 22 genesis vectors: passed.
- Static wallet security guard: passed.

Earlier failed runs on intermediate heads exposed test-fixture assumptions about directory permissions and persistent lock-file retention; these were corrected without weakening the directory permission checks or removing the persistent lock. The final tested head above is green.

## Remaining unclosed items

- Standalone `UTXOStore(path)`, `PersistentHeaderStore(path, ...)`, and `NodeRecoveryJournal(path)` still expose writable standalone constructors for compatibility/tests. They remain explicitly excluded from production node startup; enforce that exclusion or gate these constructors before any production launch.
- Complete an entrypoint-by-entrypoint audit of offline replay, snapshot, and migration writers; do not infer safety from source read-only inspection.
- Add focused tests for concurrent destination initialization and byte-for-byte preservation of main DB, WAL, SHM, and rollback-journal files when identity preflight rejects a database.
- Obtain independent security review of path/sidecar races, lock ownership, SQLite WAL behavior, and identity binding.

No network identity, genesis, magic, protocol, ports, consensus, or monetary policy was changed. PR #32 remains draft and unmerged. No Mainnet launch is authorized.

## Additional constructor reachability finding

A source-level follow-up confirmed that the normal node CLI in `src/blackroot_node.py` calls `PersistentNodeState.open_locked`. However, `PersistentNodeState.__init__` still retains a legacy multi-file mode when `database_path=None`: it opens separate writable `PersistentHeaderStore`, `UTXOStore`, and `NodeRecoveryJournal` instances without the shared database identity binding or the coordinated lock lifecycle. This mode is used by compatibility and test paths and is not the normal node CLI path, but it remains publicly callable.

This is a production-hardening blocker, not a passing claim. Before any production launch, either:
- gate the legacy multi-file constructor behind an explicit, clearly named legacy/test opt-in and update its tests/callers; or
- remove the legacy mode and migrate remaining callers to the locked, identity-bound coordinator.

The standalone store constructors remain writable as well. Their presence must not be treated as harmless solely because the normal CLI currently uses the coordinated path; independent review must verify no alternate runtime or service entrypoint can reach them.

## Additional entrypoint reachability finding (2026-12-04)

A source review of `src/blackroot_node_state.py` found that the public
`PersistentNodeState` constructor still has a legacy multi-file branch when
`database_path` is omitted. That branch directly constructs
`PersistentHeaderStore(header_path, ...)`, `UTXOStore(utxo_path)`, and
`NodeRecoveryJournal(journal_path)` without a coordinator, data-directory
lock, or canonical identity binding (currently around lines 113-126).

This is not merely three isolated standalone test constructors: it is also a
reachable `PersistentNodeState` initialization path. Production node startup
must be verified to use only `open_locked`, and the legacy branch must be
explicitly gated or removed from production-facing use before any production
launch. Existing compatibility tests may continue to exercise it only under
an explicit test/offline classification. Do not treat the documentation-only
classification as enforcement.

The snapshot-set importer and SQLite snapshot writer were also rechecked:
both acquire a destination `DataDirectoryLock` before reserving/opening the
output. The importer writes the identity record in its initial transaction;
the snapshot writer remains a byte-preserving/offline snapshot operation and
does not itself convert an arbitrary source database into a production-ready
identity-bound database.

## Production node startup call-path verification (2026-12-04)

The production CLI entrypoint `src/blackroot_node.py` was inspected at
commit `42f3c09d8a1cc84e7fd00dec0a2190d7e8d5eca4`. Its `run_node`
function constructs node state through `PersistentNodeState.open_locked`
with the configured data directory, the single coordinated database path,
and an explicit identity binding. No call to the legacy multi-file
`PersistentNodeState(...)` constructor was found in this production startup
module.

This is evidence about the current CLI call path only. It does not make the
legacy constructor safe, does not prevent future production callers from
using it, and does not classify every offline tool or external embedding.
Before production launch, add an explicit API-level gate for the legacy
multi-file path (or remove it after compatibility migration), and retain
regression tests proving production startup cannot bypass `open_locked`.


## Constructor gate and latest CI verification — 2026-12-04

The legacy multi-file `PersistentNodeState(...)` constructor is now disabled by default. Callers that intentionally exercise legacy/offline compatibility must pass the private `_allow_legacy_standalone=True` opt-in. A regression test verifies that the default constructor rejects before creating either legacy database file. The normal production CLI continues to use `open_locked`; the opt-in is not a substitute for the locked identity-bound production lifecycle.

The first full CI attempt after this gate found remaining compatibility fixtures that reopened state without the explicit opt-in. Those fixtures were corrected. On PR head `ec531b5ebc3b2b54b4f66fd15e367de893d696a7`, the latest CI is green:

- Python 3.12 reference suite: 863 tests; SQLite resource-warning check exit code 0.
- Python 3.13 reference suite: 863 tests; SQLite resource-warning check exit code 0.
- P2P v2 focused tests: passed on Python 3.12 and 3.13.
- Independent Node.js 22 genesis vectors: passed.
- Static wallet security guard: passed.

## Remaining blockers (unchanged)

- The standalone `UTXOStore(path)`, `PersistentHeaderStore(path, ...)`, and `NodeRecoveryJournal(path)` constructors still open writable SQLite connections without the node's shared coordinator/identity/lock lifecycle. They are prototype/test/offline surfaces, not approved production entrypoints; their exclusion must be enforced or their APIs gated before production.
- The private legacy opt-in remains callable by Python code and is a compatibility control, not a security boundary against malicious in-process code.
- Concurrent destination initialization and byte-for-byte preservation of DB/WAL/SHM/rollback-journal state on identity mismatch still need focused proof.
- Independent security review remains mandatory.

This green CI result validates the tested branch state only. It does not authorize merge, production deployment, or Mainnet. Network identity, genesis, magic, protocol, ports, consensus, and monetary policy remain unchanged.


## Concurrent initialization regression test — 2026-12-04

A process-level regression test now exercises two independent processes opening the same empty data directory at the same time. The directory lock is intentionally non-blocking: one process may acquire it while the other is rejected with the explicit "another BLACKROOT node already holds data directory" error. After the winner exits, a retry must open the already initialized database, validate the same canonical identity, and leave exactly one complete identity record. The test does not weaken the lock into a waiting lock.

CI on PR head `b2156f7a2e9a87fdc155f3a931effbbd18aed470` is green:
- Python 3.12 reference suite: 864 tests; SQLite resource-warning check exit code 0.
- Python 3.13 reference suite: 864 tests; SQLite resource-warning check exit code 0.
- P2P v2 focused tests: passed on Python 3.12 and 3.13.
- Independent Node.js 22 genesis vectors: passed.
- Static wallet security guard: passed.

The earlier byte-for-byte rejection tests in `tests/test_sqlite_database_identity_lifecycle.py` cover mismatched, malformed, unbound, orphan-WAL, WAL-without-SHM, empty-with-sidecar, and rollback-journal states by comparing the main database and all four SQLite file paths (main, WAL, SHM, rollback journal) before and after rejection. This is test evidence for the exercised fixtures, not a general proof against every filesystem race.

The remaining production blockers are unchanged: standalone store constructors remain writable prototype/test/offline APIs; the private legacy opt-in is not a security boundary; the full offline writer inventory and independent security review remain outstanding. No merge or Mainnet launch is authorized.


## Standalone store constructor gate — implementation in progress

The three store constructors now reject standalone writable initialization by default:

- `UTXOStore(...)` requires a coordinator-owned connection, unless the caller explicitly passes private `_allow_standalone=True` for offline/test compatibility.
- `PersistentHeaderStore(...)` applies the same default-deny rule.
- `NodeRecoveryJournal(...)` applies the same default-deny rule.

The production `PersistentNodeState.open_locked(...)` path already injects the shared coordinator connection and therefore does not use the opt-in. The legacy split-store compatibility constructor now explicitly opts in, and remains disabled by default at the `PersistentNodeState` entrypoint.

Regression tests were added for all three store classes: a default standalone constructor must raise before the target database file is created. Existing offline/test fixtures were updated to pass the explicit opt-in. Relevant test modules updated include the persistent header store, recovery journal coordinator, UTXO store, persistent node state, UTXO reorganization integration, SQLite crash recovery/online backup, and reorg process-crash recovery tests.

Important limitation: `_allow_standalone=True` is a compatibility switch, not a security boundary against arbitrary in-process Python code. CI for this new constructor gate has not yet been confirmed green. Do not merge or deploy until all remaining direct call sites are inventoried, full CI is green, and independent security review is complete.


## CI failure analysis and test-fixture correction

The first CI run after enabling the default-deny constructor gates exposed missed standalone UTXO test fixtures:

- Python 3.12 and 3.13 each ran 867 tests and failed with 71 errors caused by direct `UTXOStore(path)` calls in test-only fixtures that had not yet opted in.
- P2P v2 focused tests failed for the same reason in `tests/test_p2p_service_reorg_loopback.py`.
- Independent Node.js 22 Genesis vectors and the static wallet security guard passed.

The missing test-only opt-ins have now been added to:
- `tests/test_node_subprocess.py`
- `tests/test_p2p_reorg_sync.py`
- `tests/test_p2p_service_reorg_loopback.py`
- `tests/test_persistent_blocks.py`
- `tests/test_reorg_atomicity.py`
- `tests/test_validated_connection.py`

A source inspection at the latest branch head confirms each direct standalone constructor in those six modules now explicitly passes `_allow_standalone=True`. The default-deny behavior in production constructors is unchanged.

**Verification status:** a fresh workflow run for the latest correction commit has not yet appeared in the GitHub Actions run listing. Therefore these corrections are not yet certified; rerun and green results on both Python versions remain required. Keep PR #32 draft/unmerged.


## Source-level follow-up — 2026-12-06 (PR #32 head `964d8bf919a457461823f97a7b7a88ce030f276a`)

A fresh read-only inspection of the current PR head covered the node-state and standalone-store constructors plus the writable snapshot/migration paths in `src/blackroot_storage_migration.py`.

### Constructor gates observed

- `PersistentNodeState(database_path=...)` rejects a missing held data-directory lock and missing identity binding before constructing the coordinator.
- The legacy multi-file constructor is disabled unless the explicit private `_allow_legacy_standalone=True` compatibility opt-in is supplied.
- `UTXOStore`, `PersistentHeaderStore`, and `NodeRecoveryJournal` reject construction without an injected coordinator connection unless their explicit private `_allow_standalone=True` opt-in is supplied.
- The production CLI module and runtime module do not directly instantiate these low-level stores; the normal state lifecycle remains routed through the locked node-state entrypoint.

These are fail-closed defaults, but Python underscore-prefixed arguments are not a security boundary against arbitrary in-process code. Keep the compatibility constructors classified as offline/test-only and ensure production packaging/entrypoints cannot invoke them.

### Writable migration/snapshot paths observed

- The coordinated legacy-store importer acquires a destination `DataDirectoryLock` before reserving the target with `O_CREAT|O_EXCL`, writes the identity record in the initial transaction, validates integrity/foreign keys, and has failure cleanup for incomplete targets.
- The single-database snapshot writer acquires the destination directory lock before reserving the output, validates that the output is a regular file owned by the current user with one hard link, reads the source through a read-only SQLite URI, verifies integrity and foreign keys, and removes partial output/sidecars on failure.
- The legacy three-file snapshot helper first performs source inspection and then creates individual snapshots using the snapshot writer. This preserves separate files; it is not a conversion to a coordinated production database.

### Remaining review questions (not cleared by this source read)

1. Verify source immutability across the full migration window: the coordinated importer computes source file hashes before acquiring the destination lock and then opens the source files read-only. The destination lock protects the destination directory, not the source directories. Independent review should determine whether concurrent source writers can produce a mixed-time migration image and whether source-side locks or post-copy hash/identity revalidation are required.
2. Review symlink, hard-link, parent-directory, and sidecar race assumptions for every migration entrypoint, not only the single-file snapshot writer.
3. Confirm that every executable/packaged production entrypoint calls only the locked lifecycle; absence of direct constructor calls in the main CLI/runtime modules is not a complete whole-repository or deployment audit.
4. Retain adversarial tests for concurrent source mutation, concurrent destination initialization, and byte-for-byte preservation of the main database plus WAL/SHM/rollback-journal files on rejected identity.
5. Independent security review and deployment threat model remain mandatory.

No production code, network identity, Genesis, consensus, or issuance was changed by this audit. PR #32 remains draft/unmerged. No Mainnet launch is authorized.
