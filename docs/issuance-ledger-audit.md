# BLACKROOT issuance-ledger audit — review findings

**Status: AUDIT NOTES ONLY — no consensus or database behavior changed. This is not a Mainnet approval.**

## Scope inspected

The audit inspected the current default-branch implementations of:

- `src/blackroot_blocks.py`: coinbase validation against subsidy plus fees.
- `src/blackroot_utxo_db.py`: block connection, persisted subsidy accounting, integrity verification, and reorganization disconnect/reconnect paths.
- `src/blackroot_monetary.py`: selected fixed 10 BRT schedule and 40,000,000 BRT ceiling.

## Finding 1 — subsidy budget is stored under an issuance-sounding name

**Evidence:** On ordinary block connection and reorganization reconnection, the database computes `subsidy_issued = block_subsidy(height)` and persists that full scheduled amount in `blocks.subsidy_issued`. Separately, block transaction validation only enforces that actual coinbase outputs do not exceed subsidy plus fees.

When a miner claims less than the permitted subsidy, the persisted field still records the full subsidy budget, not actual newly created coinbase value. The cumulative cap check therefore reserves the full scheduled subsidy for every active height. This is conservative against later over-claiming, but it is not a measure of actual coins issued or spendable supply.

**Risk:** APIs, dashboards, explorers, or future code may mislabel the sum of this column as actual issued or circulating supply.

**Required resolution before Mainnet:**

1. Choose and document one unambiguous model:
   - retain a per-height subsidy budget/reservation counter and rename it accordingly (for example, `subsidy_budget_sats`), while separately tracking actual coinbase-created issuance; or
   - store actual claimed subsidy and enforce a consensus-safe cumulative issuance invariant that cannot allow a later block to claim unused past subsidy unless explicitly intended.
2. Keep fees separate from newly issued value; fees transfer existing value.
3. Make active-chain replay and integrity verification recompute both allowed subsidy budget and actual coinbase-created value from canonical block bodies.
4. Ensure reorganization disconnect removes both counters for disconnected blocks and reconnect recomputes both from replacement bodies inside the same atomic transaction.
5. Add adversarial tests for zero-claim, partial-claim, full-claim, over-budget claim, fees-only coinbase, cap boundary, disconnect/reconnect, and failed reorganization rollback.
6. Define whether unclaimed subsidy is permanently lost. The selected policy says it is not carried forward; code and tests must enforce that rule.

## Finding 2 — reorganization accounting needs explicit regression evidence

The current reorganization implementation deletes disconnected block rows and reconnects replacement bodies, recalculating scheduled subsidy at each new height. This appears to roll the stored schedule budget back with block rows, but Mainnet acceptance requires tests proving both budget and actual issuance remain consistent through multi-block disconnect/reconnect, partial claims, and rollback after a failing replacement block.

This note does not claim those tests are absent from the entire repository; a complete test inventory was not established. Reviewers must identify and run exact tests and add missing cases.

## Finding 3 — current block/chain modules explicitly disclaim production completeness

The source describes the consensus helper and header DAG as prototypes and explicitly leaves production consensus, contextual difficulty rules, and full block-body validation incomplete. A correct monetary schedule alone cannot make these components safe for Mainnet.

## Required review evidence

- Independent review of the monetary invariant and all issuance call paths.
- Deterministic cross-implementation vectors for heights 0, 1, 2,000,000, and 2,000,001.
- Tests proving fees do not inflate issuance and coinbase outputs cannot exceed subsidy plus fees.
- Tests proving active-chain replay and reorganization preserve supply accounting exactly.
- A reviewed distinction between scheduled budget, actual issuance, unspent coinbase outputs, and circulating supply.
- External security review and separate release authorization.

## Release decision

No Genesis mutation, founder allocation, public network launch, or Mainnet activation is authorized by this audit note.
