"""A stage that finished and then overran is not a failed stage.

WHAT HAPPENED
-------------
The 2026-11-11 proposal stage wrote five concepts, selected one, and
checkpointed `completed` — and `scripts/write_checkpoint.py` validates the
artifact against its own schema before writing, so that file is proof the
packet is good. Then it spent its last turn and the runner failed the whole
run for it, with every artifact on disk and `resume_state` reading
research [x] proposal [x] script not started.

On a Friday that is a film abandoned over bookkeeping, after the work was
done.

THE BLOCK IS EXECUTED HERE, NOT GREPPED FOR, the same way
tests/automation/test_node_modules_is_real.py executes the node_modules
start check. A decision nobody has run is a comment — and the control
matters as much as the pass: a cap hit with NO completed checkpoint must
STILL FAIL, or this change would let a half-written artifact through to the
next stage.
"""
from __future__ import annotations

import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts" / "run_weekly.sh"

START = "# ── MAX_TURNS DECISION"
END = "# ── END MAX_TURNS DECISION ──"


def the_decision() -> str:
    text = RUNNER.read_text()
    assert START in text, "the max_turns decision block is gone or renamed"
    assert END in text, "the END marker is gone — the slice is unbounded"
    block = text[text.index(START):text.index(END)]
    assert "stage_finished_anyway" in block, (
        "the block no longer consults the checkpoint, so this test would "
        "pass against a version that failed every overrun")
    assert "reconcile_stage" in block, (
        "the block no longer consults the ARTIFACT, so run #5's scene_plan "
        "would be failed again — see TestTheArtifactIsTheAuthority")
    return block


def run_decision(tmp_path: Path, *, checkpoint_done: bool,
                 artifact_valid: bool = False
                 ) -> subprocess.CompletedProcess:
    """Execute the REAL block with both predicates stubbed.

    TWO predicates now, which is the 2026-11-14 change:

      `stage_finished_anyway` — did the stage SAY it finished (a completed
      checkpoint)? This was the only question, and run #5 showed it being
      wrong in both directions in one night.

      `reconcile_stage` — does the stage's canonical ARTIFACT validate? If
      it does, the runner writes the checkpoint the stage never got to and
      the run carries on; if it is missing or invalid, nothing changes and
      the stage still fails.

    Stubbing the predicates rather than $PY keeps this test about the
    DECISION, which is what has the branches in it. The predicates
    themselves are tested in tests/lib/test_checkpoint_reconcile.py.
    """
    harness = tmp_path / "decide.sh"
    harness.write_text(
        "set -uo pipefail\n"
        'say()    { echo "SAY: $*"; }\n'
        'notify() { echo "NOTIFY: $*"; }\n'
        f'stage_finished_anyway() {{ return {0 if checkpoint_done else 1}; }}\n'
        'reconcile_stage() { echo "reconcile: '
        + ("WROTE" if artifact_valid else "MISSING")
        + '"; return '
        + ("0" if artifact_valid else "1")
        + '; }\n'
        f'REPO="{tmp_path}"\n'
        'SLUG="a-film"\n'
        'name="proposal"\n'
        'cap=25\n'
        'base="/tmp/stage"\n'
        'kind="max_turns"\n'
        "decide() {\n"
        + the_decision()
        + "\n  return 77\n}\n"
          "decide\n"
          'echo "RC=$?"\n')
    return subprocess.run(["bash", str(harness)], capture_output=True,
                          text=True)


class TestItPassesWhenTheStageCheckpointedCompleted:
    @pytest.fixture(scope="class")
    def result(self, tmp_path_factory):
        return run_decision(tmp_path_factory.mktemp("done"),
                            checkpoint_done=True)

    def test_it_returns_zero(self, result):
        assert "RC=0" in result.stdout, result.stdout

    def test_it_warns_in_the_run_log(self, result):
        assert "SAY:" in result.stdout
        assert "AFTER checkpointing completed" in result.stdout
        assert "warning, not failing" in result.stdout

    def test_it_warns_on_telegram_too(self, result):
        assert "NOTIFY:" in result.stdout
        assert "had already finished" in result.stdout

    def test_the_warning_says_the_run_carries_on(self, result):
        assert "The run CARRIES ON" in result.stdout

    def test_it_still_flags_the_lack_of_margin(self, result):
        """Passing is not the same as being fine: a stage that finishes on
        its last turn may not finish at all on a harder topic."""
        assert "no margin" in result.stdout


