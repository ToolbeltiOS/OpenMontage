"""The weekly runner's shape, read from the file.

Three things here were wrong on disk and silent: the launchd agent pointed at
a path with a stray "22:" in it and would never have run, its schedule said
Friday in a comment and Sunday in the keys, and every `claude -p` call was a
bare invocation that died on a usage limit with no way back in.
"""
from __future__ import annotations

import plistlib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts" / "run_weekly.sh"
PLIST = ROOT / "launchd" / "com.wak3up.docs.weekly.plist"


def code(text: str) -> str:
    """The file with its comments removed, for questions about ORDER.

    Written because this very class failed on its own prose twice: the
    comment explaining that `publish_doc.py` refuses without a listing sits
    ABOVE the `build_listing.py` call, so a naive `index()` read the
    explanation as the call and called the order wrong; and the comment in
    `dry_run.py` recording that `--listing` was removed read as `--listing`
    still being there. The same mistake was made on 2026-11-15 by a test
    that scanned `FilmLook.tsx` for `<Noise` and tripped on the sentence
    saying why `<Noise>` was gone.

    Blank the comments, keep the line count, so an index into this text and
    an index into the original agree on which line a thing is on.
    """
    out = []
    for line in text.splitlines():
        stripped = line.lstrip()
        out.append("" if stripped.startswith("#") else line)
    return "\n".join(out)



