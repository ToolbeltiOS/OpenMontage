"""The artifact is the work; the checkpoint is bookkeeping.

WHY THIS EXISTS
---------------
Run #5, 2026-11-13, got this wrong twice in one night, in opposite
directions:

  * `scene_plan` wrote a valid 158-scene artifact at 20:56 and hit its
    40-turn cap at 20:57 — no checkpoint, so the run was failed and $5.83 of
    correct work was discarded. It had to be checkpointed by hand at 21:05
    before the film could carry on.

  * `assets` checkpointed `completed` at 21:33 and then kept working for 33
    minutes until the wall cap killed it at 22:06:51. The checkpoint embeds
    a 31,885-byte asset_manifest; the file on disk ended up 52,801 bytes,
    written at 22:08:50 — two minutes AFTER the kill, by a child that
    outlived it. The overrun was forgiven on a snapshot that was already
    half an hour stale.

`lib/checkpoint_reconcile.py` asks the question that should have been asked
both times: does the canonical artifact validate, and does the checkpoint
match the bytes the next stage will actually read?

WHY THESE TESTS DRIVE THE `research` STAGE
------------------------------------------
The logic is stage-agnostic, and `research` is the pipeline's first stage,
so it has no predecessors. `lib/checkpoint.py` refuses to advance a stage
whose predecessors are not complete AND whose artifacts pass their own
schemas — rightly — and a scene_plan fixture would therefore need a valid
research_brief, proposal_packet and script just to reach the code under
test. `proposal_packet` is not on this worktree's `.gitignore` allow-list,
so there is no real one here to borrow. That inheritance is not dodged: it
is asserted on its own, in TestItInheritsThePipelineOrder.

THE CONTROLS ARE THE POINT. Each is a way this could be a hole, not a fix:

  * a MISSING artifact must still fail;
  * an INVALID artifact must still fail — "the artifact validates" is worth
    nothing if invalid does not mean invalid;
  * the `script` stage must never reach `completed`, because that
    checkpoint carries `human_approved`, which is the owner's Telegram reply
    and nothing else. A runner that writes it is the self-approval hole of
    2026-11-12 reopened from the other side. It IS reconciled — to
    `awaiting_human`, so the gate posts — and the control is that
    `completed` stays unreachable from here.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from lib import checkpoint as C           # noqa: E402
from lib import checkpoint_reconcile as R  # noqa: E402

CLI = ROOT / "scripts" / "reconcile_checkpoint.py"

#: The smallest scene_plan that passes its schema. Used only by the
#: pipeline-order test, where nothing is expected to be written.
A_SCENE_PLAN = {
    "version": "1.0",
    "scenes": [
        {"id": "s001", "type": "broll", "description": "a photograph",
         "start_seconds": 0.0, "end_seconds": 4.0,
         "script_section_id": "cold_open"},
    ],
}


def real_artifact(name: str) -> dict:
    """A DELIVERED film's artifact, so the schema under test is the real one.

    The same device as the `brief` fixture in
    tests/automation/test_write_checkpoint.py: hand-built artifacts drift
    from the schemas, and a test that validates against its own idea of the
    shape proves nothing about the pipeline.
    """
    for film in ("king-tut", "noah", "easter-island",
                 "they-said-it-couldnt-be-built"):
        path = ROOT / "projects" / film / "artifacts" / f"{name}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    pytest.skip(f"no delivered {name}.json in this worktree")


@pytest.fixture
def script_first(monkeypatch):
    """Put `script` first in the pipeline, so it has no predecessors.

    The script tests below are about THE GATE. Satisfying the order check
    instead would need a schema-valid `proposal_packet`, and there is no
    delivered one in this worktree — an earlier version of this helper
    borrowed `real_artifact("proposal_packet")` and silently SKIPPED all five
    tests, which is worse than not having them.

    Patched on `R.C`, the module object the reconciler itself holds:
    lib/checkpoint.py is importable both as `checkpoint` and as
    `lib.checkpoint`, and those are two module objects for one file, so
    patching the wrong one patches nothing. The order rule keeps its own
    test in TestItInheritsThePipelineOrder.
    """
    monkeypatch.setattr(R.C, "get_pipeline_stages",
                        lambda _pipeline=None: ["script", "scene_plan",
                                                "assets", "edit", "compose",
                                                "publish"])


@pytest.fixture
def film(tmp_path):
    """A project whose research_brief is on disk, valid, and uncheckpointed.

    This is run #5's scene_plan state, at the one stage a fixture can reach
    without three predecessors: the work is done and nothing recorded it.
    """
    brief = real_artifact("research_brief")
    C.init_project("a-film", title="A Film",
                   pipeline_type="narrated-documentary",
                   pipeline_dir=tmp_path,
                   style_playbook="wak3up-documentary")
    art = tmp_path / "a-film" / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    path = art / "research_brief.json"
    path.write_text(json.dumps(brief))
    return tmp_path, path


def valid(name: str, blob) -> bool:
    try:
        C.validate_artifact(name, blob)
        return True
    except Exception:                               # noqa: BLE001
        return False


def test_the_fixture_is_actually_valid(film):
    """If this fails, every other test in the file is meaningless."""
    _, path = film
    assert valid("research_brief", json.loads(path.read_text()))


class TestCaseOneTheCheckpointThatWasNeverWritten:
    """scene_plan, run #5: a valid artifact and no checkpoint."""

    def test_it_writes_the_checkpoint_and_carries_on(self, film):
        projects, _ = film
        rc, verdict, lines = R.reconcile(projects, "a-film", "research")
        assert rc == 0
        assert verdict == "WROTE"
        assert any("no checkpoint" in line for line in lines)
        assert (projects / "a-film" / "checkpoint_research.json").exists()

    def test_what_it_writes_is_completed(self, film):
        projects, _ = film
        R.reconcile(projects, "a-film", "research")
        written = C.read_checkpoint(projects, "a-film", "research")
        assert written["status"] == "completed"
        assert "research_brief" in written["artifacts"]

    def test_resume_state_can_then_read_it(self, film):
        """The whole purpose: the next stage must see this stage as done."""
        projects, _ = film
        R.reconcile(projects, "a-film", "research")
        assert "research" in C.get_completed_stages(projects, "a-film")

    def test_it_records_that_the_runner_wrote_it(self, film):
        """Provenance, so nobody later reads this as the stage's own word."""
        projects, _ = film
        R.reconcile(projects, "a-film", "research")
        written = C.read_checkpoint(projects, "a-film", "research")
        assert written["metadata"]["reconciled_by"].startswith("the runner")

    def test_it_is_idempotent(self, film):
        projects, _ = film
        R.reconcile(projects, "a-film", "research")
        rc, verdict, lines = R.reconcile(projects, "a-film", "research")
        assert (rc, verdict) == (0, "FRESH")
        assert any("byte for byte" in line for line in lines)


