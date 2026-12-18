#!/usr/bin/env python3
"""Break each guard, prove a test catches it, put it back. A dev tool.

A TEST THAT PASSES PROVES NOTHING ABOUT A GUARD until the guard is removed
and the test goes red. This project has shipped four guards that were never
reachable — a `texture` field nothing forwarded, camera props the renderer
never read, illustrations approved at a gate with no consumer, and a test
that asserted only that the string "MAX_RESUMES" appeared in a file — and
every one of them had a green test beside it.

So each entry below names a guard, a one-line edit that removes it, and the
test that must then fail. The edit is reverted in a `finally` whether or not
the proof succeeded, and this refuses to run at all unless the tree is clean,
because an uncommitted change plus a reverted break is a change nobody can
tell apart from the break.

IT WILL NOT RUN IN THE RUNNER WORKTREE. It edits lib/ and scripts/ for a few
seconds at a time, and a dirty code tree there cancels the week's film.

    .venv/bin/python scripts/prove_the_guards.py
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_BIN = ROOT / ".venv" / "bin" / "python"

BREAKS = [
    ("the wall cap is derived, not written",
     "scripts/run_weekly.sh",
     'WALL_ASSETS="${WALL_ASSETS:-115}"', 'WALL_ASSETS="${WALL_ASSETS:-60}"',
     "tests/automation/test_caps_are_measured.py"),
    ("three samples is what lets a cap fall",
     "lib/stage_caps.py",
     "SAMPLES_FOR_CONFIDENCE = 3", "SAMPLES_FOR_CONFIDENCE = 99",
     "tests/automation/test_caps_are_measured.py"),
    ("the floor stops a turn cap ratcheting down",
     "lib/stage_caps.py",
     'turns = max(turns, int(previous.get("turns") or 0))',
     "turns = turns",
     "tests/automation/test_caps_are_measured.py"),
    ("a DENIED names its command",
     "scripts/stage_usage.py",
     'out.append(f"  DENIED  {name}: {what}")',
     'out.append(f"  DENIED  {name}")',
     "tests/automation/test_a_denial_names_the_command.py"),
    ("the denial printer is actually called",
     "scripts/stage_usage.py",
     "    for denied in denial_lines(blob):\n        print(denied)",
     "    pass",
     "tests/automation/test_a_denial_names_the_command.py"),
    ("check_urls is the runner's step",
     "scripts/run_weekly.sh",
     'runner_step check_urls nonfatal', 'runner_step check_urls fatal',
     "tests/automation/test_deterministic_work_is_a_runner_step.py"),
    ("the backlog comes before the ledger",
     "scripts/pick_topic.py",
     "    if not briefs:\n        source = \"shorts_ledger\"",
     "    if briefs is not None:\n        source = \"shorts_ledger\"",
     "tests/automation/test_the_backlog_comes_first.py"),
    ("a skipped topic is passed over",
     "lib/backlog.py",
     'if topic.get("skip"):', 'if topic.get("never_this_key"):',
     "tests/automation/test_the_backlog_comes_first.py"),
    ("an unknown imagery rating is thin",
     "lib/backlog.py",
     'return rating.lower() not in ("excellent", "good")',
     'return rating.lower() in ("fair", "poor")',
     "tests/automation/test_the_backlog_comes_first.py"),
    ("the illustration cap is twenty",
     "lib/illustration_routing.py",
     "PER_FILM_CAP = 20", "PER_FILM_CAP = 40",
     "tests/automation/test_illustration_routing.py"),
    ("hero slots come first",
     "lib/illustration_routing.py",
     'return (0 if slot.get("hero") else 1,',
     'return (1,',
     "tests/automation/test_illustration_routing.py"),
    ("an evidence slot is never routed",
     "lib/illustration_routing.py",
     "    ok, why = illustration_spec.allowed(slot)\n    if not ok:\n        return False, why",
     "    ok, why = illustration_spec.allowed(slot)",
     "tests/automation/test_illustration_routing.py"),
    ("a filled slot is never a candidate",
     "lib/illustration_routing.py",
     '    if state == "filled":\n        return False, "the assets stage filled it"',
     "    pass",
     "tests/automation/test_illustration_routing.py"),
    ("the vowel-for-vowel guard",
     "lib/narration_lexicon.py",
     "    if vowel_for_vowel(target, window):\n        return \"misheard\"",
     "    pass",
     "tests/lib/test_short_names_are_classifiable.py"),
    ("the consonant guard",
     "lib/narration_lexicon.py",
     "    if touches_a_consonant(target, window):\n        return \"misheard\"",
     "    pass",
     "tests/lib/test_short_names_are_classifiable.py"),
    ("a bare h is spelling noise",
     "lib/narration_lexicon.py",
     '    word = word.replace("h", "")',
     "    pass",
     "tests/lib/test_short_names_are_classifiable.py"),
    ("the names gate asks about uncertain names too",
     "scripts/names_gate.py",
     "    if include_uncertain:", "    if False:",
     "tests/automation/test_the_names_gate.py"),
    ("a fallback is not recorded as heard",
     "scripts/names_gate.py",
     'verified = "closest readback, nobody listened"',
     'verified = "by ear"',
     "tests/automation/test_the_names_gate.py"),
    ("a raw verdict writes no entry",
     "scripts/names_gate.py",
     '        if reading["variant"] == "raw":\n            # NOTHING IS WRITTEN',
     '        if False:\n            # NOTHING IS WRITTEN',
     "tests/automation/test_the_names_gate.py"),
    ("a refused note says unchanged",
     "scripts/telegram_gate.py",
     '    if outcome == "refused":', "    if False:",
     "tests/automation/test_a_refused_note_says_so.py"),
    ("the runner hashes the script around the notes stage",
     "scripts/run_weekly.sh",
     'if [[ "$SCRIPT_BEFORE" == "$SCRIPT_AFTER" ]]; then',
     'if [[ "$SCRIPT_BEFORE" != "$SCRIPT_AFTER" ]]; then',
     "tests/automation/test_a_refused_note_says_so.py"),
    ("one call means one command is in the contract",
     "docs/STAGE_CONTRACT.md",
     "## ONE CALL MEANS ONE COMMAND", "## Batch your calls",
     "tests/automation/test_a_refused_note_says_so.py"),
]


def refuse_unless_safe() -> None:
    branch = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True, text=True).stdout.strip()
    if branch == "automation":
        raise SystemExit(
            "refusing: this is the runner's branch. A dirty code tree here "
            "cancels the week's film, and this tool makes one on purpose for "
            "a few seconds at a time. Run it in the dev worktree.")
    dirty = subprocess.run(
        ["git", "-C", str(ROOT), "status", "--porcelain", "--",
         "lib", "scripts", "schemas", "styles", "docs", "tests"],
        capture_output=True, text=True).stdout.strip()
    if dirty:
        raise SystemExit(
            "refusing: there are uncommitted changes under the paths this "
            "edits. A reverted break and an uncommitted change are the same "
            "diff afterwards, and nobody can tell them apart:\n" + dirty)


def run(test: str) -> int:
    return subprocess.run(
        [str(PY_BIN), "-m", "pytest", test, "-q", "-x", "--no-header",
         "-p", "no:randomly"],
        cwd=ROOT, capture_output=True, text=True).returncode


def main() -> int:
    refuse_unless_safe()
    failures = []
    for label, rel, find, replace, test in BREAKS:
        path = ROOT / rel
        original = path.read_text()
        if original.count(find) != 1:
            print(f"  SKIP  {label}: anchor not unique "
                  f"({original.count(find)}x in {rel})")
            failures.append(f"{label} (the anchor moved)")
            continue
        try:
            path.write_text(original.replace(find, replace, 1))
            rc = run(test)
        finally:
            path.write_text(original)
        if rc == 0:
            print(f"  NOT CAUGHT  {label}  ({test})")
            failures.append(label)
        else:
            print(f"  caught      {label}")

    print()
    if failures:
        print(f"{len(failures)} of {len(BREAKS)} breaks were NOT caught:")
        for failure in failures:
            print(f"   {failure}")
        return 1
    print(f"all {len(BREAKS)} breaks caught")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
