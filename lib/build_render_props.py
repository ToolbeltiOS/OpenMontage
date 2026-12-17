#!/usr/bin/env python3
"""Turn edit_decisions into the props Remotion actually renders.

Three things the edit artifact does not carry in renderable form:

1. **Cut timing.** `in_seconds`/`out_seconds` in edit_decisions are per-cut
   DURATIONS — every cut starts at 0 and they sum to the measured narration
   length. The Explainer composition sequences on absolute timeline positions
   (`from = in_seconds * fps`), so rendering the artifact as-written stacks all
   183 cuts on frame 0 and produces an eight-second film. They are laid
   back-to-back here, durations preserved.

2. **Audio.** The edit names six narration files and five music beds with a
   ducking target. Remotion is given one finished mix.

3. **Captions.** Six per-section word-level transcripts, each timed from zero,
   are merged into one track with each section's offset applied.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))

from repo_paths import resolve as resolve_repo_path  # noqa: E402

#: Run #1's slug, kept as the default so every existing caller keeps building
#: the film it always built. A second film passes --project.
DEFAULT_PROJECT = "they-said-it-couldnt-be-built"
PROJECT = DEFAULT_PROJECT
PROJ = os.path.join(ROOT, "projects", PROJECT)
ART = os.path.join(PROJ, "artifacts")
AUD = os.path.join(PROJ, "assets", "audio")
CAP = os.path.join(PROJ, "assets", "captions")
OUT = os.path.join(PROJ, "renders")

SECTIONS = ["cold_open", "act1", "act2", "act3", "act4", "outro"]


def set_sections(script: dict) -> None:
    """The timeline's sections, in the script's own order.

    SECTIONS was the six sections run #1 had. This film has a seventh — a
    title sequence, six to eight seconds of picture with no narration under
    it — and a section missing from this list is a section the audio timeline
    does not reserve time for, which puts the sound ahead of the picture from
    the next act to the end of the film. Only sections with audio on disk are
    kept: a silent section's wav IS its silence, written by the narration
    stage, and one that was never written is left out here and reported by the
    missing-file check rather than silently shortening the film.
    """
    global SECTIONS
    ordered = [s["id"] for s in script["sections"]]
    SECTIONS = [s for s in ordered if os.path.exists(os.path.join(AUD, s + ".wav"))]
    dropped = [s for s in ordered if s not in SECTIONS]
    if dropped:
        print(f"sections with no audio on disk, left out of the timeline: "
              f"{', '.join(dropped)}", file=sys.stderr)


def set_project(slug: str) -> None:
    """Point the props builder at a project workspace."""
    global PROJECT, PROJ, ART, AUD, CAP, OUT
    PROJECT = slug
    PROJ = os.path.join(ROOT, "projects", slug)
    ART = os.path.join(PROJ, "artifacts")
    AUD = os.path.join(PROJ, "assets", "audio")
    CAP = os.path.join(PROJ, "assets", "captions")
    OUT = os.path.join(PROJ, "renders")


def slot_id(cut: dict) -> str | None:
    # `title_sequence_s\d+` is here because a film with a title sequence has a
    # section that is not an act and not the cold open, and a slot id this
    # function cannot read sorts to 1e9 — which would have put the title card
    # at the END of the film, after the outro.
    m = re.search(r"(cold_open_s\d+|title_sequence_s\d+|act\d_s\d+|outro_s\d+)",
                  cut.get("reason", ""))
    return m.group(1) if m else None


PROXY_MAX = 2560  # long edge; leaves headroom for the 1.0 -> 1.08 parallax push
FPS = 30          # the composition's rate; a lead is counted in frames


def _record_derivation(original: str, derived: str, how: str) -> None:
    """Write down that a proxy was made, and whose rights it carries.

    Called from all four proxy paths below and defined nowhere, so every one
    of them raised NameError the first time it actually had a file to
    downscale. A proxy inherits its original's licence and attribution, and
    lib/derivation.py is the ledger that says so — the point of recording it
    at the step that makes the file is that the record cannot drift from what
    happened. A failure to write the ledger must not stop a render, so it is
    reported and swallowed.
    """
    try:
        from .derivation import record
    except ImportError:
        from derivation import record
    try:
        record(original, derived, PROJ, how)
    except Exception as exc:                      # noqa: BLE001 - see docstring
        print(f"derivation ledger: {type(exc).__name__}: {exc}", file=sys.stderr)


def proxy_image(path: str) -> str:
    """Downscale an oversized still once, and render against the copy.

    Several of the sourced stills are 7712x4352 — 33 megapixels. Chrome decodes
    the full image on every frame it appears in, which dominated the render:
    measured 1.0fps with the originals against 3.8fps without them, and single
    frames exceeding the 180-second per-frame timeout. Nothing is lost; the
    canvas is 1920x1080 and the largest push is 1.08.
    """
    if not os.path.isfile(path) or os.path.splitext(path)[1].lower() not in (".jpg", ".jpeg", ".png"):
        return path
    out_dir = os.path.join(OUT, "proxies")
    os.makedirs(out_dir, exist_ok=True)
    dest = os.path.join(out_dir, os.path.basename(path))
    if os.path.exists(dest) and os.path.getmtime(dest) >= os.path.getmtime(path):
        _record_derivation(path, dest,
                           f"downscaled to {PROXY_MAX}px for the render")
        return dest
    probe = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "csv=p=0", path,
    ], text=True).strip().split(",")
    w, h = int(probe[0]), int(probe[1])
    if max(w, h) <= PROXY_MAX:
        return path
    scale = f"scale={PROXY_MAX}:-2" if w >= h else f"scale=-2:{PROXY_MAX}"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-vf", scale,
                    "-q:v", "2", dest], check=True)
    _record_derivation(path, dest, f"downscaled to {PROXY_MAX}px for the render")
    return dest


VIDEO_EXT = (".mp4", ".mov", ".webm", ".mkv", ".ogv", ".avi", ".m4v")


def proxy_video(path: str) -> str:
    """Transcode oversized footage to a 1080p h264 proxy.

    Remotion extracts frames from source video on every frame it renders. Act 1
    alone carries 652 MB of footage including a 162 MB 4K webm, and with
    several workers extracting at once the machine saturates — a neighbouring
    frame of a pure-SVG schematic, with no media in it at all, exceeded the
    300-second per-frame timeout waiting its turn.
    """
    if not os.path.isfile(path) or os.path.splitext(path)[1].lower() not in VIDEO_EXT:
        return path
    out_dir = os.path.join(OUT, "proxies")
    os.makedirs(out_dir, exist_ok=True)
    dest = os.path.join(out_dir, os.path.splitext(os.path.basename(path))[0] + "_1080.mp4")
    if os.path.exists(dest) and os.path.getmtime(dest) >= os.path.getmtime(path):
        # a cache hit still records: the ledger is about the ASSET, not about
        # whether this run happened to do the work
        _record_derivation(path, dest, "transcoded to a 1080p h264 proxy")
        return dest
    try:
        w, h = subprocess.check_output([
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height", "-of", "csv=p=0", path,
        ], text=True).strip().split(",")[:2]
        w, h = int(w), int(h)
    except Exception:
        return path
    size_mb = os.path.getsize(path) / 1e6
    if max(w, h) <= 1920 and size_mb <= 40 and path.lower().endswith(".mp4"):
        return path
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-i", path,
        "-vf", "scale='min(1920,iw)':-2:flags=bicubic",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        # Half-second GOP. Remotion seeks the source once per rendered frame,
        # and with a default ~10s keyframe interval each seek decodes up to 240
        # frames; under contention that stalled the frame server for the full
        # 600s per-frame timeout. Keyframes are cheap here and seeking is not.
        "-g", "12", "-keyint_min", "12", "-sc_threshold", "0",
        "-pix_fmt", "yuv420p", "-an", dest,
    ], check=True)
    _record_derivation(path, dest, "transcoded to a 1080p h264 proxy")
    return dest


def dur(path: str) -> float:
    return float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]
    ).strip())


def music_spans(music_dir: str, ed: dict, offsets: list[float],
                total: float) -> tuple[list[dict], float]:
    """Act-aligned bed spans, read from the EDL.

    edit_decisions["music"] is the source of truth: the beds, the acts each
    covers and the levels all come from there, and renders/mix_report.json is
    the measured result of this block rather than a second opinion. A hardcoded
    bed list here is what let a re-render reinstate music that had already been
    rejected, so there is no longer one.
    """
    music = ed.get("music") or {}
    beds = music.get("beds") or []
    if not beds:
        raise SystemExit(
            "edit_decisions['music']['beds'] is empty: no bed has been chosen. "
            "Choose by ear and write the selection into the EDL; the mixer "
            "will not pick one for you.")

    banned = {r["track"] for r in music.get("rejected", [])}
    idx = {s: i for i, s in enumerate(SECTIONS)}
    spans, missing = [], []
    for bed in beds:
        track = bed["track"]
        if track in banned:
            raise SystemExit(f"bed {track!r} is on the rejected list in the EDL")
        path = resolve_repo_path(bed.get("path") or
                                 os.path.join(music_dir, track))
        if not os.path.exists(path):
            missing.append(track)
            continue
        acts = bed["acts"]
        after = idx[acts[-1]] + 1
        spans.append({"name": bed.get("name") or acts[0], "acts": acts, "track": path,
                      "start": round(offsets[idx[acts[0]]], 2),
                      "end": round(offsets[after] if after < len(offsets) else total, 2)})
    if missing:
        raise SystemExit("music beds named in the EDL were not found: " + ", ".join(missing))
    # The EDL's own level if it states one — run #1's record says -36 and is
    # published — and otherwise the playbook's, which since 2026-10-25 is -33.
    # It was -30 from 2026-10-21, decided by ear on one act-2 demo; -33 was
    # decided by ear on the whole film, which is the better test. The fallback
    # used to be -36 written here, which meant a film that stated nothing
    # silently inherited run #1's level from a constant in a function.
    from mix_audio import playbook_under_speech_lufs

    levels = music.get("levels") or {}
    under = float(levels["under_speech_lufs"]) if "under_speech_lufs" in levels \
        else playbook_under_speech_lufs()
    return spans, under



def mix_inputs_hash(ed: dict) -> str:
    """What the mix is a function of: the music block and the narration.

    Hashing the whole EDL would churn on a changed caption. Hashing only the
    music block would miss re-synthesised narration, which is the other half
    of the mix. Both, so the recorded hash answers exactly one question —
    would building the mix again produce the same mix?
    """
    import hashlib

    h = hashlib.sha256()
    h.update(json.dumps(ed.get("music") or {}, sort_keys=True).encode())
    for name in SECTIONS:
        path = os.path.join(AUD, name + ".wav")
        try:
            st = os.stat(path)
            h.update(f"{name}:{st.st_size}:{int(st.st_mtime)}".encode())
        except OSError:
            h.update(f"{name}:missing".encode())

    # THE RECONCILED RISES ARE AN INPUT TOO.
    #
    # `lib/mix_audio.py` reads `music_rise_allowed` out of render_props.json
    # and lifts the bed at those cuts, so two mixes with the same music block
    # and the same narration are still different mixes if the rise set moved.
    # Leaving them out of the hash would let `--reuse-audio` hand back a mix
    # built for a rise set that no longer exists — the same class of defect as
    # the stale bed this stamp was added to stop.
    #
    # It also means the hash is only stable after the reconcile has run once
    # against the bed it is reconciling to, which is why an audio change takes
    # two passes and the second one converges.
    props = os.path.join(ART, "render_props.json")
    rises = []
    if os.path.exists(props):
        with open(props, encoding="utf-8") as fh:
            rises = sorted(round(float(c.get("in_seconds", 0.0)), 3)
                           for c in json.load(fh).get("cuts", [])
                           if c.get("music_rise_allowed"))
    h.update(json.dumps(rises).encode())
    return h.hexdigest()[:16]


def build_audio(music_dir: str, ed: dict, reuse: bool = False) -> tuple[str, list[float]]:
    """Narration concat + crossfaded music bed, ducked, then loudness-normalised."""
    os.makedirs(OUT, exist_ok=True)
    final_path = os.path.join(OUT, "mix_final.wav")
    stamp_path = os.path.join(OUT, ".mix_inputs")
    want = mix_inputs_hash(ed)

    # REUSE ONLY WHAT THIS EDL WOULD BUILD.
    #
    # `reuse` used to mean "mix_final.wav exists", which let an intermediate
    # and the mix it feeds drift apart. Found on easter-island: `bed_eq.wav`
    # is deterministic — two rebuilds give one md5 — but the bed on disk was
    # not the bed the EDL reproduces, and `lib/music_arousal.py` reads
    # bed_eq.wav. So the music gate was grading a bed that was not in the
    # film: 8 supported rises against the stale one, 6 and a different set
    # against the real one.
    #
    # A reused mix now has to be a mix THIS edit would have produced, and the
    # hash beside it is what says so.
    if reuse and os.path.exists(final_path):
        have = ""
        if os.path.exists(stamp_path):
            with open(stamp_path, encoding="utf-8") as fh:
                have = fh.read().strip()
        if have == want:
            offsets, t = [], 0.0
            for s in SECTIONS:
                offsets.append(t)
                t += dur(os.path.join(AUD, s + ".wav"))
            print(f"audio: reusing existing mix_final.wav (inputs {want})")
            return final_path, offsets
        print(f"audio: NOT reusing — the mix on disk was built from "
              f"{have or 'inputs that were never recorded'}, this edit is "
              f"{want}. Rebuilding, because a bed that does not match its "
              f"EDL is a bed the music gate would grade instead of the one "
              f"in the film.")
    narration = os.path.join(OUT, "narration.wav")
    offsets, t = [], 0.0
    for s in SECTIONS:
        offsets.append(t)
        t += dur(os.path.join(AUD, s + ".wav"))
    total = t

    concat_list = os.path.join(OUT, "narration_concat.txt")
    with open(concat_list, "w", encoding="utf-8") as fh:
        for s in SECTIONS:
            fh.write(f"file '{os.path.join(AUD, s + '.wav')}'\n")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0",
                    "-i", concat_list, "-c", "copy", narration], check=True)

    # MUSIC IS NOT MIXED HERE.
    #
    # This function used to build its own bed and duck it with
    # sidechaincompress. That mix was rejected -- too loud and the wrong
    # character -- and replaced by lib/mix_audio.py: sparse ambient pads, at
    # most three beds assigned by act, crossfaded on the act boundaries under
    # the fade to black, and ducked by an explicit gain envelope rather than a
    # compressor, with the bed at -36 LUFS under speech.
    #
    # That replacement was applied by re-muxing onto a finished render, so it
    # never reached this function. The next full re-render rebuilt the rejected
    # mix and put it back into the film -- a bed at -11.2 LUFS against an
    # approved -36 -- and every loudness check still passed, because the FILM
    # was still -14 LUFS integrated and -1.4 dBTP. Only the music was wrong,
    # and nothing measured the music on its own.
    #
    # The approved mixer is now the only path to a mix.
    spans, under_speech = music_spans(music_dir, ed, offsets, total)
    subprocess.run([sys.executable, os.path.join(ROOT, "lib", "mix_audio.py"),
                    "--project", PROJECT,
                    json.dumps(spans), final_path, str(under_speech)], check=True)
    # Written only after the mixer returns, so a crashed mix leaves no stamp
    # and the next run rebuilds rather than trusting a half-written file.
    with open(stamp_path, "w", encoding="utf-8") as fh:
        fh.write(want + "\n")
    return final_path, offsets


def _norm(w: str) -> str:
    return w.lower().strip(".,;:!?\u201c\u201d'\"")


def build_captions(offsets: list[float], script: dict) -> tuple[list[dict], int]:
    """Script words, transcript timing.

    The transcripts come from forced alignment of the synthesised audio, so
    they carry the recogniser's spelling rather than the script's: Tiryns
    arrives as "Turin", Pausanias as "Porsanias", moai as "mowie", Pumapunku
    as "Puma Punku", and every spelled-out number comes back as digits. 128 of
    2,909 words were wrong. Burned captions are the most-read text in the film,
    so the words come from the approved script and only the timing comes from
    the transcript.

    Alignment is a plain sequence diff. Where the two agree, the script's
    spelling is used with the transcript's times; where they do not, the script
    words are distributed evenly across the span the transcript gives them.
    """
    import difflib

    words: list[dict] = []
    corrected = 0
    by_id = {sec["id"]: sec for sec in script["sections"]}

    for section, off in zip(SECTIONS, offsets):
        path = os.path.join(CAP, section, "transcript.json")
        if not os.path.exists(path):
            continue
        tr = json.load(open(path, encoding="utf-8"))
        # The beat and air markers are NOT spoken, and are not in the
        # transcript either \u2014 scripts/align_narration.py drops any line
        # starting with "[" before it aligns. Reading them as script words
        # put 392 tokens like "beat", "exposition", "awe" and "air" into the
        # diff against a transcript that has none of them, so the words
        # around each marker were "re-timed" by spreading real words across a
        # span that belonged to nothing. The damage shows up in the caption
        # gate as a cue 0.01s long carrying 462 characters a second.
        spoken_text = "\n".join(
            line for line in by_id[section]["text"].splitlines()
            if not line.strip().startswith("[")
        )
        # Keep the punctuation: it is what the caption pages break on, and a
        # subtitle track with none reads as a transcript dump.
        script_words = re.findall(
            r"[\u201c\"(]?[A-Za-z0-9'\u2019-]+[.,;:!?\u2014\u201d\")]*", spoken_text
        )
        script_words = [w for w in script_words if any(c.isalnum() for c in w)]
        # The transcript's word key is "word" — that is what
        # scripts/align_narration.py writes and what every transcript on disk
        # carries, including run #1's. This line read "text" and so raised a
        # KeyError on the first real transcript it was given; "text" is kept
        # as a fallback in case an older file is ever handed to it.
        sm = difflib.SequenceMatcher(
            a=[_norm(w.get("word") or w.get("text", "")) for w in tr],
            b=[_norm(w) for w in script_words]
        )
        out: list[dict] = []
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                for k in range(i2 - i1):
                    out.append({"word": script_words[j1 + k],
                                "start": tr[i1 + k]["start"], "end": tr[i1 + k]["end"]})
                continue
            if j1 == j2:
                continue  # the recogniser heard a word the script does not have
            if i2 > i1:
                span_start, span_end = tr[i1]["start"], tr[i2 - 1]["end"]
            else:
                # pure insertion: borrow the gap around the insertion point
                span_start = tr[i1 - 1]["end"] if i1 > 0 else 0.0
                span_end = tr[i1]["start"] if i1 < len(tr) else span_start + 0.3
                if span_end <= span_start:
                    span_end = span_start + 0.25
            n = j2 - j1
            step = (span_end - span_start) / n
            for k in range(n):
                out.append({"word": script_words[j1 + k],
                            "start": span_start + k * step,
                            "end": span_start + (k + 1) * step})
            corrected += n

        for i, w in enumerate(out):
            words.append({
                "word": w["word"],
                "startMs": round((w["start"] + off) * 1000),
                "endMs": round((w["end"] + off) * 1000),
                # Sentence-final punctuation is a real break: the narration was
                # synthesised per sentence, so these are the natural pages.
                "pageBreakAfter": w["word"].endswith((".", "?", "!")) or i == len(out) - 1,
            })
    return words, corrected


def act_chrome(script: dict) -> dict[str, tuple[str, str]]:
    """The act number and title every cut carries as on-screen chrome.

    Run #1's titles are hand-trimmed versions of its script labels — "A
    verdict two thousand years old" against the script's "The verdict that is
    two thousand years old" — so they are kept verbatim for that film rather
    than regenerated slightly differently. Every other film derives them from
    its own script labels, which is where the act titles already live.
    """
    if PROJECT == DEFAULT_PROJECT:
        return {
            "cold_open": ("00", "Cold open"),
            "act1": ("01", "A verdict two thousand years old"),
            "act2": ("02", "The statues that walked"),
            "act3": ("03", "The hole in the granite"),
            "act4": ("04", "The cases nobody has closed"),
            "outro": ("05", "Outro"),
        }
    # The number comes from the label's own act number, not from the section's
    # position: a film with a title sequence has two sections before act 1, and
    # numbering by position would put "02" on act 1 and disagree with every
    # authored scene's props, which carry the act number the script gives.
    out: dict[str, tuple[str, str]] = {}
    highest = 0
    for section in script["sections"]:
        label = (section.get("label") or section["id"]).strip()
        m = re.match(r"^Act\s+(\d+)\s*[—–-]\s*(.*)$", label)
        if m:
            n = int(m.group(1))
            highest = max(highest, n)
            out[section["id"]] = (f"{n:02d}", m.group(2).strip())
        else:
            out[section["id"]] = ("00", label)
    # Everything after the last act counts on from it; everything before is 00.
    seen_act = False
    for section in script["sections"]:
        if re.match(r"^Act\s+\d+", (section.get("label") or "").strip()):
            seen_act = True
        elif seen_act:
            out[section["id"]] = (f"{highest + 1:02d}", out[section["id"]][1])
    return out


#: Where the composer defines what a callout can look like. One file, so
#: that "which styles exist" has one answer.
CALLOUT_COMPONENT = os.path.join(
    "remotion-composer", "src", "components", "CalloutBox.tsx")


def callout_types(root: str | None = None) -> set[str]:
    """The callout styles the composer actually has, read from its source.

    Parsed out of `TYPE_DEFAULTS`, which is the object the component indexes
    with the prop. A FAILURE TO PARSE RAISES: "I could not read the list"
    and "everything is valid" are opposite answers, and the second one is
    what let `note` reach a render.
    """
    path = os.path.join(root or ROOT, CALLOUT_COMPONENT)
    try:
        src = open(path, encoding="utf-8").read()
    except OSError as error:
        raise SystemExit(f"cannot read {CALLOUT_COMPONENT}: {error}")

    block = re.search(r"TYPE_DEFAULTS[^=]*=\s*\{(.*?)\n\};", src, re.S)
    if not block:
        raise SystemExit(
            f"TYPE_DEFAULTS not found in {CALLOUT_COMPONENT} — the callout "
            "gate cannot tell which styles exist, so it refuses rather than "
            "passing everything")
    found = set(re.findall(r"^\s*(\w+):\s*\{", block.group(1), re.M))
    if not found:
        raise SystemExit(
            f"TYPE_DEFAULTS in {CALLOUT_COMPONENT} parsed to nothing")
    return found


def check_callout_types(cuts: list[dict], overlays: list[dict],
                        root: str | None = None) -> set[str]:
    """Refuse a callout style the component cannot draw.

    Checked on the props as they are about to be written, which is the last
    point before a render reads them and the cheapest point at which the
    answer is still free.
    """
    valid = callout_types(root)
    bad = []
    for where, items in (("cut", cuts), ("overlay", overlays)):
        for item in items:
            style = item.get("callout_type")
            if style is None:                      # the component defaults
                continue
            if style not in valid:
                bad.append(f"{where} {item.get('id', '?')}: "
                           f"callout_type={style!r}")
    if bad:
        raise SystemExit(
            "callout styles the composer does not define:\n  - "
            + "\n  - ".join(bad)
            + f"\n{CALLOUT_COMPONENT} defines: "
            + ", ".join(sorted(valid))
            + "\nA render reading one of these dies on the frame the cut "
              "starts, not at its first frame: 2026-11-21 lost 4h26m to "
              "frame 16301 of 36705.")
    return valid


#: The composer's own scene schemas, and the node entry that runs them.
#: These are TypeScript because the schemas are: a Python restatement of
#: them would be a second source of truth, which is the bug this gate is
#: here to catch.
def credit_lines(art: str | None = None) -> dict[str, str]:
    """asset id -> the credit that asset requires, from its own record.

    THE CREDIT IS NEVER PROSE SOMEBODY TYPED. It is the artist and the
    licence the fetcher recorded with the picture, which is the same pair
    the credits page and the pinned comment are built from — so a line on
    screen cannot disagree with the attribution the film publishes.

    `scripts/build_listing.py` reads the same records for the page; this
    reads them for the frame.
    """
    art = art or ART
    out: dict[str, str] = {}
    sys.path.insert(0, os.path.join(ROOT, "lib"))
    from asset_bank import plain

    import glob
    for path in sorted(glob.glob(os.path.join(art, "asset_bank*.json"))):
        try:
            bank = json.load(open(path, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows = [a for subject in (bank.get("subjects") or {}).values()
                for a in (subject.get("assets") or [])]
        rows += list(bank.get("derived") or [])
        for row in rows:
            aid = row.get("asset_id")
            if not aid or aid in out:
                continue
            artist = plain(row.get("artist") or "").splitlines()
            artist = artist[0].strip() if artist else ""
            licence = (row.get("licence") or "").strip()
            line = " · ".join(x for x in (artist, licence) if x)
            if line:
                out[aid] = line
    return out


def asset_id_of(cut: dict) -> str | None:
    """The bank id of the picture this cut carries, if it carries one."""
    if cut.get("asset_id"):
        return str(cut["asset_id"])
    for key in ("backgroundImage", "image", "source"):
        value = cut.get(key)
        if not isinstance(value, str) or "/" not in value:
            continue
        stem = os.path.splitext(os.path.basename(value))[0]
        return re.sub(r"_\d{3,4}$", "", stem)
    return None


def set_source_lines(cuts: list[dict], art: str | None = None) -> int:
    """Give every cut that carries an asset the credit that asset requires.

    Film #5 shipped with `sourceLine` on NONE of its 158 cuts. The credit
    line is the one piece of attribution that travels with the picture
    instead of living on a page nobody opens, and it was absent because
    nothing put it there.

    A cut that already carries one keeps it: a document card's citation is
    not an asset credit and is authored, and the assets stage sets one for
    some sourced stills.
    """
    credits = credit_lines(art)
    given = 0
    for cut in cuts:
        if cut.get("sourceLine"):
            continue
        aid = asset_id_of(cut)
        line = credits.get(aid) if aid else None
        if line:
            cut["sourceLine"] = line
            given += 1
    return given


SCENE_SCHEMAS = os.path.join(
    "remotion-composer", "src", "schemas", "docComponents.ts")
SCENE_VALIDATOR = os.path.join(
    "remotion-composer", "src", "schemas", "validate_cut_props_cli.ts")
ESBUILD = os.path.join("remotion-composer", "node_modules", ".bin", "esbuild")


def _refuse(why: str) -> "NoReturn":
    raise SystemExit(
        f"the scene-props gate could not run: {why}\n"
        "It refuses rather than passing: 'I could not check' and "
        "'everything is fine' are opposite answers, and treating them as "
        "the same is what let `note` and `distance_callout: true` reach a "
        "render.")


def scene_prop_report(props: dict, root: str | None = None) -> dict:
    """Run the composer's zod schemas over the props. Returns the report.

    Raises if the CHECK breaks — a broken check is not a clean bill.
    """
    root = root or ROOT
    esbuild = os.path.join(root, ESBUILD)
    entry = os.path.join(root, SCENE_VALIDATOR)
    if not os.path.exists(entry):
        _refuse(f"{SCENE_VALIDATOR} is missing")
    if not os.path.exists(esbuild):
        _refuse(f"{ESBUILD} is missing — run npm ci in remotion-composer")
    if shutil.which("node") is None:
        _refuse("node is not on PATH")

    work = tempfile.mkdtemp(prefix="scene-props-")
    try:
        bundle = os.path.join(work, "validate.cjs")
        built = subprocess.run(
            [esbuild, entry, "--bundle", "--platform=node", "--format=cjs",
             f"--outfile={bundle}", "--log-level=error"],
            capture_output=True, text=True)
        if built.returncode != 0:
            _refuse(f"esbuild failed on {SCENE_VALIDATOR}:\n"
                    f"{built.stderr.strip()}")

        where = os.path.join(work, "props.json")
        json.dump(props, open(where, "w", encoding="utf-8"),
                  ensure_ascii=False)
        ran = subprocess.run([shutil.which("node"), bundle, where],
                             capture_output=True, text=True)
        if ran.returncode != 0:
            _refuse(f"the validator exited {ran.returncode}:\n"
                    f"{ran.stderr.strip()}")
        try:
            return json.loads(ran.stdout)
        except json.JSONDecodeError as error:
            _refuse(f"the validator printed something that is not json "
                    f"({error}): {ran.stdout[:200]!r}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check_scene_props(props: dict, root: str | None = None) -> dict:
    """Refuse a cut whose props the composer cannot draw.

    THE SCHEMAS HAD NO CONSUMER. `docComponents.ts` has carried a zod schema
    per scene type since the buildability check was written, and nothing
    imported it — the fourth gate in this pipeline found defining a rule
    nobody enforced. Pointed at cuts it also cried wolf (85 failures on a
    film that rendered), which is why `DOC_CUT_SCHEMAS` states the cut
    contract separately. This is the consumer.

    Run on the props as they are about to be written — the same point as
    `check_callout_types`, and the last one at which the answer is free.
    A render that reads a bad prop dies on the frame the cut starts:
    2026-11-22 lost 18 minutes to frame 21867 of 36705 for one cut whose
    `distance_callout` was `true` where the component indexes `.at`.

    THE BASELINE IT INHERITED
    -------------------------
    Measured 2026-11-24 by running this gate over all six delivered films,
    so that next Friday's zero is read as a gate that ran and found nothing
    rather than a gate that never ran. Counts are of CUTS x FIELDS failing.

        #  film                         published    cuts  checked  fail
        1  they-said-it-couldnt-be-built 2026-10-20   182       89     0
        2  easter-island                 2026-10-26   169      105     0
        3  noah                          2026-11-02   159       85     0
        4  king-tut                      2026-11-09   161       91     0*
        5  atomic-bombings...nagasaki    2026-11-16   158      104    26
        6  attack-on-pearl-harbor        2026-11-23   162      162    16

        * king-tut read 6 before 2026-11-24: one inert `basemap_drift:
          true`, repaired in the artifact because it is the edit stage's
          exemplar, and five fractional timeline years that turned out to
          be the SCHEMA's error — see below.

    By field, across all six: events.year 22, density 8, basemap 6,
    basemap_drift 6.

    WHAT THE 26 IN FILM #5 ACTUALLY ARE, because they are the reason to
    trust the gate: six `timeline` cuts carry `year` as a STRING — "27
    Jul", "6 Aug", "after". `fmtYear` does `Math.abs("27 Jul")`, which is
    NaN, and `pos(year)` places every event at NaN. The delivered film
    shows **"NaN" where the years go and all five labels stacked on top of
    each other at the left edge of the frame**, for six cuts. Nothing
    failed; nothing was logged; it was published. This gate refuses it in
    about a second.

    THE OPPOSITE ERROR IS ALSO IN HERE. King Tut's fractional years
    (1922.84 = 4 Nov 1922) were a correct use of a continuous axis that
    `.int()` called a failure and `fmtYear` printed as "AD 1922.84". The
    schema was wrong and was changed; the renderer now rounds for display.
    A gate that cries wolf is a gate nobody turns on, so a failure is
    checked against the component before the data is blamed.

    COVERAGE, same measurement: 636 of 991 cuts across the six films were
    checkable. The rest are scene types with no schema at all — `broll`
    74, `text_card` 9, `comparison` 2 — and an unchecked type is reported
    in `unchecked`, never counted as a pass.
    """
    report = scene_prop_report(props, root)
    failures = report.get("failures") or []
    if failures:
        first = failures[0]
        lines = [
            f"cut {first['id']} ({first['type']}): "
            f"{first['field']} — {first['rule']}"
        ]
        if len(failures) > 1:
            lines.append(f"and {len(failures) - 1} more:")
            lines += [f"  {f['where']} {f['id']} ({f['type']}): "
                      f"{f['field']} — {f['rule']}" for f in failures[1:]]
        raise SystemExit(
            "props the composer cannot draw:\n  "
            + "\n  ".join(lines)
            + f"\nChecked against {SCENE_SCHEMAS}. Fix these in the edit "
              "stage, which rebuilds render_props.json — a patch applied "
              "here alone is overwritten on the next build.")
    return report


def main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] == "--project":
        set_project(argv[1])
        argv = argv[2:]
        sys.argv = [sys.argv[0]] + argv
    print(f"project: {PROJECT}")
    ed = json.load(open(os.path.join(ART, "edit_decisions.json"), encoding="utf-8"))

    # A cut's SCENE payload is flattened onto the cut here, once, before
    # anything else reads it.
    #
    # schemas/artifacts/edit_decisions.schema.json closes the cut object:
    # a cut states where the boundary is, how the camera moves and whether
    # the sound leads it. An authored scene also needs a component name and
    # props that differ per component, and carrying those flat made the
    # artifact fail its own schema — so an edit stage could not be
    # checkpointed at all. They live under `scene` in the artifact and are
    # flattened here, because this is the stage that builds what the
    # renderer actually reads. Existing props with the flat shape still work:
    # a cut with no `scene` key passes through untouched.
    for cut in ed.get("cuts", []):
        scene = cut.pop("scene", None)
        if isinstance(scene, dict):
            for key, value in scene.items():
                # `source` IS TWO DIFFERENT THINGS and they collide here.
                #
                # On a CUT it is the slot id — `act1_s004` — and the
                # artifact's schema requires it on every cut. On a SCENE it
                # is the component's credit line, the thing a document card
                # prints under its quotation: "Ledger c33 — contested".
                # `setdefault` therefore never wrote it, because the cut
                # always already had one, and the citation was dropped on
                # the floor of this loop. Six films' document_reveal cuts
                # authored a credit and not one of them has ever drawn it.
                #
                # Explainer reads `cut.sourceLine` for that prop, so that
                # is where it goes.
                if key == "source":
                    cut.setdefault("sourceLine", value)
                    continue
                cut.setdefault(key, value)

    script = json.load(open(os.path.join(ART, "script.json"), encoding="utf-8"))
    set_sections(script)
    music_dir = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("MUSIC_LIBRARY_DIR", "")
    if not music_dir or not os.path.isdir(music_dir):
        raise SystemExit("pass the music library dir as argv[1] or set MUSIC_LIBRARY_DIR")

    mixed, offsets = build_audio(music_dir, ed, reuse="--reuse-audio" in sys.argv)
    captions, corrected = build_captions(offsets, script)

    # The scene plan defines the order; the edit must follow it. The approved
    # edit_decisions has the outro's two cuts inverted against the plan, which
    # ends the film on a landscape photograph instead of on its title card.
    # Sorting by the plan's own start_seconds fixes that and any other
    # inversion, and is stable for anything the plan does not place.
    plan_order = {s["slot_id"]: (s["start_seconds"], i)
                  for i, s in enumerate(
                      json.load(open(os.path.join(ART, "scene_plan.json"),
                                     encoding="utf-8"))["metadata"]["slots"])}
    before = [slot_id(c) for c in ed["cuts"]]
    ed["cuts"].sort(key=lambda c: plan_order.get(slot_id(c), (1e9, 0)))
    reordered = sum(1 for a, b in zip(before, [slot_id(c) for c in ed["cuts"]]) if a != b)

    # Every cut carries the act chrome, authored or sourced. The frame and the
    # grade key off it, so a sourced photograph gets the same treatment as a
    # schematic instead of announcing itself as stock.
    ACTS = act_chrome(script)
    slot_meta = {s["slot_id"]: s for s in
                 json.load(open(os.path.join(ART, "scene_plan.json"), encoding="utf-8"))["metadata"]["slots"]}
    for cut in ed["cuts"]:
        sid = slot_id(cut)
        if not sid:
            continue
        section = slot_meta.get(sid, {}).get("script_section_id", "")
        num, title = ACTS.get(section, ("", ""))
        cut.setdefault("actNumber", num)
        cut.setdefault("actTitle", title)
        cut.setdefault("sceneIndex", "S " + sid.rsplit("_s", 1)[-1])

    # DEMOTION HAPPENS AFTER THE ILLUSTRATION GATE, NOT HERE.
    #
    # This stage is what GENERATES the pictures, so at this point none of
    # them has been shown to anybody and none is approved. Demoting here
    # would send every illustration back to its fallback before the gate
    # ever posted it, which is the same bug in the other direction from the
    # one that had the script gate approving other films' pictures.
    #
    # scripts/illustration_gate.py posts them, records a verdict per
    # picture in the film's own artifacts/illustration_approvals.json, and
    # applies `demote_unapproved` to these props before the render.

    # Oversized stills are rendered against downscaled proxies.
    proxied = 0
    for cut in ed["cuts"]:
        for key in ("source", "backgroundImage"):
            src = cut.get(key)
            if not isinstance(src, str):
                continue
            # An EDL records its inputs REPO-RELATIVE, so that the artifact
            # can be read in any worktree. king-tut's carried seventy paths
            # naming one worktree of one clone. This only rewrites a relative
            # path that does not already resolve, so a working film cannot
            # change — see lib/repo_paths.resolve.
            src = cut[key] = resolve_repo_path(src)
            new = proxy_image(src)
            if new == src:
                new = proxy_video(src)
            if new != src:
                cut[key] = new
                proxied += 1

    # cuts: durations -> absolute timeline positions, back to back
    t = 0.0
    for cut in ed["cuts"]:
        length = cut["out_seconds"] - cut["in_seconds"]
        cut["source_in_seconds"] = cut.get("source_in_seconds", 0)
        cut["in_seconds"] = round(t, 3)
        cut["out_seconds"] = round(t + length, 3)
        t += length

    # J-cuts and L-cuts move a BOUNDARY, after the back-to-back layout and
    # before anything reads a duration. Applied here rather than in the edit
    # artifact because this is the stage that rebuilds the timeline: a lead
    # written into edit_decisions and not applied here would be a decision
    # nothing acted on, which is the shape of every defect in this pipeline's
    # history.
    try:
        from .edit_leads import apply_leads
        from .camera_intent import to_props as camera_props
    except ImportError:
        from edit_leads import apply_leads
        from camera_intent import to_props as camera_props
    lead_report = apply_leads(ed["cuts"], fps=FPS)

    # Camera intent becomes the still's actual numbers. Done after the leads,
    # so a shot whose boundary moved travels at the speed its final length
    # earns rather than the one it was planned at.
    cam_applied = 0
    for cut in ed["cuts"]:
        if not cut.get("camera"):
            continue
        for key, value in camera_props(cut).items():
            cut.setdefault(key, value)
        cam_applied += 1

    # The mood table says whether the EDIT may lift the music under a cut.
    # Whether the music supports it is a separate fact that only the bed
    # knows, so the flag is reconciled against the bed that was chosen —
    # here, because this is the stage that rebuilds. Cleared on the artifact
    # instead, it would be cleared until the next render and the gate would
    # fail again with no record of why.
    #
    # On easter-island the table asked for 21 rises and the bed supported 8.
    rise_report = {"rises_kept": 0, "rises_cleared": 0, "bed": None}
    bed_for_rises = os.path.join(OUT, "bed_eq.wav")
    if os.path.exists(bed_for_rises):
        try:
            from .music_arousal import reconcile as reconcile_rises
        except ImportError:
            from music_arousal import reconcile as reconcile_rises
        rise_report = reconcile_rises(ed["cuts"], bed_for_rises)

    # Overlays reference a scene_id and carry no timing, and their text still
    # has the plan's `text — "..."` wrapper around it. Both are resolved here:
    # an overlay with no finite in_seconds makes Remotion throw on a NaN
    # Sequence `from`, and the wrapper would have been read out on screen.
    cut_by_slot = {}
    for cut in ed["cuts"]:
        sid = slot_id(cut)
        if sid:
            cut_by_slot.setdefault(sid, cut)
    overlays = []
    dropped = []
    for ov in ed.get("overlays", []):
        cut = cut_by_slot.get(ov.get("scene_id"))
        raw = (ov.get("text") or "").strip()
        kind = raw.split("\u2014", 1)[0].strip().lower()
        body = raw.split("\u2014", 1)[-1].strip().strip('\u201c\u201d"')
        if not cut or kind not in ("text", "stat"):
            # Two entries are slot descriptions that leaked into the overlay
            # list ("comparison — ancient reading vs modern quoted rate"). They
            # are display copy for nothing; dropped rather than read out.
            dropped.append(raw)
            continue
        length = cut["out_seconds"] - cut["in_seconds"]
        overlays.append({
            "type": "emphasis",
            "level": "data" if kind == "stat" else "display",
            "text": body,
            "in_seconds": cut["in_seconds"],
            "out_seconds": cut["out_seconds"],
            "hold": max(1.6, length - 1.8),
        })

    # The end card's animation is timed to the words "like" and "subscribe",
    # which are positions inside the OUTRO narration. Cut durations sum to
    # slightly less than the narration, so the card's cut starts about a
    # second before its own voice-over.
    #
    # The slack goes into a hold at the HEAD of the card rather than into the
    # preceding act: the card simply appears a beat before the voice begins,
    # which it should anyway, and the act before it does not have to be
    # re-rendered to absorb a second. The press timings are rebased onto the
    # cut so they still land on the words.
    outro_offset = offsets[SECTIONS.index("outro")]
    last = ed["cuts"][-1]
    if last.get("type") == "outro_cta":
        narr_end = outro_offset + dur(os.path.join(AUD, "outro.wav"))
        tail = 0.5
        last["out_seconds"] = round(narr_end + tail, 3)
        lead = round(outro_offset - last["in_seconds"], 3)
        if abs(lead) > 0.02:
            # The press timings are authored against the OUTRO SECTION's clock,
            # because that is the clock the word timings come off. Adding the
            # lead converts them to the card's own clock, which is what the
            # component reads. `lead` is negative when the card is not the
            # first cut of the outro — this film opens its outro on a
            # photograph and brings the card in 6.2s later.
            #
            # BOTH spellings. The component's schema declares likeAt and
            # subscribeAt; this rebased like_at and subscribe_at only, so a
            # correctly authored card had its presses left on the schema's
            # defaults of 3.4s and 5.6s — the animation landing on whatever
            # word happened to be there.
            for snake, camel in (("like_at", "likeAt"),
                                 ("subscribe_at", "subscribeAt")):
                for k in (snake, camel):
                    if k in last and last[k] is not None:
                        last[k] = round(last[k] + lead, 3)
                # Whichever one was authored, the component gets the camelCase
                # name it actually reads.
                if snake in last and last[snake] is not None:
                    last[camel] = last[snake]
            print(f"end card holds {lead:.2f}s before the narration; "
                  f"presses rebased to {last.get('likeAt')}s / "
                  f"{last.get('subscribeAt')}s")
        t = last["out_seconds"]

    # The timeline must cover the narration. edit_decisions was written against
    # a measured total of 1201.41s, but the cold open was later re-synthesised
    # at the approved speed and came back 1.3s longer. The cut durations were
    # never updated, so the film ended 1.3s before its own last words — "you
    # know where to find it" was cut off mid-phrase.
    #
    # The deficit goes on the final cut, which is the end card: holding it a
    # beat longer is the one place extra time costs nothing.
    # Measure the narration from the section files, never from a mix that may
    # have been reused from an earlier run with different narration in it.
    narration_seconds = sum(dur(os.path.join(AUD, sec + ".wav")) for sec in SECTIONS)
    deficit = narration_seconds - t
    if deficit > 0.05:
        ed["cuts"][-1]["out_seconds"] = round(ed["cuts"][-1]["out_seconds"] + deficit + 0.1, 3)
        t = ed["cuts"][-1]["out_seconds"]
        print(f"timeline extended {deficit + 0.1:.2f}s on the final cut to cover the narration")

    # THE COMPOSER'S VOCABULARY, CHECKED BEFORE THE RENDER IS SPENT.
    #
    # 2026-11-21: the render died at frame 16301 of 36705, four and a half
    # hours in, on `TypeError: Cannot read properties of undefined (reading
    # 'icon')` in CalloutBox. Cut c083 carried `callout_type: "note"`, which
    # is not one of the four the component defines; `TYPE_DEFAULTS[type]`
    # came back undefined. c125 held the same value and would have killed
    # the next attempt at 806s. A TypeScript union on the props interface
    # says nothing at runtime, because these props arrive as JSON.
    #
    # The set is READ FROM THE COMPONENT rather than restated here: a copy
    # of a list is a list that drifts from it, and the drift IS this bug.
    check_callout_types(ed["cuts"], overlays)

    props = {
        "cuts": ed["cuts"],
        "overlays": overlays,
        "captions": captions,
        "caption_style": "documentary",
        "playbook": "wak3up-documentary",
        "audio": {"narration": {"src": os.path.abspath(mixed), "volume": 1.0}},
    }
    # AND EVERY CUT AGAINST ITS SCENE TYPE'S SCHEMA, on the finished props
    # rather than the artifact, so whatever this builder resolved is what
    # gets checked. The callout gate above answers one union by reading the
    # component; this answers the whole prop shape by running the composer's
    # own zod schemas.
    # THE CREDIT LINE, from the asset's own record and nothing else.
    lines_set = set_source_lines(props["cuts"])

    scenes = check_scene_props(props)

    out = os.path.join(ART, "render_props.json")
    json.dump(props, open(out, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"order: {reordered} cuts re-sequenced to follow the scene plan")
    print(f"proxies: {proxied} oversized assets replaced (stills {PROXY_MAX}px, footage 1080p)")
    print(f"timeline: {t:.2f}s over {len(ed['cuts'])} cuts")
    # `captions[-1]` on an EMPTY list, which is how this crashed on
    # bakumatsu 2026-12-16 — after render_props.json had already been
    # written three lines above. The artifact was complete, the exit code
    # said 1, and the only thing wrong was a summary line. A build step that
    # reports failure on finished work is worse than one that says nothing:
    # the runner reads the exit code, and this one is now the gate between a
    # valid edit and the render.
    if captions:
        print(f"captions: {len(captions)} words from the script, "
              f"{corrected} re-timed where the transcript disagreed, "
              f"last at {captions[-1]['endMs'] / 1000:.2f}s")
    else:
        print("captions: NONE — no word timings were built for this film. "
              "scripts/align_narration.py over the section WAVs is what "
              "produces them; the props are written and the film will "
              "render without a caption track, as film #2 did.")
    print(f"mix: {mixed} ({dur(mixed):.2f}s)")
    if rise_report["bed"]:
        print(f"music rises: {rise_report['rises_kept']} kept, "
              f"{rise_report['rises_cleared']} cleared — the bed is not "
              f"rising there")
    print(f"overlays: {len(overlays)} kept, {len(dropped)} dropped as slot descriptions")
    for d in dropped:
        print("  dropped:", d)
    unchecked = scenes.get("unchecked") or {}
    print(f"credits: {lines_set} cut(s) given the credit their asset "
          f"requires")
    print(f"scenes: {scenes.get('checked', 0)} cuts validated against "
          f"{SCENE_SCHEMAS}"
          + (f", {sum(unchecked.values())} unchecked ("
             + ", ".join(f"{t}x{n}" for t, n in sorted(unchecked.items()))
             + ")" if unchecked else ""))
    print(f"props: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
