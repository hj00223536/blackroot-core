"""Synthetic, loopback-free microbenchmark for P2P ResourceBudget.

This measures only the synchronous reservation primitive under asyncio task
contention. It does not open sockets, model kernel buffers, or establish a
production resource profile. Supply every capacity and workload parameter
explicitly; none is a recommended network limit.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.blackroot_p2p_resources import ResourceBudget, reserve_resources


def positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be a non-negative integer")
    return parsed


async def run_benchmark(args: argparse.Namespace) -> dict[str, int | float | str]:
    budget = ResourceBudget(
        max_items=args.max_items,
        max_bytes=args.max_bytes,
        name="benchmark-node",
    )
    attempted = admitted = rejected = peak_items = peak_bytes = 0
    counter_lock = asyncio.Lock()

    async def worker() -> None:
        nonlocal attempted, admitted, rejected, peak_items, peak_bytes
        for _ in range(args.iterations):
            reservation = reserve_resources(
                ((budget, 1, args.charge_bytes),)
            )
            async with counter_lock:
                attempted += 1
                if reservation is None:
                    rejected += 1
                else:
                    admitted += 1
                    peak_items = max(peak_items, budget.items_in_use)
                    peak_bytes = max(peak_bytes, budget.bytes_in_use)
            if reservation is None:
                await asyncio.sleep(0)
                continue
            try:
                for _ in range(args.hold_yields):
                    await asyncio.sleep(0)
            finally:
                reservation.release()

    started = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(args.workers)))
    elapsed = time.perf_counter() - started
    if budget.items_in_use != 0 or budget.bytes_in_use != 0:
        raise RuntimeError("benchmark ended with leaked resource reservations")
    return {
        "scope": "ResourceBudget primitive only; no network I/O",
        "workers": args.workers,
        "iterations_per_worker": args.iterations,
        "attempted": attempted,
        "admitted": admitted,
        "rejected": rejected,
        "max_items_capacity": args.max_items,
        "max_bytes_capacity": args.max_bytes,
        "charge_bytes_per_reservation": args.charge_bytes,
        "hold_yields": args.hold_yields,
        "peak_items_in_use": peak_items,
        "peak_bytes_in_use": peak_bytes,
        "elapsed_seconds": round(elapsed, 6),
        "attempts_per_second": round(attempted / elapsed, 2) if elapsed else 0.0,
        "final_items_in_use": budget.items_in_use,
        "final_bytes_in_use": budget.bytes_in_use,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", required=True, type=positive_int)
    parser.add_argument("--iterations", required=True, type=positive_int)
    parser.add_argument("--max-items", required=True, type=positive_int)
    parser.add_argument("--max-bytes", required=True, type=positive_int)
    parser.add_argument("--charge-bytes", required=True, type=positive_int)
    parser.add_argument("--hold-yields", required=True, type=non_negative_int)
    args = parser.parse_args()
    if args.charge_bytes > args.max_bytes:
        parser.error("--charge-bytes cannot exceed --max-bytes")
    return args


def main() -> None:
    print(json.dumps(asyncio.run(run_benchmark(parse_args())), indent=2))


if __name__ == "__main__":
    main()
