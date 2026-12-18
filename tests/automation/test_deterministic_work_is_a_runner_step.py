"""Deterministic work runs as a runner step, not inside a model stage.

THE LEXICON LESSON. Saying each proper noun to the real voice and comparing
the readback is deterministic: there is no judgement in it, and it cost the
assets stage turns on a cap every week until it became a step of its own with
its own result record. The same argument applies anywhere a stage was being
asked to run a script and report what it said.

CHECK_URLS IS THE SECOND CASE, and it has the sharper evidence. The
2026-11-11 research stage went looking for a way to resolve its own
`source_url`s and reached for the shell:

    for u in "https://en.wikipedia.org/..." ...
    curl -s -L -o /dev/null --max-time 25 -w '%{http_code} %{url_effective}'

Both were DENIED, correctly — an allow-listed `curl` is an allow-listed
arbitrary fetch — and the stage spent two turns of a cap that finished with
one turn to spare finding that out. The denial was right. The work was in
the wrong place.

WHAT A RUNNER STEP OWES. Its own `<name>_step.json` with an exit code and a
duration, its own log, and a decision about whether a non-zero exit stops
the film. Both of these are NON-FATAL, because in both cases the fix is a
human judgement — a `pronunciation_guide` for a name, a different source for
a dead link — and a Friday night is not when either gets made.
"""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER = (ROOT / "scripts" / "run_weekly.sh").read_text()
DIRECTOR = (ROOT / "skills" / "pipelines" / "narrated-documentary"
            / "research-director.md").read_text()

#: Every deterministic step the runner owns, and the script it runs.
STEPS = {"lexicon": "build_narration_lexicon.py",
         "check_urls": "check_urls.py"}


class TestEachStepIsTheRunners:
    @pytest.mark.parametrize("step,script", sorted(STEPS.items()))
    def test_the_runner_invokes_it_as_a_step(self, step, script):
        assert f"runner_step {step} " in RUNNER, (
            f"{step} is not invoked through runner_step, so it has no "
            f"result record of its own")
        where = RUNNER.index(f"runner_step {step} ")
        assert script in RUNNER[where:where + 400], (
            f"the {step} step does not run {script}")

    @pytest.mark.parametrize("step", sorted(STEPS))
    def test_it_is_not_fatal(self, step):
        where = RUNNER.index(f"runner_step {step} ")
        assert "nonfatal" in RUNNER[where:where + 40], (
            f"{step} would stop the film; the fix for what it reports is a "
            f"judgement, and a Friday night is not when it gets made")

    @pytest.mark.parametrize("step", sorted(STEPS))
    def test_a_failure_reaches_the_owner(self, step):
        """A non-fatal step whose finding goes nowhere is a step that does
        not run. Both of these post to Telegram."""
        where = RUNNER.index(f"runner_step {step} ")
        block = RUNNER[where:where + 1400]
        assert "notify " in block, f"{step} fails silently"
        assert "CARRIES ON" in block, (
            f"the {step} message does not say the film carries on, which is "
            f"the difference between a report and an alarm")

    def test_the_step_record_is_written_by_the_helper(self):
        """One writer. `runner_step` builds `<name>_step.json` for every
        step there is, so a new step cannot forget to leave a record."""
        helper = RUNNER[RUNNER.index("runner_step() {"):]
        helper = helper[:helper.index("\n}")]
        assert '${name}_step.json' in helper
        assert '"exit_code"' in helper and '"seconds"' in helper


class TestTheStageNoLongerDoesIt:
    """The negative proof. A step the runner runs AND the stage is told to
    run is worse than either: it is the work twice and the denial anyway."""

    def test_the_research_director_does_not_ask_for_check_urls(self):
        assert "python scripts/check_urls.py" not in DIRECTOR, (
            "the research director still tells the stage to run it")
        assert "do not run" in DIRECTOR.lower()

    def test_it_still_says_why_curl_is_denied(self):
        """The reason has to survive the removal, or the next stage tries
        the shell again and is denied again."""
        flat = " ".join(DIRECTOR.split())
        assert "an allow-listed `curl` is an allow-listed arbitrary fetch" \
            in flat
        assert "2026-11-11" in DIRECTOR

    def test_the_gate_asks_for_what_a_checker_cannot_do(self):
        """A URL that answers 200 and is not a source — a parked domain, a
        paywall stub, a search result — passes every check there is."""
        assert "not the same question" in DIRECTOR

    def test_the_assets_prompt_does_not_rebuild_the_lexicon(self):
        assert "THE LEXICON IS ALREADY BUILT" in RUNNER


class TestWhereTheStepRuns:
    def test_check_urls_runs_after_the_brief_exists(self):
        """It reads research_brief.json. Before the research stage there is
        nothing to read, and after the angle gate the topic may already have
        been thrown away."""
        assert (RUNNER.index("pipeline_stage research ")
                < RUNNER.index("runner_step check_urls ")
                < RUNNER.index('"$REPO/scripts/check_channel_angle.py"'))

    def test_the_lexicon_runs_after_the_script_is_approved(self):
        """It says the script's proper nouns out loud. An unapproved script
        is a script whose names may still change."""
        assert RUNNER.index("runner_step lexicon ") > RUNNER.index(
            'say "approved"')

    @pytest.mark.parametrize("step", sorted(STEPS))
    def test_a_dry_run_does_neither(self, step):
        where = RUNNER.rindex('"$SMOKE" != "1"', 0,
                              RUNNER.index(f"runner_step {step} "))
        assert '"$DRY_RUN" != "1"' in RUNNER[where:where + 60]
