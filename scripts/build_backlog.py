#!/usr/bin/env python3
"""Turn the curated shortlist page into state/backlog.json.

THE PAGE IS DATA, NOT A LEDGER. It carries 20 topics in a `const T=[...]`
array with single-letter keys, and its own export mapping names them:

    t  title          s[0] hidden angle     yl  YouTube coverage level
    c  category       s[1] source depth     yt  YouTube videos
    a  angle line     s[2] low coverage     ym  coverage notes
    r  risk           s[3] free imagery     ir  imagery rating
    im imagery notes                        src sources

RANK IS NOT IN THE FILE. The export maps both `Rank` and `Risk` to `x.r`,
which is the risk string, so the rank it prints is wrong. The page's own
sort — total descending, ties by hidden angle then by low coverage — is the
ranking, and it is what its prose describes ("scored 1 to 5, for a total out
of 20. Ties are broken by hidden angle, then by low coverage"). Computed
here rather than trusted, and the owner's two test cases pin it: Shapira
first, Kaspar Hauser second.

    python3 -I scripts/build_backlog.py docs/topic_shortlist_2026-12.html \
        ~/Developer/wak3up-docs/state/backlog.json

The page is a DOWNLOAD and is treated as one: the topic array is rewritten
into JSON and parsed, never eval'd, and this runs with -I so nothing is
imported from beside it.
"""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

#: Topics that stay in the file and that the picker passes over, with the
#: owner's reason. Not deleted: a topic nobody may make is worth recording
#: as refused rather than losing, or it comes back next quarter.
SKIP = {
    "The Secret Gospel of Mark":
        "ad-limitation risk — owner's ruling 2026-12-17",
    "The Reichstag fire":
        "Nazi imagery carries an ad risk — owner's ruling 2026-12-17",
}

SCORES = ("hidden_angle", "source_depth", "low_coverage", "free_imagery")


def topics(html: str) -> list[dict]:
    start = html.index("const T=[")
    end = html.index("\n];", start)
    body = html[start + len("const T="):end + 2]
    # bare identifier keys -> quoted, so this parses as JSON rather than
    # being eval'd. The page is a download; nothing in it is executed.
    body = re.sub(r'([{,])([a-z]+):', r'\1"\2":', body)
    return json.loads(body)


def main(argv: list[str]) -> int:
    page, out = Path(argv[1]), Path(argv[2])
    raw = topics(page.read_text(encoding="utf-8", errors="replace"))
    if len(raw) != 20:
        raise SystemExit(f"expected 20 topics, the page has {len(raw)}")

    rows = []
    for x in raw:
        scores = dict(zip(SCORES, x["s"]))
        rows.append({
            "title": x["t"],
            "category": x["c"],
            # The page renders this field under its own heading "What's
            # disputed", which is what it is: the thing the film would be
            # about. The research stage seeds its brief from this and from
            # `sources` — as STARTING POINTS. Every claim is still fetched
            # and sourced, and the angle gate still judges the result.
            "whats_disputed": x["a"],
            "scores": {**scores, "total": sum(x["s"])},
            "sources": [{"title": t, "url": u} for t, u in x["src"]],
            "youtube_coverage": {
                "level": x["yl"],
                "notes": x.get("ym") or "",
                "videos": [{"title": t, "url": u} for t, u in x["yt"]],
            },
            "imagery": {"rating": x["ir"], "notes": x["im"]},
            "risk": x["r"],
        })

    # The page's own ordering: total desc, then hidden angle, then low
    # coverage. Ranks are 1-based and dense.
    rows.sort(key=lambda r: (-r["scores"]["total"],
                             -r["scores"]["hidden_angle"],
                             -r["scores"]["low_coverage"]))
    for n, row in enumerate(rows, 1):
        row["rank"] = n
        if row["title"] in SKIP:
            row["skip"] = True
            row["skip_reason"] = SKIP[row["title"]]

    missing = set(SKIP) - {r["title"] for r in rows}
    if missing:
        raise SystemExit(f"a topic to skip is not in the page: {sorted(missing)}")

    payload = {
        "version": 1,
        "source": "docs/topic_shortlist_2026-12.html",
        "built_utc": datetime.now(timezone.utc).isoformat(),
        "note": ("A CURATED BACKLOG, in rank order. The picker takes these "
                 "first and falls back to the Shorts ledger only when the "
                 "backlog is empty of eligible topics. A row with `skip` is "
                 "passed over and kept: a topic nobody may make is recorded "
                 "as refused rather than lost. Rank is computed from the "
                 "page's own rule — total descending, ties by hidden angle "
                 "then low coverage — because the page does not store it."),
        "ranking_rule": ("total score descending; ties broken by hidden "
                         "angle, then by low coverage"),
        "how_the_research_stage_uses_this": (
            "`whats_disputed` and `sources` are STARTING POINTS for the "
            "brief, not findings. Every claim still gets fetched and "
            "sourced by the research stage, and scripts/check_channel_angle.py "
            "still judges the angle on its own evidence. A backlog row is a "
            "reason to look, never a reason to believe."),
        "scores_are": {
            "hidden_angle": "is there something disputed, hidden or "
                            "unexplained to build the film on",
            "source_depth": "how much sourced material exists to cite",
            "low_coverage": "how little YouTube already covers it (higher is "
                            "less covered)",
            "free_imagery": "how much freely licensed picture material exists",
            "total": "the four, out of 20",
        },
        # `rank` first in each row, without mutating `rows` — the summary
        # printed below reads them again.
        "topics": [{"rank": r["rank"],
                    **{k: v for k, v in r.items() if k != "rank"}}
                   for r in rows],
    }
    out.write_text(json.dumps(payload, indent=1) + "\n")
    print(f"{out} — {len(rows)} topics, "
          f"{sum(1 for r in rows if r.get('skip'))} marked skip")
    for r in rows[:6]:
        flag = "  SKIP" if r.get("skip") else ""
        print(f"  {r['rank']:>2}. {r['title']:<34} total {r['scores']['total']}"
              f"  imagery {r['imagery']['rating']}{flag}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
