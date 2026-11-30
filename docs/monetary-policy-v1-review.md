# BLACKROOT monetary policy v1 — review record

**Status: DOCUMENTATION PROPOSAL — records the currently selected BRT schedule; does not freeze Mainnet consensus or authorize issuance/launch.**

## 1. Scope and source of truth

This document makes the existing monetary constants and arithmetic explicit for independent review. The implementation source is `src/blackroot_monetary.py`; the current arithmetic regression suite is `tests/test_blackroot_monetary.py`. The values below describe the repository's current selected policy and must remain identical across every implementation and client.

- Native asset: BLACKROOT (BRT; ticker remains provisional).
- Atomic units: 100,000,000 per BRT.
- Monetary model: Proof-of-Work block subsidy plus one separate, one-time founder allocation in Genesis.
- Maximum proposed lifetime issuance: 40,000,000 BRT.

## 2. Founder allocation

- Amount: 20,000,000 BRT (2,000,000,000,000,000 atomic units).
- Intended issuance point: the single canonical Genesis transaction.
- This is not a block subsidy and is not available at height 0 through `block_subsidy()`.
- The current Genesis candidate contains a zero-value OP_RETURN output; it does **not** create this allocation.
- No founder output may be created until the exact public locking script, manifest, authenticated approval record, and one-time atomic Genesis initializer have been independently reviewed and approved.
- No private key or recovery phrase may be committed to the repository or CI.

## 3. Mining subsidy

The selected schedule is a fixed, non-halving subsidy:

| Block height | Subsidy per valid block | Maximum cumulative mining issuance |
|---:|---:|---:|
| 0 | 0 BRT | 0 BRT |
| 1 | 10 BRT | 10 BRT |
| 100 | 10 BRT | 1,000 BRT |
| 2,000,000 | 10 BRT | 20,000,000 BRT |
| 2,000,001 and later | 0 BRT | 20,000,000 BRT |

Normative arithmetic for this selected schedule:

- `block_subsidy(h) = 10 BRT` when `1 <= h <= 2,000,000`.
- `block_subsidy(h) = 0 BRT` otherwise.
- The maximum scheduled mining issuance is exactly `2,000,000 × 10 = 20,000,000 BRT`.
- There is **no periodic halving** in this schedule. Adding one would change consensus and monetary issuance and requires a separately versioned policy decision, independent review, and explicit owner approval.
- Subsidy is a maximum coinbase allowance, not a guarantee that every block will be mined or that all scheduled coins will necessarily be claimed.

## 4. Supply invariant and fees

- Founder allocation: 20,000,000 BRT.
- Maximum mining issuance: 20,000,000 BRT.
- Maximum combined issuance: 40,000,000 BRT.
- The consensus implementation must reject any block or initialization that would make cumulative issued value exceed 40,000,000 BRT.
- Transaction fees are transfers of already-issued coins to miners; they are not new issuance and must not increase the supply counter.
- Unclaimed or unmined subsidy is not carried forward to later heights. The schedule is height-based, not time-based.
- All arithmetic must use integer atomic units; floating-point coin arithmetic is forbidden.

## 5. Existing implementation evidence

The current source defines:

- `COIN = 100_000_000`
- `FOUNDER_ALLOCATION = 20_000_000 × COIN`
- `MINING_ALLOCATION = 20_000_000 × COIN`
- `BLOCK_SUBSIDY = 10 × COIN`
- `FIRST_MINING_HEIGHT = 1`
- `LAST_MINING_HEIGHT = 2_000_000`
- `TOTAL_SUPPLY_CAP = FOUNDER_ALLOCATION + MINING_ALLOCATION`

The current unit tests cover the founder/mining arithmetic, height 0, first and last mining heights, the first height after mining ends, partial issuance, and invalid heights. These are source-level arithmetic tests only; they do not establish complete consensus correctness or Mainnet readiness.

## 6. Consensus and launch gates still open

This monetary schedule is not independently frozen for Mainnet. Before activation, reviewers must verify at minimum:

1. Every block-validation and reorganization path enforces the same subsidy-by-height function and cumulative issuance ceiling.
2. Coinbase output sums cannot exceed subsidy plus fees, with exact integer-overflow and boundary handling.
3. Reorganizations correctly reverse and replay issuance accounting without creating or losing supply.
4. Genesis founder issuance, mining issuance, and persistent issuance metadata are committed and verified atomically from the same authenticated manifest.
5. Independent implementations reproduce the schedule and adversarial vectors at heights 0, 1, 2,000,000, and 2,000,001.
6. The exact Genesis transaction, founder locking script, authenticated approval record, and network identity are frozen and independently reviewed.
7. A public testnet period, external security review, operational readiness, and jurisdiction-specific legal review are completed.

No Mainnet activation, public sale, exchange listing, founder-key generation, Genesis mutation, or consensus parameter change is authorized by this document.

## 7. Review questions

Independent reviewers should explicitly confirm:

- The fixed 10 BRT subsidy with no halving is intentional and unambiguous.
- The 2,000,000-block inclusive endpoint is consistent in every client.
- The 40,000,000 BRT ceiling includes the founder Genesis allocation and all mining rewards, but excludes fees as new issuance.
- Every issuance path is capability-restricted and cannot be invoked by P2P/RPC or untrusted transaction input.
- Any future change requires a new policy version and cannot silently reinterpret an existing chain.
