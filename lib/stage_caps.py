"""Turn a measurement into a runaway stop.

A CAP IS NOT A BUDGET. It exists to stop a stage that has lost the plot, and
a stage that is working must never meet one. The caps in `run_weekly.sh` were
budgets: measured against what completed, three of five stages finished AT or
OVER their cap —

    research    44 turns on a cap of 40
    proposal    29 on 25
    scene_plan  55 on 55
    edit        82 on 81, subtype error_max_turns — killed

— and the cost was five cap raises by hand across three films, plus one film
stalled for nineteen days behind a script stage that was converging when the
wall cap took it.

THE RULE, from the owner, 2026-12-17:

    turns   2 x the largest turn count measured
    wall    1.5 x the longest completed run

with two refinements this module makes explicit, because a naive reading of
the rule makes some caps SMALLER than runs that have already happened:

    * a run killed AT the turn cap counts as at-least-that-many turns, so the
      doubling is applied to a floor rather than to a number that was never
      reached freely;
    * a wall cap is never set below the longest run that was killed at a wall
      cap. The 2026-12-16 assets stage was killed twice at 60 minutes while
      its longest COMPLETED run was 21m31s; 1.5 x 21.5 is 33, and a 33-minute
      cap on a stage that has twice wanted more than 60 is the budget this
      rule exists to abolish.

`config/stage_caps.json` holds the measurements and where each came from.
This holds only the arithmetic, so a figure can never be changed without the
record of what it was measured from changing with it.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "config" / "stage_caps.json"

#: The multipliers. Named rather than inlined so a test can assert the shell
#: defaults were produced by THESE and not by somebody's judgement.
TURNS_FACTOR = 2.0
WALL_FACTOR = 1.5

#: Wall caps are rounded up to the next multiple of this, in minutes. A cap
#: of 32.7 minutes reads like a measurement; it is a stop.
WALL_STEP = 5

#: What a stage with no measurement at all gets: the cap it already had,
#: carried forward and flagged. Inventing a number for an unmeasured stage
#: and calling it derived would be the same lie the old caps told.
CARRIED_FORWARD = {"assets": {"turns": 90, "wall_min": 0},
                   "notes": {"turns": 15, "wall_min": 0}}


def record(path: Path | None = None) -> dict[str, Any]:
    return json.loads((path or RECORD).read_text())


def derive_one(stage: str, measured: dict[str, Any]) -> dict[str, int]:
    """The cap for one stage, from its own measurement."""
    turns_measured = measured.get("turns_measured")
    killed_at_turns = measured.get("killed_at_turns")
    floor = max(x for x in (turns_measured, killed_at_turns, 0)
                if x is not None)
    if floor:
        turns = int(math.ceil(floor * TURNS_FACTOR))
    else:
        turns = CARRIED_FORWARD.get(stage, {}).get("turns", 0)

    wall_measured = measured.get("wall_measured_min")
    if wall_measured:
        wall = math.ceil(wall_measured * WALL_FACTOR / WALL_STEP) * WALL_STEP
    else:
        wall = CARRIED_FORWARD.get(stage, {}).get("wall_min", 0)
    # Never below a wall a stage has already been killed at.
    killed_at_wall = measured.get("killed_at_wall_min") or 0
    wall = max(wall, int(math.ceil(killed_at_wall * WALL_FACTOR / WALL_STEP)
                         * WALL_STEP) if killed_at_wall else 0)
    return {"turns": int(turns), "wall_min": int(wall)}


def derive(path: Path | None = None) -> dict[str, dict[str, int]]:
    return {stage: derive_one(stage, measured)
            for stage, measured in record(path)["stages"].items()}


def shell(path: Path | None = None) -> str:
    """The derived caps as shell assignments, for eyeballing or for a test."""
    out = []
    for stage, caps in sorted(derive(path).items()):
        key = stage.upper().replace("-", "_")
        out.append(f"TURNS_{key}={caps['turns']}")
        if caps["wall_min"]:
            out.append(f"WALL_{key}={caps['wall_min']}")
    return "\n".join(out)


def table(path: Path | None = None) -> str:
    """What each cap is, and what it was derived from."""
    data = record(path)
    rows = ["stage        turns  wall  derived from"]
    for stage, measured in data["stages"].items():
        caps = derive_one(stage, measured)
        basis = []
        if measured.get("turns_measured") is not None:
            basis.append(f"{measured['turns_measured']} turns measured")
        if measured.get("killed_at_turns"):
            basis.append(f"killed at {measured['killed_at_turns']} turns")
        if measured.get("wall_measured_min"):
            basis.append(f"{measured['wall_measured_min']}m completed")
        if measured.get("killed_at_wall_min"):
            basis.append(f"killed at {measured['killed_at_wall_min']}m")
        if measured.get("unmeasured"):
            basis.append("UNMEASURED — carried forward")
        rows.append(f"{stage:<12} {caps['turns']:>5}  {caps['wall_min']:>4}  "
                    + ", ".join(basis))
    return "\n".join(rows)


if __name__ == "__main__":
    import sys

    print(shell() if "--shell" in sys.argv else table())