class TestCaseTwoTheCheckpointWrittenTooEarly:
    """assets, run #5: a `completed` checkpoint 33 minutes stale."""

    @staticmethod
    def _rewrite_same_meaning(path: Path) -> int:
        """Change the artifact's BYTES while keeping it valid.

        Which is the assets failure in miniature: the stage kept writing,
        the artifact stayed legal, and the checkpoint's embedded copy
        stopped being the thing the next stage would read.
        """
        blob = json.loads(path.read_text())
        path.write_text(json.dumps(blob, indent=2))
        return path.stat().st_size

    def test_a_changed_artifact_makes_the_checkpoint_stale(self, film):
        projects, path = film
        R.reconcile(projects, "a-film", "research")
        before = path.stat().st_size
        after = self._rewrite_same_meaning(path)
        assert after != before, "the fixture did not change the bytes"

        rc, verdict, lines = R.reconcile(projects, "a-film", "research")
        assert rc == 0
        assert verdict == "REWROTE"
        assert any("MID-STAGE" in line for line in lines)
        assert any(str(before) in line and str(after) in line
                   for line in lines), lines

    def test_the_rewrite_carries_the_artifacts_FINAL_bytes(self, film):
        """Not the snapshot. Anything reading run #5's assets checkpoint saw
        31,885 bytes of a file that ended up 52,801."""
        projects, path = film
        R.reconcile(projects, "a-film", "research")
        self._rewrite_same_meaning(path)
        R.reconcile(projects, "a-film", "research")
        written = C.read_checkpoint(projects, "a-film", "research")
        assert R.recorded_fingerprints(written)["research_brief"] == \
            R.fingerprint(path)
        assert written["artifacts"]["research_brief"] == \
            json.loads(path.read_text())

    def test_a_checkpoint_with_no_fingerprint_is_rewritten(self, film):
        """Every checkpoint written before 2026-11-14, including the four
        run #5 left behind. Unknowable is not the same as matching."""
        projects, path = film
        C.write_checkpoint(projects, "a-film", "research", "completed",
                           {"research_brief": json.loads(path.read_text())},
                           pipeline_type="narrated-documentary",
                           human_approval_required=True, human_approved=True)
        assert not R.recorded_fingerprints(
            C.read_checkpoint(projects, "a-film", "research"))
        rc, verdict, lines = R.reconcile(projects, "a-film", "research")
        assert (rc, verdict) == (0, "REWROTE")
        assert any("records no fingerprint" in line for line in lines)

    def test_write_checkpoint_stamps_one_so_FRESH_is_reachable(self, film):
        """The CLI the stages use has to co-operate, or every checkpoint is
        rewritten forever and the staleness signal means nothing."""
        projects, path = film
        done = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "write_checkpoint.py"),
             "--project", "a-film", "--stage", "research",
             "--artifact", "research_brief", "--human-approved",
             "--projects-dir", str(projects)],
            capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        written = C.read_checkpoint(projects, "a-film", "research")
        assert R.recorded_fingerprints(written)["research_brief"] == \
            R.fingerprint(path)
        assert R.reconcile(projects, "a-film", "research")[:2] == (0, "FRESH")