class TestTheControlItStillFailsWithoutACheckpoint:
    """THE CONTROL. Without this the change would pass a half-written
    artifact to the next stage."""

    @pytest.fixture(scope="class")
    def result(self, tmp_path_factory):
        return run_decision(tmp_path_factory.mktemp("notdone"),
                            checkpoint_done=False)

    def test_it_returns_nine(self, result):
        assert "RC=9" in result.stdout, result.stdout

    def test_it_does_not_claim_the_stage_finished(self, result):
        assert "AFTER checkpointing completed" not in result.stdout
        assert "had already finished" not in result.stdout

    def test_it_says_why_it_failed(self, result):
        assert "No completed checkpoint" in result.stdout
        assert "the artifact is missing or does not validate" in result.stdout

    def test_it_reports_what_the_artifact_check_said(self, result):
        """The failure has to carry the reason, or the owner is left to
        rediscover it at 23:00."""
        assert "reconcile: MISSING" in result.stdout

    def test_it_still_offers_the_re_fire_line(self, result):
        assert "--resume" in result.stdout


class TestTheTwoPathsAreActuallyDifferent:
    """Both fixtures run the same bytes; only the stub's exit code differs.

    If this ever fails, the decision has stopped reading the checkpoint and
    both classes above are testing one branch twice.
    """

    def test_the_outcomes_diverge(self, tmp_path_factory):
        done = run_decision(tmp_path_factory.mktemp("a"),
                            checkpoint_done=True)
        not_done = run_decision(tmp_path_factory.mktemp("b"),
                                checkpoint_done=False)
        assert "RC=0" in done.stdout
        assert "RC=9" in not_done.stdout
        assert done.stdout != not_done.stdout


#: Every cap in this repository is DERIVED from config/stage_caps.json by
#: lib/stage_caps.derive(), as of 2026-12-17. A test that pins a literal is
#: a second reader of one thing, which is how caps came to be folklore in
#: the first place — so these ask the derivation.
def derived():
    import sys
    sys.path.insert(0, str(ROOT / "lib"))
    import stage_caps

    return stage_caps.derive()


class TestTheCapsAfterThisChange:
    @pytest.fixture(scope="class")
    def flat(self) -> str:
        body = RUNNER.read_text()
        return " ".join(body.replace("#:", " ").split())

    def test_research_is_the_derived_cap(self):
        want = derived()["research"]["turns"]
        assert f'TURNS_RESEARCH="${{TURNS_RESEARCH:-{want}}}"' in RUNNER.read_text()

    def test_and_it_is_recorded_as_a_derivation_now(self, flat):
        """IT USED TO BE A MARGIN. 40 was "a judgement about an unattended
        Friday" over a measurement of ~24 — and then research finished on 44
        turns, OVER the cap, which is what a margin chosen by judgement does.
        Since 2026-12-17 every cap is 2x the largest measurement, recorded in
        config/stage_caps.json, and a judgement cannot be mistaken for a
        derivation because there is nowhere to write one."""
        assert "A CAP IS A RUNAWAY STOP, NOT A BUDGET" in flat
        assert "config/stage_caps.json" in flat
        assert derived()["research"]["turns"] > 44

    def test_it_says_why_research_cost_varies(self, flat):
        assert "depends on the TOPIC" in flat

    def test_proposal_is_the_derived_cap(self):
        want = derived()["proposal"]["turns"]
        assert f'TURNS_PROPOSAL="${{TURNS_PROPOSAL:-{want}}}"' in RUNNER.read_text()
        assert want > 29, "proposal completed on 29 turns"

    def test_the_script_cap_is_derived_from_a_converted_figure(self):
        """THE ONE CONVERTED MEASUREMENT. Three script stages completed at
        15, 18 and 53 CLI turns, but the 2026-11-27 run — killed by the wall
        cap with all six sections written — used 147 TRANSCRIPT turns counted
        by hand, about 86 CLI turns at the observed 1.7 ratio. That floor is
        larger than any completion, so it is what the cap doubles."""
        want = derived()["script"]["turns"]
        assert f'TURNS_SCRIPT="${{TURNS_SCRIPT:-{want}}}"' in RUNNER.read_text()
        import json
        record = json.loads((ROOT / "config" / "stage_caps.json").read_text())
        entry = record["stages"]["script"]
        assert entry["turns_converted"] is True
        assert entry["turns_measured"] == 86
        assert want == 172


