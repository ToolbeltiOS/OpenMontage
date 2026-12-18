#!/usr/bin/env python3
"""Decide which unfilled slots become illustrations. A runner step.

WHY A STEP AND NOT A STAGE'S JOB. The decision is arithmetic: take the
unfilled sourced slots, drop the ones where an illustration is forbidden,
sort them by hero / time on screen / carries-the-sentence, and keep twenty.
There is no judgement in any of that, and a model asked to do it spends turns
re-deriving a sort order that a function can state. The lexicon lesson, a
third time.

WHY BETWEEN THE ASSETS STAGE AND THE EDIT STAGE. "Unfilled" is not knowable
until the assets stage has gone looking, and it has to be decided before the
edit stage authors a text card over the top of it.

IT NEVER FAILS A FILM. A routing that cannot be computed means every unfilled
slot gets the authored card it would have got before this existed, which is
the behaviour of every film up to run #7.

    .venv/bin/python scripts/route_illustrations.py --project <slug>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import illustration_routing as routing  # noqa: E402


def slots_of(scene_plan: dict) -> list[dict]:
    """Every slot, wherever this plan keeps them.

    Two shapes exist on disk: `metadata.slots` (every film so far) and a
    `slots` key per scene. Read both rather than assume, because a KeyError
    here is a film that silently gets no illustrations.
    """
    found = list((scene_plan.get("metadata") or {}).get("slots") or [])
    if found:
        return found
    for scene in scene_plan.get("scenes") or []:
        found.extend(scene.get("slots") or [])
    return found


def thin_from_the_brief(brief_path: Path) -> tuple[bool, str]:
    """Does the curated backlog rate this topic's imagery as thin?

    The brief is `artifacts/topic_briefs.json`, and only a BACKLOG brief
    carries the pack. A Shorts-ledger topic has no imagery rating at all, so
    its unknown-fill slots stay unknown — which is the behaviour this had
    before the backlog existed.
    """
    if not brief_path.exists():
        return False, "no topic brief on disk"
    try:
        blob = json.loads(brief_path.read_text())
    except Exception as error:                      # noqa: BLE001
        return False, f"topic brief unreadable: {str(error)[:80]}"
    briefs = blob.get("briefs") if isinstance(blob, dict) else blob
    for brief in briefs or []:
        if brief.get("source") != "backlog":
            continue
        import backlog

        rating = ((brief.get("backlog_pack") or {}).get("imagery")
                  or {}).get("rating")
        if backlog.thin_imagery(brief):
            return True, f"the backlog rates the imagery {rating!r}"
        return False, f"the backlog rates the imagery {rating!r}"
    return False, "the topic did not come from the backlog"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--cap", type=int, default=routing.PER_FILM_CAP)
    ap.add_argument("--brief", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    project = ROOT / "projects" / args.project
    plan_path = project / "artifacts" / "scene_plan.json"
    if not plan_path.exists():
        print(f"no scene plan at {plan_path} — nothing to route")
        return 2

    thin, why_thin = thin_from_the_brief(
        Path(args.brief) if args.brief else ROOT / "artifacts"
        / "topic_briefs.json")
    print(f"thin imagery: {thin} — {why_thin}")

    slots = slots_of(json.loads(plan_path.read_text()))
    print(f"slots: {len(slots)}")
    decided = routing.route(slots, thin_imagery=thin, cap=args.cap)
    decided["project"] = args.project
    decided["why_thin"] = why_thin

    out = Path(args.out) if args.out else (project / "artifacts"
                                           / "illustration_routing.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(decided, indent=1) + "\n")

    print(f"candidates {decided['candidates']} -> "
          f"{len(decided['illustration'])} illustration, "
          f"{len(decided['authored_card'])} authored card"
          + ("  (THE CAP BIT)" if decided["cap_bit"] else ""))
    for row in decided["why_chosen"]:
        print(f"   {row['slot_id']:<16} hold {row['hold_seconds']}s"
              f"{'  HERO' if row['hero'] else ''}"
              f"{'  carries a claim' if row['carries'] else ''}")
    for row in decided["authored_card"]:
        print(f"   {row:<16} authored card — past the cap of {args.cap}")
    print(f"-> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