class TestTheControls:
    def test_a_missing_artifact_still_fails(self, film):
        projects, path = film
        path.unlink()
        rc, verdict, _ = R.reconcile(projects, "a-film", "research")
        assert (rc, verdict) == (1, "MISSING")
        assert not (projects / "a-film" / "checkpoint_research.json").exists()

    def test_an_invalid_artifact_still_fails(self, film):
        """THE CONTROL THE OWNER ASKED FOR. The rule is "the artifact
        validates", so an artifact that does not must be worth nothing."""
        projects, path = film
        broken = {"version": "1.0"}
        assert not valid("research_brief", broken), "choose a worse artifact"
        path.write_text(json.dumps(broken))
        rc, verdict, lines = R.reconcile(projects, "a-film", "research")
        assert (rc, verdict) == (1, "INVALID")
        assert any("does not validate" in line for line in lines)
        assert not (projects / "a-film" / "checkpoint_research.json").exists()

    def test_the_failure_quotes_the_validator(self, film):
        """So the run log says what is wrong with it, not merely that
        something is."""
        projects, path = film
        path.write_text(json.dumps({"version": "1.0"}))
        _, _, lines = R.reconcile(projects, "a-film", "research")
        assert any("required property" in line for line in lines), lines

    def test_half_written_json_still_fails(self, film):
        """A stage killed mid-write leaves a truncated file, which is the
        state the old comment assumed was ALWAYS the case."""
        projects, path = film
        path.write_text(json.dumps(json.loads(path.read_text()))[:120])
        rc, verdict, _ = R.reconcile(projects, "a-film", "research")
        assert (rc, verdict) == (1, "UNREADABLE")

    def test_failing_does_not_destroy_a_good_checkpoint(self, film):
        projects, path = film
        R.reconcile(projects, "a-film", "research")
        before = (projects / "a-film"
                  / "checkpoint_research.json").read_text()
        path.write_text(json.dumps({"version": "1.0"}))
        rc, _, _ = R.reconcile(projects, "a-film", "research")
        assert rc == 1
        assert (projects / "a-film"
                / "checkpoint_research.json").read_text() == before

    def test_the_script_stage_never_reaches_completed(self, film, script_first):
        """THE SELF-APPROVAL HOLE, FROM THE OTHER SIDE. The script
        checkpoint's human_approved is the owner's reply at the Telegram
        gate. A runner that writes it means a --resume skips the only human
        gate in the pipeline on the strength of nobody's approval — which
        happened on 2026-11-12 and cost $24.55.

        The reconciler now WRITES this checkpoint, so the control is tighter
        than "it refused": the status must be awaiting_human and the
        approval flag must be false.
        """
        projects, _ = film
        art = projects / "a-film" / "artifacts"
        (art / "script.json").write_text(json.dumps(real_artifact("script")))
        rc, verdict, lines = R.reconcile(projects, "a-film", "script")
        assert (rc, verdict) == (0, "AWAITING HUMAN")
        written = json.loads((projects / "a-film"
                              / "checkpoint_script.json").read_text())
        assert written["status"] == "awaiting_human"
        assert written.get("human_approved") is False
        assert any("NOT an approval" in line for line in lines)

    def test_an_approval_already_on_disk_is_not_touched(self, film, script_first):
        """A `completed` script checkpoint is somebody's answer. Reconciling
        over it — even to awaiting_human — would ask them again."""
        projects, _ = film
        art = projects / "a-film" / "artifacts"
        (art / "script.json").write_text(json.dumps(real_artifact("script")))
        R.reconcile(projects, "a-film", "script")
        path = projects / "a-film" / "checkpoint_script.json"
        approved = json.loads(path.read_text())
        approved.update(status="completed", human_approved=True)
        path.write_text(json.dumps(approved))
        before = path.read_text()

        rc, verdict, _ = R.reconcile(projects, "a-film", "script")
        assert (rc, verdict) == (0, "ALREADY APPROVED")
        assert path.read_text() == before

    def test_reconciling_twice_leaves_it_at_its_gate(self, film, script_first):
        projects, _ = film
        art = projects / "a-film" / "artifacts"
        (art / "script.json").write_text(json.dumps(real_artifact("script")))
        assert R.reconcile(projects, "a-film", "script")[1] == "AWAITING HUMAN"
        rc, verdict, _ = R.reconcile(projects, "a-film", "script")
        assert (rc, verdict) == (0, "AT ITS GATE")

    def test_the_gate_still_has_to_post_afterwards(self, film, script_first):
        """`stage_done` counts only `completed`, so the runner's own skip
        ("already approved — not asking again") stays unreachable."""
        projects, _ = film
        art = projects / "a-film" / "artifacts"
        (art / "script.json").write_text(json.dumps(real_artifact("script")))
        R.reconcile(projects, "a-film", "script")
        import sys
        sys.path.insert(0, str(Path(R.__file__).resolve().parents[1]
                               / "scripts"))
        done = subprocess.run(
            [sys.executable,
             str(Path(R.__file__).resolve().parents[1] / "scripts"
                 / "resume_state.py"),
             "--project", "a-film", "--stage", "script", "--is-done",
             "--projects-dir", str(projects)],
            capture_output=True, text=True)
        assert done.returncode != 0, (
            "awaiting_human must not count as done, or the gate is skipped")

    def test_a_valid_script_is_still_not_an_approval(self, film, script_first):
        """The gate is about WHOSE word the checkpoint is, not about the
        artifact. A perfect script must not be enough to pass it."""
        projects, _ = film
        art = projects / "a-film" / "artifacts"
        script = real_artifact("script")
        (art / "script.json").write_text(json.dumps(script))
        assert valid("script", script)
        R.reconcile(projects, "a-film", "script")
        written = json.loads((projects / "a-film"
                              / "checkpoint_script.json").read_text())
        assert written["status"] != "completed"
        assert written.get("human_approved") is not True

    def test_it_will_not_touch_a_stage_at_a_gate(self, film):
        projects, path = film
        C.write_checkpoint(projects, "a-film", "research", "awaiting_human",
                           {"research_brief": json.loads(path.read_text())},
                           pipeline_type="narrated-documentary",
                           human_approval_required=True)
        rc, verdict, _ = R.reconcile(projects, "a-film", "research")
        assert (rc, verdict) == (1, "AWAITING HUMAN")
        assert C.read_checkpoint(projects, "a-film",
                                 "research")["status"] == "awaiting_human"

    def test_a_stage_with_no_canonical_artifact_is_refused(self, film):
        projects, _ = film
        rc, verdict, _ = R.reconcile(projects, "a-film", "not-a-stage")
        assert (rc, verdict) == (1, "UNKNOWN STAGE")


