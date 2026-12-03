#!/usr/bin/env python3
"""One-shot agent cycle, for platforms whose scheduler is external (cron).

    python -m scripts.run_cycle --mode slot         # run any due slot (idempotent)
    python -m scripts.run_cycle --mode collect
    python -m scripts.run_cycle --mode deliver
    python -m scripts.run_cycle --mode collect_deliver

Exit code 0 = success or nothing due; 1 = failure.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import init_db, SessionLocal  # noqa: E402
from app.seed import bootstrap  # noqa: E402
from app.services.pipeline import (  # noqa: E402
    check_and_run_due_slots,
    collect_and_enrich,
    deliver_briefing,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s — %(message)s")


async def run(mode: str) -> int:
    init_db()
    with SessionLocal() as db:
        bootstrap(db)

    if mode == "collect":
        result = dict(await collect_and_enrich(trigger="cli"))
    elif mode == "deliver":
        result = dict(await deliver_briefing(trigger="cli", slot_key="manual", force=True))
    elif mode == "slot":
        outcomes = await check_and_run_due_slots(trigger="cli")
        result = {"outcomes": outcomes, "count": len(outcomes)}
    else:
        collect_result = await collect_and_enrich(trigger="cli")
        deliver_result = await deliver_briefing(trigger="cli", slot_key="manual", force=True)
        result = {"collect": collect_result, "deliver": deliver_result}

    print(result)
    if isinstance(result, dict) and result.get("ok") is False:
        return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one agent cycle")
    parser.add_argument("--mode", choices=["slot", "collect", "deliver", "collect_deliver"], default="slot")
    args = parser.parse_args()
    sys.exit(asyncio.run(run(args.mode)))


if __name__ == "__main__":
    main()
