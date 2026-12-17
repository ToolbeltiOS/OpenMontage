"""The reminder an hour before, and the action beside every failure.

WHAT THIS COST — the most expensive class in the audit of 2026-12-17.

    2026-12-04 19:07  REFUSED: on battery (59%) — plug in, open the lid, re-fire
    2026-12-11 19:09  REFUSED: on battery (10%) — plug in, open the lid, re-fire

Two Fridays, no film either week. Both had a Thursday 21:00 preflight that
said BATTERY, in writing, on Telegram, twenty-two hours earlier — 2026-11-26,
2026-12-03 and 2026-12-10 all did. Every one was delivered, read, and not
acted on.

Two things were missing and both are in this file.

A PREFLIGHT THAT SAYS WHAT IS WRONG AND NOT WHAT TO DO is a notification you
have to think about at 21:00 on a Thursday. Each FAIL now carries the single
command or action that clears it, and the actions LEAD the message.

AND A DAY IS TOO LONG. The fix for a battery is ten seconds and needs a
person next to the machine. The preflight plist's own comment argued against
an 18:00 check — "a notification that Friday is already lost" — and for a
token or an npm ci it is right. For the one thing that actually lost the two
Fridays it is exactly backwards.
"""
from __future__ import annotations

import plistlib
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts" / "run_weekly.sh"
SOURCE = RUNNER.read_text()


def slice_of(start: str, end: str) -> str:
    assert start in SOURCE, f"{start!r} is gone or renamed"
    return SOURCE[SOURCE.index(start):SOURCE.index(end, SOURCE.index(start))]


def run_remind(tmp_path: Path, *, ac: bool, sleep_value: str = "0",
               free_gb: str = "99") -> subprocess.CompletedProcess:
    """Execute the real `remind` function with pmset and df faked.

    The whole point of the function is what it says on battery, and a test
    that cannot put the machine on battery tests nothing.
    """
    binp = tmp_path / "bin"
    binp.mkdir(exist_ok=True)
    (binp / "pmset").write_text(
        "#!/bin/bash\n"
        'if [[ "$2" == "ps" ]]; then\n'
        f'  echo "Now drawing from \'{"AC Power" if ac else "Battery Power"}\'"\n'
        f'  echo " -InternalBattery-0 (id=1) 77%; {"charging" if ac else "discharging"}"\n'
        "  exit 0\n"
        "fi\n"
        'if [[ "$2" == "custom" ]]; then\n'
        '  echo "Battery Power:"\n'
        '  echo " sleep 1"\n'
        '  echo "AC Power:"\n'
        f'  echo " sleep {sleep_value}"\n'
        "  exit 0\n"
        "fi\n")
    (binp / "df").write_text("#!/bin/bash\n"
                             "echo 'Filesystem 1G-blocks Used Avail'\n"
                             f"echo '/dev/x 900 100 {free_gb}'\n")
    for tool in ("pmset", "df"):
        (binp / tool).chmod(0o755)

    script = (f'set -uo pipefail\n'
              f'export PATH="{binp}:$PATH"\n'
              f'REPO="{tmp_path}"\nNOTIFY=0\n'
              f'say() {{ printf "SAY %s\\n" "$*"; }}\n'
              f'{slice_of("notify() {", "# ── what a failed stage")}\n'
              f'{slice_of("remind() {", "# ── preflight exits here")}\n'
              f'remind\n')
    return subprocess.run(["bash", "-c", script], capture_output=True,
                          text=True, timeout=60)


class TestTheReminder:
    def test_on_battery_it_says_the_one_sentence(self, tmp_path):
        done = run_remind(tmp_path, ac=False)
        assert "PLUG IN AND OPEN THE LID" in done.stdout
        assert "the run starts in one hour" in done.stdout
        assert done.returncode == 1

    def test_on_battery_it_names_the_two_fridays(self, tmp_path):
        """A reminder that reads as boilerplate gets ignored like the three
        preflights did. It carries the cost."""
        done = run_remind(tmp_path, ac=False)
        assert "2026-12-04" in done.stdout and "2026-12-11" in done.stdout

    def test_on_mains_it_says_there_is_nothing_to_do(self, tmp_path):
        done = run_remind(tmp_path, ac=True)
        assert "Nothing to do" in done.stdout
        assert "PLUG IN" not in done.stdout
        assert done.returncode == 0

    def test_a_sleeping_mac_is_not_ready_either(self, tmp_path):
        """Plugged in is not enough: AC sleep must be 0 or launchd fires at
        19:00 into a Mac that is not there."""
        done = run_remind(tmp_path, ac=True, sleep_value="10")
        assert "AC sleep is '10'" in done.stdout
        assert "pmset -c sleep 0" in done.stdout
        assert done.returncode == 1

    def test_it_checks_the_disk_that_can_still_be_freed(self, tmp_path):
        done = run_remind(tmp_path, ac=True, free_gb="12")
        assert "12 GB free" in done.stdout
        assert "retain_renders.py --apply" in done.stdout
        assert done.returncode == 1

    def test_it_sends_something_either_way(self, tmp_path):
        """Silence from a reminder is indistinguishable from an agent that
        never fired."""
        for ac in (True, False):
            assert "NOTIFY(suppressed):" in run_remind(tmp_path, ac=ac).stdout

    def test_it_opens_no_model_and_takes_no_lock(self):
        body = slice_of("remind() {", "# ── preflight exits here")
        for forbidden in ("claude ", "flock", "caffeinate", "pick_topic"):
            assert forbidden not in body, (
                f"the reminder must not {forbidden!r} — it has to be able to "
                f"run while a real run is still going")

    def test_it_exits_before_anything_with_side_effects(self):
        """Beside the preflight's early exit, above the branch guard."""
        assert ('if [[ "$REMIND" == "1" ]]; then\n  remind\n  exit $?\nfi'
                in SOURCE)
        assert SOURCE.index('if [[ "$REMIND" == "1" ]]') < \
            SOURCE.index('if [[ "$RUN_ON" != "$RUN_BRANCH" ]]')


