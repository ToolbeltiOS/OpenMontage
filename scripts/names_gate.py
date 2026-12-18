#!/usr/bin/env python3
"""One audio file of every unruled name, one verdict per name. Never blocks.

WHY A GATE AND NOT A STOP
-------------------------
The lexicon step says each proper noun to the real voice and listens to the
readback. Most names come back right and are left alone. Some come back
plainly wrong and have a pronunciation guide to respell them from. What is
left is the residue this gate is for:

    UNRESOLVED   misheard, and no candidate from the guide read back clean
    UNCERTAIN    one vowel away from the name, which is the one short-name
                 case nothing structural can decide — Fellowes heard as
                 "Fellows" is right and Kido heard as "Kaido" is wrong

Both are questions about a SOUND, and the only instrument that answers a
question about a sound is an ear. On 2026-12-16 the owner ruled on eleven
bakumatsu names this way by hand, listening to each candidate, and recorded
the verdicts as "phonetic judgement, not ear" because there was no way to
hear them. This is that, as a step.

ONE FILE, NOT ONE PER NAME. Eleven names times three readings is 33 Telegram
posts, which is not a thing anybody listens to. It is one audio file: every
reading in order, 0.7 seconds apart, with a timestamp table in the caption
so a reply can name a reading rather than a position.

    0:00  Khazneh    raw
    0:03  Khazneh    p1  kazneh
    0:06  Khazneh    p2  kahzneh
    0:09  Hejaz      raw
    ...

REPLIES
-------
    Khazneh=p2 Hejaz=raw Parcak=p1

One name, one equals sign, one of `raw`, `p1`, `p2`. Order does not matter,
unknown names are reported back and ignored, and a name left out keeps the
fallback. Case is ignored on both sides.

WHAT IT DOES NOT DO: BLOCK.
---------------------------
Silence, or no reply by synthesis time, TAKES THE BEST CANDIDATE — the one
whose readback came closest to the name, or the raw spelling when no
candidate did better — and records that it was chosen by measurement rather
than heard. That is what every film before this gate existed shipped with, so
the gate can only improve on it, and a gate that could fail the run here
would turn "I was asleep" into "no film".

A reply is recorded as `verified: "by ear"`. A fallback is recorded as
`verified: "closest readback, nobody listened"`. The two are different claims
and the lexicon says which one each entry is.

    .venv/bin/python scripts/names_gate.py --project petra --hours 2
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))

import narration_lexicon as NL                                  # noqa: E402
from lib import telegram                                        # noqa: E402

VOICE = "bm_george"
#: The rate the film is narrated at. A name heard at another speed is a name
#: heard on different audio — see scripts/build_narration_lexicon.py.
PROBE_SPEED = 0.89
HF_PYTHON = str(ROOT / ".venv" / "bin" / "python")

#: Between readings. Long enough to tell two apart, short enough that eleven
#: names fit in a file somebody will actually play to the end.
GAP_SECONDS = 0.7

#: Telegram's caption limit is 1024. A table longer than this goes in a
#: follow-up message rather than being silently cut in half.
CAPTION = 950

#: What a reply may say, per name.
VARIANTS = ("raw", "p1", "p2")

REPLY = re.compile(r"([A-Za-zÀ-ɏ'’-]{2,})\s*=\s*(raw|p1|p2)",
                   re.IGNORECASE)


def unruled(lexicon: dict, include_uncertain: bool = True
            ) -> list[dict[str, Any]]:
    """Every name the lexicon could not settle, in script order.

    UNCERTAIN IS INCLUDED BY DEFAULT, and that is the whole point of the
    short-name classifier change of 2026-12-17: a lone vowel shift became
    UNCERTAIN rather than clean precisely because this gate exists to ask
    about it. A gate that ignored them would make that change an inert guard,
    which this project has shipped three of.
    """
    rows = []
    for row in lexicon.get("unresolved") or []:
        rows.append({**row, "came_from": "unresolved"})
    if include_uncertain:
        for row in lexicon.get("uncertain") or []:
            rows.append({**row, "came_from": "uncertain"})
    return rows


def readings(row: dict[str, Any]) -> list[dict[str, Any]]:
    """The raw spelling and each candidate, labelled raw / p1 / p2.

    `tried` is what `narration_lexicon.build` recorded: each candidate it
    said, what came back, and how that classified. An UNCERTAIN row has no
    candidates at all — nothing was misheard enough to try one — so it offers
    the raw spelling alone, which is still a question worth asking because
    the answer may be "that is wrong, use a guide".
    """
    word = row.get("word") or row.get("name") or ""
    out = [{"variant": "raw", "say": word, "heard": row.get("heard", ""),
            "ratio": round(NL.distance_ratio(word, row.get("heard", "")), 3)
            if row.get("heard") else None}]
    for n, attempt in enumerate((row.get("tried") or [])[:2], 1):
        said = attempt.get("say", "")
        heard = attempt.get("heard", "")
        out.append({"variant": f"p{n}", "say": said, "heard": heard,
                    "ratio": round(NL.distance_ratio(word, heard), 3)
                    if heard else None})
    return out


def best_candidate(row: dict[str, Any]) -> dict[str, Any]:
    """What is used when nobody answers: the closest readback.

    Ties go to the EARLIER reading, which puts `raw` first — the spelling
    that every film before the lexicon existed shipped with. A tie is not a
    reason to start respelling.
    """
    scored = [r for r in readings(row) if r["ratio"] is not None]
    if not scored:
        return readings(row)[0]
    return min(scored, key=lambda r: r["ratio"])


def carrier_lines(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every reading to render, flattened, with its name and variant."""
    lines = []
    for row in rows:
        word = row.get("word") or row.get("name") or ""
        for reading in readings(row):
            lines.append({"word": word, **reading,
                          "text": NL.CARRIER.format(reading["say"])})
    return lines