class TestTheScriptStageCannotApproveItsOwnGate:
    """THE REGRESSION OF 2026-11-11, AND IT WAS MINE.

    The split commit gave the script stage `stage_preamble`, which told
    every stage to "AUTO-APPROVE YOUR OWN GATE ... write your checkpoint
    completed with human_approved=True". That instruction is for the
    bookkeeping gates after the script. The script stage obeyed it, wrote
    human_approved=True on a stage whose human_approval_required is True,
    and a `--resume` run then read `stage_done script` and skipped the only
    human gate in the pipeline — straight into scene_plan and assets, $24
    on a film nobody had read.

    `telegram_gate.py` writes no checkpoint at all, so before this fix the
    only writer of that flag for the script stage WAS the script stage. The
    skip branch's comment claimed the approval was "a fact on disk, not a
    flag this script is trusting itself about". It was a fact on disk
    written by the machine.
    """

    @pytest.fixture(scope="class")
    def runner(self) -> str:
        return RUNNER.read_text()

    def test_the_preamble_carves_the_script_stage_out(self, runner):
        assert "AUTO-APPROVE YOUR OWN GATE, UNLESS YOU ARE THE SCRIPT STAGE" \
            in runner

    def test_it_tells_the_script_stage_to_write_awaiting_human(self, runner):
        assert "--stage script --artifact script --status awaiting_human" \
            in runner

    def test_it_tells_the_script_stage_not_to_pass_the_flag(self, runner):
        flat = " ".join(runner.replace("\\`", "`").split())
        assert "DO NOT pass --human-approved" in flat

    def test_it_says_what_went_wrong(self, runner):
        flat = " ".join(runner.replace("\\`", "`").split())
        assert "has approved its own script" in flat

    def test_the_awaiting_human_warning_no_longer_contradicts_it(self, runner):
        """The preamble also says awaiting_human "stops the film". For the
        script stage stopping is the point, and both sentences are in the
        same prompt."""
        # the prompt is a heredoc, so its backticks are backslash-escaped in
        # the source; strip the escapes before matching prose
        flat = " ".join(runner.replace("\\`", "`").split())
        assert ("The script stage is the exception and writes "
                "`awaiting_human` ON PURPOSE") in flat

    def test_the_runner_records_the_approval_itself(self, runner):
        """And it must, or the resume-skip has no honest way to be true."""
        gate = runner[runner.index('case "$GATE" in'):]
        gate = gate[:gate.index("esac")]
        assert "write_checkpoint.py" in gate
        assert "--human-approved" in gate

    def test_recording_the_approval_is_not_allowed_to_fail_silently(self,
                                                                    runner):
        gate = runner[runner.index('case "$GATE" in'):]
        gate = gate[:gate.index("esac")]
        assert "fail " in gate

    def test_the_skip_comment_records_the_correction(self, runner):
        assert "CORRECTED 2026-11-11" in runner
        flat = " ".join(runner.split())
        assert "written by the SCRIPT STAGE" in flat

    def test_the_skip_still_requires_a_resume(self, runner):
        """A fresh run always asks. That is what kept the blast radius to
        resumes rather than every Friday."""
        assert 'if stage_done script && [[ -n "$RESUME" ]]; then' in runner


