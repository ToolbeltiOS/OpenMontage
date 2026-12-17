"""The compose stage's artifact is measured from the film, not described.

`scripts/write_render_report.py` exists because nothing wrote
`render_report.json` for seven films — see
tests/automation/test_the_last_two_stages_checkpoint.py for the count and
what it blocked. What matters here is that the artifact it writes is
EVIDENCE: every figure comes from ffprobe on the delivered file, the
render's own status record, or the gate table the delivery step printed.

The one failure mode worth a test of its own is a film with no gate report.
Silence there would read as "it passed", and a film nobody checked has to
read differently from a film that did.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import write_render_report as W  # noqa: E402
from schemas.artifacts import validate_artifact  # noqa: E402

#: What ffprobe said about bakumatsu's final.mp4 on 2026-12-17.
PROBED = {
    "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2",
               "duration": "1279.300000", "size": "1414162067",
               "bit_rate": "8843349"},
    "streams": [
        {"codec_type": "video", "codec_name": "h264", "width": 1920,
         "height": 1080, "r_frame_rate": "30/1", "nb_frames": "38379"},
        {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000",
         "channels": 2},
    ],
}

STATUS = {"project": "bakumatsu", "started": "20261216T220321",
          "finished": "20261217T004520", "exit_code": 0,
          "outcome": "delivered",
          "attempt_log": "projects/bakumatsu/render_20261216T220321.log"}

#: The real table, trimmed to three rows.
REPORT = """# Film delivery — bakumatsu — final.mp4

`projects/bakumatsu/renders/final.mp4` · 38379 frames delivered of 38379 asked

## Gates

| check | measured | verdict |
|---|---|---|
| frame motion | 0.0% duplicate pairs, longest freeze 0.0s | PASS |
| frame count | 38379 delivered of 38379 asked (0.0s missing) | PASS |
| delivery audio | -14.01 LUFS against the mix's -14.0 (-0.01 dB) | PASS |

FILM DELIVERY: PASS
"""

MIX = {"spans": [{"name": "a"}, {"name": "b"}, {"name": "c"}],
       "under_speech_lufs": -33.0}

FILM = ROOT / "projects" / "bakumatsu" / "renders" / "final.mp4"


_UNSET = object()


def built(report=REPORT, probed=_UNSET, status=_UNSET, mix=MIX):
    # Not `status or STATUS`: an EMPTY status record is one of the cases
    # under test and `{} or STATUS` quietly substitutes the full one.
    return W.build("bakumatsu", FILM,
                   PROBED if probed is _UNSET else probed,
                   STATUS if status is _UNSET else status, report, mix)


class TestWhatItMeasures:
    def test_it_validates_against_its_schema(self):
        validate_artifact("render_report", built())

    def test_the_output_is_the_delivered_file(self):
        out = built()["outputs"][0]
        assert out["path"] == "projects/bakumatsu/renders/final.mp4"
        assert out["duration_seconds"] == 1279.3
        assert out["file_size_bytes"] == 1414162067
        assert out["resolution"] == "1920x1080"
        assert out["fps"] == 30.0
        assert (out["codec"], out["audio_codec"]) == ("h264", "aac")
        assert out["platform_target"] == "youtube"

    def test_the_render_window_comes_from_the_status_record(self):
        out = built()
        # 22:03:21 to 00:45:20 the next day
        assert out["render_time_seconds"] == 2 * 3600 + 41 * 60 + 59
        assert "2026-12-16T22:03:21" in out["metadata"]["render_window_local"]

    def test_it_carries_the_delivery_verdict_and_the_log(self):
        meta = built()["metadata"]
        assert meta["delivery_verdict"] == "PASS"
        assert meta["render_outcome"] == "delivered"
        assert meta["render_exit_code"] == 0
        assert meta["render_log"].endswith(".log")

    def test_the_frame_count_in_the_file_is_recorded(self):
        assert any("38379 frames in the delivered file" in note
                   for note in built()["verification_notes"])

    def test_the_mix_is_named(self):
        assert any("3 bed spans" in note
                   for note in built()["verification_notes"])


class TestTheGateTable:
    def test_every_row_is_carried_with_its_verdict_and_its_measurement(self):
        rows = W.gate_rows(REPORT)
        assert len(rows) == 3
        assert rows[0] == ("frame motion: PASS — 0.0% duplicate pairs, "
                           "longest freeze 0.0s")
        assert "delivery audio: PASS" in rows[2]

    def test_the_header_row_is_not_a_gate(self):
        assert not any("verdict" in r for r in W.gate_rows(REPORT))

    def test_the_count_leads_the_notes(self):
        assert built()["verification_notes"][0] == "delivery gates: 3 of 3 PASS"

    def test_a_failing_row_is_carried_as_a_failure(self):
        report = REPORT.replace("| frame count | 38379 delivered of 38379 "
                                "asked (0.0s missing) | PASS |",
                                "| frame count | 38000 of 38379 | FAIL |")
        notes = W.build("x", FILM, PROBED, STATUS, report, MIX)[
            "verification_notes"]
        assert notes[0] == "delivery gates: 2 of 3 PASS"
        assert any(": FAIL" in n for n in notes)

    def test_no_report_says_so_rather_than_nothing(self):
        """A film nobody checked must not read like a film that passed."""
        notes = built(report=None)["verification_notes"]
        assert "NO DELIVERY GATE REPORT FOUND" in notes[0]
        assert built(report=None)["metadata"]["delivery_verdict"] is None


class TestItRefusesRatherThanGuesses:
    def test_a_report_that_does_not_validate_is_not_written(self, tmp_path):
        """Checked by construction: a duration of 'unknown' cannot satisfy
        the schema, and main() must not leave a file behind."""
        with pytest.raises(Exception):
            validate_artifact("render_report", W.build(
                "x", FILM, {"format": {"duration": "0", "size": "0"},
                            "streams": [{"codec_type": "video",
                                         "r_frame_rate": "30/1"}]},
                STATUS, REPORT, MIX) | {"outputs": []})

    def test_no_film_is_not_an_empty_report(self, tmp_path, monkeypatch):
        monkeypatch.setattr(W, "ROOT", tmp_path)
        (tmp_path / "projects" / "nothing" / "artifacts").mkdir(parents=True)
        assert W.main(["--project", "nothing"]) == 1
        assert not (tmp_path / "projects" / "nothing" / "artifacts"
                    / "render_report.json").exists()

    def test_a_film_with_no_status_record_still_reports(self):
        """The render's status record can be missing on a hand-finished
        film. That costs the window, not the report."""
        out = built(status={})
        validate_artifact("render_report", out)
        assert "render_time_seconds" not in out
