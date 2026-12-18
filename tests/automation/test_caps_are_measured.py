"""A cap is a runaway stop, not a budget — and it is derived, not written.

THE AUDIT, 2026-12-17. Measured against what actually completed, three of
five stages finished AT OR OVER their cap:

    research    44 turns on a cap of 40      subtype success
    proposal    29 on 25                     subtype success
    scene_plan  55 on 55                     subtype success, exactly at it
    edit        82 on 81                     subtype error_max_turns — killed

That is not a runaway stop; that is a budget, and it cost five cap raises by
hand across three films (TURNS_EDIT 30 -> 60 -> 81) plus one film stalled
nineteen days behind a script stage that was converging when the wall cap
took it.

THE RULE, as revised by the owner later the same day:

    turns   2 x the largest CLI turn count measured
    wall    2 x the longest COMPLETED run, never below the cap already in
            force, UNTIL the stage has three completed samples — then
            1.5 x the largest of those, with no floor

The two phases are the whole point, and the tests below are built around the
transition: a stage with one or two samples may only have its cap RAISED,
and a stage with three may have it lowered to what those three took.

TWO THINGS ARE EXPLICIT IN lib/stage_caps.py rather than in the sentence: a
run killed AT the turn cap counts as at-least-that-many turns, and the floor
is applied to TURN caps as well as wall caps. The second is an extension and
is marked as one — see the assets stage, measured for the first time in the
2026-12-17 rehearsal at 43 CLI turns, where 2 x 43 would have LOWERED a
carried-forward cap of 90 on the strength of one sample.

WHY THE RECORD IS A FILE. A number in a shell script can be changed by
anyone with an opinion. A number derived from config/stage_caps.json cannot
be changed without changing the record of what it was measured from, and
these tests refuse the two from disagreeing.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

import stage_caps as S  # noqa: E402

RUNNER = (ROOT / "scripts" / "run_weekly.sh").read_text()
RECORD = json.loads((ROOT / "config" / "stage_caps.json").read_text())
STAGES = RECORD["stages"]


class TestEveryCapIsDerived:
    @pytest.mark.parametrize("stage", sorted(STAGES))
    def test_the_shell_default_equals_the_derivation(self, stage):
        caps = S.derive()[stage]
        key = stage.upper()
        assert f'TURNS_{key}="${{TURNS_{key}:-{caps["turns"]}}}"' in RUNNER, (
            f"TURNS_{key} is not the derived {caps['turns']}")
        if caps["wall_min"]:
            assert (f'WALL_{key}="${{WALL_{key}:-{caps["wall_min"]}}}"'
                    in RUNNER), (
                f"WALL_{key} is not the derived {caps['wall_min']}")

    @pytest.mark.parametrize("stage", sorted(STAGES))
    def test_the_measurement_says_where_it_came_from(self, stage):
        entry = STAGES[stage]
        assert entry.get("turns_source"), f"{stage} has no turns_source"
        for sample in entry.get("wall_samples_min") or []:
            assert sample.get("source"), (
                f"{stage} has a wall sample with no source: {sample}")

    def test_the_multipliers_are_the_ones_that_were_asked_for(self):
        assert S.TURNS_FACTOR == 2.0
        assert S.WALL_FACTOR_PROVISIONAL == 2.0
        assert S.WALL_FACTOR_SETTLED == 1.5
        assert S.SAMPLES_FOR_CONFIDENCE == 3

    def test_every_stage_that_runs_a_model_now_has_a_wall_cap(self):
        """`notes` was the one exception, because it edits one file. The
        rehearsal measured it at 52 seconds and gave it a 5-minute stop: a
        notes stage that hangs holds the whole film behind the script gate."""
        for stage in STAGES:
            assert S.derive()[stage]["wall_min"] > 0, f"{stage} is uncapped"
        assert 'WALL_NOTES="${WALL_NOTES:-5}"' in RUNNER


class TestNoCapIsBelowSomethingAlreadySeen:
    """The failure mode of applying the rule naively."""

    @pytest.mark.parametrize("stage", sorted(STAGES))
    def test_the_turn_cap_clears_every_turn_count_on_record(self, stage):
        entry, caps = STAGES[stage], S.derive()[stage]
        for field in ("turns_measured", "killed_at_turns"):
            seen = entry.get(field)
            if seen:
                assert caps["turns"] > seen, (
                    f"{stage}: a cap of {caps['turns']} is not above the "
                    f"{seen} turns already on record for {field}")

    @pytest.mark.parametrize("stage", sorted(STAGES))
    def test_the_wall_cap_clears_every_completed_run(self, stage):
        entry, caps = STAGES[stage], S.derive()[stage]
        for sample in entry.get("wall_samples_min") or []:
            assert caps["wall_min"] > sample["minutes"], (
                f"{stage}: a {caps['wall_min']}-minute cap would have killed "
                f"its own {sample['minutes']}-minute completed run")

    @pytest.mark.parametrize("stage", sorted(STAGES))
    def test_a_provisional_cap_never_falls(self, stage):
        """Under three samples, the cap may only be raised. This is the
        floor, and it is what keeps a runaway stop from becoming a budget
        again the first time a stage has a quick week."""
        entry, caps = STAGES[stage], S.derive()[stage]
        if len(entry.get("wall_samples_min") or []) >= S.SAMPLES_FOR_CONFIDENCE:
            return
        previous = (entry.get("previous_cap") or {}).get("wall_min") or 0
        assert caps["wall_min"] >= previous, (
            f"{stage}: {caps['wall_min']} is below the {previous} in force, "
            f"on {len(entry.get('wall_samples_min') or [])} sample(s)")

    def test_the_floor_holds_the_assets_turn_cap_at_ninety(self):
        """THE CASE THE EXTENSION IS FOR. The 2026-12-17 rehearsal is the
        first assets stage that ever left a usable turn figure: 43. Two
        times 43 is 86, which would have LOWERED the 90 it was carrying, on
        one sample, for the stage that has died more often than any other."""
        assert STAGES["assets"]["turns_measured"] == 43
        assert STAGES["assets"]["previous_cap"]["turns"] == 90
        assert S.derive()["assets"]["turns"] == 90
        assert "the_floor_is_applied_to_turns_too" in RECORD["rule"]

    def test_the_edit_stage_clears_the_run_that_finished(self):
        """159 CLI turns on 2026-12-17, the largest completion on record;
        132 before that; killed at 82 three times and at 61 once."""
        assert STAGES["edit"]["turns_measured"] == 159
        assert STAGES["edit"]["killed_at_turns"] == 82
        assert S.derive()["edit"]["turns"] == 318


class TestTheSettledPhase:
    """Three samples is the only thing that lets a cap come down."""

    def test_assets_is_the_only_settled_stage(self):
        settled = [s for s, e in STAGES.items()
                   if len(e.get("wall_samples_min") or [])
                   >= S.SAMPLES_FOR_CONFIDENCE]
        assert settled == ["assets"]
        assert S.derive()["assets"]["wall_min"] == 115  # 1.5 x 74m32s

    def test_the_third_sample_is_what_changes_the_factor(self):
        """The control. The same two samples, plus one more, and the rule
        moves from 2x-with-a-floor to 1.5x-with-none."""
        two = {"wall_samples_min": [{"minutes": 10, "source": "a"},
                                    {"minutes": 20, "source": "b"}],
               "previous_cap": {"wall_min": 0}}
        assert S.wall_for(two)["wall_min"] == 40          # 2.0 x 20
        three = dict(two, wall_samples_min=two["wall_samples_min"]
                     + [{"minutes": 20, "source": "c"}])
        assert S.wall_for(three)["wall_min"] == 30        # 1.5 x 20

    def test_a_settled_cap_is_allowed_below_the_one_in_force(self):
        """THE NEGATIVE PROOF for the floor being dropped at three samples.
        A stage carrying a 90-minute cap that has now finished three times
        inside 20 minutes gets 30, not 90 — which is the entire reason for
        having a second phase."""
        got = S.wall_for({"wall_samples_min": [{"minutes": 18, "source": "a"},
                                               {"minutes": 19, "source": "b"},
                                               {"minutes": 20, "source": "c"}],
                          "previous_cap": {"wall_min": 90}})
        assert got["wall_min"] == 30
        assert got["phase"].startswith("settled")

    def test_two_samples_cannot_tighten_the_same_cap(self):
        """The same stage one sample earlier keeps its 90."""
        got = S.wall_for({"wall_samples_min": [{"minutes": 18, "source": "a"},
                                               {"minutes": 20, "source": "b"}],
                          "previous_cap": {"wall_min": 90}})
        assert got["wall_min"] == 90
        assert "floored at the 90m already in force" in got["phase"]


class TestTheUnitTrap:
    """The mistake that would double every cap again."""

    def test_the_record_says_which_counter_the_caps_are_in(self):
        assert "num_turns" in RECORD["the_unit_trap"]
        assert "transcript" in RECORD["the_unit_trap"]

    def test_it_names_the_line_that_prints_the_other_counter(self):
        """THE NEAR MISS, the morning after the rehearsal. The run log reads
        "edit, 36m58s wall, 339 turns" for a stage whose num_turns was 159
        against a cap of 264. A cap of 678 was two minutes from being
        derived from that line."""
        assert "339 turns" in RECORD["the_unit_trap"]
        assert "159" in RECORD["the_unit_trap"]
        assert "against the cap" in (
            ROOT / "scripts" / "stage_usage.py").read_text(), (
            "the usage line must name both counters when they disagree")

    def test_it_names_the_resumed_stage_whose_record_is_unusable(self):
        """The 2026-12-16 assets record says num_turns 1 over 7.4 seconds for
        a stage the runner clocked at 21m31s: `num_turns` describes the LAST
        invocation, and that stage resumed after a usage limit. The WALL
        figures are the runner's own clock, which survives a resume."""
        assert "21m31s" in RECORD["the_unit_trap"]
        assert "RUNNER" in RECORD["the_unit_trap"]

    def test_a_converted_figure_says_it_is_converted(self):
        """The script stage's 86 is 147 transcript turns at the observed
        1.7 ratio — the one figure here that is not read directly, and it
        still stands because the rehearsal's real completion was smaller."""
        assert STAGES["script"].get("turns_converted") is True
        assert "147 TRANSCRIPT turns" in STAGES["script"]["turns_source"]
        assert "79 CLI turns" in STAGES["script"]["turns_source"]

    def test_the_record_says_it_was_rebuilt_from_the_older_table(self):
        """THE MISTAKE THIS FILE ALMOST SHIPPED WITH. A first version read
        only the 2026-11-27 and 2026-12-16 records and so understated
        research (44 rather than 68) and edit (82 rather than 132), and
        called the script stage unmeasured when three of its runs had
        completed. The older measurements were sitting in run_weekly.sh as a
        comment and were being read as prose."""
        where = RECORD["where_the_figures_come_from"]
        assert "2026-11-24" in where
        assert "FIRST VERSION OF THIS FILE" in where

    def test_the_other_worktrees_log_is_excluded_and_says_so(self):
        """OpenMontage/logs/2026-10-30 holds a 13h58m script row from the
        pre-cap pipeline. Folded in, it would set the script wall cap to
        1,680 minutes."""
        assert "2026-10-30" in RECORD["where_the_figures_come_from"]
        assert "EXCLUDED" in RECORD["where_the_figures_come_from"]


