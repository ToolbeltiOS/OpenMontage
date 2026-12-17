"""A watchdog never signals a process it did not start.

TWO STAGES DIED THIS WAY, and both look like nothing in the log:

    2026-11-14 10:49  edit        39s wall, no result record, no error
    2026-12-16 15:43  scene_plan  22s wall, 0-byte record, no error

Found on 2026-12-16: three orphaned wall-cap watchdogs were still running on
this machine — pids 84133, 94311 and 95163 — left behind by earlier runs that
were killed mid-stage. `claude_stage` kills its watchdog after `wait`, which
only ever happens on the happy path; a run killed between launching the
watchdog and that kill leaves the subshell sleeping out its budget, holding a
`$cpid` from a run that no longer exists.

macOS recycles pids. When an orphan woke up it sent TERM to whatever now held
that number, and twice that was the next run's `claude -p`.

Three guards, each of which alone would have prevented both deaths:

    the trap          the watchdog dies with the run, not with a clean stage
    the run check     an orphan sees its runner is gone and exits silently
    the identity      a pid is checked against the START TIME it had when the
                      watchdog began watching it, which recycling does not
                      preserve

THE CONTROL IS A RECYCLED PID: a process is watched, killed, and a DIFFERENT
process is then checked against the first one's start time. That is what a
recycled pid looks like to the guard, and it must refuse.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts" / "run_weekly.sh"
SOURCE = RUNNER.read_text()


def helpers() -> str:
    start = SOURCE.index("process_start() {")
    end = SOURCE.index("claude_stage() {")
    return SOURCE[start:end]


def ask(script: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", helpers() + "\n" + script],
                          capture_output=True, text=True, timeout=60)


class TestTheIdentityGuard:
    def test_a_live_process_is_itself(self):
        done = ask('sleep 30 & p=$!; s="$(process_start $p)"; '
                   'same_process "$p" "$s" && echo SAME || echo DIFFERENT; '
                   'kill $p')
        assert "SAME" in done.stdout

    def test_a_dead_pid_is_not_itself(self):
        done = ask('sleep 30 & p=$!; s="$(process_start $p)"; '
                   'kill -9 $p; wait $p 2>/dev/null; sleep 0.3; '
                   'same_process "$p" "$s" && echo SAME || echo DIFFERENT')
        assert "DIFFERENT" in done.stdout

    def test_a_recycled_pid_is_refused(self):
        """THE CONTROL. A second process checked against the first one's
        start time is exactly what an orphaned watchdog sees, and it is the
        case that killed two stages.

        Real pid recycling cannot be forced, so the guard is given the
        shape of it: a live process, and a start time that is not its own.
        """
        done = ask('sleep 30 & first=$!; s1="$(process_start $first)"; '
                   'kill -9 $first; wait $first 2>/dev/null; '
                   'sleep 1.2; '
                   'sleep 30 & second=$!; '
                   's2="$(process_start $second)"; '
                   '[[ "$s1" != "$s2" ]] && echo TIMES-DIFFER; '
                   'same_process "$second" "$s1" && echo WOULD-KILL '
                   '|| echo REFUSED; kill $second')
        assert "TIMES-DIFFER" in done.stdout, (
            "the two processes started in the same clock second, so this run "
            "of the control proves nothing")
        assert "REFUSED" in done.stdout
        assert "WOULD-KILL" not in done.stdout

    def test_an_unknown_pid_is_refused(self):
        done = ask('same_process 999999 "whatever" && echo WOULD-KILL '
                   '|| echo REFUSED')
        assert "REFUSED" in done.stdout


class TestTheWatchdogUsesIt:
    @pytest.fixture(scope="class")
    def watchdog(self) -> str:
        body = SOURCE[SOURCE.index("claude_stage() {"):
                      SOURCE.index("# ── WALL_CLOCK DECISION")]
        return body[body.index('cpid=$!'):]

    def test_it_records_the_start_time_when_it_starts_watching(self, watchdog):
        assert 'cstart="$(process_start "$cpid")"' in watchdog

    def test_it_checks_identity_before_the_term(self, watchdog):
        assert watchdog.index('same_process "$cpid" "$cstart"') < \
            watchdog.index("kill -TERM")

    def test_it_checks_identity_again_before_the_kill(self, watchdog):
        """The grace period is long enough for the stage to exit and the pid
        to be handed to something else."""
        after = watchdog[watchdog.index("kill -TERM"):]
        assert after.index('same_process "$cpid" "$cstart"') < \
            after.index("kill -KILL")

    def test_it_checks_the_run_is_still_alive_first(self, watchdog):
        """The guard that closes the whole class: an orphan cannot signal."""
        assert 'kill -0 "$RUNPID"' in watchdog
        assert watchdog.index('kill -0 "$RUNPID"') < \
            watchdog.index('same_process "$cpid" "$cstart"')

    def test_no_bare_kill_minus_zero_decides_anything(self, watchdog):
        """`kill -0 $cpid` only asks whether SOMETHING holds the pid, which
        is the question that killed two stages."""
        assert 'kill -0 "$cpid"' not in watchdog


class TestItDiesWithTheRun:
    def test_there_is_a_trap_on_every_exit_path(self):
        body = SOURCE[SOURCE.index("claude_stage() {"):
                      SOURCE.index("# ── WALL_CLOCK DECISION")]
        assert "trap 'kill \"$wpid\" 2>/dev/null' EXIT INT TERM" in body

    def test_the_runs_own_cleanup_is_put_back(self):
        """The lock still has to be removed on exit, so the trap cannot be
        left pointing at the watchdog."""
        body = SOURCE[SOURCE.index("claude_stage() {"):
                      SOURCE.index("# ── WALL_CLOCK DECISION")]
        assert body.index("trap 'kill") < body.index("trap cleanup EXIT")

    def test_a_killed_run_leaves_no_watchdog_behind(self, tmp_path):
        """END TO END. Start the real watchdog shape, kill the run, and
        assert nothing is left sleeping that could signal anything."""
        marker = tmp_path / "ran"
        script = tmp_path / "run.sh"
        script.write_text(
            "set -uo pipefail\n"
            + helpers() + "\n"
            + "RUNPID=$$\n"
            "cleanup() { :; }\n"
            "sleep 300 & cpid=$!\n"
            'cstart="$(process_start "$cpid")"\n'
            "(\n"
            "  sleep 2\n"
            '  if ! kill -0 "$RUNPID" 2>/dev/null; then exit 0; fi\n'
            f'  if same_process "$cpid" "$cstart"; then echo signalled > {marker}; fi\n'
            ") &\n"
            "wpid=$!\n"
            "trap 'kill \"$wpid\" 2>/dev/null' EXIT INT TERM\n"
            "echo READY\n"
            # `wait`, not `sleep`: bash defers a trap until the foreground
            # command finishes, and `wait` is interruptible where `sleep` is
            # not. The real claude_stage blocks on `wait "$cpid"`, so this
            # mirrors it — an earlier version of this test blocked on sleep
            # and timed out proving nothing.
            "wait \"$cpid\"\n")
        proc = subprocess.Popen(["bash", str(script)], stdout=subprocess.PIPE,
                                text=True)
        assert proc.stdout.readline().strip() == "READY"
        proc.terminate()
        proc.wait(timeout=10)
        time.sleep(3.5)                      # past when the watchdog would fire
        assert not marker.exists(), (
            "the watchdog outlived the run and still signalled — this is the "
            "orphan that killed the 2026-11-14 edit and 2026-12-16 scene_plan "
            "stages")
