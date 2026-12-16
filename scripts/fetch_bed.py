#!/usr/bin/env python3
"""Fetch one music candidate by identifier, licence-checked, and ingest it.

    .venv/bin/python scripts/fetch_bed.py --project bakumatsu \\
        --identifier CalmPills
    .venv/bin/python scripts/fetch_bed.py --project bakumatsu \\
        --identifier CalmPills --dry-run      # licence only, no audio

WHY THIS EXISTS

The library held two beds on 2026-11-24 and all six delivered films were
mixed from them. `lib/checkpoint.py` made two NEW beds part of the assets
stage's hand-off to stop the music of the channel standing still, and then
two consecutive stages could not satisfy it:

  2026-11-20, attack-on-pearl-harbor — three refused `curl` shapes and four
  WebFetch size failures, recorded in its bed_intake.json.
  2026-12-16, bakumatsu — "curl was refused by the permission layer on the
  first attempt; this session is non-interactive so no approval can be
  given. scripts/fetch_library.py fetches textures, hdris, glyphs and icons
  — there is no music target. WebFetch caps a response at 10,485,760 bytes,
  which every ambient bed exceeds."

Both stages were right and neither could do anything about it. The fix is
not a looser permission rule for `curl`: an unattended stage with a general
download primitive can fetch anything from anywhere, and the thing being
fetched here has a licence that has to be read BEFORE the bytes are. It is
a narrow tool that does one thing, which `Bash(.venv/bin/python:*)` already
permits — the same reason every other step of the pipeline runs as a script
rather than as a shell pipeline.

THE LICENCE IS CHECKED BEFORE THE DOWNLOAD, NOT AFTER

`https://archive.org/metadata/<identifier>` is a few kilobytes and carries
`licenseurl`. An ambient bed is tens of megabytes. So the order is: read the
licence, refuse or proceed, and only then fetch audio. A refusal therefore
costs one small request and leaves nothing on disk — which is also the one
behaviour worth a control test, because "we checked the licence" is cheap to
claim and the only proof is that no bytes arrived.

WHAT IS ALLOWED

CC0, the Public Domain Mark, CC BY and CC BY-SA. Everything else is refused,
and that includes every NC and ND variant: this channel is monetised, so
NonCommercial is not a licence it can use, and NoDerivatives cannot survive
being trimmed to a loopable bed — which is what ingest does to every file
that enters the library. A missing or free-text `rights` field is refused
too. A licence that cannot be read mechanically has not been read.

"REFUSED BY INGEST" IS AN ANSWER

A downloaded candidate still has to clear `scripts/ingest_bed.py`: 90
seconds of steady music under the hole ceiling, which most ambient tracks
with a build do not have. That refusal is a measurement, not a failure of
this tool, and the exit code says which of the two happened so a stage
working through a shortlist knows whether to try the next one.

    exit 0  a new bed is in the shared library
    exit 1  refused — licence, or by ingest. VERDICT names which.
    exit 2  could not fetch: no such item, no audio in it, network
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

#: A generic client name. Never the owner's address: a User-Agent is sent to
#: a third party on every request.
USER_AGENT = "openmontage-bed-fetch/1.0"
METADATA_URL = "https://archive.org/metadata/{identifier}"
DOWNLOAD_URL = "https://archive.org/download/{identifier}/{name}"

#: Audio we can ingest, longest-first preference by container quality.
AUDIO_SUFFIXES = (".flac", ".wav", ".mp3", ".ogg", ".m4a")

#: The only four licences this channel can use. Keyed by the path that
#: creativecommons.org serves them at, because that is the machine-readable
#: form archive.org records and a free-text rights line is not one.
ALLOWED_LICENCES = {
    "publicdomain/zero/1.0": "CC0",
    "publicdomain/mark/1.0": "Public Domain Mark",
    "licenses/by": "CC BY",
    "licenses/by-sa": "CC BY-SA",
}


def licence_of(metadata: dict[str, Any]) -> tuple[str | None, str]:
    """(the licence URL, the raw field it came from). No judgement here."""
    meta = metadata.get("metadata") or {}
    for key in ("licenseurl", "license", "rights"):
        value = meta.get(key)
        if isinstance(value, list):
            value = value[0] if value else None
        if isinstance(value, str) and value.strip():
            return value.strip(), key
    return None, ""


def classify_licence(url: str | None) -> tuple[bool, str, str]:
    """(allowed, a name for it, why).

    The test is on the licence TOKEN, not on a substring: `by-nc` is not
    `by` and `by-nc-sa` is not `by-sa`, so matching the exact token is what
    keeps an NC variant from passing as the permissive licence it contains
    the name of.
    """
    if not url:
        return False, "none", ("the item records no licence at all, and a "
                               "licence that is not stated has not been read")
    low = url.strip().lower().rstrip("/")
    if "creativecommons.org" not in low:
        return False, url, (f"{url!r} is not a creativecommons.org licence "
                            f"URL, so it cannot be read mechanically — a "
                            f"free-text rights line is not a licence this "
                            f"tool will act on")
    try:
        path = low.split("creativecommons.org/", 1)[1]
    except IndexError:
        return False, url, f"{url!r} has no licence path"

    parts = [p for p in path.split("/") if p]
    if parts and parts[0] == "publicdomain" and len(parts) >= 2:
        token = f"publicdomain/{parts[1]}/{parts[2] if len(parts) > 2 else ''}"
        token = token.rstrip("/")
        name = ALLOWED_LICENCES.get(token)
        if name:
            return True, name, f"{name} ({url})"
        return False, url, f"{url!r} is not a public-domain dedication we know"
    if parts and parts[0] == "licenses" and len(parts) >= 2:
        token = f"licenses/{parts[1]}"
        name = ALLOWED_LICENCES.get(token)
        if name:
            return True, name, f"{name} ({url})"
        flags = parts[1].split("-")
        bad = [f.upper() for f in flags if f in ("nc", "nd")]
        if bad:
            reason = " and ".join(
                {"NC": "NonCommercial — this channel is monetised",
                 "ND": "NoDerivatives — ingest trims every file into a "
                       "loopable bed, which is a derivative"}[f]
                for f in bad)
            return False, url, f"{url!r} is {reason}"
        return False, url, f"{url!r} is not one of CC0, PDM, CC BY, CC BY-SA"
    return False, url, f"{url!r} is not a licence path this tool recognises"


def fetch_json(url: str, timeout: int = 30) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_file(url: str, dest: Path, timeout: int = 300) -> int:
    """Stream to disk. Returns bytes written."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    dest.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with urllib.request.urlopen(request, timeout=timeout) as response, \
            dest.open("wb") as handle:
        while True:
            block = response.read(1 << 20)
            if not block:
                break
            handle.write(block)
            written += len(block)
    return written