class TestTheAgentCanActuallyFire:
    def test_the_program_it_runs_exists(self):
        """A path with a stray "22:" in it is a Friday that never happens."""
        d = plistlib.loads(PLIST.read_bytes())
        for program in (Path(a) for a in d["ProgramArguments"]
                        if a.startswith("/")):
            assert program.exists(), (
                f"launchd points at {program}, which is not there")

    @pytest.mark.parametrize("plist", sorted(
        (ROOT / "launchd").glob("com.wak3up.docs.*.plist")),
        ids=lambda p: p.stem)
    def test_EVERY_agent_runs_something_that_exists(self, plist):
        """This test existed for the weekly agent only, and the other two
        were broken in exactly the way it was written to catch.

        Measured 2026-11-06: the metrics agent pointed at
        `OpenMontage/9:scripts/pull_metrics.py` and the tripwire at
        `OpenMontage/12:scripts/weekly_tripwire.sh` — the same stray
        "<line number>:" paste as the original "22:" defect. `launchctl
        list` had them at exit 2 and exit 127. The tripwire is the thing
        that pages when no film gets made, and it had never once run.

        Parametrised over the directory rather than three named constants,
        so a fourth agent is covered the day it is added.
        """
        d = plistlib.loads(plist.read_bytes())
        # EVERY argument that is a path, not just the last one. An agent may
        # pass flags after its script — the credits agent passes `--all` —
        # and reading only the last argument would check the flag and skip
        # the script, which is the thing that goes missing.
        paths = [Path(a) for a in d["ProgramArguments"] if a.startswith("/")]
        assert paths, f"{plist.name} runs nothing by absolute path"
        for program in paths:
            assert program.exists(), (
                f"{plist.name} points at {program}, which is not there — the "
                f"agent will exit 127 every time it fires and say nothing")

    @pytest.mark.parametrize("plist", sorted(
        (ROOT / "launchd").glob("com.wak3up.docs.*.plist")),
        ids=lambda p: p.stem)
    def test_every_agent_names_the_shared_state_directory(self, plist):
        """All three touch the published ledger — the picker reads it, the
        publisher appends to it, the metrics puller walks it and the tripwire
        asks whether it grew this week. It lives outside every worktree
        precisely because a per-branch copy is what made the runner re-pick
        Noah, so the agents say where it is rather than inheriting a guess.
        """
        d = plistlib.loads(plist.read_bytes())
        state = d["EnvironmentVariables"].get("WAK3UP_DOCS_STATE")
        assert state == "/Users/mac/Developer/wak3up-docs/state", (
            f"{plist.name} does not name WAK3UP_DOCS_STATE (got {state!r})")

    @pytest.mark.parametrize("plist", sorted(
        (ROOT / "launchd").glob("com.wak3up.docs.*.plist")),
        ids=lambda p: p.stem)
    def test_EVERY_agent_runs_something_that_exists(self, plist):
        """This test existed for the weekly agent only, and the other two
        were broken in exactly the way it was written to catch.

        Measured 2026-11-06: the metrics agent pointed at
        `OpenMontage/9:scripts/pull_metrics.py` and the tripwire at
        `OpenMontage/12:scripts/weekly_tripwire.sh` — the same stray
        "<line number>:" paste as the original "22:" defect. `launchctl
        list` had them at exit 2 and exit 127. The tripwire is the thing
        that pages when no film gets made, and it had never once run.

        Parametrised over the directory rather than three named constants,
        so a fourth agent is covered the day it is added.

        EVERY PATH-SHAPED ARGUMENT IS CHECKED, not the last one. The fourth
        agent arrived the same week and it takes a FLAG: afterpublish runs
        `python after_publish.py --all`, and reading argv[-1] as the script
        asked whether `--all` was a file on disk. The interpreter is checked
        too, which the old form never did — a venv moved out from under an
        agent fails it exactly as a mistyped script does.
        """
        d = plistlib.loads(plist.read_bytes())
        argv = [Path(a) for a in d["ProgramArguments"] if "/" in a]
        assert argv, f"{plist.name} names no path at all in ProgramArguments"
        for program in argv:
            assert program.exists(), (
                f"{plist.name} points at {program}, which is not there — the "
                f"agent will exit 127 every time it fires and say nothing")

    @pytest.mark.parametrize("plist", sorted(
        (ROOT / "launchd").glob("com.wak3up.docs.*.plist")),
        ids=lambda p: p.stem)
    def test_every_agent_names_the_shared_state_directory(self, plist):
        """All three touch the published ledger — the picker reads it, the
        publisher appends to it, the metrics puller walks it and the tripwire
        asks whether it grew this week. It lives outside every worktree
        precisely because a per-branch copy is what made the runner re-pick
        Noah, so the agents say where it is rather than inheriting a guess.
        """
        d = plistlib.loads(plist.read_bytes())
        state = d["EnvironmentVariables"].get("WAK3UP_DOCS_STATE")
        assert state == "/Users/mac/Developer/wak3up-docs/state", (
            f"{plist.name} does not name WAK3UP_DOCS_STATE (got {state!r})")

    def test_it_fires_friday_at_nineteen_hundred(self):
        """Weekday 5 is Friday. It said Weekday 0 — Sunday — under a comment
        claiming Friday, which is not the same day or the same hour."""
        d = plistlib.loads(PLIST.read_bytes())
        when = d["StartCalendarInterval"]
        assert when["Weekday"] == 5, when
        assert when["Hour"] == 19, when

    def test_the_comment_and_the_keys_agree(self):
        text = PLIST.read_text()
        assert "Friday 19:00" in text


