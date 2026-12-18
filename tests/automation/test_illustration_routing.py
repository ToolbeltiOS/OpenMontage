"""An unfilled sourced slot becomes a picture, not a text card.

WHAT THIS REPLACES. A `still` slot says what picture the film needs. When the
assets stage comes back with nothing freely licensed, the honest options were
a text card or a still of something else — and run #1 came back with a third
of its slots as text cards and schematics, which is a slideshow with
narration over it. The 2026-12-17 Petra rehearsal left TEN slots unfilled and
the illustration gate reported "no illustration cuts in this film".

THE OWNER'S RULING, 2026-12-17: route those slots to the illustration class
instead, up to twenty per film, so a thin-imagery topic like Hammarskjöld —
rated Poor in the backlog — gets pictures rather than text.

THE OWNER'S TEST CASE, which is TestTheOwnersCase below: a film with 40
unfilled sourced slots gets 20 illustration slots and 20 authored, in planner
priority order.

THE PRIORITY ORDER, and why each term:

  1. HERO MOMENTS. A text card on the one shot an act is built around is the
     film apologising.
  2. TIME ON SCREEN. Nine seconds of a text card is nine seconds of reading.
  3. CARRIES-THE-SENTENCE. A slot with a claim behind it is a picture the
     narration is pointing at; a card can only describe it.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

import illustration_routing as R  # noqa: E402
import illustration_spec as S  # noqa: E402

DIRECTOR = (ROOT / "skills" / "pipelines" / "narrated-documentary"
            / "scene-director.md").read_text()
RUNNER = (ROOT / "scripts" / "run_weekly.sh").read_text()


def slot(sid, **kw):
    base = {"slot_id": sid, "treatment": "still", "needs_authoring": True,
            "target_hold_seconds": 5.0}
    base.update(kw)
    return base


class TestTheOwnersCase:
    """40 unfilled sourced slots -> 20 illustration, 20 authored."""

    @pytest.fixture
    def forty(self):
        # Descending holds, so priority order is knowable by eye: s00 holds
        # longest. Three heroes scattered through, to prove hero beats hold.
        return [slot(f"s{n:02d}", target_hold_seconds=40 - n,
                     hero=n in (12, 25, 38),
                     claim_refs=["c1"] if n % 2 else [])
                for n in range(40)]

    def test_twenty_and_twenty(self, forty):
        got = R.route(forty)
        assert got["candidates"] == 40
        assert len(got["illustration"]) == 20
        assert len(got["authored_card"]) == 20
        assert got["cap_bit"] is True

    def test_the_heroes_come_first_whatever_they_hold(self, forty):
        """s38 holds 2 seconds and is third in the film's priority, because
        it is the shot its act is built around."""
        got = R.route(forty)
        assert got["illustration"][:3] == ["s12", "s25", "s38"]

    def test_then_strictly_by_time_on_screen(self, forty):
        got = R.route(forty)
        rest = got["illustration"][3:]
        # s12 is a hero and is already above; the rest fall by hold.
        assert rest == [f"s{n:02d}" for n in range(0, 18) if n != 12]
        assert len(rest) == 17

    def test_nothing_is_lost_only_moved(self, forty):
        got = R.route(forty)
        assert sorted(got["illustration"] + got["authored_card"]) == \
            sorted(s["slot_id"] for s in forty)

    def test_the_cap_is_the_owners_twenty(self):
        assert R.PER_FILM_CAP == 20
        assert "PER_FILM_CAP" in DIRECTOR
        assert "**20 per film**" in DIRECTOR


class TestWhatIsACandidate:
    def test_an_unfilled_sourced_slot_is(self):
        ok, why = R.candidate(slot("a"))
        assert ok and "recorded it unfilled" in why

    def test_an_unfilled_reason_counts_as_well_as_needs_authoring(self):
        ok, _ = R.candidate(slot("a", needs_authoring=False,
                                 unfilled_reason="nothing on commons"))
        assert ok

    def test_a_graphic_is_not_unfilled_it_is_finished(self):
        """A schematic, a timeline, a stat card — none was ever going to
        hold a photograph, so the archive did not refuse it."""
        ok, why = R.candidate(slot("a", treatment="graphic"))
        assert not ok and "not a sourced slot" in why

    def test_a_filled_slot_is_never_a_candidate(self):
        ok, why = R.candidate(slot("a", needs_authoring=False,
                                   path="assets/x.jpg"))
        assert not ok and "filled it" in why

    def test_a_filled_slot_is_not_a_candidate_even_on_a_thin_film(self):
        """THE NEGATIVE PROOF for the backlog trigger. "The pack says the
        pictures are thin" must never take a picture off the screen that the
        assets stage actually found."""
        ok, why = R.candidate(slot("a", needs_authoring=False,
                                   asset_id="cc0-1234"), thin_imagery=True)
        assert not ok and "filled it" in why

    @pytest.mark.parametrize("tag", ["evidence", "stills_of_record"])
    def test_an_evidence_slot_is_refused_at_any_priority(self, tag):
        """Refusal 1 is asked BEFORE the order is. A hero slot holding for
        twelve seconds and carrying three claims still gets a card if the
        picture there IS the argument."""
        ok, why = R.candidate(slot("a", hero=True, target_hold_seconds=12,
                                   claim_id="c9", slot_type=tag))
        assert not ok
        assert "inventing" in why
        got = R.route([slot("a", hero=True, slot_type=tag), slot("b")])
        assert got["illustration"] == ["b"]
        assert any(r["slot_id"] == "a" for r in got["not_a_candidate"])


class TestTheTwoWaysToKnow:
    def test_unknown_fill_is_not_a_candidate_on_an_ordinary_film(self):
        ok, why = R.candidate(slot("a", needs_authoring=False))
        assert not ok and "does not rate the imagery thin" in why

    def test_unknown_fill_is_a_candidate_when_the_pack_says_thin(self):
        """The Hammarskjöld case: rated Poor before a line is written."""
        ok, why = R.candidate(slot("a", needs_authoring=False),
                              thin_imagery=True)
        assert ok and "rates the imagery thin" in why

    def test_the_flag_reaches_the_routing_and_is_recorded(self):
        got = R.route([slot("a", needs_authoring=False)], thin_imagery=True)
        assert got["thin_imagery"] is True
        assert got["illustration"] == ["a"]


class TestTheRecordItLeaves:
    def test_it_says_whether_the_cap_bit(self):
        """A film where the cap bit and a film where nothing was unfilled
        both end with no overflow only in the second case, and the
        difference matters when somebody asks why a card is on screen."""
        assert R.route([slot("a")])["cap_bit"] is False
        assert R.route([slot(f"s{n}") for n in range(25)])["cap_bit"] is True

    def test_each_chosen_slot_says_what_chose_it(self):
        got = R.route([slot("a", hero=True, claim_id="c1")])
        row = got["why_chosen"][0]
        assert row == {"slot_id": "a", "why": row["why"], "hero": True,
                       "hold_seconds": 5.0, "carries": True}

    def test_each_rejected_slot_says_why(self):
        got = R.route([slot("a", treatment="graphic")])
        assert got["not_a_candidate"][0]["slot_id"] == "a"
        assert got["not_a_candidate"][0]["why"]


class TestTheHouseStyle:
    """Monochrome or two-tone, engraving or ink wash, period-appropriate,
    no text in the image — owner's ruling 2026-12-17."""

    def test_there_are_two_hands_and_both_are_monochrome(self):
        assert set(S.STYLES) == {"engraving", "ink_wash"}
        assert "monochrome" in S.STYLES["engraving"]
        assert "two-tone" in S.STYLES["ink_wash"]
        assert "no colour" in S.STYLES["engraving"]
        assert "no colour" in S.STYLES["ink_wash"]

    def test_the_style_is_no_longer_pinned_to_one_century(self):
        """It said "nineteenth-century steel engraving", which is the wrong
        hand for a scene in the Han dynasty or in second-century Arabia."""
        assert "nineteenth-century" not in S.STYLES["engraving"]

    def test_an_unknown_style_falls_back_rather_than_raising(self):
        """A typo in a slot must not stop a film at the render, and every
        style here is monochrome, so the worst a fallback does is draw the
        right thing in the wrong century's hand."""
        assert S.style_prompt("nonsense") == S.STYLES[S.DEFAULT_STYLE]
        assert S.style_prompt(None) == S.STYLES[S.DEFAULT_STYLE]
        assert S.style_prompt(" Ink_Wash ") == S.STYLES["ink_wash"]

    def test_the_period_goes_in_the_prompt_not_the_style(self):
        got = S.full_prompt("A traveller before the Khazneh",
                            "ink_wash", "second-century Nabataea")
        assert "second-century Nabataea" in got
        assert "nothing later" in got
        assert S.STYLES["ink_wash"] in got
        assert "second-century" not in S.STYLES["ink_wash"]

    def test_no_text_in_the_image(self):
        for word in ("text", "watermark", "signature", "logo"):
            assert word in S.NEGATIVE_PROMPT
        assert "THE HOUSE STYLE IS NOT YOURS TO WRITE" in DIRECTOR

    def test_the_director_says_not_to_write_the_style(self):
        assert "asks for colour, for" in DIRECTOR
        assert "props.period" in DIRECTOR
        assert "props.style" in DIRECTOR


