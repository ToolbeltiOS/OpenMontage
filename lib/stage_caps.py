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

THE RULE, from the owner, 2026-12-17 and revised the same day:

    turns   2 x the largest CLI turn count measured
    wall    2 x the longest COMPLETED run, never below the cap already in
            force, UNTIL the stage has three completed samples — then
            1.5 x the largest of those, with no floor

The two phases are the point. One or two samples cannot tell a slow stage
from a stuck one, so the provisional cap is generous and only ever rises;
three samples can, so the settled cap is tight and is allowed to fall. The
floor is what stops a cap ratcheting DOWN on a single short run, which is how
a runaway stop turns back into a budget.

TWO THINGS THIS MODULE MAKES EXPLICIT, because they are not in the sentence:

    * a run killed AT the turn cap counts as at-least-that-many turns, so the
      doubling is applied to a floor rather than to a number that was never
      reached freely;
    * the floor is applied to TURN caps as well, which the owner stated only
      for walls. The assets stage was measured for the first time on
      2026-12-17 at 43 CLI turns, and 2 x 43 = 86 would have LOWERED its
      carried-forward cap of 90 on the strength of one sample from the stage
      that has died more often than any other.

WHAT THE OLD KILLED-AT-WALL FLOOR BECAME. It said a wall cap is never below
1.5 x the longest run killed at a wall cap. The new floor subsumes it: a
stage can only be killed AT its cap, so the cap in force is already that
figure. `killed_at_wall_min` stays in the record as evidence and is no longer
an input to the arithmetic.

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

#: A wall cap before and after the stage has enough samples to be trusted.
WALL_FACTOR_PROVISIONAL = 2.0
WALL_FACTOR_SETTLED = 1.5

#: How many COMPLETED runs it takes to move a stage onto the settled factor.
SAMPLES_FOR_CONFIDENCE = 3

#: Wall caps are rounded up to the next multiple of this, in minutes. A cap
#: of 32.7 minutes reads like a measurement; it is a stop.
WALL_STEP = 5


def record(path: Path | None = None) -> dict[str, Any]:
    return json.loads((path or RECORD).read_text())


def _round_up(minutes: float) -> int:
    return int(math.ceil(minutes / WALL_STEP) * WALL_STEP)


def samples(measured: dict[str, Any]) -> list[float]:
    """The COMPLETED wall samples, in minutes, largest last."""
    return sorted(float(s["minutes"])
                  for s in measured.get("wall_samples_min") or [])


def wall_for(measured: dict[str, Any]) -> dict[str, Any]:
    """One stage's wall cap, and which phase of the rule produced it."""
    got = samples(measured)
    floor = int((measured.get("previous_cap") or {}).get("wall_min") or 0)
    if not got:
        return {"wall_min": floor, "phase": "carried forward — no sample",
                "samples": 0}
    if len(got) >= SAMPLES_FOR_CONFIDENCE:
        # Settled: three runs is enough to be held to what they took, and
        # the floor is deliberately NOT applied — this is the one place the
        # rule is allowed to tighten a cap.
        return {"wall_min": _round_up(got[-1] * WALL_FACTOR_SETTLED),
                "phase": f"settled, {WALL_FACTOR_SETTLED}x of {got[-1]}m",
                "samples": len(got)}
    provisional = _round_up(got[-1] * WALL_FACTOR_PROVISIONAL)
    return {"wall_min": max(provisional, floor),
            "phase": (f"provisional, {WALL_FACTOR_PROVISIONAL}x of {got[-1]}m"
                      + (f" floored at the {floor}m already in force"
                         if floor > provisional else "")),
            "samples": len(got)}


def derive_one(stage: str, measured: dict[str, Any]) -> dict[str, int]:
    """The cap for one stage, from its own measurement."""
    previous = measured.get("previous_cap") or {}
    turns_floor = max(x for x in (measured.get("turns_measured"),
                                  measured.get("killed_at_turns"), 0)
                      if x is not None)
    turns = int(math.ceil(turns_floor * TURNS_FACTOR)) if turns_floor else 0
    # Never below the cap already in force — see the module docstring.
    turns = max(turns, int(previous.get("turns") or 0))
    return {"turns": turns, "wall_min": int(wall_for(measured)["wall_min"])}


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
    rows = [f"{'stage':<12} {'turns':>5} {'wall':>5}  derived from"]
    for stage, measured in data["stages"].items():
        caps = derive_one(stage, measured)
        basis = []
        if measured.get("turns_measured") is not None:
            basis.append(f"{measured['turns_measured']} turns measured"
                         + (" (converted)" if measured.get("turns_converted")
                            else ""))
        if measured.get("killed_at_turns"):
            basis.append(f"killed at {measured['killed_at_turns']} turns")
        basis.append(wall_for(measured)["phase"])
        if measured.get("killed_at_wall_min"):
            basis.append(f"was killed at {measured['killed_at_wall_min']}m")
        rows.append(f"{stage:<12} {caps['turns']:>5} {caps['wall_min']:>5}  "
                    + ", ".join(basis))
    return "\n".join(rows)


if __name__ == "__main__":
    import sys

    print(shell() if "--shell" in sys.argv else table())
