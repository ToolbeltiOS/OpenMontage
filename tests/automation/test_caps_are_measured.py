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

THE RULE: turns = 2 x the largest turn count measured, wall = 1.5 x the
longest completed run, recorded as measured. Two refinements are explicit in
lib/stage_caps.py because a naive reading makes some caps SMALLER than runs
that have already happened — a run killed at the turn cap counts as
at-least-that-many, and a wall cap is never set below a wall a stage has
already been killed at.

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
        assert f'TURNS_{key}="${{TURNS_{key}:-{caps["turns"]}}}"' in RUNNER
        if caps["wall_min"]:
            assert f'WALL_{key}="${{WALL_{key}:-{caps["wall_min"]}}}"' in RUNNER

    @pytest.mark.parametrize("stage", sorted(STAGES))
    def test_the_measurement_says_where_it_came_from(self, stage):
        """A figure with no provenance is a figure somebody made up."""
        entry = STAGES[stage]
        assert entry.get("turns_source"), f"{stage} has no turns_source"
        assert entry.get("wall_source"), f"{stage} has no wall_source"

    def test_the_multipliers_are_the_ones_that_were_asked_for(self):
        assert (S.TURNS_FACTOR, S.WALL_FACTOR) == (2.0, 1.5)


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
    def test_the_wall_cap_clears_every_wall_on_record(self, stage):
        entry, caps = STAGES[stage], S.derive()[stage]
        if not caps["wall_min"]:
            return
        for field in ("wall_measured_min", "killed_at_wall_min"):
            seen = entry.get(field)
            if seen:
                assert caps["wall_min"] >= seen, (
                    f"{stage}: a {caps['wall_min']}-minute cap is below the "
                    f"{seen} minutes already on record for {field}")

    def test_the_assets_stage_keeps_its_hour(self):
        """THE CASE THE REFINEMENT IS FOR. Its longest COMPLETED run was
        21m31s, so 1.5x is 33 — and it was killed at 60 minutes twice on
        2026-12-16. A 33-minute cap on a stage that has twice wanted more
        than an hour is the budget this rule abolishes."""
        assert STAGES["assets"]["killed_at_wall_min"] == 60
        assert S.derive()["assets"]["wall_min"] >= 60

    def test_the_edit_stage_clears_the_only_run_that_finished(self):
        """132 turns against a cap of 162 is the ONLY finished edit stage on
        record. It was also killed at 82 three times, and at 61 once."""
        assert STAGES["edit"]["turns_measured"] == 132
        assert STAGES["edit"]["killed_at_turns"] == 82
        assert S.derive()["edit"]["turns"] == 264


class TestTheUnitTrap:
    """The mistake that would double every cap again."""

    def test_the_record_says_which_counter_the_caps_are_in(self):
        assert "num_turns" in RECORD["the_unit_trap"]
        assert "transcript" in RECORD["the_unit_trap"]

    def test_it_names_the_resumed_stage_whose_record_is_unusable(self):
        """The 2026-12-16 assets record says num_turns 1 over 7.4 seconds for
        a stage the runner clocked at 21m31s: `num_turns` describes the LAST
        invocation, and that stage resumed after a usage limit."""
        assert "21m31s" in RECORD["the_unit_trap"]
        assert STAGES["assets"].get("unmeasured") is True

    def test_an_unmeasured_stage_is_flagged_not_invented(self):
        """The assets stage has no usable turn figure: three 0-byte records
        and two that describe a resumed invocation. A derived-looking number
        for it would be the same lie the old caps told."""
        assert STAGES["assets"].get("unmeasured") is True
        assert STAGES["assets"]["turns_measured"] is None
        assert "NO USABLE TURN FIGURE" in STAGES["assets"]["turns_source"]
        assert S.derive()["assets"]["turns"] == \
            S.CARRIED_FORWARD["assets"]["turns"]

    def test_a_converted_figure_says_it_is_converted(self):
        """The script stage's 86 is 147 transcript turns at the observed
        1.7 ratio — the one figure here that is not read directly."""
        assert STAGES["script"].get("turns_converted") is True
        assert "147 TRANSCRIPT turns" in STAGES["script"]["turns_source"]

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


class TestTheArithmetic:
    def test_a_completed_run_doubles(self):
        assert S.derive_one("x", {"turns_measured": 50})["turns"] == 100

    def test_a_killed_run_is_a_floor_not_a_maximum(self):
        assert S.derive_one("x", {"turns_measured": 10,
                                  "killed_at_turns": 81})["turns"] == 162

    def test_a_wall_rounds_up_to_the_next_five(self):
        assert S.derive_one("x", {"wall_measured_min": 21.8})["wall_min"] == 35
        assert S.derive_one("x", {"wall_measured_min": 12.4})["wall_min"] == 20

    def test_a_wall_never_drops_below_a_kill(self):
        got = S.derive_one("x", {"wall_measured_min": 21.5,
                                 "killed_at_wall_min": 60})
        assert got["wall_min"] == 90

    def test_nothing_measured_means_nothing_derived(self):
        assert S.derive_one("unknown-stage", {})["turns"] == 0