def timestamp_table(lines: list[dict[str, Any]],
                    durations: list[float]) -> str:
    """Where each reading starts, as mm:ss, in the order they play."""
    at, rows = 0.0, []
    for line, length in zip(lines, durations):
        rows.append(f"{int(at) // 60}:{int(at) % 60:02d}  "
                    f"{line['word']}  {line['variant']}"
                    + (f"  {line['say']}" if line["variant"] != "raw" else ""))
        at += length + GAP_SECONDS
    return "\n".join(rows)


def parse(text: str, names: Iterable[str]) -> tuple[dict[str, str],
                                                    list[str]]:
    """(name -> variant, names in the reply this film does not have).

    A NAME THIS FILM DOES NOT HAVE IS REPORTED, NOT IGNORED. A typo in a
    reply is the difference between a ruling and no ruling, and a gate that
    swallows it leaves somebody believing they answered.
    """
    known = {n.lower(): n for n in names}
    picked, unknown = {}, []
    for raw_name, variant in REPLY.findall(text or ""):
        proper = known.get(raw_name.lower())
        if proper is None:
            unknown.append(raw_name)
            continue
        picked[proper] = variant.lower()
    return picked, unknown


def render(lines: list[dict[str, Any]], work: Path) -> list[float]:
    """Say each reading once, into work/, and return the durations."""
    import os

    env = dict(os.environ, HYPERFRAMES_PYTHON=HF_PYTHON)
    durations = []
    for n, line in enumerate(lines):
        dest = work / f"say_{n:03d}.wav"
        if not dest.exists():
            proc = subprocess.run(
                ["npx", "hyperframes", "tts", line["text"], "--voice", VOICE,
                 "--speed", f"{PROBE_SPEED:.3f}", "--output", str(dest),
                 "--json"], cwd=ROOT, env=env, capture_output=True, text=True)
            if not dest.exists():
                raise SystemExit(f"tts failed for {line['text']!r}: "
                                 f"{proc.stdout[-200:]} {proc.stderr[-200:]}")
        durations.append(probe_duration(dest))
    return durations


def probe_duration(path: Path) -> float:
    got = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True)
    try:
        return float(got.stdout.strip())
    except ValueError:
        return 0.0


def stitch(count: int, work: Path, dest: Path) -> Path:
    """One file, every reading in order, GAP_SECONDS apart."""
    listing = work / "concat.txt"
    silence = work / "gap.wav"
    if not silence.exists():
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
             f"anullsrc=r=24000:cl=mono", "-t", f"{GAP_SECONDS}",
             str(silence)], check=True, capture_output=True)
    parts = []
    for n in range(count):
        parts.append(f"file '{work / f'say_{n:03d}.wav'}'")
        if n != count - 1:
            parts.append(f"file '{silence}'")
    listing.write_text("\n".join(parts) + "\n")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0",
         "-i", str(listing), "-ar", "24000", "-ac", "1", str(dest)],
        check=True, capture_output=True)
    return dest


