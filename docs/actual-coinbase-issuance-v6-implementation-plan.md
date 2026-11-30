# Actual Coinbase Issuance v6 — Implementation Plan

Status: implementation in progress on this branch. Runtime helper, UTXO v6 persistence, and focused tests have been added; full execution and review remain outstanding.

## Scope

Separate three distinct quantities:

1. `scheduled_subsidy_budget_sats`: the consensus allowance returned by `block_subsidy(height)`.
2. `actual_new_coinbase_issuance_sats`: value created by the coinbase after subtracting the fees that were transferred into it.
3. `unspent_utxo_value_sats`: the sum of live UTXO values, which is not interchangeable with cumulative issuance or circulating supply.

Never label the scheduled budget as actual issuance or circulating supply.

## Source findings

- `src/blackroot_blocks.py::validate_block_transactions` validates that the coinbase output total does not exceed subsidy plus fees, and returns the updated UTXO map and computed fees.
- `src/blackroot_utxo_db.py::connect_block` and the reconnect loop in `reorganize` currently persist `block_subsidy(height)` in `blocks.subsidy_issued`.
- `verify_integrity` checks that this persisted field equals the consensus subsidy schedule.
- `verify_active_chain_replay` reconstructs block bodies and recomputes fees, so it can independently recompute coinbase output totals and verify actual issuance.
- `disconnect_tip` deletes the block row within the same write transaction as its undo operations; an issuance column stored on that row will roll back with the same atomicity.
- UTXO schema is version 5. Existing non-empty schema-v5 databases must not be silently upgraded or reinterpreted.

## Accounting formula

For a validated block:

```text
coinbase_output_total_sats = sum(output.value for output in coinbase.outputs)
actual_new_coinbase_issuance_sats =
    max(0, coinbase_output_total_sats - computed_fees_sats)
scheduled_subsidy_budget_sats = block_subsidy(height)
```

The existing consensus rule remains:

```text
coinbase_output_total_sats <= scheduled_subsidy_budget_sats + computed_fees_sats
```

Fees are transfers from existing UTXOs, not new issuance. A miner may claim less than the allowed subsidy; unclaimed subsidy is not issued. If the coinbase claims no more than the fees, net new issuance is zero. This accounting definition must be reviewed against the project's intended monetary semantics before activation.

## Proposed schema v6

Do not repurpose the v5 `subsidy_issued` column in-place. Introduce explicit fields:

- `subsidy_budget_sats INTEGER NOT NULL CHECK(subsidy_budget_sats >= 0)`
- `actual_coinbase_issuance_sats INTEGER NOT NULL CHECK(actual_coinbase_issuance_sats >= 0)`

The v6 schema uses explicit names. The current implementation renames the legacy v5 `subsidy_issued` budget column to `subsidy_budget_sats` only when the database has no persisted UTXOs, blocks, transaction rows, body archive, or undo rows. A migration from a non-empty v5 database cannot infer actual issuance from the old budget column alone. Therefore:

- Empty v5 databases may be rebuilt only through an explicit, reviewed empty-database migration.
- Non-empty v5 databases must fail closed and require a verified replay/reindex from canonical block bodies.
- Do not automatically backfill actual issuance using the scheduled subsidy budget.
- Keep schema migration and metadata initialization atomic under the existing database lock/coordinator.

## Required implementation paths

1. [x] Update table creation and schema version handling for v6.
2. [x] In `connect_block`, derive coinbase output total from the validated block, compute actual issuance using computed fees, persist both budget and actual issuance, and enforce cumulative cap using actual issuance plus bootstrap issuance.
3. [x] Apply the same calculation in the replacement-branch reconnect loop inside `reorganize`.
4. [ ] Extend `verify_integrity` to independently recompute fees as well as coinbase outputs; current checks compare the stored actual value against the coinbase outputs and persisted fee total.
5. [x] In `verify_active_chain_replay`, independently recompute actual issuance from reconstructed coinbase transactions and computed fees, verify stored values, and report budget and actual issuance under distinct names.
6. [x] Keep disconnect and reorg rollback atomic by storing both values on the block row.
7. [ ] Update every downstream caller and readiness surface, and remove any remaining ambiguous legacy labels.

## Required adversarial tests

- zero, partial, and full subsidy claims;
- coinbase output equal to fees (zero net issuance);
- fees-only reward and a coinbase reward below fees;
- coinbase over budget plus fees rejected;
- height 0 and heights 1, 2,000,000, and 2,000,001;
- cap accounting includes authenticated bootstrap allocation exactly once;
- direct connect and reconnect produce identical accounting;
- disconnect restores the previous cumulative values;
- multi-block reorganization updates both budget and actual issuance;
- invalid replacement block rolls back UTXOs and all issuance fields;
- replay and integrity verification detect tampered accounting fields;
- non-empty schema-v5 database refuses unsafe automatic migration.

## Release gates

- Focused unit tests and full reference suite pass on the exact candidate commit.
- CI results are green on the candidate head.
- Independent review covers consensus semantics, database migration, reorg atomicity, and supply-cap enforcement.
- Genesis allocation remains disabled until a separately authenticated and reviewed Genesis manifest exists.
- No production Genesis, mainnet activation, public token sale, or mainnet announcement before all gates pass.

## Explicit non-goals

This change does not alter network identity, P2P magic, protocol version, ports, block subsidy schedule, founder allocation, Genesis, or consensus rules. It does not authorize a mainnet launch.