class TestTheRefusalThatChanged:
    def test_a_real_person_may_now_be_a_labelled_impression(self):
        assert "Not a person who existed" not in DIRECTOR
        assert "A real historical person" in DIRECTOR
        assert "artist's impression" in DIRECTOR

    def test_the_three_things_it_is_still_never(self):
        assert "Never as a likeness claim" in DIRECTOR
        assert "Never as evidence" in DIRECTOR
        assert "Never where a real portrait exists" in DIRECTOR

    def test_the_other_two_refusals_stand(self):
        assert "Not evidence, and not a still of record" in DIRECTOR
        assert "Not a substitute for a still you could have sourced" in DIRECTOR
        assert S.FORBIDDEN_TAGS == ("evidence", "stills_of_record")

    def test_it_says_why_the_old_rule_was_wrong(self):
        """A film about Kaspar Hauser or Dag Hammarskjöld could show
        everything except the person it was about."""
        assert "Kaspar Hauser" in DIRECTOR
        assert "2026-12-17" in DIRECTOR


class TestTheStaleSentence:
    def test_the_gate_is_no_longer_said_to_be_the_script_gate(self):
        assert "The script\ngate shows each illustration" not in DIRECTOR
        assert "illustration_gate.py" in DIRECTOR

    def test_it_says_the_gate_never_blocks(self):
        assert "NEVER\nBLOCKS" in DIRECTOR or "NEVER BLOCKS" in DIRECTOR
        assert "misses Monday" in DIRECTOR

    def test_the_gate_really_is_a_step_of_its_own(self):
        assert "illustration_gate.py" in RUNNER
        assert RUNNER.index("illustration_gate.py") > RUNNER.index(
            "pipeline_stage edit ")


