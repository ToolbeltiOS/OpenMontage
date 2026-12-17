"""The model's job ends at the decision; the runner does the arithmetic.

WHAT THIS COST, 2026-12-16

The bakumatsu edit stage spent its entire 81-turn cap — 24m22s, $9.27, 143
transcript turns — and produced a valid 151-cut `edit_decisions.json` whose
`total_duration_seconds` is 1279.3 against the measured narration's 1279.23.
That is the whole judgement the stage exists to make, and it made it right,
on the correct clock, unprompted.

It was then failed, because three of its five declared outputs were missing:

    missing: artifacts/render_props.json
    missing: renders/mix_final.wav
    missing: renders/mix_report.json

None of those three is a judgement. `lib/build_render_props.py` turns the EDL
into props and drives `lib/mix_audio.py` from the EDL's own `music` block,
which that artifact itself describes as "the source of truth ...
renders/mix_report.json is the measured RESULT of this block, not a second
opinion". Running it by hand afterwards took ninety seconds and needed no
model at all.

So the runner finishes them, before it judges the hand-off, whenever the EDL
validates. An EDL that does NOT validate is a stage that genuinely did not
finish, and nothing is built from it.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts" / "run_weekly.sh"
SOURCE = RUNNER.read_text()

START = "complete_stage_outputs() {"
END = "\nreconcile_stage() {"


def the_function() -> str:
    assert START in SOURCE, "complete_stage_outputs is gone or renamed"
    return SOURCE[SOURCE.index(START):SOURCE.index(END)]


def run_function(tmp_path: Path, stage: str, edl: dict | str | None,
                 ) -> subprocess.CompletedProcess:
    """Execute the real bash function against a fake repo.

    `$PY` is a script that records its arguments instead of building
    anything, so the test asserts WHAT THE RUNNER WOULD RUN without needing
    ffmpeg, a music library or 245 MB of mix.
    """
    repo = tmp_path / "repo"
    (repo / "projects" / "film" / "artifacts").mkdir(
        parents=True, exist_ok=True)
    if edl is not None:
        body = edl if isinstance(edl, str) else json.dumps(edl)
        (repo / "projects" / "film" / "artifacts"
         / "edit_decisions.json").write_text(body)

    calls = tmp_path / "calls.txt"
    fake_py = tmp_path / "fake_py"
    fake_py.write_text(
        "#!/bin/bash\n"
        f'echo "$@" >> {calls}\n'
        # the validator call is `-c <code> <repo> <edl>`; answer VALID unless
        # the EDL is the string "not json"
        'if [[ "$1" == "-c" ]]; then\n'
        '  if grep -q "not json" "$4" 2>/dev/null; then\n'
        '    echo "INVALID ValueError: no"\n'
        '  else\n'
        '    echo VALID\n'
        '  fi\n'
        '  exit 0\n'
        'fi\n'
        'exit 0\n')
    fake_py.chmod(0o755)

    script = (f'set -uo pipefail\n'
              f'REPO="{repo}"\nSLUG="film"\nPY="{fake_py}"\n'
              f'say() {{ printf "SAY %s\\n" "$*"; }}\n'
              f'{the_function()}\n'
              f'complete_stage_outputs "{stage}"\n')
    proc = subprocess.run(["bash", "-c", script], capture_output=True,
                          text=True, timeout=60)
    proc.calls = calls.read_text() if calls.exists() else ""   # type: ignore
    return proc


VALID_EDL = {"version": "1.0", "cuts": [{"id": "c001"}]}


class TestItBuildsWhenTheEdlIsGood:
    def test_it_runs_the_props_builder(self, tmp_path):
        proc = run_function(tmp_path, "edit", VALID_EDL)
        assert "build_render_props.py" in proc.calls, proc.calls
        assert "--project film" in proc.calls

    def test_it_points_the_builder_at_the_candidates_dir(self, tmp_path):
        """Where the EDL's bed paths resolve from: the beds are recorded as
        `trimmed/05nocti23.wav`, relative to assets/music/candidates."""
        proc = run_function(tmp_path, "edit", VALID_EDL)
        assert "assets/music/candidates" in proc.calls

    def test_it_reuses_the_audio_it_already_built(self, tmp_path):
        """--reuse-audio is hash-checked against the EDL, so it reuses only a
        mix THIS edit would have produced. Without it every judgement of the
        hand-off re-mixes 245 MB."""
        proc = run_function(tmp_path, "edit", VALID_EDL)
        assert "--reuse-audio" in proc.calls

    def test_it_says_what_it_is_doing(self, tmp_path):
        proc = run_function(tmp_path, "edit", VALID_EDL)
        assert "the runner builds the props and the mix itself" in proc.stdout


class TestItRefusesToBuildFromRubbish:
    def test_an_invalid_edl_builds_nothing(self, tmp_path):
        """A stage that wrote an unparseable EDL genuinely did not finish,
        and props built from one would be the half-artifact the reconciler
        exists to refuse."""
        proc = run_function(tmp_path, "edit", "not json")
        assert "build_render_props.py" not in proc.calls
        assert "does NOT validate" in proc.stdout

    def test_no_edl_at_all_builds_nothing(self, tmp_path):
        proc = run_function(tmp_path, "edit", None)
        assert "build_render_props.py" not in proc.calls

    def test_it_does_nothing_for_any_other_stage(self, tmp_path):
        for stage in ("assets", "scene_plan", "script", "compose"):
            proc = run_function(tmp_path, stage, VALID_EDL)
            assert "build_render_props.py" not in proc.calls, stage


class TestItRunsBeforeTheJudgement:
    """The ordering IS the fix. Built after the reconciler has spoken, the
    props would arrive one run too late every time."""

    def test_reconcile_stage_calls_it_first(self):
        body = SOURCE[SOURCE.index("\nreconcile_stage() {"):]
        body = body[:body.index("\n}")]
        # The CALL, not a comment that happens to name it: with the call
        # commented out, `"complete_stage_outputs" in body` still passed on
        # the explanatory line above it.
        call = '\n  complete_stage_outputs "$stage"'
        assert call in body, "reconcile_stage does not call it"
        assert body.index(call) < body.index("reconcile_checkpoint.py")

    def test_and_reconcile_stage_is_what_both_cap_paths_use(self):
        """So one choke point covers the wall cap and the turn cap. The
        2026-12-16 failure came through the turn cap; the assets failures
        came through the wall cap."""
        for marker in ("# ── WALL_CLOCK DECISION", "# ── MAX_TURNS DECISION"):
            start = SOURCE.index(marker)
            block = SOURCE[start:start + 3000]
            assert "reconcile_stage" in block, marker


class TestTheCaptionsCrashIsGuarded:
    """The same build, on the same film, then died printing a summary.

    `captions[-1]['endMs']` on an empty list — AFTER render_props.json had
    been written three lines above. The artifact was complete and the exit
    code said 1. Now that this build step is the gate between a valid edit
    and the render, an exit code that lies about finished work stops a film.
    """

    SOURCE = (ROOT / "lib" / "build_render_props.py").read_text()

    def test_the_index_is_guarded(self):
        assert "if captions:" in self.SOURCE
        # the first occurrence is in the comment explaining the crash
        where = self.SOURCE.rindex("captions[-1]")
        guard = self.SOURCE.rindex("if captions:", 0, where)
        assert where - guard < 400, \
            "captions[-1] is no longer inside the `if captions:` guard"

    def test_and_it_says_what_is_missing_instead(self):
        assert "captions: NONE" in self.SOURCE
        assert "align_narration.py" in self.SOURCE