class TestTheArtifactIsTheAuthority:
    """THE GENERAL CASE THE RULE ABOVE MISSED, AND IT COST A FILM A NIGHT.

    Run #5, 2026-11-13. The scene_plan stage wrote a 158-scene
    `scene_plan.json` at 20:56 — schema-valid, 0.0 to 1191.9s with no gaps,
    matching the approved script exactly — and hit its 40-turn cap at 20:57,
    one turn before it could write the checkpoint. `stage_finished_anyway`
    had nothing to read, so the run was failed and $5.83 of correct work was
    thrown away over bookkeeping. The checkpoint had to be written by hand
    at 21:05 before the film could carry on.

    A checkpoint is bookkeeping; the ARTIFACT is the work. So when the
    checkpoint is absent the runner asks the artifact, and if it validates
    against its own schema it writes the checkpoint itself and carries on
    with a warning.

    The control is the whole reason this is safe: a MISSING or INVALID
    artifact must still fail, and the class above holds that.
    """

    @pytest.fixture(scope="class")
    def result(self, tmp_path_factory):
        return run_decision(tmp_path_factory.mktemp("noteyet"),
                            checkpoint_done=False, artifact_valid=True)

    def test_it_returns_zero(self, result):
        assert "RC=0" in result.stdout, result.stdout

    def test_it_does_not_pretend_the_stage_checkpointed(self, result):
        """It did not. Saying so would make the run log a liar about the one
        thing this rule turns on."""
        assert "AFTER checkpointing completed" not in result.stdout

    def test_it_says_the_artifact_is_what_saved_it(self, result):
        assert "ARTIFACT VALIDATES" in result.stdout
        assert "the runner wrote the checkpoint" in result.stdout

    def test_it_warns_rather_than_passing_quietly(self, result):
        assert "warning, not failing" in result.stdout
        assert "NOTIFY:" in result.stdout
        assert "The run CARRIES ON" in result.stdout

    def test_the_telegram_message_names_the_measurement(self, result):
        """So the next person to read it knows which failure this is."""
        assert "scene_plan" in result.stdout
        assert "5.83" in result.stdout

    def test_it_still_flags_the_lack_of_margin(self, result):
        assert "no margin" in result.stdout

    def test_the_three_outcomes_are_three(self, tmp_path_factory):
        """Checkpointed, not-checkpointed-but-valid, and neither. If any two
        of these are the same bytes, a branch has stopped existing."""
        checkpointed = run_decision(tmp_path_factory.mktemp("c"),
                                    checkpoint_done=True)
        reconciled = run_decision(tmp_path_factory.mktemp("r"),
                                  checkpoint_done=False, artifact_valid=True)
        failed = run_decision(tmp_path_factory.mktemp("f"),
                              checkpoint_done=False, artifact_valid=False)
        assert "RC=0" in checkpointed.stdout
        assert "RC=0" in reconciled.stdout
        assert "RC=9" in failed.stdout
        assert len({checkpointed.stdout, reconciled.stdout,
                    failed.stdout}) == 3

    def test_a_checkpointed_stage_is_not_reconciled_twice(self,
                                                          tmp_path_factory):
        """The cheap path stays cheap: if the stage said it finished, the
        artifact check is not run at all."""
        done = run_decision(tmp_path_factory.mktemp("d"),
                            checkpoint_done=True, artifact_valid=True)
        assert "reconcile:" not in done.stdout


class TestTheWallCapUsesTheSameRule:
    """One rule, two clocks. The wall cap killed run #5's assets stage, and
    the same question — does the artifact validate — belongs there.
    """

    @pytest.fixture(scope="class")
    def block(self) -> str:
        text = RUNNER.read_text()
        start = "# ── WALL_CLOCK DECISION"
        end = "# ── END WALL_CLOCK DECISION ──"
        assert start in text and end in text
        return text[text.index(start):text.index(end)]

    def test_it_consults_the_artifact_too(self, block):
        assert "reconcile_stage" in block

    def test_it_asks_the_checkpoint_first(self, block):
        """Cheapest question first: the checkpoint is one file read."""
        assert block.index("stage_finished_anyway") < \
            block.index("reconcile_stage")

    def test_its_failure_still_names_the_wall(self, block):
        assert "ran out of time" in block

    def test_its_failure_carries_the_artifact_verdict(self, block):
        assert "$reconcile_out" in block


