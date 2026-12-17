#!/usr/bin/env python3
"""The compose stage's artifact, written from the film it delivered.

WHY THIS EXISTS
---------------
`compose` has had no agent since run #4. `scripts/await_render.py` waits for
the render and `run_weekly.sh` says so in as many words — "No `stage_done
compose` test: compose has no agent now, so nothing writes its checkpoint".
So nothing wrote `render_report.json` either, and on 2026-12-17, verifying
bakumatsu's publish, the count came out: SEVEN published films, not one
`checkpoint_compose.json` or `checkpoint_publish.json` between them.

That is not only untidy bookkeeping. `write_checkpoint.py` enforces stage
order, so a missing compose checkpoint makes the PUBLISH checkpoint
unreachable — bakumatsu's had to be written by hand, and only after this
artifact was built by hand first. And "an artifact exists but no completed
checkpoint" is also what a half-finished stage leaves, so the two states
were indistinguishable to everything that reads them.

WHAT IT MEASURES
----------------
Nothing is taken on trust and nothing is retyped. The dimensions, codecs,
duration and size come from `ffprobe` on the delivered file; the window and
the exit code from the render's own `render_status.json`; the gate verdicts
from the table the delivery step printed into `reports/film_delivery_*.md`,
parsed row by row. A film whose gate report cannot be found is reported as
such rather than described as passing.

    .venv/bin/python scripts/write_render_report.py --project bakumatsu
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

#: Which renderer family this channel's films are built with. One value,
#: because there is one pipeline; it is in the artifact so a reader does not
#: have to know that.
RENDER_GRAMMAR = "documentary-montage"


def probe(film: Path) -> dict[str, Any]:
    """ffprobe, as JSON. Raises if the file cannot be read as a film."""
    done = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format",
         "-show_streams", str(film)], capture_output=True, text=True)
    if done.returncode != 0 or not done.stdout.strip():
        raise SystemExit(f"ffprobe could not read {film}: "
                         f"{done.stderr.strip()[:300]}")
    return json.loads(done.stdout)


def gate_rows(report: str) -> list[str]:
    """The delivery gate table, one line per row, as it was written.

    Parsed from the markdown rather than recomputed: this artifact is a
    record of what the gates said, and a second measurement here would be a
    second opinion nobody asked for.
    """
    rows = []
    for line in report.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == 3 and cells[2] in {"PASS", "FAIL"}:
            rows.append(f"{cells[0]}: {cells[2]} — {cells[1]}")
    return rows


def build(slug: str, film: Path, probed: dict[str, Any],
          status: dict[str, Any], report: str | None,
          mix: dict[str, Any] | None) -> dict[str, Any]:
    """Assemble the artifact. Pure: everything measured is an argument."""
    video = next(s for s in probed["streams"] if s["codec_type"] == "video")
    audio = next((s for s in probed["streams"]
                  if s["codec_type"] == "audio"), {})
    num, _, den = video.get("r_frame_rate", "0/1").partition("/")

    output: dict[str, Any] = {
        "path": str(film.relative_to(ROOT)) if film.is_relative_to(ROOT)
                else str(film),
        "format": "mp4",
        "codec": video.get("codec_name", "unknown"),
        "resolution": f"{video.get('width')}x{video.get('height')}",
        "fps": round(float(num) / float(den or 1), 3) if float(den or 0) else 0,
        "duration_seconds": float(probed["format"]["duration"]),
        "file_size_bytes": int(probed["format"]["size"]),
        "platform_target": "youtube",
    }
    if audio.get("codec_name"):
        output["audio_codec"] = audio["codec_name"]

    notes: list[str] = []
    rows = gate_rows(report or "")
    if rows:
        notes.append(f"delivery gates: {sum(1 for r in rows if ': PASS' in r)}"
                     f" of {len(rows)} PASS")
        notes += rows
    else:
        # NOT silence. A film with no gate report is a film nobody checked,
        # and that has to read differently from a film that passed.
        notes.append("NO DELIVERY GATE REPORT FOUND — this artifact says "
                     "nothing about whether the gates ran")
    if video.get("nb_frames"):
        notes.append(f"{video['nb_frames']} frames in the delivered file")
    if mix:
        notes.append(f"mix: {len(mix.get('spans') or [])} bed spans, "
                     f"under-speech {mix.get('under_speech_lufs')} LUFS")

    started = finished = None
    for key, raw in (("started", status.get("started")),
                     ("finished", status.get("finished"))):
        if raw:
            try:
                parsed = datetime.strptime(str(raw), "%Y%m%dT%H%M%S")
            except ValueError:
                continue
            if key == "started":
                started = parsed
            else:
                finished = parsed

    verdict = re.search(r"^FILM DELIVERY: (\w+)", report or "", re.M)
    out: dict[str, Any] = {
        "version": "1.0",
        "outputs": [output],
        "render_grammar": RENDER_GRAMMAR,
        "verification_notes": notes,
        "decision_log_ref": f"projects/{slug}/decision_log.json",
        "metadata": {
            "note": ("Written by scripts/write_render_report.py from the "
                     "delivered file, the render's own status record and the "
                     "delivery gate report. The compose stage has no agent; "
                     "this is its hand-off, and without it the publish "
                     "stage's checkpoint cannot be written at all — "
                     "write_checkpoint.py enforces stage order."),
            "render_log": status.get("attempt_log"),
            "render_exit_code": status.get("exit_code"),
            "render_outcome": status.get("outcome"),
            "delivery_verdict": verdict.group(1) if verdict else None,
        },
    }
    if started and finished:
        out["render_time_seconds"] = (finished - started).total_seconds()
        out["metadata"]["render_window_local"] = (
            f"{started.isoformat()} to {finished.isoformat()}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--film", default=None,
                    help="default: projects/<project>/renders/final.mp4")
    ap.add_argument("--out", default=None,
                    help="default: projects/<project>/artifacts/"
                         "render_report.json")
    args = ap.parse_args(argv)

    project = ROOT / "projects" / args.project
    film = Path(args.film) if args.film else project / "renders" / "final.mp4"
    if not film.exists():
        print(f"no film at {film} — the compose stage has delivered nothing, "
              f"so there is no report to write.")
        return 1

    status_path = project / "render_status.json"
    status = json.loads(status_path.read_text()) if status_path.exists() else {}

    report = None
    for candidate in (ROOT / "reports" / f"film_delivery_final.md",
                      ROOT / "reports" / f"film_delivery_{args.project}.md"):
        if candidate.exists():
            text = candidate.read_text()
            # The report is per-run and overwritten; only trust one that
            # names THIS film.
            if args.project in text.splitlines()[0]:
                report = text
                break

    mix_path = project / "renders" / "mix_report.json"
    mix = json.loads(mix_path.read_text()) if mix_path.exists() else None

    out = build(args.project, film, probe(film), status, report, mix)

    from schemas.artifacts import validate_artifact
    try:
        validate_artifact("render_report", out)
    except Exception as error:                              # noqa: BLE001
        print(f"REFUSED: the report does not validate ({error}). Nothing "
              f"written — a checkpoint written on an artifact the next "
              f"reader cannot parse is worse than none.", file=sys.stderr)
        return 2

    dest = Path(args.out) if args.out \
        else project / "artifacts" / "render_report.json"
    dest.write_text(json.dumps(out, indent=1) + "\n")
    print(f"render_report: {dest.relative_to(ROOT)} "
          f"({out['outputs'][0]['duration_seconds']}s, "
          f"{out['outputs'][0]['resolution']}, "
          f"{len(out['verification_notes'])} notes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
