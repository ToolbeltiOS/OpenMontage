"""Work already recorded cannot be un-recorded by a re-entered stage.

THE SHAPE THAT PRODUCED THIS, 2026-12-16

The bakumatsu assets stage fetched three new beds — the shared library went
from two to five, the first new music on the channel since 2026-11-24 — and
was then killed by its 60-minute wall cap with the asset bank unfinished at
7 of 11 subjects. The music was done. The bank was not.

`known_before` is read from the library manifest at the START of a run, so
on the NEXT run those three beds are "already in the library", which is
true. The bug was what that then did to the record: `intake_record` rebuilt
`bed_intake.json` from its own run's rows, so a re-entered stage
re-ingesting the same three candidates — still sitting in
assets/music/candidates/ — would write `new_to_the_library: []`, and
`lib/checkpoint_reconcile.py` would refuse the hand-off for want of two new
beds that the library already held. The work would be done and the gate
would say it was not.

So the record is cumulative. It is NOT append-only: a bed is carried
forward only while it is still in the library, because a record that
survives the deletion of the file it describes is how a checkpoint comes to
claim something nobody can play.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "lib"))

import ingest_bed as I  # noqa: E402

#: The three bakumatsu actually fetched, with their measured windows.
THREE = [
    {"track": "Uplifting_Pills_-_Calm_Pill_19_20.wav", "source": "CalmPills",
     "seconds": 792.8, "hole_db": 6.09, "sha256": "a" * 64, "written": True},
    {"track": "05nocti23.wav", "source": "nocti23",
     "seconds": 627.4, "hole_db": 6.84, "sha256": "b" * 64, "written": True},
    {"track": "01_Everywhere_Drone.wav", "source": "EverywhereDrone",
     "seconds": 1749.3, "hole_db": 6.93, "sha256": "c" * 64, "written": True},
]
#: What the library held before any of this.
ORIGINAL_TWO = ["Ancient Civilisations - Alex Jones _ Xander Jones.wav",
                "Lake Jupiter - John Patitucci.wav"]


@pytest.fixture()
def film(tmp_path):
    project = tmp_path / "projects" / "film"
    (project / "artifacts").mkdir(parents=True)
    library = tmp_path / "state" / "music"
    library.mkdir(parents=True)
    return project, library


def manifest(library: Path, tracks: list[str]) -> None:
    (library / I.MANIFEST).write_text(json.dumps(
        {"beds": [{"track": t} for t in tracks]}, indent=1))


def record(project: Path, library: Path, rows: list[dict],
           known_before: set[str]) -> dict:
    path = I.intake_record(project, library, rows, known_before)
    return json.loads(path.read_text())


class TestTheReRunCannotEmptyIt:
    def test_the_first_run_records_three(self, film):
        project, library = film
        manifest(library, ORIGINAL_TWO + [r["track"] for r in THREE])
        out = record(project, library, THREE, set(ORIGINAL_TWO))
        assert len(out["new_to_the_library"]) == 3
        assert out.get("runs") is None            # nothing prior to merge

    def test_re_ingesting_the_same_three_leaves_it_at_three(self, film):
        """The test the fix exists for. Second run: the same three
        candidates, and `known_before` now contains them, so every row
        comes back as `already_in_the_library` and the fresh `new` list is
        empty."""
        project, library = film
        everything = ORIGINAL_TWO + [r["track"] for r in THREE]
        manifest(library, everything)
        record(project, library, THREE, set(ORIGINAL_TWO))

        out = record(project, library, THREE, set(everything))
        assert len(out["new_to_the_library"]) == 3, out["new_to_the_library"]
        assert {r["track"] for r in out["new_to_the_library"]} == \
            {r["track"] for r in THREE}
        assert out["runs"] == 2

    def test_the_measurements_survive_the_merge(self, film):
        project, library = film
        everything = ORIGINAL_TWO + [r["track"] for r in THREE]
        manifest(library, everything)
        record(project, library, THREE, set(ORIGINAL_TWO))
        out = record(project, library, THREE, set(everything))
        by_track = {r["track"]: r for r in out["new_to_the_library"]}
        assert by_track["05nocti23.wav"]["seconds"] == 627.4
        assert by_track["05nocti23.wav"]["hole_db"] == 6.84
        assert by_track["01_Everywhere_Drone.wav"]["sha256"] == "c" * 64

    def test_a_fourth_bed_on_a_later_run_is_added_not_substituted(self, film):
        project, library = film
        everything = ORIGINAL_TWO + [r["track"] for r in THREE]
        manifest(library, everything)
        record(project, library, THREE, set(ORIGINAL_TWO))

        fourth = {"track": "fourth.wav", "source": "x", "seconds": 300.0,
                  "hole_db": 5.0, "sha256": "d" * 64, "written": True}
        manifest(library, everything + ["fourth.wav"])
        out = record(project, library, [fourth], set(everything))
        assert len(out["new_to_the_library"]) == 4
        assert out["runs"] == 2

    def test_a_refusal_from_an_earlier_run_is_kept(self, film):
        project, library = film
        manifest(library, ORIGINAL_TWO)
        refused = {"source": "rb-102.mp3", "refused": "no steady 90s"}
        record(project, library, [refused], set(ORIGINAL_TWO))
        out = record(project, library,
                     [{"source": "exp041.mp3", "refused": "19.1 dB build"}],
                     set(ORIGINAL_TWO))
        sources = {r["source"] for r in out["refused"]}
        assert sources == {"rb-102.mp3", "exp041.mp3"}

    def test_a_refusal_is_not_duplicated_by_a_re_run(self, film):
        project, library = film
        manifest(library, ORIGINAL_TWO)
        refused = [{"source": "rb-102.mp3", "refused": "no steady 90s"}]
        record(project, library, refused, set(ORIGINAL_TWO))
        out = record(project, library, refused, set(ORIGINAL_TWO))
        assert len(out["refused"]) == 1

    def test_a_key_the_stage_recorded_itself_survives(self, film):
        """The 2026-12-16 blocker record, a shortlist, a licence-refusal
        list: a stage writes those into this file and an ingest run must not
        wipe them."""
        project, library = film
        manifest(library, ORIGINAL_TWO + [r["track"] for r in THREE])
        first = record(project, library, THREE, set(ORIGINAL_TWO))
        path = project / "artifacts" / "bed_intake.json"
        first["candidates_identified_but_not_downloaded"] = [{"item": "x"}]
        path.write_text(json.dumps(first))
        out = record(project, library, THREE,
                     set(ORIGINAL_TWO + [r["track"] for r in THREE]))
        assert out["candidates_identified_but_not_downloaded"] == [{"item": "x"}]


class TestItIsNotAppendOnly:
    """Cumulative is not the same as permanent. A record that outlives the
    file it describes is a checkpoint claiming something nobody can play."""

    def test_a_bed_deleted_from_the_library_is_dropped(self, film):
        project, library = film
        everything = ORIGINAL_TWO + [r["track"] for r in THREE]
        manifest(library, everything)
        record(project, library, THREE, set(ORIGINAL_TWO))

        # somebody cleared one out of the library
        manifest(library, [t for t in everything if t != "05nocti23.wav"])
        out = record(project, library, [], set(everything))
        tracks = {r["track"] for r in out["new_to_the_library"]}
        assert "05nocti23.wav" not in tracks
        assert len(tracks) == 2
        assert out["dropped_no_longer_in_the_library"] == ["05nocti23.wav"]

    def test_with_no_manifest_at_all_nothing_is_carried(self, film):
        """No library means no claim. Carrying a record forward against a
        library that cannot be read is the failure this guards."""
        project, library = film
        manifest(library, ORIGINAL_TWO + [r["track"] for r in THREE])
        record(project, library, THREE, set(ORIGINAL_TWO))
        (library / I.MANIFEST).unlink()
        out = record(project, library, [], set())
        assert out["new_to_the_library"] == []


class TestTheControl:
    """The reconciler's refusal is what made this matter, so prove it still
    reads this file the way the bug assumed."""

    def test_the_reconciler_counts_new_beds_from_this_file(self):
        import checkpoint_reconcile as R
        source = Path(R.__file__).read_text()
        assert "bed_intake" in source or "fresh" in source
        import checkpoint as C
        assert ("artifacts/bed_intake.json", "beds") in C.STAGE_OUTPUTS["assets"]
        assert C.MIN_NEW_BEDS == 2

    def test_an_empty_record_would_still_fail_the_hand_off(self, film):
        """So the merge is load-bearing: without it the second run writes
        exactly this, and two is the minimum."""
        project, library = film
        manifest(library, ORIGINAL_TWO + [r["track"] for r in THREE])
        out = record(project, library, [],
                     set(ORIGINAL_TWO + [r["track"] for r in THREE]))
        import checkpoint as C
        assert len(out["new_to_the_library"]) < C.MIN_NEW_BEDS
