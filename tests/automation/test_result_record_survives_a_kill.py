"""A stage that is killed still says what it did.

SIX 0-BYTE RESULT RECORDS, and the sixth is what finally moved this:

    2026-11-11  assets      turns, cost, stop reason
    2026-11-13  assets      turns, cost, stop reason
    2026-11-20  assets      turns, cost, stop reason
    2026-11-27  script      a whole hour, and roughly $19 of it unmeasured
    2026-12-16  scene_plan  21.5s and the $0.598 it cost
    2026-12-16  assets      a full 60-minute wall cap

Three fixes went into the grace period and the hole stayed open, because the
grace period is the wrong lever: `claude -p --output-format json` writes its
result record to stdout ONCE, at the end of a clean run, and there is no
partial form of it. A stage that is signalled writes nothing at all.

The figures were never gone. The CLI flushes a `cost-state` record into the
session transcript on the way out even when signalled, and that record
carries every field the ledger reports. The runner was reading the one
channel that goes silent under a signal and ignoring the one that does not.

THE CONTROL IS THE POINT, and it is what the three earlier fixes lacked.
This kills a stage on purpose and asserts the PRECONDITION — that
`$base.json` really is 0 bytes — before asserting the ledger is full. A test
that only checked the ledger would pass if the kill stopped happening, and
the next kill would find the hole open again.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts" / "run_weekly.sh"
SOURCE = RUNNER.read_text()

SESSION = "11111111-2222-3333-4444-555555555555"

#: What the CLI leaves behind on its way out, from the real 2026-12-16
#: scene_plan transcript (docs/STAGE_RESULT_RECORD.md quotes it).
COST_STATE = {
    "type": "cost-state", "totalCostUSD": 0.59787, "totalAPIDuration": 16447,
    "totalDuration": 21469,
    "modelUsage": {"claude-opus-5": {
        "outputTokens": 1253, "thinkingTokens": 284,
        "cacheReadInputTokens": 146490, "cacheCreationInputTokens": 49326,
        "costUSD": 0.59787}},
}


def watchdog_helpers() -> str:
    """`process_start` and `same_process`, which claude_stage now calls.

    Sliced in because the function DEPENDS on them: without these the
    watchdog's `same_process` call fails with "command not found", the TERM
    branch is skipped, the fake stage is never killed, and the whole file
    times out proving nothing. That happened — the guards landed after this
    file last ran.
    """
    return SOURCE[SOURCE.index("process_start() {"):
                  SOURCE.index("claude_stage() {")]


def claude_stage_body() -> str:
    """The real function, from its definition to the end of its loop."""
    start = SOURCE.index("claude_stage() {")
    end = SOURCE.index("\n}\n", SOURCE.index("# ── END WALL_CLOCK DECISION",
                                                  start)) + 3
    body = SOURCE[start:end]
    assert "claude \"${args[@]}\"" in body, "the slice missed the invocation"
    return body


def write_transcript(dir_: Path, session: str, turns: int = 3) -> Path:
    project = dir_ / "-Users-mac-Developer-wak3up-docs-runner"
    project.mkdir(parents=True, exist_ok=True)
    path = project / f"{session}.jsonl"
    lines = []
    for n in range(turns):
        # the same message id twice, because the CLI streams one assistant
        # message across several lines and counting lines counts streaming
        for _ in range(2):
            lines.append(json.dumps({
                "type": "assistant",
                "message": {"id": f"msg_{n}", "usage": {"output_tokens": 10}}}))
    lines.append(json.dumps(COST_STATE))
    path.write_text("\n".join(lines) + "\n")
    return path


def run_killed_stage(tmp_path: Path, *, transcript: bool = True,
                     ignore_term: bool = True) -> dict:
    """Run the REAL claude_stage against a `claude` that will not finish.

    Returns {"rc", "stdout", "base_bytes", "row"}.
    """
    binp = tmp_path / "bin"
    binp.mkdir(exist_ok=True)
    transcripts = tmp_path / "transcripts"
    if transcript:
        write_transcript(transcripts, SESSION)

    # A `claude` that writes NOTHING to stdout and outlives its cap. With
    # the TERM trapped and ignored it reaches the KILL, which is the
    # 2026-11-27 script stage exactly.
    (binp / "claude").write_text(
        "#!/bin/bash\n"
        + ("trap '' TERM\n" if ignore_term else "")
        + "sleep 300\n")
    (binp / "claude").chmod(0o755)
    (binp / "uuidgen").write_text(f"#!/bin/bash\necho {SESSION}\n")
    (binp / "uuidgen").chmod(0o755)

    logdir = tmp_path / "logs"
    logdir.mkdir(exist_ok=True)
    base = logdir / "fake_stage"
    ledger = logdir / "usage.jsonl"

    script = (
        f'set -uo pipefail\n'
        f'export PATH="{binp}:$PATH"\n'
        f'export CLAUDE_TRANSCRIPTS_DIR="{transcripts}"\n'
        f'REPO="{ROOT}"\nPY="{sys.executable}"\nSLUG="a-film"\n'
        f'LOGDIR="{logdir}"\n'
        f'WALL_FAKE=1\nWALL_GRACE_SECONDS=2\nNOTIFY=0\n'
        f'say()    {{ printf "SAY %s\\n" "$*"; }}\n'
        f'notify() {{ printf "NOTIFY %s\\n" "$*"; }}\n'
        f'fail()   {{ printf "FAIL %s\\n" "$*"; exit 11; }}\n'
        f'assert_code_clean() {{ return 0; }}\n'
        f'RUNPID=$$\ncleanup() {{ :; }}\n'
        f'stage_finished_anyway() {{ return 1; }}\n'
        f'reconcile_stage() {{ echo "no artifact"; return 1; }}\n'
        f'stage_evidence() {{ echo evidence; }}\n'
        f'{watchdog_helpers()}\n'
        f'{claude_stage_body()}\n'
        f'claude_stage fake "{base}" "a prompt" 5\n'
        # the caller's exit code IS the stage's verdict, so it is carried
        # out of the harness rather than swallowed by the echo
        f'rc=$?\necho "RC=$rc"\nexit "$rc"\n')
    done = subprocess.run(["bash", "-c", script], capture_output=True,
                          text=True, timeout=300)
    row = None
    if ledger.exists():
        rows = [json.loads(l) for l in ledger.read_text().splitlines() if l.strip()]
        row = rows[-1] if rows else None
    return {"rc": done.returncode, "stdout": done.stdout + done.stderr,
            "base_bytes": (base.with_suffix(".json").stat().st_size
                           if base.with_suffix(".json").exists() else None),
            "row": row}


@pytest.fixture(scope="module")
def killed(tmp_path_factory):
    return run_killed_stage(tmp_path_factory.mktemp("killed"))


class TestThePrecondition:
    """THE PART THE THREE EARLIER FIXES DID NOT HAVE.

    If the kill stops happening, every assertion below passes for the wrong
    reason and the next real kill finds the hole open again.
    """

    def test_the_result_record_really_is_empty(self, killed):
        assert killed["base_bytes"] == 0, (
            f"the stage was not killed before it could write — "
            f"{killed['base_bytes']} bytes on disk. Every other assertion "
            f"in this file is meaningless.")

    def test_the_watchdog_really_signalled_it(self, killed):
        assert "wall cap" in killed["stdout"].lower(), killed["stdout"][-600:]


class TestTheFiguresSurvive:
    def test_the_ledger_row_exists_at_all(self, killed):
        assert killed["row"] is not None, killed["stdout"][-800:]

    def test_the_cost_is_not_null(self, killed):
        assert killed["row"]["cost_usd"] == pytest.approx(0.59787)

    def test_the_turns_are_counted_from_distinct_message_ids(self, killed):
        """Three assistant messages written across six lines. A reader that
        counts lines reports six."""
        assert killed["row"]["turns"] == 3

    def test_the_session_is_named_even_though_nothing_reported_it(self, killed):
        """The id was only ever IN the record that was never written, which
        is why the six earlier cases cannot be audited now."""
        assert killed["row"]["session_id"] == SESSION

    def test_the_row_says_it_is_a_reconstruction(self, killed):
        assert killed["row"]["source"] == "transcript"
        assert killed["row"]["transcript"].endswith(f"{SESSION}.jsonl")

    def test_the_tokens_come_through(self, killed):
        assert killed["row"]["cache_read_tokens"] == 146490
        assert killed["row"]["output_tokens"] == 1253

    def test_it_is_still_marked_as_killed_by_the_wall_cap(self, killed):
        assert killed["row"]["killed_by_wall_cap_min"] == 1


class TestItIsNotMistakenForAFinishedStage:
    def test_the_stage_still_fails(self, killed):
        """A reconstruction is bookkeeping, not a verdict. The artifact
        still rules, and this stage left none."""
        assert killed["rc"] != 0, killed["stdout"][-400:]
        assert "RC=11" in killed["stdout"]

    def test_the_runner_still_says_it_did_not_finish(self, killed):
        assert "FAIL" in killed["stdout"]


class TestTheNegative:
    """A fallback that invents zeros is worse than a blank."""

    @pytest.fixture(scope="class")
    def no_transcript(self, tmp_path_factory):
        return run_killed_stage(tmp_path_factory.mktemp("bare"),
                                transcript=False)

    def test_the_figures_are_null_again(self, no_transcript):
        row = no_transcript["row"]
        assert row is not None
        assert row["cost_usd"] is None
        assert row["turns"] is None
        assert row["source"] is None

    def test_it_says_why_rather_than_reading_as_a_cheap_stage(self,
                                                              no_transcript):
        why = no_transcript["row"].get("why_no_figures") or ""
        assert SESSION in why
        assert "not low ones" in why

    def test_the_session_is_still_recorded_so_it_can_be_audited_later(
            self, no_transcript):
        assert no_transcript["row"]["session_id"] == SESSION


class TestTheRunnerNamesTheSession:
    def test_it_generates_an_id_before_the_stage_starts(self):
        body = claude_stage_body()
        assert 'sid="$(uuidgen' in body
        assert body.index("sid=") < body.index('claude "${args[@]}"')

    def test_it_passes_it_to_the_cli(self):
        assert '--session-id "$sid"' in claude_stage_body()

    def test_it_hands_it_to_the_ledger_whether_the_stage_finished_or_not(self):
        body = claude_stage_body()
        usage = body[body.index("stage_usage.py"):]
        assert '--session-id "$sid"' in usage[:400]
