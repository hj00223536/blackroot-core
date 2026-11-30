"""BLACKROOT BRT monetary rules selected by the project owner.

The founder allocation is a separate, one-time genesis output. It is not a
block subsidy. The mining schedule applies only to heights 1 through 2,000,000.
A founder output is not implemented in the current genesis candidate.
"""
from __future__ import annotations

COIN = 100_000_000
FOUNDER_ALLOCATION = 20_000_000 * COIN
MINING_ALLOCATION = 20_000_000 * COIN
TOTAL_SUPPLY_CAP = FOUNDER_ALLOCATION + MINING_ALLOCATION
MAX_MONEY = TOTAL_SUPPLY_CAP

BLOCK_SUBSIDY = 10 * COIN
FIRST_MINING_HEIGHT = 1
LAST_MINING_HEIGHT = 2_000_000


def block_subsidy(height: int) -> int:
    """Return mining subsidy only; genesis founder issuance is not a block reward."""
    if not isinstance(height, int) or isinstance(height, bool) or height < 0:
        raise ValueError("height must be a non-negative integer")
    if FIRST_MINING_HEIGHT <= height <= LAST_MINING_HEIGHT:
        return BLOCK_SUBSIDY
    return 0


def mining_issuance_through_height(height: int) -> int:
    """Return the maximum scheduled mining issuance through an inclusive height."""
    if not isinstance(height, int) or isinstance(height, bool) or height < 0:
        raise ValueError("height must be a non-negative integer")
    eligible_blocks = max(0, min(height, LAST_MINING_HEIGHT) - FIRST_MINING_HEIGHT + 1)
    return eligible_blocks * BLOCK_SUBSIDY


def total_supply_cap() -> int:
    """Return the total founder-plus-mining supply ceiling in atomic units."""
    return TOTAL_SUPPLY_CAP

def actual_coinbase_issuance(
    coinbase_output_total_sats: int,
    computed_fees_sats: int,
    scheduled_subsidy_budget_sats: int,
) -> int:
    """Return net new issuance represented by a validated coinbase transaction.

    Fees are existing value transferred to the miner, not newly created value.
    The caller must independently validate the block and compute fees. This
    helper also enforces the consensus upper bound for the coinbase outputs.
    """
    values = (
        coinbase_output_total_sats,
        computed_fees_sats,
        scheduled_subsidy_budget_sats,
    )
    if any(
        not isinstance(value, int) or isinstance(value, bool) or value < 0
        for value in values
    ):
        raise ValueError("coinbase totals, fees, and subsidy budget must be non-negative integers")
    if coinbase_output_total_sats > scheduled_subsidy_budget_sats + computed_fees_sats:
        raise ValueError("coinbase outputs exceed scheduled subsidy budget plus fees")
    return max(0, coinbase_output_total_sats - computed_fees_sats)
