# Backup and restore implementation-readiness matrix

**Status: review artifact only — no production backup or restore implementation exists.**

This matrix separates behavior already exercised by tests from production controls that remain absent. It is intentionally not a substitute for implementation or an operational recovery exercise.

## Existing regression evidence

| Area | Existing evidence | What it proves | What it does not prove |
|---|---|---|---|
| SQLite online backup | `tests/test_sqlite_online_backup.py` | SQLite online-backup API can capture committed WAL state; selected chain, UTXO and archived-body data can be reopened and checked | A coordinated production backup command, manifest authentication, atomic publication, or full-node artifact inventory |
| Corrupt backup | `tests/test_sqlite_online_backup.py` | A modified archived block body is rejected by application integrity validation; source state remains unchanged | Detection of every possible database, manifest, filesystem or metadata mutation |
| Abrupt SQLite exit | `tests/test_sqlite_crash_recovery.py` | An uncommitted SQLite transaction is rolled back after child-process termination | Physical power-loss durability or storage-device failure guarantees |
| Recovery journal crash | `tests/test_recovery_journal_process_crash.py` | The two tested crash checkpoints reconcile to the old or new tip | All possible crash points, multi-device failures, or production restore activation |
| Reorganization crash | `tests/test_reorg_process_crash_recovery.py` | The tested interruption during a real reorganization restores the prior database rows | A complete adversarial restore workflow |
| Coordinator transaction | `tests/test_recovery_journal_coordinator.py` | Recovery intent participates in the outer transaction and rejects a third observed tip | External freshness, authority provenance, or anti-rollback |

## Required implementation gates

| Gate | Required behavior | Required adversarial evidence |
|---|---|---|
| B01 — quiescence | Backup coordinator owns the exclusive data-directory lock and confirms no active transaction or pending recovery intent | Competing node/backup process; unresolved intent; lock acquisition failure |
| B02 — staging | Create a new private staging directory; reject symlinks, hard links, aliases and pre-existing targets | Path substitution, destination collision, permission failure |
| B03 — snapshot | Use SQLite online backup with bounded progress/retry behavior | WAL frames not checkpointed; concurrent readers/writers; bounded failure |
| B04 — artifact verification | Check file inventory, sizes, cryptographic digests, SQLite integrity, foreign keys and application-level chain/UTXO consistency | Truncation, byte mutation, swapped file, missing/extra artifact, wrong network or Genesis |
| B05 — authenticated manifest | Canonical manifest binds network, Genesis, schema, tip, sequence, artifacts and build identity; signature verified against an independently authenticated trust root | Invalid signature, unknown/revoked key, altered metadata, stale but correctly signed manifest |
| B06 — publication | Fsync files and staging directory; atomically publish without replacing an existing backup | Process termination, disk full, fsync/rename failure; no partial backup advertised |
| R01 — isolated restore | Restore only into a fresh private candidate directory; never overwrite active state | Symlink/path alias, pre-existing destination, interruption during copy |
| R02 — freshness | Verify external anti-rollback state before trusting candidate metadata | Restore an old local database and old manifest while external sequence is newer |
| R03 — deterministic validation | Validate schema, identity, Genesis, full chain/UTXO replay, recovery journal and trust state without serving peers or mining | Corrupt body, inconsistent tip, altered UTXO, pending journal, invalid trust evidence |
| R04 — activation | Require explicit operator authorization; atomically switch only after all checks; preserve prior active directory | Crash at each activation boundary; candidate failure leaves active reference unchanged |
| R05 — audit/recovery | Record manifest digest, tool/build identity, validation results and operator action; document rollback to prior active directory | Missing audit record, interrupted restore, repeat execution and recovery idempotency |

## Exit criteria

1. Every gate has an implementation commit and a deterministic automated test.
2. Fault injection covers each filesystem and process boundary; test results include exact commit, command, environment and fixture digest.
3. A restore rehearsal validates a candidate on an isolated machine without exposing wallet secrets or enabling peer service.
4. External trust roots and freshness state are independently governed; local database contents cannot authenticate their own freshness.
5. An independent reviewer signs off on the implementation and a witnessed recovery rehearsal.

## Current release boundary

The existing tests are valuable regression evidence, not a production backup/restore system. The repository still lacks the production backup command, authenticated canonical manifest, external freshness authority, isolated restore staging/activation protocol, complete restore runbook and independent security review. No Genesis issuance, founder allocation, deposits, public Testnet or Mainnet is authorized by this matrix. BLACKROOT remains local-only under the current owner decision.