class TestEveryClaudeStageIsResumable:
    def test_claude_is_invoked_in_exactly_one_place(self):
        """The wrapper, and nowhere else.

        A second bare `claude -p` would be a stage that cannot be slept on
        and re-entered — which is the whole defect. Comments and the strings
        `say` prints are not invocations, so they are stripped first.
        """
        body = RUNNER.read_text()
        lines = [l for l in body.splitlines() if not l.lstrip().startswith("#")]
        # strip double-quoted strings, so `say "writing the script (claude -p)"`
        # is not read as running it
        # Comments too, not just quoted strings: this file now DISCUSSES
        # `claude -p` in its header, and a sentence about a call is not one.
        stripped = [re.sub(r'"[^"]*"', '""', l) for l in lines]
        stripped = ["" if l.lstrip().startswith("#") else l for l in stripped]
        # `claude -p "$prompt"` became `claude "${args[@]}"` when the turn
        # cap arrived, because --max-turns is only passed when there is one.
        # So this matches the COMMAND, not one spelling of its arguments —
        # and `claude_stage` does not match, since the name has no space
        # after "claude".
        calls = [i for i, l in enumerate(stripped)
                 if re.search(r"(^|\s|\|)claude\s", l)]
        assert len(calls) == 1, (
            f"{len(calls)} places run `claude`; only claude_stage() may — a "
            f"second invocation is a stage that cannot be capped, slept on "
            f"or re-entered")

        # and that one call is inside claude_stage()
        start = next(i for i, l in enumerate(lines) if l.startswith("claude_stage()"))
        end = next(i for i, l in enumerate(lines[start:], start) if l == "}")
        assert start < calls[0] < end, (
            "the one `claude -p` is outside claude_stage(), so it is not wrapped")

    def test_the_wrapper_sleeps_only_on_a_usage_limit(self):
        body = RUNNER.read_text()
        assert "usage_limit.py" in body
        assert "MAX_RESUMES" in body

    def test_the_resume_cap_is_actually_SET(self):
        """A name the script only MENTIONS is not a cap.

        This assertion used to be `"MAX_RESUMES" in body`, which passed while
        the variable was used four times and assigned nowhere. Measured, under
        `set -u` an unbound name in `(( ))` ABORTS THE SHELL — neither branch
        runs, nothing after runs, and the exit status is 0. The first usage
        limit would have killed the weekly run silently, looking to launchd
        like a clean finish.
        """
        import re

        body = RUNNER.read_text()
        assert re.search(r"^MAX_RESUMES=", body, re.M), (
            "MAX_RESUMES is used but never assigned")

    def test_the_cap_holds_when_the_script_is_actually_run(self):
        """INJECTED: run the arithmetic under the shell's own options.

        Reading the file cannot tell you what `set -u` does to an unbound
        name in `(( ))`. Running it can.
        """
        import re
        import subprocess

        body = RUNNER.read_text()
        assign = re.search(r"^(MAX_RESUMES=\S+)", body, re.M)
        assert assign, "MAX_RESUMES is not assigned"
        # `bash <file>`, which is how launchd invokes it — not `bash -c`,
        # which aborts with a different status.
        import tempfile

        probe = f"""set -uo pipefail
{assign.group(1)}
resumes=7
if (( resumes > MAX_RESUMES )); then echo CAPPED; else echo FELL_THROUGH; fi
"""
        with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as fh:
            fh.write(probe)
            path = fh.name
        out = subprocess.run(["bash", path], capture_output=True, text=True)
        assert out.stdout.strip() == "CAPPED", (
            f"stdout={out.stdout!r} stderr={out.stderr!r} — the cap does not "
            f"hold under the options the runner sets")

    def test_an_unset_cap_kills_the_run_silently_which_is_the_defect(self):
        """The same probe without the assignment, to prove the test can fail.

        And to pin what actually happens, because it is not what it looks
        like: the shell aborts, so NEITHER branch runs and nothing after the
        `if` runs either — and it exits 0, so the caller cannot tell.
        """
        import subprocess

        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as fh:
            fh.write("""set -uo pipefail
resumes=7
if (( resumes > MAX_RESUMES )); then echo CAPPED; else echo FELL; fi
echo AFTER
""")
            path = fh.name
        out = subprocess.run(["bash", path], capture_output=True, text=True)
        assert out.stdout.strip() == "", (
            f"expected the shell to abort before printing anything; "
            f"got {out.stdout!r}")
        assert "unbound variable" in out.stderr
        assert out.returncode == 0, (
            f"the silent part: launchd runs `bash <file>` and that form exits "
            f"0, so a run killed this way looks like a clean finish. Got "
            f"{out.returncode}.")

    def test_it_gives_up_loudly_rather_than_waiting_out_a_week(self):
        body = RUNNER.read_text()
        assert "giving up" in body

    def test_it_says_when_it_will_be_back(self):
        """The owner asked for 'paused: usage limit, resuming at <time>'."""
        body = RUNNER.read_text()
        assert "paused: usage limit, resuming at" in body

    def test_both_long_stages_are_told_to_resume(self):
        """A stage that re-enters without this starts at research again."""
        body = RUNNER.read_text()
        assert body.count("resume_state.py") >= 2, (
            "the script stage and the render stage both have to be told what "
            "is already finished")