class TestTheCapsReMeasuredFromRunFive:
    """SUPERSEDED 2026-12-17, and kept because the measurements are evidence.

    This class used to assert the 2026-11-14 derivation: scene_plan 41 + a
    third = 55, edit 61 + a third = 81, assets "NOT RE-MEASURED AND LEFT AT
    30". Every one of those produced a BUDGET rather than a runaway stop, and
    the audit counted what that cost — three of five stages finishing at or
    over their cap, five cap raises by hand across three films, one film
    stalled nineteen days.

    What it asserts now is that the old derivation is LABELLED AS HISTORY and
    that the measurements inside it survived into config/stage_caps.json. A
    first version of that file read only the two most recent runs and so
    understated research and edit and wrongly called the script stage
    unmeasured: the comment in run_weekly.sh was the evidence, and it was
    being read as prose.
    """

    @pytest.fixture(scope="class")
    def runner(self) -> str:
        return RUNNER.read_text()

    @pytest.fixture(scope="class")
    def flat(self, runner) -> str:
        return " ".join(runner.replace("#:", " ").split())

    @pytest.fixture(scope="class")
    def record(self) -> dict:
        import json

        return json.loads((ROOT / "config" / "stage_caps.json").read_text())

    def test_the_old_derivation_is_marked_superseded(self, flat):
        assert "SUPERSEDED 2026-12-17" in flat
        assert "produced BUDGETS" in flat

    def test_the_old_measurements_are_still_in_the_file(self, flat):
        """Labelled, not deleted. They are the only record of what runs #5
        and #6 spent, and the live record was rebuilt from them."""
        assert "41 + a third = 54.67 -> 55" in flat
        assert "61 + a third = 81.3 -> 81" in flat
        assert "NOT RE-MEASURED AND LEFT AT 30" in flat

    def test_scene_plans_measurement_survived_into_the_record(self, record):
        entry = record["stages"]["scene_plan"]
        assert entry["turns_measured"] == 55
        assert entry["killed_at_turns"] == 56
        assert derived()["scene_plan"]["turns"] == 112

    def test_both_of_edits_finished_runs_are_in_the_record(self, record):
        """132 against a cap of 162 was in the old table all along and was
        missed by the first version of the record, which took the 82 it was
        killed at for the maximum. The 2026-12-17 rehearsal then completed
        the stage at 159, which is the measurement now."""
        entry = record["stages"]["edit"]
        assert entry["turns_measured"] == 159
        assert "132" in entry["turns_source"]      # still on the record
        assert "159" in entry["turns_source"]
        assert derived()["edit"]["turns"] == 318

    def test_assets_finally_has_a_turn_figure(self, record):
        """FOR THREE RUNS IT HAD NONE and the record said so rather than
        inventing one: three 0-byte result records, and two more that said
        num_turns 1 and 7 because the stage had resumed after a usage limit
        and the record describes only the last invocation. The 2026-12-17
        rehearsal completed it in one invocation at 43 CLI turns.

        2 x 43 is 86, BELOW the 90 it was carrying, so the cap does not
        move: a cap is not lowered on one sample from the stage that has
        died more often than any other."""
        entry = record["stages"]["assets"]
        assert entry.get("unmeasured") is None
        assert entry["turns_measured"] == 43
        assert "FIRST TIME" in entry["turns_source"]
        assert entry["previous_cap"]["turns"] == 90
        assert derived()["assets"]["turns"] == 90

    def test_a_cap_raised_to_make_a_run_pass_still_measures_nothing(self,
                                                                   flat):
        """THE RULE THAT DID NOT CHANGE. It is enforced by the record now
        rather than by prose: a cap moves only when a MEASUREMENT moves."""
        assert "a cap raised to make a run pass measures nothing" in flat
        assert "config/stage_caps.json" in flat