class TestTheAgent:
    PLIST = ROOT / "launchd" / "com.wak3up.docs.remind.plist"

    def test_it_runs_an_hour_before_the_film(self):
        d = plistlib.loads(self.PLIST.read_bytes())
        assert d["StartCalendarInterval"] == {"Weekday": 5, "Hour": 18,
                                              "Minute": 0}
        weekly = plistlib.loads(
            (ROOT / "launchd" / "com.wak3up.docs.weekly.plist").read_bytes())
        assert weekly["StartCalendarInterval"]["Hour"] - \
            d["StartCalendarInterval"]["Hour"] == 1
        assert weekly["StartCalendarInterval"]["Weekday"] == \
            d["StartCalendarInterval"]["Weekday"]

    def test_it_runs_the_reminder_and_not_a_whole_preflight(self):
        d = plistlib.loads(self.PLIST.read_bytes())
        assert d["ProgramArguments"][-1] == "--remind"

    def test_the_thursday_preflight_is_still_there(self):
        """IN ADDITION TO, not instead of. An hour is not enough for a
        token, an npm ci or a disk."""
        d = plistlib.loads((ROOT / "launchd"
                            / "com.wak3up.docs.preflight.plist").read_bytes())
        assert d["StartCalendarInterval"] == {"Weekday": 4, "Hour": 21,
                                              "Minute": 0}

    def test_it_says_why_it_contradicts_the_preflights_own_comment(self):
        body = self.PLIST.read_text()
        assert "2026-12-04" in body and "2026-12-11" in body


class TestEveryFailureNamesItsAction:
    def test_no_pf_bad_is_left_without_one(self):
        """A FAIL with no action is the defect this closes."""
        bare = []
        lines = SOURCE.splitlines()
        for n, line in enumerate(lines):
            if "pf_bad " not in line or line.lstrip().startswith("#"):
                continue
            block = line
            i = n
            while block.rstrip().endswith("\\") and i + 1 < len(lines):
                i += 1
                block += "\n" + lines[i]
            # three arguments: what, why, action — and an EMPTY third one
            # is the same defect as a missing one.
            if block.count('"') < 6 or re.search(r'\s""\s*$', block):
                bare.append(block.strip()[:70])
        assert not bare, f"pf_bad calls with no action: {bare}"

    def test_the_power_failure_names_the_physical_action(self):
        assert "PLUG IN THE CHARGER AND OPEN THE LID" in SOURCE

    def test_the_actions_lead_the_message(self):
        """Not trailing the table: the table is what was read and ignored.

        Asserted on the notify CALL, not on the assembly above it — `todo`
        can be built perfectly and never interpolated, and that is exactly
        what a broken version of this looks like.
        """
        verdict = slice_of('local todo=""', "Fix tonight and re-run")
        assert "<b>Do this:</b>" in verdict
        call = verdict[verdict.index('notify "$verdict'):]
        assert "$todo" in call, "the actions are built and never sent"
        assert call.index("$todo") < call.index("<pre>$body</pre>")

    def test_a_failure_with_no_action_says_so_rather_than_passing(self):
        fn = slice_of("pf_bad()  {", "preflight() {")
        assert "no action was written for this failure" in fn

    @pytest.mark.parametrize("check,fragment", [
        ("branch", "git checkout automation"),
        ("disk", "retain_renders.py --apply"),
        ("sleep policy", "pmset -c sleep 0"),
        ("youtube", "yt_authorize.py"),
        ("node_modules", "npm ci"),
    ])
    def test_the_action_is_runnable(self, check, fragment):
        assert fragment in SOURCE, f"{check} lost its action"
