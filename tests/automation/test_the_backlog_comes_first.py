"""The curated backlog is the picker's first source; the ledger is the fallback.

WHAT THE SHORTS LEDGER IS GOOD FOR, AND WHAT IT IS NOT. 500 posts of measured
audience response is the only evidence this channel has about what people turn
up for — and it is evidence about SHORTS. A twenty-minute documentary is a
different object, and no amount of view counts can tell a subject with one
disputed thread from a subject with ten. Clustering by capitalised phrase also
invents topics: "Million Years", "Found", "Pond", "Build".

THE BACKLOG ANSWERS THE QUESTION THE LEDGER CANNOT: is there a hidden angle,
is it deeply sourced, is it uncovered, and are there free pictures. Twenty
topics, scored by hand on those four, taken in rank order.

THE OWNER'S TWO TEST CASES, 2026-12-17, which are the first two tests below:

    with the backlog present          -> The Shapira Scrolls
    with Shapira already in projects/ -> Kaspar Hauser

TWO TOPICS STAY IN THE FILE AND ARE PASSED OVER, both for ad-limitation risk:
the Reichstag fire (rank 4, Nazi imagery) and the Secret Gospel of Mark
(rank 6). Deleting them would lose the reason with the topic.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

import backlog as B  # noqa: E402

PICKER = (ROOT / "scripts" / "pick_topic.py").read_text()
RUNNER = (ROOT / "scripts" / "run_weekly.sh").read_text()


def never_ineligible(title, **kw):
    return None


@pytest.fixture(scope="module")
def real():
    pack = B.read_backlog()
    if pack.get("missing"):
        pytest.skip(f"no backlog at {pack['missing']}")
    return pack


class TestTheOwnersTwoCases:
    def test_fridays_pick_is_the_shapira_scrolls(self, real):
        takeable, _ = B.eligible(real, never_ineligible)
        assert takeable[0]["title"] == "The Shapira Scrolls"
        assert takeable[0]["rank"] == 1

    def test_with_shapira_in_projects_it_is_kaspar_hauser(self, real):
        """The control. `projects/<slug>` in ANY worktree is one of the four
        defences, and it runs over a backlog pick exactly as it runs over a
        cluster — which is the thing that was bypassed in November and cost
        a week."""
        def made_shapira(title, **kw):
            if "Shapira" in title:
                return "projects/the-shapira-scrolls/ already exists"
            return None

        takeable, passed = B.eligible(real, made_shapira)
        assert takeable[0]["title"] == "Kaspar Hauser"
        assert any("Shapira" in row["entity"] for row in passed)


class TestSkipWithAReason:
    def test_both_skipped_topics_are_still_in_the_file(self, real):
        titles = [t["title"] for t in B.topics(real)]
        assert "The Reichstag fire" in titles
        assert "The Secret Gospel of Mark" in titles

    def test_the_picker_passes_over_them(self, real):
        takeable, passed = B.eligible(real, never_ineligible)
        taken = [t["title"] for t in takeable]
        assert "The Reichstag fire" not in taken
        assert "The Secret Gospel of Mark" not in taken
        why = {row["entity"]: row["why"] for row in passed}
        assert "ad risk" in why["The Reichstag fire"]
        assert "ad-limitation risk" in why["The Secret Gospel of Mark"]

    def test_a_skip_without_a_reason_still_says_so(self):
        """A skip whose reason was lost is reported as one, not silently."""
        _, passed = B.eligible({"topics": [{"rank": 1, "title": "X",
                                            "skip": True}]},
                               never_ineligible)
        assert passed[0]["why"] == "skip: no reason recorded"

    def test_eighteen_of_twenty_are_takeable(self, real):
        takeable, passed = B.eligible(real, never_ineligible)
        assert (len(takeable), len(passed)) == (18, 2)


class TestRankOrder:
    def test_topics_come_out_in_rank_order(self, real):
        ranks = [t["rank"] for t in B.topics(real)]
        assert ranks == sorted(ranks) == list(range(1, 21))

    def test_a_row_with_no_rank_goes_last_rather_than_first(self):
        """A missing rank sorting to 0 would make the least-known topic the
        film of the week."""
        got = B.topics({"topics": [{"title": "no rank"},
                                   {"title": "one", "rank": 1}]})
        assert [t["title"] for t in got] == ["one", "no rank"]


class TestTheBriefItBuilds:
    def test_it_carries_the_pack_the_research_stage_seeds_from(self, real):
        brief = B.as_brief(B.topics(real)[0])
        pack = brief["backlog_pack"]
        assert pack["whats_disputed"]
        assert len(pack["sources"]) >= 3
        assert all(s.get("url", "").startswith("http")
                   for s in pack["sources"])
        assert brief["source"] == "backlog"

    def test_the_angle_says_the_pack_is_a_starting_point(self, real):
        """A claim copied out of `whats_disputed` with the pack cited as its
        source is not a sourced claim; it is a claim about the pack."""
        brief = B.as_brief(B.topics(real)[0])
        claim = brief["angle"]["claim"]
        assert "STARTING POINTS" in claim
        assert "still fetched" in claim
        assert "angle gate still judges" in claim

    def test_there_is_no_median_views_standing_in_for_nothing(self, real):
        """A brief reporting 0 views reads as a subject the audience ignored,
        which is the opposite of what a rank-1 backlog entry means."""
        brief = B.as_brief(B.topics(real)[0])
        assert "median_views" not in brief
        assert "shorts" not in brief


class TestThinImagery:
    @pytest.mark.parametrize("rating,thin", [
        ("Excellent", False), ("Good", False), ("excellent", False),
        ("Fair", True), ("Poor", True), ("", True), ("unheard-of", True)])
    def test_only_excellent_and_good_are_not_thin(self, rating, thin):
        """AN UNKNOWN RATING IS THIN. The routing exists so a thin-imagery
        film gets pictures instead of text; guessing "fine" on a rating this
        does not recognise gets that exactly backwards."""
        assert B.thin_imagery({"imagery": {"rating": rating}}) is thin

    def test_the_hammarskjold_crash_is_thin(self, real):
        """The owner's example: rated Poor, and the reason the illustration
        class exists."""
        crash = [t for t in B.topics(real)
                 if "Hammarskj" in t["title"]][0]
        assert crash["imagery"]["rating"] == "Poor"
        assert B.thin_imagery(B.as_brief(crash)) is True


class TestTheFallback:
    def test_a_missing_backlog_is_not_an_error(self, tmp_path):
        """It is how this channel ran for seven films."""
        got = B.read_backlog(tmp_path / "nothing.json")
        assert got["topics"] == []
        assert "nothing.json" in got["missing"]

    def test_a_broken_backlog_raises_rather_than_falling_back(self, tmp_path):
        """Silently reverting to the ledger would hide a typo in the one
        file that decides what gets made."""
        bad = tmp_path / "backlog.json"
        bad.write_text("{not json")
        with pytest.raises(json.JSONDecodeError):
            B.read_backlog(bad)

    def test_the_picker_only_falls_back_when_nothing_is_eligible(self):
        assert "if not briefs:" in PICKER
        where = PICKER.index("if not briefs:")
        assert "_from_the_shorts_ledger" in PICKER[where:where + 400]
        assert "nothing eligible" in PICKER[where:where + 400]

    def test_the_ledger_is_not_read_at_all_on_a_backlog_run(self):
        """It is an SSH read of a file on the droplet. A Friday night should
        not depend on it when the answer is already on disk."""
        main = PICKER[PICKER.index("\ndef main("):
                      PICKER.index("def _from_the_shorts_ledger")]
        assert "read_ledger()" not in main
        assert "read_ledger()" in PICKER  # still there, in the fallback

    def test_the_two_sources_are_never_mixed_in_one_run(self):
        """A brief would then carry a median-views figure that means
        something beside one that does not."""
        assert "NOT topped up from the ledger" in PICKER

    def test_the_output_says_which_source_chose_the_film(self):
        assert '"source": source,' in PICKER


class TestTheDefencesStillRun:
    @pytest.mark.parametrize("defence", ["made", "banned", "projects",
                                         "covered", "made_slugs"])
    def test_every_defence_is_passed_to_the_backlog_filter(self, defence):
        where = PICKER.index("takeable, passed_over = backlog_lib.eligible(")
        assert f"{defence}=" in PICKER[where:where + 320], (
            f"{defence} is not applied to a backlog pick")

    def test_the_collision_tripwire_still_runs_on_a_backlog_brief(self):
        """It is reached through _finish, whichever source made the brief."""
        finish = PICKER[PICKER.index("def _finish("):]
        assert "COLLISION" in finish
        assert "refusing to offer a topic" in finish


class TestTheRunnerAndTheExtractor:
    def test_the_research_prompt_knows_about_the_pack(self):
        assert "backlog_pack" in RUNNER
        assert "STARTING POINTS AND NOTHING MORE" in RUNNER
        assert "floor of" in RUNNER

    def test_the_owner_override_still_wins(self):
        """`--brief <file>` skips the picker entirely, backlog and all."""
        assert 'if [[ -z "$BRIEF" ]]; then' in RUNNER
        where = RUNNER.index('if [[ -z "$BRIEF" ]]; then')
        assert "pick_topic.py" in RUNNER[where:where + 400]

    def test_the_extractor_is_in_the_repo(self):
        script = ROOT / "scripts" / "build_backlog.py"
        assert script.exists(), (
            "the backlog was extracted by a script in a scratch directory, "
            "which is a generator that is not in git")
        text = script.read_text()
        assert "never eval" in text or "rather than\nbeing eval" in text

    def test_the_source_page_is_in_the_repo(self):
        assert (ROOT / "docs" / "topic_shortlist_2026-12.html").exists()
        assert "topic_shortlist_2026-12.html" in (
            ROOT / "scripts" / "build_backlog.py").read_text()

    def test_the_rank_is_computed_because_the_page_gets_it_wrong(self):
        """The page's own export maps both `Rank` and `Risk` to `x.r`, which
        is the risk string, so the rank it prints is not a rank."""
        text = (ROOT / "scripts" / "build_backlog.py").read_text()
        assert "RANK IS NOT IN THE FILE" in text
        assert "rows.sort(" in text
