#!/usr/bin/env python3
"""Publish a finished documentary, scheduled, private until it goes.

REUSES RUN #1's PUBLISH PATH, PARAMETERISED. `publish/build_listing.py` and
`publish/upload.py` are run #1's record and are hardcoded to it; the shape of
what they do is right and is what this follows — listing from the project's
own artifacts, resumable upload, thumbnail, playlist — with
the project as an argument and three things added that a weekly run needs:

    publishAt       private now, public on the FIRST FREE MONDAY 09:00
                    America/Toronto — the first Monday the ledger has no film
                    on, so the channel always carries a one-film buffer
                    instead of racing the next Friday. A film that uploads
                    public at 3am has no premiere and no chance to be pulled.
    captions        the sidecar SRT, via captions.insert. Run #1 burnt them
                    into the picture; run #2 ships a track.
    the ledger      artifacts/publish.json for this film, and an append to
                    artifacts/published.json, which the topic picker reads to
                    know what has already been made.

BEFORE THE FIRST RUN the OAuth refresh token has to keep working, or every
Friday at 22:00 will fail at the last step. See `--check-token`.

WHAT ACTUALLY EXPIRES ONE, established 2026-10-21. This client's consent
screen is PUBLISHED: `publish/client_secrets.json` and the droplet's
`~/wak3up/client_secrets.json` carry the same client_id in the same project,
and the Shorts poster refreshes it daily without dying — which a client in
testing could not do, since testing expires refresh tokens after seven days.

So the March `invalid_grant` was not testing status. On a published client a
refresh token dies from SIX MONTHS OF DISUSE, from the user revoking access,
or from passing the hundred-tokens-per-account-per-client limit. Disuse is
the one that fits a token minted once for a single film and left alone.

A weekly run is twenty-six times more often than the inactivity rule needs,
so it will not fire — but the check still watches the gap, because the rule
that bit once is the rule worth watching.

    python scripts/publish_doc.py --project <id> --check-token
    python scripts/publish_doc.py --project <id> --dry-run
    python scripts/publish_doc.py --project <id>
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))

PUBLISH_DIR = Path.home() / "Developer" / "wak3up-docs" / "publish"
TOKEN = PUBLISH_DIR / "yt_token.pkl"
#: Written beside the token the first time it is seen, so that "has this
#: refresh token lived longer than a week" is answerable at all.
TOKEN_SEEN = PUBLISH_DIR / "yt_token_first_seen.json"

RETRIABLE = {500, 502, 503, 504}
PLAYLIST = "Documentaries"
PUBLISH_HOUR = 9
PUBLISH_TZ = "America/Toronto"

#: A refresh token on a PUBLISHED client dies after this long unused.
#: Google's documented rule; the weekly run touches it every seven days.
INACTIVITY_MONTHS = 6

#: Warn once the gap gets within this of the cliff.
WARN_AFTER_MONTHS = 4

#: Kept so the old proof-by-age file and anything that imported this name
#: still resolve. Nothing uses it for a decision any more: this client is
#: published, which the matching client_ids and the daily Shorts refresh
#: establish.
TESTING_MODE_DAYS = 7


#: How far ahead the search for a free Monday will look. A year of them.
#: Reaching the end means the ledger claims every Monday for a year is
#: spoken for, which is a ledger to look at rather than a date to pick.
SEARCH_WEEKS = 52


def next_monday(hour: int = PUBLISH_HOUR, tz_name: str = PUBLISH_TZ,
                now: datetime | None = None) -> datetime:
    """The next Monday at 09:00 local, as UTC.

    Next, not this: a run that finishes on Monday morning schedules for the
    following week rather than for four hours' time.

    This is the EARLIEST a film may go out, not where it goes — see
    `next_free_monday`, which starts here and walks forward past the Mondays
    the channel has already spoken for.
    """
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(tz_name)
    now = now.astimezone(tz) if now else datetime.now(tz)
    days = (7 - now.weekday()) % 7 or 7
    target = (now + timedelta(days=days)).replace(
        hour=hour, minute=0, second=0, microsecond=0)
    return target.astimezone(timezone.utc)


def taken_dates(films: list[dict[str, Any]] | None = None) -> set[str]:
    """Every date the channel has already spoken for, as YYYY-MM-DD.

    One field answers both halves of "scheduled or published": the ledger's
    `published` is written as the date the film goes PUBLIC, which for a
    film uploaded private and scheduled is a date in the future. Bakumatsu
    was written there on 2026-12-17 as `published: 2026-12-21`.

    A missing ledger is an empty set — a fresh machine has spoken for
    nothing. DAMAGE IS NOT: `shared_state.read_published` raises on a
    ledger it cannot parse, and that exception is deliberately not caught
    here, because reading damage as "nothing is taken" would stack this
    film on top of one already scheduled. See lib/shared_state.py.
    """
    if films is None:
        import shared_state

        films = shared_state.published_films(allow_missing=True)
    return {str(film["published"])[:10] for film in films
            if film.get("published")}


def next_free_monday(hour: int = PUBLISH_HOUR, tz_name: str = PUBLISH_TZ,
                     now: datetime | None = None,
                     films: list[dict[str, Any]] | None = None) -> datetime:
    """The first Monday 09:00 local with NO FILM ON IT, as UTC.

    THE BUFFER IS THE POINT. Every film used to take the next Monday, which
    is the first Monday after the Friday that made it — so the channel
    published what it had just finished, and a run that failed or slipped
    was a Monday with nothing on it. Taking the first FREE Monday instead
    means a finished film sits one week out: bakumatsu was delivered on
    2026-12-17 for the 21st, so the film made on Friday the 18th goes out on
    the 28th, and the week after that is still covered if a run dies.

    It costs nothing but patience. The alternative — a second film on a
    Monday that already has one — spends two weeks of work on one day.

    `now` and `films` are for tests and for answering "what would it pick";
    the run passes neither.
    """
    monday = next_monday(hour, tz_name, now)
    taken = taken_dates(films)
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(tz_name)
    for _ in range(SEARCH_WEEKS):
        local = monday.astimezone(tz)
        if local.date().isoformat() not in taken:
            return monday
        # A week later at the SAME WALL-CLOCK TIME. Adding to the local
        # datetime and converting back keeps 09:00 across a DST change;
        # adding to the UTC one would make it 08:00 or 10:00.
        monday = (local + timedelta(days=7)).astimezone(timezone.utc)
    raise SystemExit(
        f"no free Monday in the next {SEARCH_WEEKS} weeks: the ledger says "
        f"every one of them already has a film on it. That is a ledger to "
        f"read, not a date to pick.")


def token_age_days() -> float | None:
    """How long this refresh token has been working, in days."""
    if not TOKEN_SEEN.exists():
        return None
    try:
        seen = json.loads(TOKEN_SEEN.read_text())
    except Exception:
        return None
    first = datetime.fromisoformat(seen["first_seen"])
    if first.tzinfo is None:
        first = first.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - first).total_seconds() / 86400


def days_since_last_use() -> float | None:
    """How long since this token was last refreshed, in days.

    This is the number that matters on a published client: six months of
    disuse kills a refresh token, and nothing else here is on a clock.
    """
    if not TOKEN_SEEN.exists():
        return None
    try:
        seen = json.loads(TOKEN_SEEN.read_text())
    except Exception:
        return None
    raw = seen.get("last_used") or seen.get("first_seen")
    last = datetime.fromisoformat(raw)
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - last).total_seconds() / 86400


def _mark_used() -> None:
    now = datetime.now(timezone.utc).isoformat()
    record = {}
    if TOKEN_SEEN.exists():
        try:
            record = json.loads(TOKEN_SEEN.read_text())
        except Exception:
            record = {}
    record.setdefault("first_seen", now)
    record["last_used"] = now
    record["note"] = (
        "This client's consent screen is published: the same client_id is in "
        "publish/client_secrets.json and the droplet's, and the Shorts "
        "poster refreshes it daily. On a published client a refresh token "
        "dies from six months of DISUSE, so last_used is the field that "
        "matters.")
    TOKEN_SEEN.write_text(json.dumps(record, indent=1) + "\n")


def check_token(verbose: bool = True) -> tuple[bool, str]:
    """Does this token refresh, and is it being used often enough to live?

    No proof-by-age any more. That test existed because a client in testing
    mode expires refresh tokens at seven days and a token cannot be asked
    what mode its client is in — but this one's mode is established: the
    droplet's uploader carries the identical client_id in the same project
    and refreshes it daily, which testing mode would not survive.
    """
    from google.auth.transport.requests import Request

    if not TOKEN.exists():
        return False, f"no token at {TOKEN}: run publish/yt_authorize.py"

    credentials = pickle.loads(TOKEN.read_bytes())
    if not credentials.refresh_token:
        return False, "the token carries no refresh token: re-authorise"

    idle = days_since_last_use()
    try:
        credentials.refresh(Request())
    except Exception as error:
        hint = ""
        if idle is not None and idle > INACTIVITY_MONTHS * 30:
            hint = (f" It had not been used for {idle / 30:.1f} months, past "
                    f"the {INACTIVITY_MONTHS}-month inactivity limit, which "
                    f"is the likeliest cause.")
        return False, (f"the refresh token no longer works ({error}).{hint} "
                       f"Re-authorise with publish/yt_authorize.py.")
    TOKEN.write_bytes(pickle.dumps(credentials))
    _mark_used()

    if idle is not None and idle > WARN_AFTER_MONTHS * 30:
        return True, (f"refreshes, and had gone {idle / 30:.1f} months "
                      f"unused — the limit is {INACTIVITY_MONTHS}. A weekly "
                      f"run keeps it alive; a long pause would not.")
    return True, (f"refreshes. Consent screen published, so nothing expires "
                  f"on a schedule; the live rule is "
                  f"{INACTIVITY_MONTHS} months unused"
                  + (f" and it has been {idle:.1f} days" if idle is not None
                     else ""))


def client():
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build

    credentials = pickle.loads(TOKEN.read_bytes())
    if credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
        TOKEN.write_bytes(pickle.dumps(credentials))
    return build("youtube", "v3", credentials=credentials)


def upload(yt, listing: dict, video: Path,
           publish_at: datetime | None) -> str:
    """Upload the film. `publish_at` None means public the moment it finishes.

    The two are mutually exclusive at the API: `publishAt` is only meaningful
    on a private video, and sending it with `privacyStatus: public` is
    rejected. So this is one branch, not a merge of two dicts.

    SCHEDULING IS THE DEFAULT AND SHOULD STAY THAT WAY for the weekly run: a
    film that uploads public at 3am has no premiere and no chance to be
    pulled. `--now` is for a film a human is watching go out.
    """
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    status: dict = {k: listing[k] for k in
                    ("selfDeclaredMadeForKids", "license", "embeddable",
                     "publicStatsViewable", "containsSyntheticMedia")
                    if k in listing}
    if publish_at is None:
        status["privacyStatus"] = "public"
    else:
        status["privacyStatus"] = "private"
        status["publishAt"] = publish_at.isoformat().replace("+00:00", "Z")

    body = {
        "snippet": {k: listing[k] for k in
                    ("title", "description", "tags", "categoryId",
                     "defaultLanguage", "defaultAudioLanguage")},
        "status": status,
    }
    media = MediaFileUpload(str(video), chunksize=8 * 1024 * 1024,
                            resumable=True, mimetype="video/mp4")
    request = yt.videos().insert(part="snippet,status", body=body,
                                 media_body=media)
    response, tries, last = None, 0, 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                percent = int(status.progress() * 100)
                if percent >= last + 5:
                    print(f"  {percent}%", flush=True)
                    last = percent
        except HttpError as error:
            if error.resp.status in RETRIABLE and tries < 5:
                tries += 1
                time.sleep(2 ** tries)
                continue
            raise
    return response["id"]


def srt_cues(path: Path) -> list[dict[str, Any]]:
    """The track on disk, back as cues, so what is CHECKED is what is SENT.

    Re-deriving from render_props.json would check the words rather than the
    file, and a stale SRT beside fresh words would pass and then upload the
    stale one.
    """
    import re as _re

    stamp = _re.compile(r"(\d\d):(\d\d):(\d\d),(\d\d\d)")

    def ms(match, at: int) -> int:
        h, m, sec, milli = (int(match[at + i]) for i in range(4))
        return ((h * 60 + m) * 60 + sec) * 1000 + milli

    cues: list[dict[str, Any]] = []
    for block in path.read_text(encoding="utf-8").strip().split("\n\n"):
        lines = [l for l in block.splitlines() if l.strip()]
        if len(lines) < 3:
            continue
        found = stamp.findall(lines[1])
        if len(found) != 2:
            continue
        flat = [x for pair in found for x in pair]
        cues.append({"text": " ".join(lines[2:]).strip(),
                     # the file's own line breaks ARE the cue's lines, and
                     # `check` measures them — it wraps a cue whose lines
                     # are missing into a KeyError, which is the right
                     # answer to an incomplete cue and a confusing one to
                     # read, so they are carried here.
                     "lines": [l.strip() for l in lines[2:]],
                     "startMs": ms(flat, 0), "endMs": ms(flat, 4)})
    return cues


def caption_verdict(captions: Path, video: Path) -> tuple[bool, str]:
    """(upload it?, why) — the track's own checker, run before sending.

    THE DEFAULT IS NOW TO UPLOAD, so the gate matters. On 2026-11-15 the
    track built for run #6 held 25 cues of 296 over the 20 characters-a-
    second ceiling, every one a mid-sentence fragment, and it was held back
    by hand. Nothing in the chain would have stopped it: this function is
    that hand, written down.

    A failing track is NOT uploaded and YouTube's auto-captions stand,
    because auto-captions that are roughly right beat a sidecar that is
    precisely unreadable — and the note says which cues and why.
    """
    sys.path.insert(0, str(ROOT / "lib"))
    try:
        from captions_srt import audio_duration, check

        media = audio_duration(str(video)) if video.exists() else None
        problems = check(srt_cues(captions), media)
    except Exception as error:                            # noqa: BLE001
        # A checker that cannot run is not permission to upload.
        return False, f"could not be checked ({type(error).__name__}: {error})"
    if problems:
        return False, f"{len(problems)} problem(s): " + "; ".join(problems[:3])
    return True, "CAPTIONS: PASS"


def publish_log(project: str, video_id: str, url: str, listing: dict,
                publish_at: datetime | None, uploaded: datetime,
                playlist_id: str | None, done: list[str],
                manual: list[str]) -> dict[str, Any]:
    """The `publish_log` artifact — the stage's declared output.

    WHY THERE ARE TWO FILES. `publish.json` is this script's own account of
    what it did, in whatever shape was useful at the time, and five films
    were published reading it. `publish_log.json` is what
    `lib/checkpoint.STAGE_OUTPUTS["publish"]` has always NAMED as this
    stage's artifact, with a schema
    (`schemas/artifacts/publish_log.schema.json`) and a validator. Nothing
    wrote it, so the publish stage could never be checkpointed at all:
    `write_checkpoint.py` refuses a stage whose canonical artifact is
    missing, and `compose` was in the same state, so the refusal came back
    as a stage-order violation one stage earlier. Seven published films,
    no checkpoint for either.

    `status` is the PUBLISH ACTION, not the audience. A film uploaded
    private and scheduled is `published` with `visibility: private`: the
    action completed, the file is on the channel, and the privacy field is
    the one that says nobody can see it yet. Reading those two as one field
    is how a scheduled film comes to look like a draft.
    """
    entry: dict[str, Any] = {
        "platform": "youtube",
        "status": "published",
        "url": url,
        "video_id": video_id,
        "visibility": "public" if publish_at is None else "private",
        "timestamp": uploaded.isoformat(),
        "metadata_used": {
            "title": listing.get("title", ""),
            "description": listing.get("description", ""),
            "hashtags": list(listing.get("tags") or []),
            "chapters": list(listing.get("chapters") or []),
        },
    }
    return {
        "version": "1.0",
        "entries": [entry],
        "metadata": {
            "project": project,
            "scheduled_utc": None if publish_at is None
                             else publish_at.isoformat(),
            "scheduled_local": None if publish_at is None else
                f"{PUBLISH_HOUR:02d}:00 {PUBLISH_TZ}",
            "schedule_rule": (
                "the first Monday the ledger has no film on, scheduled or "
                "published — next_free_monday(), so the channel carries one "
                "finished film of buffer"),
            "playlist": {"title": PLAYLIST, "id": playlist_id},
            "done": list(done),
            "manual": list(manual),
            "the_api_cannot_answer": [
                "containsSyntheticMedia — declared in the listing, never "
                "returned by videos.list. The Studio toggle is the "
                "authority." ] if listing.get("containsSyntheticMedia") else [],
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--listing", default=None)
    ap.add_argument("--video", default=None)
    ap.add_argument("--thumbnail", default=None)
    ap.add_argument("--captions", default=None)
    ap.add_argument("--check-token", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--root", default=None,
                    help="the tree the project lives under (default: this "
                         "repo). Only the dry run passes this: it builds a "
                         "project in a temporary directory and must be able "
                         "to reach the publisher by the SAME default paths "
                         "the weekly chain uses, or it is not testing them")
    ap.add_argument("--now", action="store_true",
                    help="publish PUBLIC immediately instead of uploading "
                         "private and scheduling. There is no undo for an "
                         "audience that has already seen it; the weekly run "
                         "must not use this")
    args = ap.parse_args(argv)

    ok, message = check_token()
    print(("token: " if ok else "TOKEN: ") + message)
    if args.check_token:
        return 0 if ok else 1
    if not ok and not args.dry_run:
        import telegram
        telegram.send(f"<b>Publish blocked</b>\n{message}")
        return 1

    root = Path(args.root) if args.root else ROOT
    project = root / "projects" / args.project
    artifacts = project / "artifacts"
    listing_path = Path(args.listing) if args.listing else artifacts / "listing.json"
    if not listing_path.exists():
        # Same shape of failure as a missing script: an earlier stage exited
        # 0 and wrote nothing. Said plainly rather than as a traceback.
        print(f"no listing at {listing_path} — nothing to publish. The "
              f"listing is built from the project's own artifacts by the "
              f"compose stage.")
        return 1
    listing = json.loads(listing_path.read_text())
    sys.path.insert(0, str(ROOT / "scripts"))
    from build_credits_page import page_url
    video = Path(args.video) if args.video else project / "renders" / "final.mp4"
    thumbnail = Path(args.thumbnail) if args.thumbnail else project / "renders" / "thumbnail.jpg"
    captions = Path(args.captions) if args.captions else artifacts / "captions.en.srt"
    publish_at = None if args.now else next_free_monday()

    print(f"{args.project}: {listing['title']!r}")
    print(f"  video     {video} ({'present' if video.exists() else 'MISSING'})")
    print(f"  thumbnail {thumbnail} ({'present' if thumbnail.exists() else 'missing'})")
    print(f"  captions  {captions} ({'present' if captions.exists() else 'missing'})")
    if publish_at is None:
        print("  PUBLIC IMMEDIATELY — not scheduled, and there is no undo "
              "for an audience that has already seen it")
    else:
        soonest = next_monday()
        print(f"  private now, public {publish_at.isoformat()} "
              f"({PUBLISH_HOUR:02d}:00 {PUBLISH_TZ})"
              + ("" if publish_at == soonest else
                 f" — the first Monday the ledger has free; "
                 f"{soonest.date()} is taken"))
    if args.dry_run:
        print("dry run: nothing uploaded")
        return 0
    if not video.exists():
        raise SystemExit(f"no video at {video}")

    yt = client()
    video_id = upload(yt, listing, video, publish_at)
    url = f"https://www.youtube.com/watch?v={video_id}"
    print(f"uploaded: {url}")

    done = [("uploaded PUBLIC immediately" if publish_at is None
             else f"uploaded private, scheduled {publish_at.isoformat()}")]
    manual: list[str] = []
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    if thumbnail.exists():
        try:
            yt.thumbnails().set(videoId=video_id,
                                media_body=MediaFileUpload(str(thumbnail))).execute()
            done.append("custom thumbnail set")
        except HttpError as error:
            manual.append(f"thumbnail rejected ({error.resp.status}) — "
                          f"set it in Studio: {thumbnail}")

    try:
        found = yt.playlists().list(part="snippet", mine=True, maxResults=50).execute()
        playlist_id = next(
            (p["id"] for p in found.get("items", [])
             if p["snippet"]["title"] == PLAYLIST), None)
        if playlist_id is None:
            playlist_id = yt.playlists().insert(part="snippet,status", body={
                "snippet": {"title": PLAYLIST},
                "status": {"privacyStatus": "public"}}).execute()["id"]
            done.append(f"playlist {PLAYLIST!r} created")
        yt.playlistItems().insert(part="snippet", body={"snippet": {
            "playlistId": playlist_id,
            "resourceId": {"kind": "youtube#video", "videoId": video_id}}}).execute()
        done.append(f"added to {PLAYLIST!r}")
    except HttpError as error:
        playlist_id = None
        manual.append(f"playlist failed ({error.resp.status}) — add it in Studio")

    # NO CREDITS COMMENT. The attribution is the hosted credits page the
    # description links to, above the fold, pushed before this upload runs
    # and live from the moment anyone can see the film. CC BY 4.0 3(a)(2)
    # is satisfied by "providing a URI or hyperlink to a resource that
    # includes the required information", so the page IS the attribution
    # rather than a stand-in for a comment.
    #
    # The comment was a second copy of the same list. It cost a per-film
    # manual pin that was never required, an hourly agent, a length limit
    # measured against the live API, a split-into-replies path, and an
    # idempotency check against the channel — all to publish, twice, what
    # the description already links. Existing comments on the six
    # published films are left exactly as they are.
    done.append(f"credits are at {page_url(args.project)} — linked in "
                f"the description, which is the attribution")

    if captions.exists():
        good, why = caption_verdict(captions, video)
        if not good:
            manual.append(
                f"captions NOT uploaded — the track fails its own checker: "
                f"{why}. YouTube's auto-captions stand, which is the honest "
                f"state: a sidecar that is precisely unreadable is worse "
                f"than one that is roughly right. Fix the grouping and "
                f"upload {captions.name} in Studio.")
        else:
            try:
                yt.captions().insert(
                    part="snippet",
                    body={"snippet": {"videoId": video_id, "language": "en",
                                      "name": "English", "isDraft": False}},
                    media_body=MediaFileUpload(
                        str(captions), mimetype="application/octet-stream")
                ).execute()
                done.append(f"closed captions uploaded ({why})")
            except HttpError as error:
                manual.append(f"captions failed ({error.resp.status}) — "
                              f"upload {captions.name} in Studio")
    else:
        manual.append(
            f"no caption file at {captions} — YouTube's auto-captions stand. "
            f"Nothing in the chain builds a track for a film whose word "
            f"timings are gone, which is the case for noah, easter-island "
            f"and they-said-it-couldnt-be-built.")

    manual += ["set the End Screen (no API)"]

    # WHAT CAME BACK IS NOT WHAT WENT OUT, FOR ONE FIELD.
    #
    # Every other status field round-trips through videos.list -- privacy,
    # licence, embeddable, publicStatsViewable, madeForKids,
    # selfDeclaredMadeForKids. `containsSyntheticMedia` does not come back at
    # all, so whether the disclosure was applied or silently dropped cannot be
    # established from here. The narration IS synthesised, so this is not a
    # field to assume about: it goes on the Studio list every time the listing
    # declares it, and the toggle in Studio is the authority.
    if listing.get("containsSyntheticMedia"):
        manual.append(
            "confirm the Altered content disclosure is ON in Studio — the "
            "narration is synthesised and the API does not return "
            "containsSyntheticMedia, so it cannot be verified from here")

    now = datetime.now(timezone.utc)

    # ── THE STAGE'S DECLARED ARTIFACT, which nothing wrote for seven films ─
    #
    # `lib/checkpoint.STAGE_OUTPUTS["publish"]` has always named
    # `publish_log.json`, with a schema and a validator, and this script
    # wrote `publish.json` instead — so the publish stage could not be
    # checkpointed at all. Written FIRST, so that both files carry the same
    # final `done` and `manual` lists rather than publish.json carrying a
    # shorter copy.
    #
    # Validated before it lands: a checkpoint written on an artifact the
    # next reader cannot parse is worse than no checkpoint. A failure here
    # must NOT fail the publish — the film is already on the channel by
    # now, and the honest response to a bookkeeping fault is to say so on
    # the manual list.
    log = publish_log(args.project, video_id, url, listing, publish_at, now,
                      playlist_id, done, manual)
    try:
        sys.path.insert(0, str(ROOT))
        from schemas.artifacts import validate_artifact

        validate_artifact("publish_log", log)
        (artifacts / "publish_log.json").write_text(
            json.dumps(log, indent=1) + "\n")
        done.append("publish_log.json written — the publish stage's artifact, "
                    "so the stage can be checkpointed")
    except Exception as error:                              # noqa: BLE001
        manual.append(f"publish_log.json NOT written ({type(error).__name__}: "
                      f"{error}) — the film is published and the publish "
                      f"stage cannot be checkpointed without it.")
    # The lists are final now, so the log's copy of them is too.
    log["metadata"]["done"] = list(done)
    log["metadata"]["manual"] = list(manual)
    if (artifacts / "publish_log.json").exists():
        (artifacts / "publish_log.json").write_text(
            json.dumps(log, indent=1) + "\n")

    record = {
        "project": args.project, "video_id": video_id, "url": url,
        "title": listing["title"], "uploaded": now.isoformat(),
        "public_immediately": publish_at is None,
        "publish_at": now.isoformat() if publish_at is None
                      else publish_at.isoformat(),
        "playlist_id": playlist_id,
        "done": done, "manual": manual,
    }
    (artifacts / "publish.json").write_text(json.dumps(record, indent=1) + "\n")

    # THE LEDGER IS NOT IN THE REPOSITORY. It was `artifacts/published.json`,
    # tracked in git, so it forked per branch: Noah was published from the
    # `asset-library` worktree on 2026-11-02 and appended to that branch's
    # copy, and the runner — pinned to `automation` — picked Noah again four
    # days later because its own copy ended at Easter Island.
    #
    # One ledger, outside every worktree, written under a lock and replaced
    # atomically, idempotent on video_id so a retried publish cannot make the
    # channel's own history disagree about how many films exist.
    import shared_state

    ledger_path = shared_state.append_film({
        "project": args.project, "video_id": video_id, "title": listing["title"],
        "url": url,
        "published": (now if publish_at is None else publish_at).date().isoformat(),
        "entities": listing.get("entities", []),
    })
    print(f"ledger: {ledger_path}")

    import telegram
    telegram.send(
        (f"<b>Published</b> — {listing['title']}\n{url}\nPublic now\n\n"
         if publish_at is None else
         f"<b>Scheduled</b> — {listing['title']}\n{url}\n"
         f"Public {publish_at.astimezone().strftime('%a %d %b %H:%M')} "
         f"({PUBLISH_TZ})\n\n")
        + "\n".join(f"✓ {d}" for d in done)
        + ("\n\n<b>In Studio:</b>\n" + "\n".join(f"· {m}" for m in manual)
           if manual else ""))
    print("\n".join(done + [f"MANUAL: {m}" for m in manual]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