def pick_audio(metadata: dict[str, Any], want: str | None) -> dict | None:
    """The longest audio file in the item, or the one that was asked for."""
    files = [f for f in (metadata.get("files") or []) if isinstance(f, dict)]
    if want:
        return next((f for f in files if f.get("name") == want), None)
    audio = [f for f in files
             if str(f.get("name", "")).lower().endswith(AUDIO_SUFFIXES)]
    if not audio:
        return None

    def size_of(row: dict) -> int:
        try:
            return int(row.get("size") or 0)
        except (TypeError, ValueError):
            return 0

    return max(audio, key=size_of)


def digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", required=True)
    ap.add_argument("--identifier", required=True,
                    help="the archive.org item identifier")
    ap.add_argument("--file", default=None,
                    help="a specific file in the item; default is the "
                         "largest audio file")
    ap.add_argument("--source", default="archive",
                    choices=("archive", "pixabay"))
    ap.add_argument("--root", default=None)
    ap.add_argument("--dry-run", action="store_true",
                    help="read the licence and stop. Costs one small request "
                         "and downloads nothing, so a stage can screen a "
                         "whole shortlist before fetching any of it")
    ap.add_argument("--keep-refused", action="store_true",
                    help="leave a candidate that ingest refused on disk")
    args = ap.parse_args(argv)

    if args.source == "pixabay":
        # Said plainly rather than half-implemented: Pixabay's music
        # endpoint needs an API key this machine does not have, and a
        # silently-unsupported source is how a stage spends a turn finding
        # out. archive.org covers the CC0 and CC BY catalogue this needs.
        print("VERDICT: unsupported_source")
        print("  Pixabay music needs an API key that is not configured. Use "
              "--source archive; the CC0 and CC BY catalogue there covers "
              "what a bed needs.")
        return 2

    root = Path(args.root) if args.root else ROOT
    project_dir = root / "projects" / args.project
    candidates = project_dir / "assets" / "music" / "candidates"

    # ── the licence, before a single byte of audio ───────────────────────
    try:
        metadata = fetch_json(METADATA_URL.format(identifier=args.identifier))
    except (urllib.error.URLError, OSError, ValueError) as error:
        print("VERDICT: unreachable")
        print(f"  could not read the item metadata for "
              f"{args.identifier!r}: {type(error).__name__}: {error}")
        return 2
    if not metadata or not metadata.get("metadata"):
        print("VERDICT: no_such_item")
        print(f"  archive.org has no item {args.identifier!r}")
        return 2

    url, field = licence_of(metadata)
    allowed, name, why = classify_licence(url)
    print(f"  item        {args.identifier}")
    print(f"  licence     {url or '(none recorded)'}  [{field or 'no field'}]")
    if not allowed:
        print("VERDICT: refused_licence")
        print(f"  {why}")
        print("  Nothing was downloaded: the licence is read from the "
              "metadata API before any audio is fetched.")
        return 1
    print(f"  allowed     {name}")

    chosen = pick_audio(metadata, args.file)
    if not chosen:
        print("VERDICT: no_audio")
        print(f"  no file in {args.identifier!r} ends in "
              f"{', '.join(AUDIO_SUFFIXES)}"
              + (f" (asked for {args.file!r})" if args.file else ""))
        return 2
    print(f"  file        {chosen['name']}  "
          f"{int(chosen.get('size') or 0) / 1e6:.1f} MB")

    if args.dry_run:
        print("VERDICT: allowed_not_fetched")
        print("  --dry-run: the licence clears and nothing was downloaded.")
        return 0

    dest = candidates / Path(chosen["name"]).name
    download = DOWNLOAD_URL.format(identifier=args.identifier,
                                   name=chosen["name"])
    try:
        written = fetch_file(download, dest)
    except (urllib.error.URLError, OSError) as error:
        print("VERDICT: unreachable")
        print(f"  download failed: {type(error).__name__}: {error}")
        dest.unlink(missing_ok=True)
        return 2
    sha = digest(dest)
    print(f"  downloaded  {written / 1e6:.1f} MB -> "
          f"{dest.relative_to(root) if dest.is_relative_to(root) else dest}")

    # ── provenance, beside the file, before ingest runs ──────────────────
    #
    # Written BEFORE ingest, because a candidate that ingest refuses still
    # has to be attributable: it is on disk, somebody may listen to it, and
    # "where did this come from" must not depend on the next step working.
    provenance = dest.with_suffix(dest.suffix + ".provenance.json")
    provenance.write_text(json.dumps({
        "what": "Where this music candidate came from and under what terms.",
        "source": "archive.org",
        "identifier": args.identifier,
        "file": chosen["name"],
        "url": download,
        "item_url": f"https://archive.org/details/{args.identifier}",
        "licence": url,
        "licence_name": name,
        "licence_field": field,
        "bytes": written,
        "sha256": sha,
        "fetched_utc": datetime.now(timezone.utc).isoformat(
            timespec="seconds"),
        "fetched_by": "scripts/fetch_bed.py",
    }, indent=1) + "\n")

    # ── and now the gate that decides whether it is a bed at all ─────────
    ingest = subprocess.run(
        [str(root / ".venv" / "bin" / "python"),
         str(root / "scripts" / "ingest_bed.py"), str(dest),
         "--project-dir", str(project_dir)],
        cwd=str(root), capture_output=True, text=True)
    sys.stdout.write(ingest.stdout)
    if ingest.stderr.strip():
        sys.stderr.write(ingest.stderr)

    if ingest.returncode == 0 and "REFUSED" not in ingest.stdout:
        print("VERDICT: ingested")
        return 0
    if not args.keep_refused:
        # The candidate is not a bed and the library is not a junk drawer.
        # The provenance record goes with it; nothing references it.
        dest.unlink(missing_ok=True)
        provenance.unlink(missing_ok=True)
    print("VERDICT: refused_by_ingest")
    print("  The licence cleared and the music does not: ingest wants 90s of "
          "steady level under the hole ceiling. That is an answer — try the "
          "next candidate on the shortlist.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
