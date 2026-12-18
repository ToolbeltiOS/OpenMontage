#!/usr/bin/env python3
"""What the next documentary should be about, and whether it can be made.

THE TWO QUESTIONS, IN ORDER
---------------------------
A weekly documentary fails in two ways. It is about something nobody wants to
watch, or it is about something there are no pictures of. Run #1 answered the
first by hand and never asked the second, and paid for it: a third of its
slots came back as text cards and schematics because the archive had nothing.

So this asks them in order and refuses to skip the second.

    1. WHAT PERFORMS. Asked of the CURATED BACKLOG first and of the Shorts
       ledger only when the backlog has nothing left — owner's ruling,
       2026-12-17. The ledger is 500 posts of measured audience response and
       it is the only evidence this channel has about what people turn up
       for, but it is evidence about SHORTS, and it cannot tell a subject
       with one disputed thread from a subject with ten. Every topic in
       state/backlog.json was scored by hand on hidden angle, source depth,
       low coverage and free imagery, and is taken in rank order. See
       lib/backlog.py.

    2. IS IT A THING. Clustering by capitalised phrase produces topics and it
       also produces "Million Years", "Found", "Pond" and "Build". Neither
       other check can tell them apart — those Shorts really did get views,
       and Commons really does have a deep category for ponds — so the
       phrase is asked of Wikidata: a documentary subject is a place, a
       person, a structure or a dated event. See lib/entity_check.py.

    3. WHAT CAN BE BUILT. For each named entity in a cluster, count the
       assets that actually exist and that the licence filter would accept.
       A cluster is eligible only if its top six entities each clear eight.

They run in that order because each is slower than the last, and counting
assets for a phrase that is not a thing is a slow way to learn nothing.

    0. HAVE WE MADE IT ALREADY. Asked first and three ways, because on
       2026-11-06 it was asked one way and got the wrong answer: the
       published ledger (now shared across every worktree, not tracked per
       branch), whether `projects/<slug>/` exists in ANY worktree, and
       whether the channel already has a long-form upload on the subject.
       See lib/shared_state.py and lib/already_covered.py.

NO DEPRIORITISATION. The channel's niche is conspiracy, mystery, archaeology,
space and religion, and the ranking is by measured performance within it. A
subject is not demoted for being the channel's subject.

    python scripts/pick_topic.py --project-root . --top 3
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))

#: The droplet holds the Shorts ledger. Read-only, over SSH, as everything
#: that touches the Shorts side is.
SSH_HOST = "toolbelt@143.198.34.8"
SSH_KEY = Path.home() / ".ssh" / "wak3up_key"
LEDGER = "~/wak3up/temp/performance_history.json"

#: A cluster is eligible only if its top entities each clear this many usable
#: assets. Eight is two more than the six a 20-minute act needs, so a subject
#: that only just clears is still one failed fetch away from a text card.
MIN_ASSETS_PER_ENTITY = 8

#: ...across this many of its entities. Six because an act is roughly six
#: subjects and a film is four acts; a cluster with two deep entities and
#: four thin ones is a film that runs out in act two.
ENTITIES_CHECKED = 6

#: Shorts newer than this have not finished accumulating views.
MIN_AGE_DAYS = 7

#: Words that carry no subject. A title is three or four words of substance
#: and a lot of this.
STOPWORDS = set("""a an the and or but of in on at to for with from by as is
are was were be been being this that these those it its they them their there
here what which who whom whose when where why how all any both each few more
most other some such no nor not only own same so than too very can will just
should now you your we our us i me my he she his her him them one two three
did do does doing done had has have having if into about after before over
under again further then once because while during above below up down out
off new old first last next best worst shorts short video real truth facts
fact secret secrets hidden revealed revealing explained story history
mystery""".split())

#: Entities are capitalised multi-word phrases, which in this corpus is what
#: a place or a person looks like.
ENTITY = re.compile(r"\b([A-Z][a-z]{2,}(?:\s+(?:of|the|de|al|el)\s+)?"
                    r"(?:\s+[A-Z][a-z]{2,})*)\b")


def read_ledger(host: str = SSH_HOST, key: Path = SSH_KEY,
                path: str = LEDGER) -> list[dict[str, Any]]:
    """The Shorts performance ledger, over SSH, read-only."""
    result = subprocess.run(
        ["ssh", "-o", "ConnectTimeout=20", "-o", "BatchMode=yes",
         "-i", str(key), host, f"cat {path}"],
        capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        raise SystemExit(
            f"could not read the Shorts ledger from {host}: "
            f"{result.stderr.strip()[:200]}")
    return json.loads(result.stdout)


def age_days(entry: dict[str, Any], now: datetime | None = None) -> float:
    now = now or datetime.now(timezone.utc)
    raw = (entry.get("uploaded_at") or "").replace("Z", "+00:00")
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        return 0.0
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (now - when).total_seconds() / 86400


def entities_in(title: str) -> list[str]:
    """The named things a title is about."""
    cleaned = re.sub(r"#\w+", " ", title)
    found = []
    for match in ENTITY.finditer(cleaned):
        phrase = " ".join(match.group(1).split())
        words = [w for w in phrase.split() if w.lower() not in STOPWORDS]
        if not words:
            continue
        phrase = " ".join(words)
        if len(phrase) >= 4 and phrase.lower() not in STOPWORDS:
            found.append(phrase)
    return found


def cluster(ledger: list[dict[str, Any]], min_age_days: float = MIN_AGE_DAYS
            ) -> list[dict[str, Any]]:
    """Group the ledger by the entity its titles name, and score each group.

    Scored on MEDIAN views rather than mean: one Short that found an
    algorithm is not an audience for a subject, and a mean lets it speak for
    five that did not.
    """
    import statistics

    buckets: dict[str, list[dict]] = defaultdict(list)
    for entry in ledger:
        if age_days(entry) < min_age_days:
            continue
        for name in set(entities_in(entry.get("title", ""))):
            buckets[name].append(entry)

    clusters = []
    for name, entries in buckets.items():
        if len(entries) < 2:
            continue                       # one post is an anecdote
        views = [int(e.get("views") or 0) for e in entries]
        engagement = [float(e.get("engagement_rate") or 0) for e in entries]
        clusters.append({
            "entity": name,
            "shorts": len(entries),
            "median_views": int(statistics.median(views)),
            "best_views": max(views),
            "mean_engagement": round(statistics.fmean(engagement), 2),
            "titles": [e.get("title", "") for e in entries][:8],
            "urls": [e.get("url", "") for e in entries][:8],
        })
    clusters.sort(key=lambda c: (c["median_views"], c["shorts"]), reverse=True)
    return clusters


def already_made(published_path: Path | None = None) -> set[str]:
    """Entities the channel has already made a documentary about.

    THE LEDGER IS NOT IN THE REPOSITORY. It used to be
    `artifacts/published.json`, tracked in git, which meant one copy per
    branch — and on 2026-11-06 this function was handed the `automation`
    copy, which did not have the Noah film in it because Noah was published
    out of the `asset-library` worktree four days earlier. The subject came
    back as fresh and was picked again.

    It now lives outside every worktree; see lib/shared_state.py. A missing
    or damaged ledger RAISES rather than reading as "nothing published yet",
    because those two answers are opposite and the second one re-makes
    every film the channel has.
    """
    import shared_state

    done: set[str] = set()
    for film in shared_state.published_films(published_path):
        done.update(name.lower() for name in (film.get("entities") or []))
        done.update(entities_in(film.get("title", "")))
    return {name.lower() for name in done}


def already_made_slugs(published_path: Path | None = None) -> set[str]:
    """The project slug of every published film.

    A second key into the same ledger. `already_made` returns the entities
    the films NAMED; this returns what the picker called each film when it
    chose it, because the ledger's `project` field is exactly
    `slug_of(entity)` from that week's pick. It is the one defence that
    survives the project directory being deleted — which retention now does
    on purpose. See `why_ineligible` for the run this was written for.
    """
    import shared_state

    return {str(film["project"]).lower()
            for film in shared_state.published_films(published_path)
            if film.get("project")}


def blacklisted(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {line.strip().lower() for line in path.read_text().splitlines()
            if line.strip() and not line.startswith("#")}


#: Title shapes, filled with the subject. These are not invented: each is the
#: shape of a title that already performed on this channel, and the brief
#: quotes the Short it came from so the claim can be checked.
TITLE_SHAPES = [
    "{entity}: The Part Nobody Can Explain",
    "What {entity} Was Really Built For",
    "The {entity} Problem",
    "{entity} Should Not Exist",
]


def split_container(candidate: dict[str, Any], limit: int = 3
                    ) -> list[dict[str, Any]]:
    """The film-sized things inside a container, as candidates of their own.

    A country is not a documentary; the thing in the country is. The parts
    come from what the channel's own Shorts named first — that is what the
    audience actually responded to — and then from the lead of the
    container's article.

    They inherit the container's measured performance, HALVED and marked
    `derived_from`, because the Shorts were about the container and the
    evidence for the part is weaker by exactly that much. A brief built from
    one says so.
    """
    import sys as _sys
    from pathlib import Path as _Path

    _sys.path.insert(0, str(ROOT / "lib"))
    from entity_check import article_item, article_links, is_a_subject

    seen = {candidate["entity"].lower()}
    parts: list[dict[str, Any]] = []

    def consider(name: str) -> None:
        if len(parts) >= limit or name.lower() in seen:
            return
        seen.add(name.lower())
        verdict = is_a_subject(name)
        if not verdict["subject"]:
            return
        parts.append({
            **candidate,
            "entity": name,
            "derived_from": candidate["entity"],
            "median_views": candidate["median_views"] // 2,
            "wikidata": verdict,
            "note": (f"split out of {candidate['entity']}, which is a "
                     f"container. The Shorts were about "
                     f"{candidate['entity']}; the evidence for this part is "
                     f"weaker and its score is halved to say so."),
        })

    for title in candidate.get("titles", []):
        for name in entities_in(title):
            consider(name)
    if len(parts) < limit:
        _, article = article_item(candidate["entity"])
        for name in article_links(article or candidate["entity"]):
            consider(name)
            if len(parts) >= limit:
                break
    return parts


#: Angle constraints the owner has set on a specific subject, keyed by
#: entity. These OVERRIDE the derived angle, because a derived angle is read
#: off Shorts titles and the owner knows what the channel has already made.
#:
#: The picker cannot know that run #1 covered the walking statues; the
#: ledger records the film, not its arguments.
ANGLE_CONSTRAINTS: dict[str, dict[str, Any]] = {
    "easter island": {
        "spine": [
            "rongorongo — the undeciphered script",
            "the collapse debate — ecocide against rats and the 1862 slave "
            "raids, both sides' best case",
            "the buried statue bodies",
            "the birdman cult at Orongo",
        ],
        "recap": {
            "what": "the walking statues",
            "max_seconds": 60,
            "where": "act 1",
            "why": "run #1 covered them; they are the hook the audience "
                   "arrives with and not the film",
        },
        # Named explicitly rather than parsed out of the prose above: the
        # depth check has to answer "can the film be made AS SPECIFIED",
        # and guessing which words in a sentence are the subjects is how it
        # would answer a different question.
        "entities": [
            "Rongorongo", "Orongo", "Rano Raraku", "Moai",
            "Polynesian rat", "Ahu Tongariki",
        ],
        "set_by": "owner, 2026-10-21",
    },
    "noah": {
        # The owner's opening clause, which is not the spine and not the
        # register: it is what KIND of film this is. "As an artefact" rules
        # out the two films this subject usually becomes — one that sets out
        # to verify the Flood and one that sets out to disprove it — and the
        # question it leaves is the one the spine answers.
        "framing": "A mystery-first investigation of the Flood story AS AN "
                   "ARTEFACT: why the same story exists across cultures.",
        "spine": [
            "the same story in older cultures — Gilgamesh tablet XI, read by "
            "George Smith in 1872; Atrahasis; the Manu flood",
            "the Black Sea deluge hypothesis (Ryan & Pitman, 1997), and its "
            "critics",
            "the Ark's stated dimensions, and the Dutch full-scale build",
            "Durupınar and the Ararat expeditions — the claims, their best "
            "evidence, and the geological reading",
        ],
        # Measured with lib/source_depth.py on 2026-10-26, not guessed. The
        # two that do not clear are LISTED ANYWAY, so the brief's depth table
        # shows them failing rather than reporting 8 of 8 on a list that quietly
        # dropped them.
        "entities": [
            "Epic of Gilgamesh", "Flood Tablet",
            "George Smith (Assyriologist)", "Matsya", "Black Sea",
            "Noah's Ark", "Ark van Noach", "Mount Ararat", "Durupınar",
        ],
        # DURUPINAR WAS NEVER THIN. It measured 0.5 because the depth check
        # applied a filename test to the members of the subject's OWN Commons
        # category, and `Category:Durupınar Site` is filed under a capital S
        # with a Turkish ı and holds thirteen photographs named in Turkish,
        # Polish and Czech: "Arka Noego", "Noemova archa", "NuhunGemisi",
        # "Üzengili". Every one is CC BY or CC BY-SA and four are over 3,800
        # pixels wide. Fixed in lib/source_depth.py; it now counts 13.
        #
        # So the act's hero is a PHOTOGRAPH, and the satellite fallback is
        # not needed. The coordinates are kept below because the formation is
        # a shape in the ground and an overhead is the shot that shows it is
        # a shape — an addition to the act, not its hero.
        "satellite": {
            "lat": 39.44064, "lon": 44.23481,
            "wikidata": "Q1267546",
            "use": "optional overhead, to show the outline. NOT the hero: "
                   "there are 13 usable photographs.",
            "sources": ["Sentinel-2 / NASA Worldview true colour",
                        "USGS or Copernicus DEM tile for a terrain render"],
        },
        "supporting": {
            # The owner's ruling, 2026-10-26: acceptable below the floor as a
            # supporting entity, which is a different job from a spine one.
            "Atrahasis": {
                "counted": 6.0,
                "as": "one tablet image plus an authored evidence card",
                "not": "a spine entity — it does not carry an act",
            },
        },
        "register": {
            "both_sides": "Believers and sceptics each get their strongest "
                          "case, stated at its strongest.",
            "evidence": "Nothing is stated as fact without a ledger entry.",
            "forbidden": ["sermon", "debunk"],
            "why": "the subject is why the same story exists across cultures. "
                   "A film that arrives knowing the answer is not "
                   "investigating, and either register loses the half of the "
                   "audience it was not written for.",
        },
        "titles": {
            "min_chars": 30,
            "max_chars": 45,
            "exemplars": ["The Flood Before the Bible",
                          "They Keep Finding the Ark"],
            "exemplars_note": "VOICE EXAMPLES, NOT CANDIDATES — the owner's "
                              "own ruling, 2026-10-26. They are 26 and 25 "
                              "characters and the 30-45 rule stands; they "
                              "are here to show the register and must not be "
                              "used as titles",
            "default": "The Flood Story Before the Bible",
            "default_rule": "use the default unless the script argues "
                            "otherwise, and say what the argument is",
            "candidates": [
                "The Flood Story Before the Bible",
                "Everybody Keeps Finding Noah's Ark",
                "The Flood That Predates the Bible",
                "Four Cultures, One Flood Story",
            ],
        },
        "set_by": "owner, 2026-10-26",
    },
}


def angle_of(candidate: dict[str, Any]) -> dict[str, Any]:
    """What the audience actually responded to, in their own titles.

    The angle is not generated. It is the recurring claim across the Shorts
    that performed, quoted, because a brief that invents its own angle has
    thrown away the only evidence it had.
    """
    import statistics

    titles = candidate.get("titles", [])
    cleaned = [re.sub(r"\s*#\w+", "", t).strip() for t in titles if t]
    words = Counter(
        w.lower() for t in cleaned for w in re.findall(r"[A-Za-z']+", t)
        if w.lower() not in STOPWORDS and len(w) > 3)
    angle = {
        "recurring_words": [w for w, _ in words.most_common(8)],
        "source_titles": cleaned[:6],
        "claim": (f"The Shorts that performed on {candidate['entity']} keep "
                  f"returning to: " + ", ".join(w for w, _ in words.most_common(4))
                  + ". The film has to answer that, not introduce the subject."),
    }
    constraint = ANGLE_CONSTRAINTS.get(candidate["entity"].lower())
    if constraint:
        angle["constraint"] = constraint
        claim = "The open files are: " + "; ".join(constraint["spine"]) + ". "
        # A recap is only meaningful where a previous film already argued
        # something. A subject the channel has not covered has nothing to
        # recap, and reading constraint["recap"] unconditionally made the
        # second constraint anybody added a KeyError.
        recap = constraint.get("recap")
        if recap:
            claim += (
                f"{recap['what'].capitalize()} get a recap of no more than "
                f"{recap['max_seconds']} seconds in {recap['where']} and are "
                f"not the spine — {recap['why']}.")
        register = constraint.get("register")
        if register:
            claim += (f"{register['both_sides']} {register['evidence']} "
                      f"No {' or '.join(register['forbidden'])} register.")
        angle["claim"] = claim
    return angle


def write_backlog_brief(brief: dict[str, Any], out_dir: Path) -> Path:
    """One readable brief for a topic that came from the curated backlog.

    A SEPARATE WRITER, not a branch in the other one. The Shorts brief is
    built around median views across a cluster, and there is no honest value
    for that here: a backlog topic was chosen because of what is DISPUTED
    about it, not because an audience already watched something about it.
    Writing a 0 into that sentence would read as a subject nobody wanted.
    """
    pack = brief["backlog_pack"]
    scores = pack.get("scores") or {}
    imagery = pack.get("imagery") or {}
    coverage = pack.get("youtube_coverage") or {}
    lines = [
        f"# Brief — {brief['entity']}",
        "",
        f"**From the curated backlog, rank {brief.get('rank')}** "
        f"({brief.get('category') or 'uncategorised'}). Scored "
        f"{scores.get('total')} — hidden angle {scores.get('hidden_angle')}, "
        f"source depth {scores.get('source_depth')}, low coverage "
        f"{scores.get('low_coverage')}, free imagery "
        f"{scores.get('free_imagery')}.",
        "",
        "## What is disputed",
        "",
        pack.get("whats_disputed") or "(nothing recorded)",
        "",
        "*A STARTING POINT, NOT A FINDING.* Every claim above is fetched,",
        "read and sourced again in the research stage, and the angle gate",
        "judges the result exactly as it judges a Shorts-derived topic.",
        "",
        "## Sources to start from",
        "",
    ]
    for source in pack.get("sources") or []:
        lines.append(f"- {source.get('title', 'untitled')}  \n  "
                     f"{source.get('url', '')}")
    lines += ["", "## Pictures", "",
              f"**{imagery.get('rating') or 'unrated'}.** "
              f"{imagery.get('notes') or ''}", ""]
    if thin := brief.get("thin_imagery"):
        lines += [
            "Rated Fair or Poor, so a sourced slot with no usable free "
            "picture is routed to the ILLUSTRATION class rather than to an "
            "authored card — see the scene director. The film gets pictures "
            "instead of text.", ""]
    lines += ["## What the channel already has", "",
              f"**{coverage.get('level') or 'unknown'}.** "
              f"{coverage.get('notes') or ''}", ""]
    for video in coverage.get("videos") or []:
        lines.append(f"- {video.get('title', '')}  \n  "
                     f"{video.get('url', '')}")
    if pack.get("risk"):
        lines += ["", "## The risk", "", pack["risk"], ""]
    lines += ["", "## Title candidates", ""]
    lines += [f"{n}. {title}"
              for n, title in enumerate(brief["title_candidates"], 1)]
    lines.append("")
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = (out_dir
            / f"brief_{re.sub(r'[^a-z0-9]+', '_', brief['entity'].lower())}.md")
    dest.write_text("\n".join(lines))
    return dest


def write_brief(brief: dict[str, Any], out_dir: Path) -> Path:
    """One readable brief, for a human to choose from."""
    if brief.get("source") == "backlog":
        return write_backlog_brief(brief, out_dir)
    entity = brief["entity"]
    angle = brief["angle"]
    constraint = angle.get("constraint")
    lines = [
        f"# Brief — {entity}",
        "",
        f"**Median {brief['median_views']} views across {brief['shorts']} "
        f"Shorts** (best {brief['best_views']}, mean engagement "
        f"{brief['mean_engagement']}%). "
        + (brief.get("wikidata", {}).get("description", "") or ""),
        "",
        "## The angle",
        "",
        angle["claim"],
        "",
    ]
    if constraint:
        lines += [
            f"*Set by {constraint['set_by']}; it overrides what the Shorts "
            f"titles would suggest, because the picker cannot know what a "
            f"previous film already argued.*",
            "",
        ]
        if constraint.get("framing"):
            lines += [f"**{constraint['framing']}**", ""]
        lines += [
            "**The spine, in order:**", "",
        ]
        lines += [f"{n}. {item}" for n, item in enumerate(constraint["spine"], 1)]
        recap = constraint.get("recap")
        if recap:
            lines += [
                "",
                f"**{recap['what'].capitalize()}:** at most "
                f"{recap['max_seconds']}s, in {recap['where']}, as a recap. "
                f"{recap['why'].capitalize()}.",
            ]
        register = constraint.get("register")
        if register:
            lines += [
                "", "**Register.**",
                f"- {register['both_sides']}",
                f"- {register['evidence']}",
                f"- No {' or '.join(register['forbidden'])} register.",
                f"- {register['why'][:1].upper()}{register['why'][1:]}",
            ]
        supporting = constraint.get("supporting")
        if supporting:
            lines += ["", "**Supporting, not spine.** Below the asset floor "
                      "on purpose — these do not carry an act:", "",
                      "| entity | counted | used as |", "|---|---|---|"]
            for name, row in supporting.items():
                lines.append(f"| {name} | {row['counted']} | {row['as']} |")
            lines.append("")
        thin = constraint.get("thin")
        if thin:
            lines += [
                "", "**Named in the spine, but thin on Commons.** Measured, "
                "not assumed — these will not clear the asset floor and the "
                "film has to be shot around them:", "",
                "| entity | counted | shoot instead | why |",
                "|---|---|---|---|",
            ]
            for name, row in thin.items():
                lines.append(
                    f"| {name} | {row['counted']} | "
                    f"{', '.join(row['shoot_instead'])} | {row['why']} |")
        lines.append("")
    lines += [
        "## Title candidates",
        "",
    ]
    lines += [f"{n}. {t}" for n, t in enumerate(brief["title_candidates"], 1)]
    lines += ["", "## The Shorts this came from", ""]
    for title, url in zip(angle["source_titles"], brief.get("urls", [])):
        lines.append(f"- {title}  \n  {url}")
    if brief.get("spine_entities"):
        clears = sum(1 for r in brief["spine_entities"] if r["clears"])
        lines += ["", "## The spine, and whether it can be sourced", "",
                  "These are the film's own subjects, named in the "
                  "constraint. The list below them is what the island's "
                  "article suggests, which is a different and weaker "
                  "question.", "",
                  "| entity | category files | counted | clears 8 |",
                  "|---|---|---|---|"]
        for row in brief["spine_entities"]:
            lines.append(f"| {row['entity']} | {row['category_files']} | "
                         f"{row['counted']} | "
                         f"{'yes' if row['clears'] else '**no**'} |")
        lines += ["", f"**{clears} of {len(brief['spine_entities'])}** spine "
                      f"entities clear {brief['min_assets']} usable assets.", ""]

    lines += ["", "## What the island's article suggests", "",
              "| entity | category files | counted | clears 8 |",
              "|---|---|---|---|"]
    for row in brief.get("entities", [])[:10]:
        lines.append(f"| {row['entity']} | {row['category_files']} | "
                     f"{row['counted']} | {'yes' if row['clears'] else '**no**'} |")
    lines += ["",
              f"Eligible: **{brief['deepest_six']}** of the top entities clear "
              f"{brief['min_assets']} usable assets each.", ""]
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"brief_{re.sub(r'[^a-z0-9]+', '_', entity.lower())}.md"
    dest.write_text("\n".join(lines))
    return dest


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--candidates", type=int, default=12,
                    help="how many clusters to run the source-depth check on")
    ap.add_argument("--published", default=None)
    ap.add_argument("--blacklist", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--ledger-json", default=None,
                    help="read the ledger from a file instead of over SSH")
    ap.add_argument("--split", type=int, default=3,
                    help="how many sub-entities to take out of a container")
    ap.add_argument("--skip-depth", action="store_true",
                    help="rank only; do not count assets")
    ap.add_argument("--backlog", default=None,
                    help="read the curated backlog from this file instead "
                         "of from the shared state directory")
    ap.add_argument("--no-backlog", action="store_true",
                    help="ignore the curated backlog and rank the Shorts "
                         "ledger, which is what this did before 2026-12-17")
    ap.add_argument("--skip-youtube", action="store_true",
                    help="do not ask the channel what it has already "
                         "published (offline runs and tests)")
    args = ap.parse_args()

    # `published` stays None unless overridden, so the shared ledger is read
    # from its one location rather than from a path this script guessed.
    published = Path(args.published) if args.published else None
    blacklist = Path(args.blacklist) if args.blacklist else ROOT / "artifacts" / "topic_blacklist.txt"

    import shared_state
    from already_covered import (channel_films, covered_subjects,
                                 project_slugs, slug_of, why_ineligible)

    done, banned = already_made(published), blacklisted(blacklist)
    done_slugs = already_made_slugs(published)
    print(f"ledger: {shared_state.published_path()} "
          f"({len(shared_state.published_films(published))} films)")

    # Two more ways to be already-made, neither of which reads the ledger.
    # See lib/already_covered.py for why one file was never enough.
    # Searched across every worktree, not just this one: projects/noah has
    # never existed in the automation tree, so a search scoped to the
    # caller's tree would have missed Noah exactly as the ledger did.
    from already_covered import worktree_roots

    trees = worktree_roots(ROOT)
    projects = project_slugs(ROOT)
    print(f"projects: {len(projects)} distinct slug(s) across "
          f"{len(trees)} worktree(s) ({', '.join(t.name for t in trees)})")

    covered: dict[str, list[str]] = {}
    youtube_check: dict[str, Any] = {"ok": False}
    if args.skip_youtube:
        youtube_check = {"ok": False, "skipped": True}
        print("youtube: skipped (--skip-youtube)")
    else:
        try:
            films = channel_films()
            covered = covered_subjects(films)
            youtube_check = {"ok": True, "long_form_uploads": len(films),
                             "subjects": len(covered),
                             "video_ids": [f["video_id"] for f in films]}
            print(f"youtube: {len(films)} long-form uploads naming "
                  f"{len(covered)} subjects")
        except Exception as error:
            # FAIL OPEN, LOUDLY. This is the second line of defence; the
            # ledger is the first and it is now shared and seeded. Stopping
            # the week's film because YouTube was unreachable would trade a
            # rare duplicate for a guaranteed missed Friday. The warning is
            # printed AND recorded in the output, so a run that picked
            # without this check can be told apart afterwards from one that
            # passed it.
            youtube_check = {"ok": False, "error": str(error)[:300]}
            print(f"youtube: CHECK DID NOT RUN — {str(error)[:200]}")
            print("         the ledger and the project directories are still "
                  "being honoured; this run is not covered by the "
                  "channel-side check")

    # ── THE CURATED BACKLOG COMES FIRST ──────────────────────────────────
    #
    # Owner's ruling, 2026-12-17. The Shorts ledger is the FALLBACK and only
    # when the backlog has nothing eligible left. The four defences built
    # above — the published ledger, projects/<slug> in any worktree, the
    # channel's own long-form uploads, the blacklist — run over a backlog
    # pick exactly as they run over a cluster. See lib/backlog.py, and see
    # lib/already_covered.py for the week that was lost to one code path
    # looking like it could not matter.
    #
    # THE LEDGER IS NOT READ AT ALL ON A BACKLOG RUN. It is an SSH read of a
    # file on the droplet, and a Friday night should not depend on it when
    # the answer is already on disk.
    import backlog as backlog_lib

    excluded: list[dict[str, Any]] = []
    briefs: list[dict[str, Any]] = []
    source = "backlog"
    ledger: list[dict[str, Any]] = []
    if args.no_backlog:
        print("backlog: ignored (--no-backlog)")
        pack = {"topics": []}
    else:
        pack = backlog_lib.read_backlog(
            Path(args.backlog) if args.backlog else None)
        if pack.get("missing"):
            print(f"backlog: no file at {pack['missing']}")
        else:
            print(f"backlog: {len(pack.get('topics') or [])} topics from "
                  f"{backlog_lib.backlog_path() if not args.backlog else args.backlog}")

    takeable, passed_over = backlog_lib.eligible(
        pack, why_ineligible, made=done, banned=banned, projects=projects,
        covered=covered, made_slugs=done_slugs)
    for row in passed_over:
        print(f"   pass: #{row['rank']} {str(row['entity'])[:34]:34s} "
              f"{row['why'][:64]}")
        excluded.append({"entity": row["entity"], "why": row["why"],
                         "from": "backlog", "rank": row["rank"]})
    if takeable:
        briefs = []
        for topic in takeable[:args.top]:
            brief = backlog_lib.as_brief(topic)
            brief["thin_imagery"] = backlog_lib.thin_imagery(brief)
            brief["title_candidates"] = [
                shape.format(entity=brief["entity"]) for shape in TITLE_SHAPES]
            briefs.append(brief)
        print(f"backlog: taking {len(briefs)} in rank order — "
              + ", ".join(f"#{b['rank']} {b['entity']}" for b in briefs))
        if len(briefs) < args.top:
            # NOT topped up from the ledger. A run that mixed the two would
            # carry a median-views figure that means something beside one
            # that does not, and no later reader could tell which film came
            # from which. Said loudly instead, because three briefs exist so
            # that the angle gate can reject one and the film still happens.
            print(f"   WARNING: only {len(briefs)} of {args.top} briefs. The "
                  f"angle gate can reject {len(briefs) - 1} of them before "
                  f"this run has no film.")

    if not briefs:
        source = "shorts_ledger"
        print("backlog: nothing eligible — falling back to the Shorts ledger")
        briefs = _from_the_shorts_ledger(args, done, banned, done_slugs,
                                         projects, covered, excluded)
        ledger = _LEDGER_READ.get("rows") or []

    return _finish(args, briefs, excluded, source, ledger, shared_state,
                   published, projects, youtube_check, done,
                   fresh_count=_LEDGER_READ.get("fresh"))


#: Where _from_the_shorts_ledger leaves the rows it read, so that _finish can
#: report `ledger_size` without reading the droplet twice.
_LEDGER_READ: dict[str, Any] = {}


def _from_the_shorts_ledger(args, done, banned, done_slugs, projects,
                            covered, excluded) -> list[dict[str, Any]]:
    """What this script did before the backlog existed, unchanged."""
    from already_covered import why_ineligible

    ledger = (json.loads(Path(args.ledger_json).read_text())
              if args.ledger_json else read_ledger())
    _LEDGER_READ["rows"] = ledger
    print(f"ledger: {len(ledger)} Shorts")

    clusters = cluster(ledger)
    print(f"clusters: {len(clusters)} entities named by two or more")

    fresh = []
    for candidate in clusters:
        reason = why_ineligible(candidate["entity"], made=done, banned=banned,
                                projects=projects, covered=covered,
                                made_slugs=done_slugs)
        if reason is None:
            fresh.append(candidate)
        else:
            excluded.append({"entity": candidate["entity"], "why": reason})
    _LEDGER_READ["fresh"] = len(fresh)
    print(f"after skipping {len(excluded)} already made, blacklisted, "
          f"already a project or already on the channel: {len(fresh)}")
    for row in excluded[:12]:
        print(f"   skip: {row['entity'][:34]:34s} {row['why']}")

    # Is it a thing, and is it FILM-SIZED? Cheap, and it removes most of what
    # clustering invents.
    from entity_check import is_a_subject

    subjects = []
    for candidate in fresh[:args.candidates * 3]:
        verdict = is_a_subject(candidate["entity"])
        if verdict["subject"]:
            subjects.append({**candidate, "wikidata": verdict})
        elif verdict.get("container"):
            # A CONTAINER IS SPLIT, NOT DROPPED. The audience that watched
            # two Shorts about Japan watched them for something inside
            # Japan, and throwing the cluster away throws that away too. The
            # sub-entities inherit the evidence and are marked derived, so a
            # brief never claims the Shorts were about it.
            print(f"   container: {candidate['entity'][:26]:26s} "
                  f"{verdict['why'][:46]}")
            for part in split_container(candidate, args.split):
                # A PART FACES THE SAME DEFENCES THE CONTAINER FACED. It did
                # not until 2026-11-20. `why_ineligible` ran over `clusters`
                # above — before any container was split — and a part went
                # straight onto the shortlist, so the ledger, the blacklist,
                # the project directories and the channel's own uploads were
                # all bypassed for every subject a split produced.
                #
                # "Japan" is not a published film, so the container passed.
                # Its top part was "Atomic bombings of Hiroshima and
                # Nagasaki", published four days earlier as NWSDd5RJQ0Y, and
                # the 19:00 run picked it, found that film's research
                # checkpoint already in place, skipped the stage and died on
                # the angle gate at 19:08 with no film and no retry.
                reason = why_ineligible(
                    part["entity"], made=done, banned=banned,
                    projects=projects, covered=covered,
                    made_slugs=done_slugs)
                if reason is not None:
                    print(f"      -> {part['entity'][:30]:30s} "
                          f"SKIP {reason[:60]}")
                    excluded.append({"entity": part["entity"],
                                     "why": reason,
                                     "derived_from": candidate["entity"]})
                    continue
                print(f"      -> {part['entity']}")
                subjects.append(part)
        else:
            print(f"   not a subject: {candidate['entity'][:28]:28s} "
                  f"{verdict['why'][:52]}")
        if len(subjects) >= args.candidates:
            break
    # Re-sorted, because a split inserts its parts where the container was
    # and a halved score has to rank where a halved score belongs. Without
    # this, two parts of Japan at 214 came above Noah at 366 purely because
    # Japan was second in the list.
    subjects.sort(key=lambda c: (c["median_views"], c["shorts"]), reverse=True)
    print(f"of those, {len(subjects)} name something "
          f"({sum(1 for c in subjects if c.get('derived_from'))} split out of "
          f"a container)")

    briefs = []
    if args.skip_depth:
        briefs = [{**c, "eligible": None} for c in subjects[:args.top]]
    else:
        from source_depth import check_cluster

        for candidate in subjects:
            depth = check_cluster(candidate, ledger,
                                  min_assets=MIN_ASSETS_PER_ENTITY,
                                  entities=ENTITIES_CHECKED)
            print(f"   {candidate['entity'][:34]:34s} "
                  f"median {candidate['median_views']:5d} views  "
                  f"depth {depth['deepest_six']}  "
                  f"{'ELIGIBLE' if depth['eligible'] else 'thin'}")
            if depth["eligible"]:
                angle = angle_of(candidate)
                constraint = angle.get("constraint")
                if constraint and constraint.get("entities"):
                    from source_depth import depth_of

                    depth["spine_entities"] = [
                        depth_of(name, MIN_ASSETS_PER_ENTITY)
                        for name in constraint["entities"]]
                titles = constraint.get("titles") if constraint else None
                briefs.append({
                    **candidate, **depth, "angle": angle,
                    # The owner's candidates when they set any: the generic
                    # shapes are read off the channel's Shorts and know
                    # nothing about THIS film's argument. For Noah they would
                    # also have produced "Noah: The Part Nobody Can Explain",
                    # which is the last film's title with a word swapped.
                    "title_candidates": (
                        titles["candidates"] if titles else
                        [shape.format(entity=candidate["entity"])
                         for shape in TITLE_SHAPES]),
                    **({"title_rule": {k: titles[k] for k in titles
                                       if k != "candidates"}}
                       if titles else {}),
                })
            if len(briefs) >= args.top:
                break
    return briefs


def _finish(args, briefs, excluded, source, ledger, shared_state, published,
            projects, youtube_check, done, fresh_count=None) -> int:
    """Everything that happens once the briefs exist, whichever source made
    them: the collision tripwire, the output file, the pick history and the
    readable briefs."""
    from already_covered import slug_of

    # A FRESH RUN MUST NEVER ENTER A PROJECT DIRECTORY THAT ALREADY EXISTS.
    # Stage reuse reads whatever checkpoints it finds there, so a colliding
    # slug does not start a film — it silently resumes a different one. That
    # is how 2026-11-20 ended with nothing: research was skipped as "already
    # finished" and the angle gate judged a brief written the week before,
    # exiting 1 where only a 3 would have taken the next topic.
    #
    # Every defence above should make this unreachable, which is the point:
    # it is a tripwire, so it REFUSES and names the collision rather than
    # dropping the brief and leaving the run looking merely unlucky.
    collisions = [(brief["entity"], projects[slug_of(brief["entity"])])
                  for brief in briefs
                  if slug_of(brief["entity"]) in projects]
    if collisions:
        for entity, where in collisions:
            print(f"   COLLISION: {entity} -> {where}")
        sys.exit("refusing to offer a topic whose project directory already "
                 "exists — a fresh run would reuse another film's "
                 "checkpoints: "
                 + "; ".join(f"{e} ({w})" for e, w in collisions))

    out = Path(args.out) if args.out else ROOT / "artifacts" / "topic_briefs.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "generated": datetime.now(timezone.utc).isoformat(),
        # WHICH SOURCE CHOSE THIS. A backlog brief and a Shorts-ledger brief
        # are different objects — one carries a median-views figure that
        # means something and one does not — and every later reader, the
        # research stage included, branches on this.
        "source": source,
        "ledger_size": len(ledger),
        "clusters_considered": fresh_count,
        "min_assets_per_entity": MIN_ASSETS_PER_ENTITY,
        "entities_checked": ENTITIES_CHECKED,
        # What the exclusions were, and whether the channel-side check ran.
        # A brief that was chosen while the YouTube check was down is a
        # different object from one that passed it, and the difference has
        # to survive into the file or nobody can tell them apart later.
        "published_ledger": str(shared_state.published_path()),
        "youtube_check": youtube_check,
        "excluded": excluded,
        "briefs": briefs,
    }, indent=1) + "\n")

    # The pick history, outside every branch. A RECORD, NOT A GATE — see
    # lib/shared_state.py. It exists because "what did the picker choose on
    # which commit in which tree" was unanswerable while this bug was being
    # diagnosed, and the answer had to be reconstructed from a stale
    # topic_briefs.json that the next run would have overwritten.
    if briefs:
        try:
            shared_state.record_pick(
                briefs[0]["entity"], slug_of(briefs[0]["entity"]),
                repo=str(ROOT),
                branch=subprocess.run(
                    ["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"],
                    capture_output=True, text=True).stdout.strip() or None,
                head=subprocess.run(
                    ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                    capture_output=True, text=True).stdout.strip() or None,
                median_views=briefs[0].get("median_views"),
                runners_up=[b["entity"] for b in briefs[1:]],
                youtube_check_ok=bool(youtube_check.get("ok")),
                ledger_films=len(shared_state.published_films(published)))
            print(f"   pick recorded ({source})")
        except Exception as error:
            # A history that cannot be written must not stop a film.
            print(f"   (pick history not recorded: {str(error)[:120]})")
    written = [write_brief(b, ROOT / "reports" / "briefs") for b in briefs
               if b.get("angle")]
    def shown(path: Path) -> str:
        """Relative inside the repo, absolute outside it.

        `--out` is a documented flag and `relative_to` RAISES on a path that
        is not under ROOT, so every use of it outside the tree crashed the
        picker after all of its work was already written to disk.
        """
        try:
            return str(path.relative_to(ROOT))
        except ValueError:
            return str(path)

    print(f"\n{len(briefs)} briefs -> {shown(out)}")
    for path in written:
        print(f"   {shown(path)}")
    return 0 if briefs else 1


if __name__ == "__main__":
    raise SystemExit(main())