class TestItInheritsThePipelineOrder:
    """A checkpoint written out of order would be a worse hole than the one
    this fixes: a stage marked done on a film whose script was never
    approved. `lib/checkpoint.py` refuses that, and the reconciler must not
    find a way around it.
    """

    def test_it_cannot_checkpoint_a_stage_whose_predecessors_are_missing(
            self, tmp_path):
        C.init_project("bare", title="Bare",
                       pipeline_type="narrated-documentary",
                       pipeline_dir=tmp_path,
                       style_playbook="wak3up-documentary")
        art = tmp_path / "bare" / "artifacts"
        art.mkdir(parents=True, exist_ok=True)
        (art / "scene_plan.json").write_text(json.dumps(A_SCENE_PLAN))
        assert valid("scene_plan", A_SCENE_PLAN), "the artifact must be good"
        rc, verdict, lines = R.reconcile(tmp_path, "bare", "scene_plan")
        assert rc == 1
        assert verdict == "REFUSED BY THE CHECKPOINT RULES"
        assert any("PREREQUISITE VIOLATION" in line for line in lines), lines
        assert not (tmp_path / "bare" / "checkpoint_scene_plan.json").exists()

    def test_the_refusal_is_reported_and_not_raised(self, tmp_path):
        """It used to propagate, which put a traceback in the run log and
        made the verdict depend on WHICH of the two `checkpoint` module
        objects was imported first — `checkpoint` or `lib.checkpoint`. The
        test passed alone and failed in the suite."""
        C.init_project("bare2", title="Bare",
                       pipeline_type="narrated-documentary",
                       pipeline_dir=tmp_path,
                       style_playbook="wak3up-documentary")
        art = tmp_path / "bare2" / "artifacts"
        art.mkdir(parents=True, exist_ok=True)
        (art / "scene_plan.json").write_text(json.dumps(A_SCENE_PLAN))
        rc, _, lines = R.reconcile(tmp_path, "bare2", "scene_plan")
        assert rc == 1
        assert any("Nothing was written" in line for line in lines)


