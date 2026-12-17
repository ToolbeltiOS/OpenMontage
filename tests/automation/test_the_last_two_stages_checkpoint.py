"""`compose` and `publish` leave a checkpoint, agent or no agent.

WHAT THIS COST — counted 2026-12-17, verifying bakumatsu's publish against
the live API.

Seven published films, and not one `checkpoint_compose.json` or
`checkpoint_publish.json` between them:

    projects/*/checkpoint_{research,proposal,script,scene_plan,assets,edit}   present
    projects/*/checkpoint_{compose,publish}                                   NONE, EVER

No film was at fault. `compose` and `publish` are the two MODEL-FREE stages,
run from `run_weekly.sh` as plain commands, and no plain command in the chain
called `write_checkpoint.py`. So every film ended its life reading "an
artifact exists but no completed checkpoint" — which is also exactly what a
half-finished stage leaves behind, so the two states could not be told apart
by anything that reads them.

There was a second half. `lib/checkpoint.STAGE_OUTPUTS["publish"]` has always
named `artifacts/publish_log.json`, with a schema and a validator, and
`publish_doc.py` wrote `artifacts/publish.json` — a different file in a
different shape. So even a runner that tried to checkpoint the publish stage
would have been refused for a missing artifact; and because
`write_checkpoint.py` enforces stage order, the refusal arrived as a
PREREQUISITE VIOLATION naming `compose` one stage earlier. Bakumatsu's two
checkpoints were written by hand on 2026-12-17, and only after both missing
artifacts were built by hand first. That is the evidence this is real.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "lib"))

from schemas.artifacts import validate_artifact  # noqa: E402

RUNNER = ROOT / "scripts" / "run_weekly.sh"
SOURCE = RUNNER.read_text()

START = "checkpoint_stage() {"
END = "\nreconcile_stage() {"


def the_function() -> str:
    assert START in SOURCE, "checkpoint_stage is gone or renamed"
    return SOURCE[SOURCE.index(START):SOURCE.index(END)]


def run_function(tmp_path: Path, stage: str, artifacts: list[str],
                 rc: int = 0) -> subprocess.CompletedProcess:
    """Execute the real bash function with `$PY` recording its arguments."""
    calls = tmp_path / "calls.txt"
    fake_py = tmp_path / "fake_py"
    fake_py.write_text("#!/bin/bash\n"
                       f'echo "$@" >> {calls}\n'
                       f'echo "REFUSED: no" \n'
                       f'exit {rc}\n')
    fake_py.chmod(0o755)
    logdir = tmp_path / "logs"
    logdir.mkdir()
    script = (f'set -uo pipefail\n'
              f'REPO="{tmp_path}/repo"\nSLUG="film"\nPY="{fake_py}"\n'
              f'LOGDIR="{logdir}"\n'
              f'say() {{ printf "SAY %s\\n" "$*"; }}\n'
              f'{the_function()}\n'
              f'checkpoint_stage {stage} {" ".join(artifacts)}\n')
    proc = subprocess.run(["bash", "-c", script], capture_output=True,
                          text=True, timeout=60)
    proc.calls = calls.read_text() if calls.exists() else ""   # type: ignore
    return proc


class TestTheRunnerWritesThem:
    def test_the_compose_checkpoint_is_written_when_the_render_delivers(self):
        """Immediately after `await_render.py` returns 0 — which is also the
        path a RESUMED run takes, since the waiter returns 0 at once for a
        film already delivered."""
        delivered = SOURCE.index('0) say "the film is delivered')
        nextcase = SOURCE.index('2) fail "render"', delivered)
        branch = SOURCE[delivered:nextcase]
        assert "write_render_report.py" in branch
        assert "checkpoint_stage compose render_report" in branch

    def test_the_publish_checkpoint_is_written_after_the_upload(self):
        assert '[[ "$DRY_RUN" == "1" ]] || checkpoint_stage publish publish_log' \
            in SOURCE

    def test_it_comes_after_the_publisher_not_before(self):
        assert (SOURCE.index("scripts/publish_doc.py")
                < SOURCE.index("checkpoint_stage publish"))

    def test_a_dry_run_checkpoints_nothing(self):
        """A dry run uploads nothing, so publish_log.json does not exist and
        a checkpoint would be a claim about a film that was never published."""
        line = [l for l in SOURCE.splitlines()
                if "checkpoint_stage publish" in l][0]
        assert 'DRY_RUN' in line


class TestTheFunctionItself:
    def test_it_passes_the_stage_and_its_artifact(self, tmp_path):
        proc = run_function(tmp_path, "compose", ["render_report"])
        assert "--stage compose" in proc.calls, proc.calls
        assert "--artifact render_report" in proc.calls

    def test_it_passes_every_artifact_it_is_given(self, tmp_path):
        proc = run_function(tmp_path, "publish", ["publish_log", "cost_log"])
        assert "--artifact publish_log" in proc.calls
        assert "--artifact cost_log" in proc.calls

    def test_it_says_so_when_the_checkpoint_lands(self, tmp_path):
        proc = run_function(tmp_path, "publish", ["publish_log"], rc=0)
        assert "publish: checkpoint written" in proc.stdout

    def test_a_refusal_is_loud_and_not_fatal(self, tmp_path):
        """By the time this runs the film is rendered or already on the
        channel. Failing the week over bookkeeping is the worse error — but
        silence is what let seven films go by, so it must SAY so."""
        proc = run_function(tmp_path, "publish", ["publish_log"], rc=2)
        assert "NO CHECKPOINT" in proc.stdout
        assert proc.returncode == 0


class TestThePublisherWritesItsOwnArtifact:
    """`STAGE_OUTPUTS["publish"]` names publish_log.json. Now something
    writes it, and it validates before it lands."""

    LISTING = {
        "title": "Three Documents That Will Not Hold",
        "description": "There is a letter in Japan's compiled records.",
        "tags": ["bakumatsu", "meiji"],
        "chapters": [{"time": "00:00", "title": "Cold open"}],
        "containsSyntheticMedia": True,
    }

    def _log(self, publish_at):
        import publish_doc as P
        from datetime import datetime, timezone

        return P.publish_log(
            "bakumatsu", "mO29w43jOd8",
            "https://www.youtube.com/watch?v=mO29w43jOd8", self.LISTING,
            publish_at, datetime(2026, 12, 17, 5, 47, tzinfo=timezone.utc),
            "PLGLHDmJ31GMo", ["uploaded private"], ["set the End Screen"])

    def test_a_scheduled_film_validates(self):
        from datetime import datetime, timezone
        from schemas.artifacts import validate_artifact

        log = self._log(datetime(2026, 12, 21, 14, 0, tzinfo=timezone.utc))
        validate_artifact("publish_log", log)      # raises if it does not

    def test_a_scheduled_film_is_published_and_private(self):
        """THE PAIR THAT MUST NOT COLLAPSE INTO ONE FIELD. The publish ACTION
        completed — the file is on the channel, in the playlist, with its
        thumbnail — and nobody can see it yet. Read as one field, a scheduled
        film looks like a draft."""
        from datetime import datetime, timezone

        entry = self._log(
            datetime(2026, 12, 21, 14, 0, tzinfo=timezone.utc))["entries"][0]
        assert entry["status"] == "published"
        assert entry["visibility"] == "private"

    def test_a_film_published_now_is_public(self):
        entry = self._log(None)["entries"][0]
        assert entry["status"] == "published"
        assert entry["visibility"] == "public"
        assert self._log(None)["metadata"]["scheduled_utc"] is None

    def test_it_carries_the_metadata_that_went_out(self):
        from datetime import datetime, timezone

        used = self._log(datetime(2026, 12, 21, 14, 0, tzinfo=timezone.utc)
                         )["entries"][0]["metadata_used"]
        assert used["title"] == self.LISTING["title"]
        assert used["hashtags"] == self.LISTING["tags"]
        assert used["chapters"] == self.LISTING["chapters"]

    def test_it_records_what_the_api_cannot_answer(self):
        from datetime import datetime, timezone

        log = self._log(datetime(2026, 12, 21, 14, 0, tzinfo=timezone.utc))
        assert any("containsSyntheticMedia" in note
                   for note in log["metadata"]["the_api_cannot_answer"])

    def test_the_publisher_writes_it_beside_publish_json(self):
        src = (ROOT / "scripts" / "publish_doc.py").read_text()
        assert '(artifacts / "publish_log.json").write_text(' in src
        # before publish.json, so both carry the same final lists
        assert (src.index('(artifacts / "publish_log.json").write_text')
                < src.index('(artifacts / "publish.json").write_text'))

    def test_it_is_validated_before_it_lands(self):
        src = (ROOT / "scripts" / "publish_doc.py").read_text()
        assert (src.index('validate_artifact("publish_log", log)')
                < src.index('(artifacts / "publish_log.json").write_text'))


class TestThePublishEndToEnd:
    """A whole publish, with the API faked at the client: the two files the
    stage leaves, and the checkpoint that can now be written on one of them.

    The source assertions above survived a break that deleted the write
    itself — they matched text elsewhere in the same function. This does not.
    """

    @pytest.fixture
    def published(self, tmp_path, monkeypatch):
        import types

        import publish_doc as P
        import shared_state

        project = tmp_path / "projects" / "film"
        (project / "artifacts").mkdir(parents=True)
        (project / "renders").mkdir(parents=True)
        (project / "artifacts" / "listing.json").write_text(json.dumps({
            "title": "A Film", "description": "Words.", "tags": ["a", "b"],
            "categoryId": "27", "defaultLanguage": "en",
            "defaultAudioLanguage": "en", "license": "youtube",
            "embeddable": True, "publicStatsViewable": True,
            "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True,
            "chapters": [{"time": "00:00", "title": "Cold open"}],
            "entities": ["Edo"]}))
        (project / "renders" / "final.mp4").write_bytes(b"not really a film")
        (project / "renders" / "thumbnail.jpg").write_bytes(
            b"\xff\xd8JPEG\xff\xd9")

        monkeypatch.setenv(shared_state.STATE_DIR_ENV, str(tmp_path / "state"))
        monkeypatch.setattr(P, "check_token", lambda *a, **k: (True, "fine"))
        monkeypatch.setattr(P, "upload",
                            lambda *a, **k: "VIDEOID1234")

        class FakeYT:
            def thumbnails(self): return self
            def set(self, **k): return self
            def playlists(self): return self
            def playlistItems(self): return self
            def captions(self): return self
            def list(self, **k): return self
            def insert(self, **k): return self
            def execute(self):
                return {"items": [{"id": "PL1",
                                   "snippet": {"title": "Documentaries"}}],
                        "id": "PL1"}
        monkeypatch.setattr(P, "client", lambda: FakeYT())
        monkeypatch.setitem(sys.modules, "telegram", types.SimpleNamespace(
            send=lambda *a, **k: None, escape=lambda t: t,
            updates=lambda **k: []))

        rc = P.main(["--project", "film", "--root", str(tmp_path)])
        return rc, project / "artifacts"

    def test_it_publishes(self, published):
        rc, _ = published
        assert rc == 0

    def test_it_leaves_the_stages_declared_artifact(self, published):
        _, artifacts = published
        log = json.loads((artifacts / "publish_log.json").read_text())
        validate_artifact("publish_log", log)
        assert log["entries"][0]["video_id"] == "VIDEOID1234"
        assert log["entries"][0]["status"] == "published"
        assert log["entries"][0]["visibility"] == "private"

    def test_both_files_tell_the_same_story(self, published):
        _, artifacts = published
        log = json.loads((artifacts / "publish_log.json").read_text())
        record = json.loads((artifacts / "publish.json").read_text())
        assert log["entries"][0]["video_id"] == record["video_id"]
        assert log["entries"][0]["timestamp"] == record["uploaded"]
        assert log["metadata"]["scheduled_utc"] == record["publish_at"]
        # the same final lists, not a shorter earlier copy
        assert log["metadata"]["done"] == record["done"]
        assert log["metadata"]["manual"] == record["manual"]

    def test_the_schedule_is_the_free_monday_and_then_that_monday_is_taken(
            self, published):
        """The buffer, end to end. Nothing was in the ledger when this film
        published, so it took the soonest Monday — and the moment it was
        appended, that Monday became unavailable to the next film."""
        import publish_doc as P

        _, artifacts = published
        when = json.loads(
            (artifacts / "publish_log.json").read_text())["metadata"][
                "scheduled_utc"]
        assert when == P.next_free_monday(films=[]).isoformat()
        assert when[:10] in P.taken_dates()          # the ledger claims it now
        assert P.next_free_monday().isoformat() != when

    def test_the_artifact_is_acceptable_as_a_checkpoint_payload(self,
                                                                published):
        """THE POINT OF THE WHOLE ITEM. A publish checkpoint carrying this
        file validates — which is what `REFUSED: no artifact 'publish_log'`
        used to mean it did not."""
        from lib.checkpoint import validate_checkpoint

        _, artifacts = published
        log = json.loads((artifacts / "publish_log.json").read_text())
        validate_checkpoint({
            "version": "1.0", "project_id": "film",
            "pipeline_type": "narrated-documentary", "stage": "publish",
            "status": "completed", "human_approved": True,
            "timestamp": "2026-12-17T00:00:00+00:00",
            "artifacts": {"publish_log": log}})

    def test_the_writer_no_longer_refuses_for_a_missing_artifact(
            self, published):
        """What is left between the publisher and its checkpoint is stage
        ORDER, which the runner satisfies by having run the stages. It must
        never again be the artifact itself."""
        _, artifacts = published
        project_dir = artifacts.parent
        done = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "write_checkpoint.py"),
             "--project", "film", "--stage", "publish",
             "--artifact", "publish_log", "--human-approved",
             "--projects-dir", str(project_dir.parent)],
            capture_output=True, text=True)
        both = done.stdout + done.stderr
        assert "no artifact 'publish_log'" not in both, both
        assert "not valid JSON" not in both, both