class TestItRunsAsAStep:
    def test_the_runner_routes_between_assets_and_edit(self):
        assert "runner_step route_illustrations nonfatal" in RUNNER
        assert (RUNNER.index("pipeline_stage assets ")
                < RUNNER.index("runner_step route_illustrations")
                < RUNNER.index("pipeline_stage edit "))

    def test_it_is_not_fatal(self):
        """No routing means every unfilled slot gets the authored card it
        would have got before this existed."""
        where = RUNNER.index("runner_step route_illustrations")
        assert "nonfatal" in RUNNER[where:where + 48]
        assert "falls back to an authored card" in RUNNER[where:where + 600]

    def test_the_edit_stage_is_told_not_to_re_derive_it(self):
        assert "illustration_routing.json" in RUNNER
        assert "Do not re-derive the order" in RUNNER

    def test_the_step_reads_both_scene_plan_shapes(self):
        """A KeyError here is a film that silently gets no illustrations."""
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "route_illustrations", ROOT / "scripts" / "route_illustrations.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        assert mod.slots_of({"metadata": {"slots": [{"slot_id": "a"}]}}) == \
            [{"slot_id": "a"}]
        assert mod.slots_of({"scenes": [{"slots": [{"slot_id": "b"}]}]}) == \
            [{"slot_id": "b"}]
        assert mod.slots_of({}) == []


class TestTheRealRehearsalPlan:
    def test_petras_ten_text_cards_would_have_been_pictures(self):
        """THE CONTROL IS A REAL FILM. The 2026-12-17 rehearsal left ten
        slots unfilled and its illustration gate reported "no illustration
        cuts in this film — nothing to approve"."""
        plan = (ROOT / "tests" / "fixtures" / "petra_scene_plan.json")
        if not plan.exists():
            pytest.skip("the Petra scene plan fixture is not in this tree")
        slots = (json.loads(plan.read_text())["metadata"]["slots"])
        got = R.route(slots)
        assert got["candidates"] == 10
        assert len(got["illustration"]) == 10
        assert got["cap_bit"] is False
        # Longest hold first, since none of the ten is a hero slot.
        assert got["illustration"][0] == "act5_s150"