class TestTheCLI:
    def test_it_exists_and_is_executable(self):
        assert CLI.exists()
        assert CLI.stat().st_mode & 0o111

    def test_it_exits_zero_and_names_the_verdict(self, film):
        projects, _ = film
        done = subprocess.run(
            [sys.executable, str(CLI), "--project", "a-film",
             "--stage", "research", "--projects-dir", str(projects)],
            capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        assert "reconcile: WROTE" in done.stdout

    def test_it_exits_one_on_a_missing_artifact(self, film):
        projects, path = film
        path.unlink()
        done = subprocess.run(
            [sys.executable, str(CLI), "--project", "a-film",
             "--stage", "research", "--projects-dir", str(projects)],
            capture_output=True, text=True)
        assert done.returncode == 1
        assert "MISSING" in done.stdout

    def test_quiet_prints_the_verdict_word_only(self, film):
        projects, _ = film
        done = subprocess.run(
            [sys.executable, str(CLI), "--project", "a-film", "--quiet",
             "--stage", "research", "--projects-dir", str(projects)],
            capture_output=True, text=True)
        assert done.stdout.strip() == "WROTE"

    def test_the_runner_calls_it(self):
        weekly = (ROOT / "scripts" / "run_weekly.sh").read_text()
        assert "scripts/reconcile_checkpoint.py" in weekly
        assert "reconcile_stage() {" in weekly

    def test_the_runner_reconciles_a_stage_that_ended_well_too(self):
        """"Written only after the artifact stops changing" is only enforced
        if EVERY stage is reconciled once it has exited. A stage that
        checkpoints early and then exits 0 is the assets failure without
        the wall cap."""
        weekly = (ROOT / "scripts" / "run_weekly.sh").read_text()
        body = weekly[weekly.index("pipeline_stage() {"):]
        body = body[:body.index("\n}\n")]
        assert "reconcile_stage" in body
        assert "MID-STAGE" in body or "mid-stage" in body.lower()


#: A schema-valid edit_decisions and nothing else: the shape of a stage that
#: wrote its headline artifact and left the render four files short.
EDIT_DECISIONS = {
    "version": "1.0",
    "render_runtime": "remotion",
    "cuts": [{"id": "c001", "in_seconds": 0.0, "out_seconds": 4.0,
              "source": "assets/images/bank/x.jpg"}],
}


@pytest.fixture
def edit_film(tmp_path):
    """A project whose edit stage left ONLY `edit_decisions.json`.

    Driven at `edit` rather than `research` — unlike every fixture above —
    because `edit` is the one stage that owes more than one output, and the
    incompleteness check returns before `_write`, so the pipeline-order
    rules that would otherwise demand valid predecessors are never reached.
    """
    project = tmp_path / "shortfall"
    (project / "artifacts").mkdir(parents=True)
    (project / "artifacts" / "edit_decisions.json").write_text(
        json.dumps(EDIT_DECISIONS), encoding="utf-8")
    return tmp_path


def _complete(root):
    """The other four outputs the edit stage owes, non-empty."""
    project = root / "shortfall"
    (project / "artifacts" / "render_props.json").write_text("{}")
    (project / "renders").mkdir(exist_ok=True)
    (project / "renders" / "mix_final.wav").write_bytes(b"RIFF....WAVE")
    (project / "renders" / "mix_report.json").write_text("{}")
    trimmed = project / "assets" / "music" / "candidates" / "trimmed"
    trimmed.mkdir(parents=True, exist_ok=True)
    (trimmed / "bed_dark_drone.wav").write_bytes(b"RIFF....WAVE")


class TestAStageOwesItsWholeHandOff:
    """A checkpoint says the hand-off is complete. It was written on the
    strength of ONE file.

    `run_weekly.sh` carried a hand-written check for exactly this — "the
    edit stage did not leave: ..." — naming two of the five paths the edit
    stage owes, which is the tell: the bookkeeping could not be trusted to
    notice, so the render had to re-ask, badly.
    """

    def test_edit_decisions_alone_does_not_reconcile(self, edit_film):
        """THE CONTROL."""
        rc, verdict, _ = R.reconcile(edit_film, "shortfall", "edit")
        assert (rc, verdict) == (1, "INCOMPLETE")

    def test_it_writes_no_checkpoint(self, edit_film):
        R.reconcile(edit_film, "shortfall", "edit")
        assert not list((edit_film / "shortfall").glob("checkpoint_*.json")), (
            "a checkpoint was written for a stage that owes four more files")

    def test_it_names_every_missing_output(self, edit_film):
        _, _, lines = R.reconcile(edit_film, "shortfall", "edit")
        said = "\n".join(lines)
        for owed in ("render_props.json", "mix_final.wav", "mix_report.json",
                     "trimmed"):
            assert owed in said, f"the report does not mention {owed}"

    def test_the_valid_artifact_is_not_held_against_the_stage(self, edit_film):
        """The distinction worth keeping: the artifact IS fine. What is
        missing is the rest of the hand-off, and the message should say so
        rather than implying the file is bad."""
        _, _, lines = R.reconcile(edit_film, "shortfall", "edit")
        assert "validates" in "\n".join(lines)

    def test_the_whole_set_gets_past_the_check(self, edit_film):
        _complete(edit_film)
        _, verdict, _ = R.reconcile(edit_film, "shortfall", "edit")
        assert verdict != "INCOMPLETE"

    def test_an_empty_trimmed_directory_is_not_a_trimmed_directory(
            self, edit_film):
        """`mkdir` is not the work. mix_report.json names the beds the mix
        was made from, and an empty directory makes that record
        unfollowable — which is the defect the directory is checked for."""
        _complete(edit_film)
        trimmed = (edit_film / "shortfall" / "assets" / "music"
                   / "candidates" / "trimmed")
        for child in trimmed.iterdir():
            child.unlink()
        rc, verdict, lines = R.reconcile(edit_film, "shortfall", "edit")
        assert (rc, verdict) == (1, "INCOMPLETE")
        assert "empty" in "\n".join(lines)

    def test_a_zero_byte_output_does_not_count(self, edit_film):
        _complete(edit_film)
        (edit_film / "shortfall" / "renders" / "mix_final.wav").write_bytes(b"")
        rc, verdict, lines = R.reconcile(edit_film, "shortfall", "edit")
        assert (rc, verdict) == (1, "INCOMPLETE")
        assert "0 bytes" in "\n".join(lines)

    def test_a_single_output_stage_is_unaffected(self, film):
        """Every other stage declares exactly its canonical artifact, so
        nothing above this class changes behaviour."""
        projects, _ = film
        rc, verdict, _ = R.reconcile(projects, "a-film", "research")
        assert rc == 0, verdict


class TestTheDeclarationCannotDisagreeWithItself:
    def test_every_stage_with_a_canonical_artifact_declares_its_outputs(self):
        import lib.checkpoint as C
        for stage in C.CANONICAL_STAGE_ARTIFACTS:
            assert stage in C.STAGE_OUTPUTS, (
                f"{stage} has a canonical artifact but no declared output "
                f"set, so the reconciler would check nothing for it")

    def test_the_canonical_artifact_is_the_first_output(self):
        """Two tables naming what a stage produces is one too many unless
        they are held in step."""
        import lib.checkpoint as C
        for stage, outputs in C.STAGE_OUTPUTS.items():
            canonical = C.CANONICAL_STAGE_ARTIFACTS.get(stage)
            if canonical is None:
                continue
            first, kind = outputs[0]
            assert first == f"artifacts/{canonical}.json", (
                f"{stage}: declares {first} first, but its canonical "
                f"artifact is {canonical}")
            assert kind == "artifact"

    @staticmethod
    def edit_prompt() -> str:
        """Just the edit stage's prompt, and nothing after it.

        THE FIRST VERSION OF THIS WAS VACUOUS. It sliced from
        `pipeline_stage edit ` to the next `pipeline_stage ` — but `edit` is
        the LAST stage in the file, so the search returned -1 and the slice
        ran 209 lines to the end of the script. Every output "appeared in
        the prompt" because its name appeared SOMEWHERE LATER in the file;
        `trimmed` matched a comment on the pre-render check, and the test
        passed while the prompt did not name it at all.

        So the end is anchored on the prompt's own last words, and asserted.
        """
        runner = (Path(__file__).resolve().parents[2]
                  / "scripts" / "run_weekly.sh").read_text()
        start = runner.index('pipeline_stage edit ')
        end = runner.index('STOP."', start) + len('STOP."')
        prompt = runner[start:end]
        assert "pipeline_stage" not in prompt[20:], (
            "the slice ran past the edit prompt into another stage")
        return prompt

    def test_the_slice_is_the_prompt_and_not_the_rest_of_the_file(self):
        """The guard on the test above, because without it that test cannot
        fail."""
        prompt = self.edit_prompt()
        assert prompt.rstrip().endswith('STOP."')
        assert "<b>cost</b>" not in prompt, "the slice reached the run summary"
        assert len(prompt) < 6000, f"{len(prompt)} chars is not one prompt"

    def test_the_edit_stage_prompt_names_every_output_it_owes(self):
        """"The stage prompt names the set" — otherwise the agent is being
        marked against a list it was never given."""
        import lib.checkpoint as C
        prompt = self.edit_prompt()
        for rel, _kind in C.STAGE_OUTPUTS["edit"]:
            leaf = rel.rstrip("/").split("/")[-1]
            assert leaf in prompt, (
                f"the edit stage prompt never mentions {leaf}, but the "
                f"reconciler will fail the stage without it")