def apply_rulings(lexicon: dict, rows: list[dict[str, Any]],
                  picked: dict[str, str]) -> list[dict[str, Any]]:
    """Turn the verdicts into lexicon entries. Returns what it decided.

    A REPLY AND A FALLBACK ARE DIFFERENT CLAIMS and the entry says which:
    `by ear` for a reply, `closest readback, nobody listened` for a
    fallback. Nothing downstream may read them as the same thing.
    """
    decided = []
    by_word = {}
    for row in rows:
        word = row.get("word") or row.get("name") or ""
        by_word[word] = row
    for word, row in by_word.items():
        chosen_variant = picked.get(word)
        if chosen_variant:
            match = [r for r in readings(row)
                     if r["variant"] == chosen_variant]
            if not match:
                decided.append({"word": word, "skipped": True,
                                "why": f"{chosen_variant} does not exist for "
                                       f"this name"})
                continue
            reading, verified = match[0], "by ear"
        else:
            reading = best_candidate(row)
            verified = "closest readback, nobody listened"
        decided.append({"word": word, "variant": reading["variant"],
                        "say": reading["say"], "verified": verified,
                        "heard": reading.get("heard"),
                        "came_from": row.get("came_from")})
        if reading["variant"] == "raw":
            # NOTHING IS WRITTEN FOR A RAW VERDICT. The raw spelling is what
            # the synthesiser does with no entry at all, and an entry that
            # respells a word to itself is refused by NL.validate().
            continue
        lexicon.setdefault("entries", []).append({
            "word": word, "say": reading["say"], "respelled": True,
            "misheard_as": row.get("heard", ""),
            "why": (f"chosen at the names gate ({reading['variant']}); the "
                    f"readback was {reading.get('heard', '')!r}"),
            "verified": verified,
        })
    return decided


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--hours", type=float, default=2.0)
    ap.add_argument("--no-uncertain", action="store_true")
    ap.add_argument("--dry-run", action="store_true",
                    help="build the audio and the table, send nothing")
    args = ap.parse_args(argv)

    project = ROOT / "projects" / args.project
    path = project / "artifacts" / "lexicon.json"
    if not path.exists():
        print(f"no lexicon at {path} — nothing to ask about")
        return 0
    lexicon = json.loads(path.read_text())
    rows = unruled(lexicon, include_uncertain=not args.no_uncertain)
    if not rows:
        print("every name in this film was settled by the probe — "
              "nothing to approve")
        return 0

    names = [r.get("word") or r.get("name") or "" for r in rows]
    lines = carrier_lines(rows)
    print(f"{len(rows)} name(s), {len(lines)} reading(s): "
          + ", ".join(names))

    work = project / "work" / "names_gate"
    work.mkdir(parents=True, exist_ok=True)
    durations = render(lines, work)
    audio = stitch(len(lines), work, work / "names.wav")
    table = timestamp_table(lines, durations)
    print(table)

    caption = (f"<b>names nobody has ruled on — {args.project}</b>\n"
               f"{len(rows)} name(s), raw then p1 then p2, "
               f"{GAP_SECONDS}s apart.\n\n"
               f"Reply like: <code>"
               + " ".join(f"{n}=p2" for n in names[:2]) + "</code>\n"
               f"Anything you leave out takes the closest readback and is "
               f"recorded as such. This never blocks the film.\n\n"
               f"<pre>{table[:CAPTION]}</pre>")

    record = {"project": args.project, "names": names,
              "readings": lines, "table": table,
              "audio": str(audio), "gap_seconds": GAP_SECONDS,
              "hours": args.hours}

    if args.dry_run:
        print("dry run: nothing sent")
        (project / "artifacts" / "names_gate.json").write_text(
            json.dumps({**record, "dry_run": True}, indent=1) + "\n")
        return 0

    offset = telegram.drain()
    sent = telegram.send_audio(audio, caption)
    if sent is None:
        # THE AUDIO DID NOT GO. Asking about a sound nobody can hear is
        # worse than not asking: it records an approval nobody could give.
        # So it falls back without asking, loudly, and says so.
        print("the audio did not send — every name takes its closest "
              "readback, unheard")
        decided = apply_rulings(lexicon, rows, {})
    else:
        reply = telegram.await_reply(offset, args.hours)
        text = (reply or {}).get("text", "") if reply else ""
        picked, unknown = parse(text, names)
        if unknown:
            print(f"   not names in this film, ignored: {', '.join(unknown)}")
            telegram.send(
                "<b>names gate</b>\nThese are not names in this film and "
                "were ignored: <code>" + ", ".join(unknown) + "</code>",
                quiet=True)
        if not picked:
            print(f"no verdicts in {text[:80]!r} — every name takes its "
                  f"closest readback")
        decided = apply_rulings(lexicon, rows, picked)
        record["reply"] = text
        record["unknown_in_reply"] = unknown

    for row in decided:
        print(f"   {row['word']:<14} {row.get('variant', '-'):<4} "
              f"{row.get('say', ''):<14} {row.get('verified', row.get('why'))}")

    record["decided"] = decided
    lexicon.setdefault("names_gate", []).append(
        {"decided": decided, "hours": args.hours})
    problems = NL.validate(lexicon)
    if problems:
        # A GATE MUST NOT WRITE AN INVALID LEXICON. Report and keep the file
        # as it was; the raw spellings are a working film.
        for problem in problems:
            print(f"REFUSING to write: {problem}", file=sys.stderr)
        return 0
    path.write_text(json.dumps(lexicon, indent=1) + "\n")
    (project / "artifacts" / "names_gate.json").write_text(
        json.dumps(record, indent=1) + "\n")
    print(f"-> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