class TestWhatAFilmCostIsRecorded:
    def test_usage_is_written_per_stage(self):
        body = RUNNER.read_text()
        assert "stage_usage.py" in body
        assert "usage.jsonl" in body

    def test_the_run_ends_with_a_total(self):
        body = RUNNER.read_text()
        assert "what this film cost" in body
        assert "TOTAL" in body


class TestSmokeMode:
    """`--dry-run` proves the hand-offs. It does not prove the schedule.

    The thing that actually goes wrong with a scheduled job is whether launchd
    runs the script at all, with the right environment, writing where it
    should — and the agent's plist pointed at a file that did not exist for
    three days without anything noticing, because nothing had ever made
    launchd try.

    RUN_WEEKLY_SMOKE=1 runs the real path and stops at the gate.
    """

    def test_it_is_read_from_the_environment(self):
        import re

        body = RUNNER.read_text()
        assert re.search(r'^SMOKE="\$\{RUN_WEEKLY_SMOKE:-0\}"', body, re.M)

    def test_it_does_not_call_claude(self):
        body = RUNNER.read_text()
        i = body.index('if [[ "$SMOKE" == "1" ]]; then\n  say "smoke: not calling claude -p"')
        assert i > 0

    def test_it_stops_at_the_gate_and_exits_zero(self):
        body = RUNNER.read_text()
        block = body[body.index("# ── 3. the human"):]
        block = block[:block.index("# ── 4.")]
        assert "smoke run reached the gate" in block
        assert "exit 0" in block

    def test_it_stops_before_the_render_and_the_publish(self):
        body = RUNNER.read_text()
        smoke_exit = body.index('say "done (smoke)"')
        assert smoke_exit < body.index("# ── 4.")
        assert smoke_exit < body.index("# ── 5. publish")

    def test_it_still_takes_the_lock_and_rotates_the_logs(self):
        """The point is to exercise those, not to skip them."""
        body = RUNNER.read_text()
        smoke_exit = body.index('say "done (smoke)"')
        assert body.index("rotate_logs.sh") < smoke_exit
        assert body.index('mkdir "$LOCK"') < smoke_exit
        assert body.index("pick_topic.py") < smoke_exit

    def test_the_telegram_line_is_the_one_asked_for(self):
        body = RUNNER.read_text()
        assert "<b>smoke run reached the gate</b>" in body

    def test_the_plist_carries_no_smoke_variable(self):
        """Friday must run for real. This fails if the env is left behind."""
        from pathlib import Path

        for plist in (Path("launchd/com.wak3up.docs.weekly.plist"),
                      Path.home() / "Library" / "LaunchAgents"
                      / "com.wak3up.docs.weekly.plist"):
            if plist.exists():
                assert "RUN_WEEKLY_SMOKE" not in plist.read_text(), (
                    f"{plist} still carries the smoke flag — Friday would "
                    f"pick a topic, post to Telegram and stop")


#: When each agent says it runs, and when launchd is told to run it. These
#: are kept in one table because the two have disagreed three times:
#:
#:   weekly    Weekday 0 under a comment claiming Friday    (fixed earlier)
#:   metrics   Weekday 0 Hour 2 under "Tuesday 09 local"    — Sunday, 02:00
#:   tripwire  Hour 0 under a header reading "Sunday noon"  — midnight
#:
#: launchd Weekday: 0 (or 7) Sunday, 1 Monday ... 5 Friday.
AGENT_SCHEDULE = {
    "com.wak3up.docs.weekly": {"Weekday": 5, "Hour": 19, "Minute": 0},
    "com.wak3up.docs.preflight": {"Weekday": 4, "Hour": 21, "Minute": 0},
    # The hour before, for the one thing still fixable at 18:00. Two Fridays
    # were lost to a battery the Thursday preflight had already named.
    "com.wak3up.docs.remind": {"Weekday": 5, "Hour": 18, "Minute": 0},
    "com.wak3up.docs.metrics": {"Weekday": 2, "Hour": 9, "Minute": 0},
    "com.wak3up.docs.tripwire": {"Weekday": 0, "Hour": 12, "Minute": 0},
}

