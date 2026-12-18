"""The curated backlog, and why it comes before the Shorts ledger.

WHAT THE SHORTS LEDGER IS GOOD FOR, AND WHAT IT IS NOT. It is 500 posts of
measured audience response, which is the only evidence this channel has about
what people turn up for — and it is evidence about SHORTS. A twenty-minute
documentary is a different thing, and the ledger cannot tell a subject with
one disputed thread from a subject with ten. Clustering by capitalised phrase
also invents topics: "Million Years", "Found", "Pond", "Build".

A CURATED BACKLOG ANSWERS THE QUESTION THE LEDGER CANNOT: is there a hidden
angle, is it deeply sourced, is it uncovered, and are there free pictures of
it. Each topic in `state/backlog.json` was scored on those four and ranked by
the total. The picker takes them in rank order.

THE LEDGER IS THE FALLBACK, not the other way round, and only when the
backlog has nothing eligible left. Mixing the two in one run was considered
and rejected: a brief would then have to carry both a median-views figure
that means something and one that does not, and no reader could tell which
film came from which.

A TOPIC MAY BE SKIPPED WITH A REASON AND STAY IN THE FILE. Two are, both for
ad-limitation risk rather than for being wrong:

    Reichstag fire          rank 4   Nazi imagery carries an ad risk
    Secret Gospel of Mark   rank 6   ad-limitation risk

They stay because the reason is worth keeping next to the topic. A topic
deleted from the file is a topic somebody adds again in six months.

THE FOUR DEFENCES STILL APPLY. The published ledger, `projects/<slug>` in
ANY worktree, the channel's own long-form uploads, and the blacklist all run
over a backlog pick exactly as they run over a cluster — see
lib/already_covered.py for the week that was lost to one of them being
bypassed by a code path that looked like it could not matter.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

#: Where the backlog lives. Outside every worktree, beside the published
#: ledger and the pick history, for the reason in lib/shared_state.py: a
#: git-tracked state file is one state file per branch.
FILENAME = "backlog.json"


def backlog_path(state_dir: Path | None = None) -> Path:
    if state_dir is not None:
        return state_dir / FILENAME
    import shared_state

    return shared_state.state_dir() / FILENAME


def read_backlog(path: Path | None = None) -> dict[str, Any]:
    """The backlog, or an empty one when the file is not there.

    A MISSING BACKLOG IS NOT AN ERROR. It is how this channel ran for seven
    films, and the Shorts ledger still works. A backlog that cannot be PARSED
    is a different thing and raises, because silently falling back to the
    ledger would hide a typo in the one file that decides what gets made.
    """
    path = path or backlog_path()
    if not path.exists():
        return {"topics": [], "missing": str(path)}
    return json.loads(path.read_text())


def topics(backlog: dict[str, Any]) -> list[dict[str, Any]]:
    """Every topic, in rank order, skipped ones included."""
    return sorted(backlog.get("topics") or [],
                  key=lambda t: t.get("rank", 10_000))


def eligible(backlog: dict[str, Any],
             why_ineligible: Callable[..., str | None],
             **defences: Any) -> tuple[list[dict[str, Any]],
                                       list[dict[str, Any]]]:
    """(takeable, passed over) in rank order.

    `why_ineligible` is lib/already_covered.why_ineligible, passed in rather
    than imported so this module has no opinion about how "already made" is
    decided and the tests can drive it directly.
    """
    takeable, passed = [], []
    for topic in topics(backlog):
        title = topic.get("title") or ""
        if topic.get("skip"):
            passed.append({"entity": title, "rank": topic.get("rank"),
                           "why": "skip: " + (topic.get("skip_reason")
                                              or "no reason recorded")})
            continue
        reason = why_ineligible(title, **defences)
        if reason is not None:
            passed.append({"entity": title, "rank": topic.get("rank"),
                           "why": reason})
            continue
        takeable.append(topic)
    return takeable, passed


def as_brief(topic: dict[str, Any]) -> dict[str, Any]:
    """One backlog topic in the shape the rest of the picker speaks.

    `source: "backlog"` is what every later reader branches on. There is no
    `median_views` and there must not be a zero standing in for one: a brief
    that reports 0 views reads as a subject the audience ignored, which is
    the opposite of what a rank-1 backlog entry means.
    """
    scores = topic.get("scores") or {}
    disputed = topic.get("whats_disputed") or ""
    sources = topic.get("sources") or []
    return {
        "source": "backlog",
        "entity": topic["title"],
        "rank": topic.get("rank"),
        "category": topic.get("category"),
        "backlog_pack": {
            "whats_disputed": disputed,
            "sources": sources,
            "youtube_coverage": topic.get("youtube_coverage") or {},
            "imagery": topic.get("imagery") or {},
            "risk": topic.get("risk"),
            "scores": scores,
        },
        "urls": [s.get("url") for s in sources if s.get("url")],
        "angle": {
            "source": "backlog",
            "claim": (
                f"What is disputed about {topic['title']}: {disputed} "
                f"That is the film's question. The pack's "
                f"{len(sources)} source(s) and the line above are STARTING "
                f"POINTS — every claim is still fetched, read and sourced in "
                f"this stage, and the angle gate still judges the result."),
            "whats_disputed": disputed,
            "source_titles": [s.get("title", "") for s in sources],
            "recurring_words": [],
        },
        # Scored by hand when the pack was built, not measured here.
        "pack_scores": scores,
    }


def thin_imagery(topic_or_brief: dict[str, Any]) -> bool:
    """Does the pack say the pictures are thin?

    Fair and Poor route sourced slots to the illustration class rather than
    to an authored card — see the scene director. Excellent and Good do not.
    A rating this does not recognise is treated as THIN, because the whole
    point of the routing is that a thin-imagery film gets pictures instead of
    text, and guessing "fine" on an unknown rating gets that backwards.
    """
    pack = topic_or_brief.get("backlog_pack") or topic_or_brief
    rating = str(((pack.get("imagery") or {}).get("rating") or "")).strip()
    return rating.lower() not in ("excellent", "good")
