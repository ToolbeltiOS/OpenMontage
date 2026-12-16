"""The cuts are laid against the narration that exists, not the planned one.

WHY THIS TEST EXISTS

The edit director has said it since it was written: "The narration track is
the spine. Place it at t=0 and let its **measured** timings define the
timeline... If narration runtime and planned slot holds disagree, the
narration wins." It was prose, and nothing in the repository read
`narration_measured.json`.

This project has been bitten by that exact shape before. Run #1's
`pause_policy` asked for "a full beat of silence after each verdict
sentence"; the delivered film held thirteen seconds of silence in twenty
minutes and never stopped talking for longer than 2.8s, because a policy in
prose is not a number and no stage downstream could act on it. The air is
written as `[air 2.5s]` now for exactly that reason.

On 2026-12-16 bakumatsu's narration measured 1279.23s against a scene plan
of 1199.8s. That is +6.6%, inside the 10% band, so the script was not sent
back — and the only thing between the edit and a 79-second disagreement was
a stage reading a paragraph and choosing to obey it.

The important part is the second test class: NO OTHER GATE CATCHES IT.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "scripts"))

from buildability import (RELAY_TOLERANCE_SECONDS,  # noqa: E402
                          check_narration_relay, check_timeline_coverage)
import check_narration_relay as CLI  # noqa: E402

FPS = 30
MEASURED = 1279.23          # what ffprobe read back off the section wavs
PLANNED = 1199.8            # what the scene plan asked for


def cuts_to(total_seconds: float, n: int = 10) -> list[dict]:
    """`n` contiguous cuts filling exactly `total_seconds`, frame-aligned."""
    frames = round(total_seconds * FPS)
    edges = [round(i * frames / n) for i in range(n + 1)]
    return [{"id": f"c{i:03d}", "type": "broll",
             "in_seconds": edges[i] / FPS, "out_seconds": edges[i + 1] / FPS}
            for i in range(n)]


class TestTheRelayItself:
    def test_an_edit_on_the_measured_clock_passes(self):
        problems, facts = check_narration_relay(
            cuts_to(MEASURED), MEASURED, PLANNED, FPS)
        assert problems == []
        assert facts["drift_seconds"] == pytest.approx(0, abs=0.05)

    def test_an_edit_on_the_planned_clock_fails_and_says_so(self):
        """The failure a reader can act on: not '79 seconds of drift' but
        'you read the wrong file'."""
        problems, facts = check_narration_relay(
            cuts_to(PLANNED), MEASURED, PLANNED, FPS)
        assert len(problems) == 1
        assert "PLANNED clock" in problems[0]
        assert "scene_plan.json instead of narration_measured.json" \
            in problems[0]
        assert facts["drift_seconds"] == pytest.approx(-79.43, abs=0.1)

    def test_plain_drift_reads_as_drift_not_as_the_wrong_file(self):
        problems, _ = check_narration_relay(
            cuts_to(MEASURED - 20), MEASURED, PLANNED, FPS)
        assert "narration wins" in problems[0]
        assert "PLANNED clock" not in problems[0]

    def test_a_frame_of_rounding_is_not_a_failure(self):
        problems, _ = check_narration_relay(
            cuts_to(MEASURED + 1 / FPS), MEASURED, PLANNED, FPS)
        assert problems == []

    def test_the_tolerance_is_where_it_says_it_is(self):
        inside = check_narration_relay(
            cuts_to(MEASURED + RELAY_TOLERANCE_SECONDS - 0.1), MEASURED,
            PLANNED, FPS)[0]
        outside = check_narration_relay(
            cuts_to(MEASURED + RELAY_TOLERANCE_SECONDS + 0.5), MEASURED,
            PLANNED, FPS)[0]
        assert inside == [] and len(outside) == 1

    def test_no_measured_narration_is_a_failure_not_a_pass(self):
        problems, _ = check_narration_relay(cuts_to(PLANNED), 0.0, PLANNED,
                                            FPS)
        assert problems and "missing" in problems[0]

    def test_no_cuts_at_all(self):
        problems, facts = check_narration_relay([], MEASURED, PLANNED, FPS)
        assert problems == ["the props carry no cuts at all"]
        assert facts["cuts"] == 0


class TestNoOtherGateCatchesIt:
    """The whole argument for this gate. An edit built against the planned
    clock is INTERNALLY consistent, so every existing check is content."""

    def test_timeline_coverage_is_happy_with_the_wrong_clock(self):
        problems, facts = check_timeline_coverage(cuts_to(PLANNED), FPS)
        assert problems == [], problems
        assert facts["cuts"] == 10

    def test_and_equally_happy_with_the_right_one(self):
        """Coverage cannot tell them apart, which is the point: it asks
        whether the cuts agree with each other, never whether they agree
        with the voice."""
        assert check_timeline_coverage(cuts_to(MEASURED), FPS)[0] == []


@pytest.fixture()
def film(tmp_path):
    artifacts = tmp_path / "projects" / "film" / "artifacts"
    artifacts.mkdir(parents=True)
    (artifacts / "narration_measured.json").write_text(
        json.dumps({"total_seconds": MEASURED}))
    (artifacts / "scene_plan.json").write_text(json.dumps(
        {"scenes": [{"id": "s1", "start_seconds": 0.0,
                     "end_seconds": PLANNED}]}))
    return artifacts


class TestTheGateAsTheRunnerCallsIt:
    def test_it_passes_on_a_measured_edit(self, film, capsys):
        (film / "render_props.json").write_text(
            json.dumps({"cuts": cuts_to(MEASURED)}))
        assert CLI.main(["--project", "film",
                         "--root", str(film.parents[2])]) == 0
        assert "NARRATION RELAY: PASS" in capsys.readouterr().out

    def test_it_fails_on_a_planned_edit(self, film, capsys):
        (film / "render_props.json").write_text(
            json.dumps({"cuts": cuts_to(PLANNED)}))
        assert CLI.main(["--project", "film",
                         "--root", str(film.parents[2])]) == 1
        out = capsys.readouterr().out
        assert "NARRATION RELAY: FAIL" in out
        assert "1279.23" in out and "1199.8" in out

    def test_no_props_yet_is_not_a_failure(self, film, capsys):
        assert CLI.main(["--project", "film",
                         "--root", str(film.parents[2])]) == 0
        assert "nothing to check yet" in capsys.readouterr().out

    def test_but_a_missing_measurement_is(self, film, capsys):
        (film / "render_props.json").write_text(
            json.dumps({"cuts": cuts_to(MEASURED)}))
        (film / "narration_measured.json").unlink()
        assert CLI.main(["--project", "film",
                         "--root", str(film.parents[2])]) == 1
        assert "nothing measured the clock" in capsys.readouterr().out


class TestTheRunnerActuallyCallsIt:
    """A gate with no consumer is this repository's recurring defect — three
    of them so far, revoked rather than waived. So: is it wired up?"""

    SOURCE = (ROOT / "scripts" / "run_weekly.sh").read_text()

    def test_the_runner_runs_the_gate(self):
        assert "scripts/check_narration_relay.py" in self.SOURCE

    def test_and_a_failure_stops_the_run(self):
        where = self.SOURCE.index("check_narration_relay.py")
        after = self.SOURCE[where:where + 400]
        assert 'fail "narration relay"' in after

    def test_it_runs_before_the_render_reads_the_props(self):
        assert self.SOURCE.index("check_narration_relay.py") < \
            self.SOURCE.index("# ── 4a. the illustration gate")