#: And what the PROSE says, which is the other half of the same drift. The
#: three disagreements above were a plist contradicting its own comment; on
#: 2026-11-10 it was the reverse — the weekly plist and this table both said
#: Friday 19:00, correctly and deliberately, while run_weekly.sh's header and
#: the README's timetable both still said 22:00. A schedule nobody can read
#: off the documentation is the same defect whichever side is stale.
SCHEDULE_IN_PROSE = {
    "scripts/run_weekly.sh": "Friday 19:00",
    "README.md": "Fri 19:00",
}

#: The agent that runs every hour instead, and so has no calendar at all.
INTERVAL_AGENTS = {"com.wak3up.docs.afterpublish": 3600}


class TestEveryAgentRunsWhenItSaysItDoes:
    @pytest.mark.parametrize("label", sorted(AGENT_SCHEDULE))
    def test_the_calendar_is_the_one_in_the_table(self, label):
        d = plistlib.loads((ROOT / "launchd" / f"{label}.plist").read_bytes())
        assert d.get("StartCalendarInterval") == AGENT_SCHEDULE[label], (
            f"{label} does not fire when this table says it does — and the "
            f"table is what the comments in the plists claim")

    @pytest.mark.parametrize("label", sorted(INTERVAL_AGENTS))
    def test_an_interval_agent_has_no_calendar(self, label):
        d = plistlib.loads((ROOT / "launchd" / f"{label}.plist").read_bytes())
        assert d.get("StartInterval") == INTERVAL_AGENTS[label]
        assert "StartCalendarInterval" not in d

    @pytest.mark.parametrize("path,text", sorted(SCHEDULE_IN_PROSE.items()))
    def test_the_prose_says_the_same_hour_as_the_plist(self, path, text):
        """The documentation is the other half of the schedule.

        Whoever is deciding whether to wait for a film reads the README, not
        a plist. On 2026-11-10 the README promised Friday 22:00 for a run
        that had been starting at 19:00 since the hour was deliberately
        moved, and run_weekly.sh's own header said the same.
        """
        body = (ROOT / path).read_text()
        assert text in body, f"{path} no longer states the run's hour as {text!r}"
        assert "22:00" not in body, (
            f"{path} still says 22:00 somewhere; the weekly agent fires at "
            f"19:00 and this is how the two drifted apart")

    def test_the_preflight_runs_the_night_before(self):
        """Not the hour before: everything it checks takes longer to fix."""
        weekly = AGENT_SCHEDULE["com.wak3up.docs.weekly"]
        pre = AGENT_SCHEDULE["com.wak3up.docs.preflight"]
        assert pre["Weekday"] == weekly["Weekday"] - 1, (
            "the preflight is not the day before the run")
        assert pre["Hour"] >= 18, (
            "a preflight in the small hours is one nobody reads in time")

    def test_the_preflight_agent_asks_for_preflight_and_nothing_else(self):
        """A plist that ran the real thing would make a film every Thursday."""
        d = plistlib.loads(
            (ROOT / "launchd" / "com.wak3up.docs.preflight.plist").read_bytes())
        args = [str(a) for a in d["ProgramArguments"]]
        assert args[-1] == "--preflight", args
        assert args[-2].endswith("run_weekly.sh"), args
        assert d.get("RunAtLoad") is False, (
            "RunAtLoad would fire a preflight every time the agent is "
            "loaded, which is every login")

    def test_the_table_covers_every_agent_on_disk(self):
        """So a fifth agent cannot be added without a time being stated."""
        on_disk = {p.stem for p in (ROOT / "launchd").glob("com.wak3up.docs.*.plist")}
        assert on_disk == set(AGENT_SCHEDULE) | set(INTERVAL_AGENTS), (
            f"an agent exists with no entry in the schedule table: "
            f"{on_disk ^ (set(AGENT_SCHEDULE) | set(INTERVAL_AGENTS))}")


