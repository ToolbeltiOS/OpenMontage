"""One audio file of every unruled name, one verdict per name, never blocks.

WHY IT EXISTS. The lexicon step says each proper noun to the real voice and
listens. Most come back right. Some come back wrong and have a guide to
respell them from. What is left is a question about a SOUND, and the only
instrument that answers one is an ear — which nothing in this pipeline has.

On 2026-12-16 the owner ruled on eleven bakumatsu names by hand and recorded
every verdict as "phonetic judgement, not ear", because there was no way to
hear them. This is that, as a step, with the ear supplied.

THE SHAPE IS THE ILLUSTRATION GATE'S: post, wait, apply, never fail. A gate
that could fail the run would turn "I was asleep" into "no film".
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


G = _load("names_gate_under_test", ROOT / "scripts" / "names_gate.py")
RUNNER = (ROOT / "scripts" / "run_weekly.sh").read_text()


def row(word, heard, *tried, came_from="unresolved"):
    return {"word": word, "heard": heard, "came_from": came_from,
            "tried": [{"say": s, "heard": h} for s, h in tried]}


class TestWhatItAsksAbout:
    def test_unresolved_and_uncertain_both(self):
        """UNCERTAIN IS THE POINT. The short-name classifier sends a lone
        vowel shift to `uncertain` precisely because this gate exists to ask
        about it; a gate that ignored them would make that change an inert
        guard, which this project has shipped three of."""
        got = G.unruled({"unresolved": [{"word": "Khazneh"}],
                         "uncertain": [{"word": "Kido"}]})
        assert [r["word"] for r in got] == ["Khazneh", "Kido"]
        assert [r["came_from"] for r in got] == ["unresolved", "uncertain"]

    def test_uncertain_can_be_left_out_on_purpose(self):
        got = G.unruled({"unresolved": [{"word": "Khazneh"}],
                         "uncertain": [{"word": "Kido"}]},
                        include_uncertain=False)
        assert [r["word"] for r in got] == ["Khazneh"]

    def test_a_settled_film_asks_nothing(self):
        assert G.unruled({"entries": [{"word": "x"}], "read_correctly": []}) \
            == []


class TestTheReadings:
    def test_raw_then_p1_then_p2(self):
        got = G.readings(row("Khazneh", "The name is Kazna.",
                             ("kazneh", "The name is Kazneh."),
                             ("kahzneh", "The name is Kahzneh.")))
        assert [r["variant"] for r in got] == ["raw", "p1", "p2"]
        assert [r["say"] for r in got] == ["Khazneh", "kazneh", "kahzneh"]

    def test_an_uncertain_name_offers_the_raw_alone(self):
        """Nothing was misheard enough to try a candidate. The question is
        still worth asking: the answer may be "that is wrong, add a guide"."""
        got = G.readings(row("Kido", "The name is Kaido.",
                             came_from="uncertain"))
        assert [r["variant"] for r in got] == ["raw"]

    def test_no_more_than_three_readings_per_name(self):
        got = G.readings(row("X", "h", ("a", "h"), ("b", "h"), ("c", "h")))
        assert len(got) == 3

    def test_every_reading_carries_how_far_off_it_was(self):
        got = G.readings(row("Siq", "The name is Sik."))
        assert got[0]["ratio"] == 0.0


class TestTheFallback:
    def test_silence_takes_the_closest_readback(self):
        got = G.best_candidate(row("Khazneh", "The name is Kazna.",
                                   ("kahzneh", "The name is Khazneh.")))
        assert got["variant"] == "p1"

    def test_a_tie_goes_to_the_raw_spelling(self):
        """Which is what every film before the lexicon existed shipped with.
        A tie is not a reason to start respelling."""
        got = G.best_candidate(row("Siq", "The name is Sik.",
                                   ("sik", "The name is Sik.")))
        assert got["variant"] == "raw"

    def test_a_name_with_no_readback_at_all_falls_back_to_raw(self):
        got = G.best_candidate({"word": "Khazneh", "tried": []})
        assert got["variant"] == "raw"

    def test_a_fallback_is_not_recorded_as_heard(self):
        """THE TWO CLAIMS ARE DIFFERENT and nothing downstream may read them
        as the same thing."""
        lexicon = {}
        decided = G.apply_rulings(
            lexicon, [row("Khazneh", "The name is Kazna.",
                          ("kahzneh", "The name is Khazneh."))], {})
        assert decided[0]["verified"] == "closest readback, nobody listened"
        assert lexicon["entries"][0]["verified"] == \
            "closest readback, nobody listened"

    def test_a_reply_is_recorded_as_by_ear(self):
        lexicon = {}
        decided = G.apply_rulings(
            lexicon, [row("Khazneh", "x", ("kazneh", "y"),
                          ("kahzneh", "z"))], {"Khazneh": "p2"})
        assert decided[0]["verified"] == "by ear"
        assert decided[0]["say"] == "kahzneh"
        assert lexicon["entries"][0]["verified"] == "by ear"

    def test_a_raw_verdict_writes_no_entry(self):
        """The raw spelling is what the synthesiser does with no entry at
        all, and an entry respelling a word to itself is refused by
        narration_lexicon.validate()."""
        lexicon = {}
        decided = G.apply_rulings(
            lexicon, [row("Hejaz", "x", ("hejahz", "y"))], {"Hejaz": "raw"})
        assert decided[0]["variant"] == "raw"
        assert lexicon.get("entries") is None

    def test_a_verdict_for_a_variant_that_does_not_exist_is_skipped(self):
        lexicon = {}
        decided = G.apply_rulings(
            lexicon, [row("Kido", "x", came_from="uncertain")],
            {"Kido": "p2"})
        assert decided[0]["skipped"] is True
        assert "does not exist" in decided[0]["why"]


class TestTheReplyFormat:
    def test_the_owners_format(self):
        picked, unknown = G.parse("Khazneh=p2 Hejaz=raw",
                                  ["Khazneh", "Hejaz", "Parcak"])
        assert picked == {"Khazneh": "p2", "Hejaz": "raw"}
        assert unknown == []

    def test_order_and_case_do_not_matter(self):
        picked, _ = G.parse("hejaz=RAW  KHAZNEH = p1",
                            ["Khazneh", "Hejaz"])
        assert picked == {"Hejaz": "raw", "Khazneh": "p1"}

    def test_a_name_left_out_gets_no_verdict(self):
        picked, _ = G.parse("Khazneh=p2", ["Khazneh", "Hejaz"])
        assert "Hejaz" not in picked

    def test_a_name_this_film_does_not_have_is_reported_not_swallowed(self):
        """A typo in a reply is the difference between a ruling and no
        ruling, and a gate that swallows it leaves somebody believing they
        answered."""
        picked, unknown = G.parse("Kazneh=p2 Hejaz=raw",
                                  ["Khazneh", "Hejaz"])
        assert picked == {"Hejaz": "raw"}
        assert unknown == ["Kazneh"]

    def test_prose_around_a_verdict_does_not_stop_it(self):
        picked, _ = G.parse("the second one sounds right: Khazneh=p2 thanks",
                            ["Khazneh"])
        assert picked == {"Khazneh": "p2"}

    def test_an_invented_variant_is_not_a_verdict(self):
        picked, unknown = G.parse("Khazneh=p9 Hejaz=best", ["Khazneh",
                                                            "Hejaz"])
        assert picked == {}

    def test_an_empty_reply_is_no_verdicts_not_a_crash(self):
        assert G.parse("", ["X"]) == ({}, [])
        assert G.parse(None, ["X"]) == ({}, [])


class TestTheAudioAndTheTable:
    def test_one_file_not_one_per_name(self):
        """Eleven names times three readings is 33 Telegram posts, which is
        not a thing anybody listens to."""
        text = (ROOT / "scripts" / "names_gate.py").read_text()
        assert "ONE FILE, NOT ONE PER NAME" in text
        assert "send_audio" in text
        assert text.count("send_audio") == 1

    def test_the_gap_is_the_owners_seven_tenths(self):
        assert G.GAP_SECONDS == 0.7

    def test_the_table_says_where_each_reading_starts(self):
        lines = G.carrier_lines([row("Khazneh", "x", ("kazneh", "y")),
                                 row("Hejaz", "x")])
        table = G.timestamp_table(lines, [2.0, 2.0, 2.0])
        assert table.splitlines() == [
            "0:00  Khazneh  raw",
            "0:02  Khazneh  p1  kazneh",
            "0:05  Hejaz  raw",
        ]

    def test_the_gap_is_counted_between_readings_not_after_the_last(self):
        lines = G.carrier_lines([row("A", "x"), row("B", "x")])
        table = G.timestamp_table(lines, [1.0, 1.0])
        assert table.splitlines()[1].startswith("0:01")

    def test_every_reading_is_the_same_carrier_sentence(self):
        lines = G.carrier_lines([row("Khazneh", "x", ("kazneh", "y"))])
        assert lines[0]["text"] == "The name is Khazneh."
        assert lines[1]["text"] == "The name is kazneh."

    def test_a_long_table_is_cut_in_the_caption_not_in_the_record(self):
        """Telegram's caption limit is 1024. The record keeps all of it."""
        text = (ROOT / "scripts" / "names_gate.py").read_text()
        assert "table[:CAPTION]" in text
        assert '"table": table,' in text


