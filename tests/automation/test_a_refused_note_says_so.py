"""A refused note is reported as a refusal, not reposted as "(revised)".

WHAT HAPPENED, 2026-12-17. The owner's note at the script gate asked to "use
Pixazo so it looks better" on three slides. The notes stage refused, and it
was right three times over: the script has sections and not slides, the
schema sets `additionalProperties: false` so there is nowhere to put a
backend choice, and "so it looks better" is the reason the scene director's
third refusal exists to refuse.

The repost then went out headed "<i>petra</i> — script gate (revised)" over a
script that had not changed by a single byte, with no mention of the refusal
anywhere. An owner reading "(revised)" looks for the change, does not find
it, and approves anyway — the same informed-consent failure as an "ok" on
style frames that never uploaded, which this gate already guards against.

THE RUNNER DECIDES IT BY HASHING, not by reading the stage's prose. A stage
may say anything; the file either changed or it did not.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


TG = _load("telegram_gate_under_test", ROOT / "scripts" / "telegram_gate.py")
RUNNER = (ROOT / "scripts" / "run_weekly.sh").read_text()


class TestTheHeader:
    def test_the_first_post_says_nothing_about_revisions(self):
        assert TG.revision_line(1, None, None) == ("", "")

    def test_an_applied_note_is_still_revised(self):
        head, under = TG.revision_line(2, "applied", None)
        assert head == " (revised)"
        assert under == ""

    def test_a_refused_note_says_unchanged_in_the_header(self):
        head, under = TG.revision_line(2, "refused", "because X")
        assert "UNCHANGED" in head
        assert "NOTES REFUSED" in head
        assert "revised" not in head

    def test_the_reason_travels_with_the_refusal(self):
        """"Your notes were not applied" without a reason is half a
        message. The stage's own closing report is the other half."""
        _, under = TG.revision_line(2, "refused", "the schema forbids it")
        assert "YOUR NOTES WERE NOT APPLIED" in under
        assert "byte for byte" in under
        assert "the schema forbids it" in under

    def test_a_refusal_with_no_report_says_that_too(self):
        """Silence about why is itself worth saying; the alternative is a
        repost that looks like a bug."""
        _, under = TG.revision_line(2, "refused", "")
        assert "It left no report" in under
        assert "nothing says why" in under

    def test_it_tells_the_owner_what_to_do_next(self):
        """There is no second round of notes, so "ok or no" is the whole
        choice and it should not have to be worked out."""
        _, under = TG.revision_line(2, "refused", "x")
        assert "approve the script as it stands" in under
        assert "second round of notes is not" in under

    def test_the_report_is_cut_not_dropped(self):
        _, under = TG.revision_line(2, "refused", "y" * 9000)
        assert len(under) < TG.NOTES_REPORT_CHARS + 900
        assert "yyyy" in under

    def test_an_unknown_outcome_falls_back_to_revised(self):
        """A caller that does not pass the flag gets the old behaviour
        rather than a crash — this gate must not fail the film."""
        assert TG.revision_line(2, None, None)[0] == " (revised)"
        assert TG.revision_line(2, "", None)[0] == " (revised)"


class TestThePostUsesIt:
    def test_post_takes_the_outcome_and_the_report(self):
        import inspect

        params = inspect.signature(TG.post).parameters
        assert "notes_outcome" in params
        assert "notes_report" in params

    def test_the_question_carries_the_refusal(self):
        """The header is one `require` and the question is another; the
        refusal goes with the QUESTION, because that is the message the
        reply is to."""
        text = (ROOT / "scripts" / "telegram_gate.py").read_text()
        where = text.index("Notes are applied and reposted once.")
        assert "unchanged_note" in text[where:where + 200]

    def test_the_run_log_says_it_was_said(self):
        text = (ROOT / "scripts" / "telegram_gate.py").read_text()
        assert "SAID THE SCRIPT IS UNCHANGED" in text


class TestTheRunnerDecidesByHashing:
    def test_it_hashes_before_and_after(self):
        assert "SCRIPT_BEFORE=" in RUNNER
        assert "SCRIPT_AFTER=" in RUNNER
        assert RUNNER.index("SCRIPT_BEFORE=") < RUNNER.index(
            'claude_stage "notes"') < RUNNER.index("SCRIPT_AFTER=")

    def test_an_unchanged_script_is_refused_not_applied(self):
        where = RUNNER.index('if [[ "$SCRIPT_BEFORE" == "$SCRIPT_AFTER" ]]')
        block = RUNNER[where:where + 300]
        assert 'NOTES_OUTCOME="refused"' in block
        assert 'NOTES_OUTCOME="applied"' in block

    def test_the_outcome_reaches_the_gate(self):
        assert '--notes-outcome "$NOTES_OUTCOME"' in RUNNER
        assert '--notes-report "$LOGDIR/notes_stage.log"' in RUNNER

    def test_the_report_file_is_the_one_the_runner_writes(self):
        """`--report "$base.log"` on the usage call is where a stage's own
        closing message lands. A path nobody writes is an empty refusal."""
        assert '--report "$base.log"' in RUNNER

    def test_the_notes_prompt_says_a_refusal_is_allowed(self):
        """A stage that believes it must produce a change produces a token
        one, which is worse than a refusal and harder to see."""
        assert "IF YOU REFUSE A NOTE, SAY SO AND CHANGE NOTHING" in RUNNER
        assert "Do not make a token edit" in RUNNER

    def test_the_outcome_starts_empty(self):
        assert 'NOTES_OUTCOME=""' in RUNNER


class TestTheStageContract:
    @pytest.fixture(scope="class")
    def contract(self):
        return (ROOT / "docs" / "STAGE_CONTRACT.md").read_text()

    def test_one_call_means_one_command(self, contract):
        assert "## ONE CALL MEANS ONE COMMAND" in contract
        assert "A turn is a round trip, not a command" in contract

    def test_it_shows_the_cost_of_not_batching(self, contract):
        assert "# ONE turn" in contract
        assert "TWO turns" in contract

    def test_it_is_measured_not_asserted(self, contract):
        assert "159 CLI turns" in contract
        assert "76,000" in contract

    def test_it_says_not_to_poll(self, contract):
        assert "Do not poll" in contract
        assert "sleep 120" in contract

    def test_it_says_to_read_a_denial_before_retrying(self, contract):
        assert "Read a DENIED before trying a variant" in contract
        assert "second denied turn" in contract

    def test_it_says_where_the_rule_does_not_apply(self, contract):
        """Batching a write with the read that justifies it is how a stage
        overwrites the wrong file."""
        assert "Not when the second command depends on the first" in contract
        assert "overwrites the wrong file" in contract

    def test_the_stale_cap_list_is_gone(self, contract):
        """It said "script 60, scene_plan 40, assets 30, edit 30" — four
        numbers, none of them true since 2026-11-24, in the file a stage
        reads to find out what its budget is."""
        assert "script 60, scene_plan 40" not in contract
        assert "config/stage_caps.json" in contract