class TestEveryAgentRunsTheSameBranch:
    """The agents ran out of the OpenMontage worktree, which is pinned to
    `asset-library`, while every fix lands on `automation` in the runner.
    The files were identical by luck, not by construction — and a ledger
    that was one copy per branch is exactly how the runner re-picked Noah.
    """

    @pytest.mark.parametrize("plist", sorted(
        (ROOT / "launchd").glob("com.wak3up.docs.*.plist")),
        ids=lambda p: p.stem)
    def test_it_runs_out_of_the_runner_worktree(self, plist):
        d = plistlib.loads(plist.read_bytes())
        assert d["WorkingDirectory"] == "/Users/mac/Developer/wak3up-docs/runner"
        for arg in d["ProgramArguments"]:
            if arg.startswith("/Users/mac/Developer/wak3up-docs/"):
                assert "/runner/" in arg, (
                    f"{plist.name} runs {arg}, which is a different worktree "
                    f"and therefore a different branch")



class TestTheListingIsBuiltByTheChain:
    """Run #6 passed all eight delivery gates and could not be uploaded.

    `publish_doc.py` refuses without `artifacts/listing.json` and says the
    listing "is built from the project's own artifacts by the compose
    stage" — but compose has had no agent since run #4, so for five films
    NOTHING built it. The film of 2026-11-15 rendered for two hours and
    eighteen minutes, posted its thumbnail, pushed its credits page, and
    then stopped dead on a file no stage owned.

    The reason it was never caught is worse than the gap: `scripts/dry_run.py`
    exists to prove the joins, and it wrote the listing BY HAND and then
    handed the publisher `--listing` pointing at its own file. It faked the
    artifact whose existence it was checking, so it reported the join
    holding every week.
    """

    CHAIN = code(RUNNER.read_text())

    def test_the_chain_builds_the_listing(self):
        assert "build_listing.py" in self.CHAIN, (
            "nothing in run_weekly.sh builds artifacts/listing.json, so the "
            "publisher will refuse every film")

    def test_it_is_built_after_the_render(self):
        """A listing names the film's measured chapter times, so it cannot
        be built before there is narration to measure."""
        assert (self.CHAIN.index("await_render.py")
                < self.CHAIN.index("build_listing.py"))

    def test_it_is_built_before_the_publisher_needs_it(self):
        assert (self.CHAIN.index("build_listing.py")
                < self.CHAIN.index("publish_doc.py"))

    def test_it_is_built_before_the_credits_page_is_pushed(self):
        """The credits page is a public push. A film whose listing cannot be
        built is a film that will not go up, and it should not leave a
        published page behind."""
        assert (self.CHAIN.index("build_listing.py")
                < self.CHAIN.index("publish_credits_page.sh"))

    def test_exactly_one_program_in_the_chain_writes_the_listing(self):
        """Zero is what shipped. Two would be worse: a second writer means
        the publisher reads whichever ran last.

        This is the test that would have caught it, and it does not need the
        chain to run — only to be read.
        """
        writers = []
        for script in sorted((ROOT / "scripts").glob("*.py")):
            text = script.read_text(encoding="utf-8", errors="replace")
            # A path ending in listing.json that is being written to, not
            # merely named in a message or a comment.
            if re.search(r'"listing\.json"[^\n]*\n?[^\n]*write_text|'
                         r'write_text[^\n]*listing\.json|'
                         r'listing_path\.write_text', text):
                writers.append(script.name)
        assert writers == ["build_listing.py"], (
            f"expected build_listing.py alone to write the listing, "
            f"got {writers or 'NOTHING — this is the run #6 defect'}")

    def test_the_dry_run_no_longer_fabricates_one(self):
        """The fake that hid the gap for five films."""
        dry = code((ROOT / "scripts" / "dry_run.py").read_text())
        assert "--listing" not in dry, (
            "the dry run is handing the publisher a listing path again, "
            "which bypasses the default path the weekly chain uses")
        assert "build_listing.py" in dry, (
            "the dry run must build the listing with the same program the "
            "weekly chain calls, or it is not testing that join")
