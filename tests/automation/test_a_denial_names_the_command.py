"""A DENIED in the run log names the tool and the command, not just a count.

THE COUNT WAS NEVER A FINDING. The `usage:` line said "7 DENIED" and stopped,
and the detail went only to `<stage>_stage.json` and the per-stage report —
so the three `curl` denials that cost the 2026-11-11 research stage two turns
of a cap with one turn of margin stayed invisible until somebody opened a
JSON file a month later and went looking.

The 2026-12-17 rehearsal was denied 17 times across five stages. Every one of
those is a stage asking for something the runner should either be doing for
it (the lexicon, check_urls) or refusing on purpose (`curl`, `git push`).
Both are findings, and a finding that only exists in a ledger is a finding
nobody has.

Owner's ruling, 2026-12-17: "a DENIED names the tool and command in the run
log, not just the ledger".
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SU = _load("stage_usage_under_test", ROOT / "scripts" / "stage_usage.py")


def blob(*denials):
    return {"permission_denials": list(denials)}


class TestItNamesBoth:
    def test_the_tool_and_the_command_are_both_there(self):
        got = SU.denial_lines(blob(
            {"tool_name": "Bash",
             "tool_input": {"command": "curl -s -L https://example.org/a"}}))
        assert got == ["  DENIED  Bash: curl -s -L https://example.org/a"]

    def test_a_tool_that_is_not_bash_says_what_it_wanted(self):
        got = SU.denial_lines(blob(
            {"tool_name": "WebFetch", "tool_input": {"url": "https://x/y"}},
            {"tool_name": "Write", "tool_input": {"file_path": "lib/x.py"}}))
        assert got == ["  DENIED  WebFetch: https://x/y",
                       "  DENIED  Write: lib/x.py"]

    def test_an_input_with_no_known_field_is_still_reported(self):
        """Better a JSON blob in the log than a silent denial."""
        got = SU.denial_lines(blob({"tool_name": "Odd",
                                    "tool_input": {"zzz": 1}}))
        assert got == ['  DENIED  Odd: {"zzz": 1}']

    def test_a_denial_that_is_not_a_dict_does_not_crash_the_log(self):
        """A reporter that raises inside a stage teardown loses the whole
        usage line, which is the one thing it exists to print."""
        assert SU.denial_lines(blob("something went wrong")) == [
            "  DENIED  something went wrong"]

    def test_no_denials_means_no_lines(self):
        assert SU.denial_lines({}) == []
        assert SU.denial_lines({"permission_denials": []}) == []

    def test_a_long_command_is_cut_not_dropped(self):
        long = "x" * 4000
        got = SU.denial_lines(blob({"tool_name": "Bash",
                                    "tool_input": {"command": long}}))
        assert len(got) == 1
        assert len(got[0]) < SU.DENIAL_WIDTH + 40
        assert got[0].endswith("…")

    def test_a_multiline_command_becomes_one_line(self):
        """A heredoc in the middle of a run log breaks every grep that
        reads this file."""
        got = SU.denial_lines(blob(
            {"tool_name": "Bash",
             "tool_input": {"command": "python - <<EOF\nimport os\nEOF"}}))
        assert len(got) == 1 and "\n" not in got[0]


class TestItReachesTheRunLog:
    def test_the_printer_is_wired_to_stdout_under_the_usage_line(self):
        """The run log IS this script's stdout — run_weekly.sh tees it. A
        formatter nobody calls is the third inert guard this pipeline has
        shipped, so the call site is asserted, not just the function."""
        src = (ROOT / "scripts" / "stage_usage.py").read_text()
        head, _, tail = src.partition("    print(line(row))")
        assert tail, "the usage line is no longer printed the documented way"
        assert "for denied in denial_lines(blob):" in tail.split("if args.ledger")[0]

    def test_the_per_stage_report_uses_the_same_formatter(self):
        """It used to print the tool name alone, in its own loop, capped at
        five. Two readers of one thing is how they drift."""
        row = {"stage": "edit", "turns": 3, "turns_reported": 3,
               "wall": "1m", "cost_usd": 0.1}
        text = SU.report_text(blob(
            {"tool_name": "Bash", "tool_input": {"command": "git push"}}), row)
        assert "DENIED  Bash: git push" in text

    def test_the_real_rehearsal_record_reads_cleanly(self):
        """The control is a real file: the edit stage of 2026-12-17, which
        was denied seven Bash calls."""
        rec = ROOT / "logs" / "2026-12-17" / "edit_stage.json"
        if not rec.exists():
            pytest.skip("the rehearsal logs are not in this tree")
        got = SU.denial_lines(json.loads(rec.read_text()))
        assert len(got) == 7
        assert all(l.startswith("  DENIED  Bash: ") for l in got)
        assert any("ingest_bed.py" in l for l in got)


class TestTheNegative:
    def test_the_count_alone_is_not_enough_any_more(self):
        """THE OLD BEHAVIOUR, named so it cannot come back quietly. The
        usage line still carries the count — it is the headline — but the
        count is no longer the only thing that reaches the log."""
        row = {"stage": "edit", "attempt": 1, "wall": "36m58s", "turns": 339,
               "turns_reported": 159, "cost_usd": 18.29, "output_tokens": None,
               "cache_read_tokens": 0, "cache_read_usd": 0,
               "context_per_turn": None, "permission_denials": 7,
               "is_error": False, "killed_by_wall_cap_min": None}
        assert "7 DENIED" in SU.line(row)
        assert "curl" not in SU.line(row), (
            "the usage line is a headline; the commands go under it")