class TestItNeverBlocks:
    def test_every_path_returns_zero(self):
        text = (ROOT / "scripts" / "names_gate.py").read_text()
        body = text[text.index("def main("):]
        assert "return 1" not in body
        assert "return 2" not in body
        assert "raise SystemExit" not in body.split("if __name__")[0]

    def test_a_film_with_no_lexicon_is_not_an_error(self, tmp_path):
        assert G.main(["--project", "a-film-that-does-not-exist"]) == 0

    def test_a_failed_upload_falls_back_without_asking(self):
        """Asking about a sound nobody can hear is worse than not asking: it
        records an approval nobody could give."""
        text = (ROOT / "scripts" / "names_gate.py").read_text()
        assert "if sent is None:" in text
        where = text.index("if sent is None:")
        assert "unheard" in text[where:where + 400]
        assert "apply_rulings(lexicon, rows, {})" in text[where:where + 400]

    def test_an_invalid_lexicon_is_refused_rather_than_written(self):
        text = (ROOT / "scripts" / "names_gate.py").read_text()
        assert "REFUSING to write" in text
        where = text.index("REFUSING to write")
        assert "return 0" in text[where:where + 200]


class TestItRunsInTheRunner:
    def test_it_runs_after_the_lexicon_step(self):
        assert (RUNNER.index("runner_step lexicon ")
                < RUNNER.index("runner_step names_gate "))

    def test_it_is_a_nonfatal_runner_step(self):
        where = RUNNER.index("runner_step names_gate ")
        assert "nonfatal" in RUNNER[where:where + 40]
        assert "closest readback, unheard" in RUNNER[where:where + 400]

    def test_it_runs_before_synthesis(self):
        """Its own deadline. A verdict that arrives after the narration is
        rendered is a verdict about a file that already exists."""
        assert RUNNER.index("runner_step names_gate ") < RUNNER.index(
            "pipeline_stage assets ")

    def test_the_window_is_configurable_and_named(self):
        assert 'NAMES_GATE_HOURS="${NAMES_GATE_HOURS:-2}"' in RUNNER
        assert "never blocks" in RUNNER