class TestTheArithmetic:
    def test_a_completed_run_doubles(self):
        assert S.derive_one("x", {"turns_measured": 50})["turns"] == 100

    def test_a_killed_run_is_a_floor_not_a_maximum(self):
        assert S.derive_one("x", {"turns_measured": 10,
                                  "killed_at_turns": 81})["turns"] == 162

    def test_a_wall_rounds_up_to_the_next_five(self):
        one = lambda m: S.wall_for({"wall_samples_min":  # noqa: E731
                                    [{"minutes": m, "source": "s"}]})
        assert one(21.8)["wall_min"] == 45    # 2 x 21.8 = 43.6 -> 45
        assert one(12.4)["wall_min"] == 25    # 2 x 12.4 = 24.8 -> 25
        assert one(0.87)["wall_min"] == 5     # 2 x 0.87 = 1.74 -> 5

    def test_nothing_measured_means_nothing_derived(self):
        assert S.derive_one("unknown-stage", {})["turns"] == 0
        assert S.wall_for({})["wall_min"] == 0
        assert S.wall_for({})["samples"] == 0

    def test_a_stage_with_no_sample_keeps_what_it_had(self):
        got = S.wall_for({"previous_cap": {"wall_min": 60}})
        assert got["wall_min"] == 60
        assert "carried forward" in got["phase"]

    def test_the_killed_at_wall_figure_is_evidence_not_an_input(self):
        """THE RULE THAT RETIRED. It used to be 'never below 1.5 x the
        longest run killed at a wall cap'. A stage can only be killed AT its
        cap, so the cap in force already is that figure, and keeping both
        would compound them: scene_plan was killed at 35, and 1.5 x 35 = 55
        would have been its cap rather than the 45 its own 21m46s earns."""
        with_kill = S.wall_for(
            {"wall_samples_min": [{"minutes": 21.77, "source": "s"}],
             "killed_at_wall_min": 35, "previous_cap": {"wall_min": 35}})
        assert with_kill["wall_min"] == 45
        assert "what_retired_the_killed_at_wall_floor" in RECORD["rule"]
