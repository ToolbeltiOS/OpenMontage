#!/usr/bin/env python3
"""Were the cuts laid against the narration that exists?

    .venv/bin/python scripts/check_narration_relay.py --project bakumatsu

Reads `artifacts/render_props.json` — the hand-off the render actually
consumes — and `artifacts/narration_measured.json`, the clock ffprobe read
back off the synthesised section wavs. The cuts have to end where the voice
ends.

THE RULE WAS ALREADY WRITTEN; IT WAS JUST NOT A NUMBER. The edit director
says "let its **measured** timings define the timeline" and "if narration
runtime and planned slot holds disagree, the narration wins". Nothing read
`narration_measured.json`, so on 2026-12-16 the only thing between
bakumatsu's edit and a 79-second disagreement — narration 1279.23s against a
scene plan of 1199.8s — was a stage reading that paragraph and choosing to
obey it. See lib/buildability.check_narration_relay for what it would have
cost and why no other gate would have caught it.

Exit 0: the relay holds. Exit 1: it does not, and stdout says which clock
the edit was built against.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from buildability import RELAY_TOLERANCE_SECONDS, check_narration_relay  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", required=True)
    ap.add_argument("--root", default=None,
                    help="the tree the project lives under (default: this "
                         "repo), so a dev checkout can read the runner's")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--tolerance", type=float,
                    default=RELAY_TOLERANCE_SECONDS)
    args = ap.parse_args(argv)

    root = Path(args.root) if args.root else ROOT
    artifacts = root / "projects" / args.project / "artifacts"
    props_path = artifacts / "render_props.json"
    measured_path = artifacts / "narration_measured.json"

    if not props_path.exists():
        print(f"NARRATION RELAY: no {props_path.name} — nothing to check yet")
        return 0
    if not measured_path.exists():
        # Not a pass. A film whose narration was never measured cannot have
        # been relayed against it, and saying "fine" here is how the rule
        # stayed prose for six films.
        print(f"NARRATION RELAY: FAIL — {measured_path.name} is missing, so "
              f"nothing measured the clock the edit was supposed to use")
        return 1

    props = json.loads(props_path.read_text())
    cuts = props.get("cuts") or []
    measured = float(json.loads(measured_path.read_text())
                     .get("total_seconds") or 0.0)

    planned = None
    plan_path = artifacts / "scene_plan.json"
    if plan_path.exists():
        scenes = json.loads(plan_path.read_text()).get("scenes") or []
        if scenes:
            planned = max(float(s.get("end_seconds") or 0.0) for s in scenes)

    problems, facts = check_narration_relay(
        cuts, measured, planned, args.fps, args.tolerance)

    print(f"  cuts                 {facts.get('cuts')}")
    print(f"  cuts end at          {facts.get('cut_seconds')}s")
    print(f"  measured narration   {facts.get('measured_narration_seconds')}s")
    if "planned_seconds" in facts:
        print(f"  planned (scene plan) {facts['planned_seconds']}s "
              f"({facts['planned_vs_measured_seconds']:+}s vs measured)")
    print(f"  drift                {facts.get('drift_seconds')}s "
          f"(tolerance {facts.get('tolerance_seconds')}s)")
    for problem in problems:
        print(f"  · {problem}")
    print(f"NARRATION RELAY: {'FAIL' if problems else 'PASS'}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
