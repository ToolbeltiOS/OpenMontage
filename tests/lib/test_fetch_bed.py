"""Fetching a bed: the licence is read before the bytes are.

WHY THE CONTROL IS THE POINT OF THIS FILE

Two consecutive assets stages could not satisfy the two-new-beds hand-off
because they had no sanctioned way to download a file — pearl-harbor on
2026-11-20 with three refused `curl` shapes and four WebFetch size
failures, bakumatsu on 2026-12-16 with the same. The fix is a narrow tool
rather than a looser rule for `curl`, and the whole argument for it is that
it reads the licence first.

That claim is cheap to make and has exactly one proof: when an item is
NonCommercial, NO AUDIO REQUEST IS MADE AT ALL. So the fetcher here records
every URL it is asked for, and the control asserts the audio URL is not
among them and that nothing landed on disk. A test that only checked the
exit code would pass just as well on a tool that downloads 40 MB and then
deletes it.

NC AND ND ARE REFUSED ON PURPOSE, not by omission. The channel is
monetised, so NonCommercial is not a licence it can use; and ingest trims
every file that enters the library into a loopable bed, which is a
derivative, so NoDerivatives cannot survive the next step.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_bed as F  # noqa: E402

CC0 = "http://creativecommons.org/publicdomain/zero/1.0/"
PDM = "https://creativecommons.org/publicdomain/mark/1.0/"
BY = "https://creativecommons.org/licenses/by/4.0/"
BY_SA = "https://creativecommons.org/licenses/by-sa/3.0/"
BY_NC = "https://creativecommons.org/licenses/by-nc/4.0/"
BY_NC_SA = "https://creativecommons.org/licenses/by-nc-sa/4.0/"
BY_NC_ND = "https://creativecommons.org/licenses/by-nc-nd/4.0/"
BY_ND = "https://creativecommons.org/licenses/by-nd/4.0/"


def item(licence: str | None, files=None) -> dict:
    meta = {"identifier": "CalmPills", "title": "Calm Pills"}
    if licence:
        meta["licenseurl"] = licence
    return {"metadata": meta,
            "files": files if files is not None else
            [{"name": "notes.txt", "size": "900"},
             {"name": "calm_pill_one.mp3", "size": "41000000"},
             {"name": "calm_pill_two.mp3", "size": "52000000"}]}


@pytest.fixture()
def wired(tmp_path, monkeypatch):
    """A fetcher that records every URL asked for and touches no network."""
    asked: list[str] = []
    state = {"metadata": item(CC0), "ingest_stdout": "took calm_pill_two.mp3",
             "ingest_rc": 0}

    def fake_json(url, timeout=30):
        asked.append(url)
        if state["metadata"] is None:
            raise OSError("no such item")
        return state["metadata"]

    def fake_file(url, dest, timeout=300):
        asked.append(url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"\x00" * 2048)
        return 2048

    class FakeIngest:
        def __init__(self, rc, out):
            self.returncode, self.stdout, self.stderr = rc, out, ""

    def fake_run(cmd, **_kw):
        asked.append("INGEST " + " ".join(str(c) for c in cmd[-3:]))
        return FakeIngest(state["ingest_rc"], state["ingest_stdout"])

    monkeypatch.setattr(F, "fetch_json", fake_json)
    monkeypatch.setattr(F, "fetch_file", fake_file)
    monkeypatch.setattr(F.subprocess, "run", fake_run)
    (tmp_path / "projects" / "film").mkdir(parents=True)
    return {"asked": asked, "state": state, "root": tmp_path,
            "candidates": tmp_path / "projects" / "film" / "assets" /
                          "music" / "candidates"}


def run(wired, *extra) -> int:
    return F.main(["--project", "film", "--identifier", "CalmPills",
                   "--root", str(wired["root"]), *extra])


class TestTheControlAnNCItemIsRefusedBeforeDownload:
    """The one test this tool exists to pass."""

    def test_no_audio_request_is_made(self, wired, capsys):
        wired["state"]["metadata"] = item(BY_NC)
        assert run(wired) == 1
        out = capsys.readouterr().out
        assert "VERDICT: refused_licence" in out
        assert "NonCommercial" in out and "monetised" in out
        # The proof: exactly one request, and it was the metadata.
        assert wired["asked"] == [
            "https://archive.org/metadata/CalmPills"], wired["asked"]
        assert not any("download" in u for u in wired["asked"])

    def test_and_nothing_is_written_to_disk(self, wired):
        wired["state"]["metadata"] = item(BY_NC)
        run(wired)
        assert not wired["candidates"].exists() or \
            list(wired["candidates"].iterdir()) == []

    def test_and_ingest_is_never_reached(self, wired):
        wired["state"]["metadata"] = item(BY_NC)
        run(wired)
        assert not any(u.startswith("INGEST") for u in wired["asked"])

    @pytest.mark.parametrize("licence,flag", [
        (BY_NC, "NonCommercial"), (BY_NC_SA, "NonCommercial"),
        (BY_NC_ND, "NonCommercial"), (BY_ND, "NoDerivatives")])
    def test_every_nc_and_nd_variant_is_refused_the_same_way(
            self, wired, capsys, licence, flag):
        wired["state"]["metadata"] = item(licence)
        assert run(wired) == 1
        out = capsys.readouterr().out
        assert "refused_licence" in out and flag in out
        assert wired["asked"] == ["https://archive.org/metadata/CalmPills"]


class TestWhatIsAllowed:
    @pytest.mark.parametrize("licence,name", [
        (CC0, "CC0"), (PDM, "Public Domain Mark"),
        (BY, "CC BY"), (BY_SA, "CC BY-SA")])
    def test_the_four_permissive_licences_pass(self, licence, name):
        allowed, got, _why = F.classify_licence(licence)
        assert allowed and got == name

    @pytest.mark.parametrize("licence", [BY_NC, BY_NC_SA, BY_NC_ND, BY_ND])
    def test_and_the_restrictive_ones_do_not(self, licence):
        assert F.classify_licence(licence)[0] is False

    def test_by_nc_is_not_read_as_by(self):
        """The substring trap: 'by-nc' contains 'by' and 'by-nc-sa'
        contains 'by-sa'. The token is matched, not the substring."""
        assert F.classify_licence(BY)[0] is True
        assert F.classify_licence(BY_NC)[0] is False
        assert F.classify_licence(BY_SA)[0] is True
        assert F.classify_licence(BY_NC_SA)[0] is False

    def test_no_licence_at_all_is_refused(self):
        allowed, _name, why = F.classify_licence(None)
        assert not allowed and "has not been read" in why

    def test_free_text_rights_are_refused(self):
        allowed, _n, why = F.classify_licence("Used with permission")
        assert not allowed and "cannot be read mechanically" in why

    def test_a_licence_field_other_than_licenseurl_is_still_read(self):
        got, field = F.licence_of({"metadata": {"rights": CC0}})
        assert got == CC0 and field == "rights"


class TestTheHappyPath:
    def test_it_downloads_the_largest_audio_file(self, wired, capsys):
        assert run(wired) == 0
        out = capsys.readouterr().out
        assert "VERDICT: ingested" in out
        assert any(u.endswith("/calm_pill_two.mp3") for u in wired["asked"])
        assert not any(u.endswith("notes.txt") for u in wired["asked"])

    def test_provenance_lands_beside_the_file(self, wired):
        run(wired)
        side = wired["candidates"] / "calm_pill_two.mp3.provenance.json"
        assert side.exists()
        rec = json.loads(side.read_text())
        assert rec["licence"] == CC0
        assert rec["licence_name"] == "CC0"
        assert rec["identifier"] == "CalmPills"
        assert rec["url"].endswith("/calm_pill_two.mp3")
        assert len(rec["sha256"]) == 64
        assert rec["bytes"] == 2048

    def test_it_runs_ingest_on_what_it_fetched(self, wired):
        run(wired)
        ingests = [u for u in wired["asked"] if u.startswith("INGEST")]
        assert len(ingests) == 1
        assert "calm_pill_two.mp3" in ingests[0]
        assert "--project-dir" in ingests[0]

    def test_a_named_file_overrides_the_largest(self, wired):
        assert run(wired, "--file", "calm_pill_one.mp3") == 0
        assert any(u.endswith("/calm_pill_one.mp3") for u in wired["asked"])

    def test_the_user_agent_is_generic(self):
        """A User-Agent goes to a third party on every request. It must not
        carry anything about the person running this."""
        assert F.USER_AGENT == "openmontage-bed-fetch/1.0"
        assert "@" not in F.USER_AGENT


class TestRefusedByIngestIsAnAnswer:
    def test_it_says_so_rather_than_crashing(self, wired, capsys):
        wired["state"]["ingest_stdout"] = \
            "REFUSED  calm_pill_two.mp3\n  no steady 90s at any ceiling"
        assert run(wired) == 1
        out = capsys.readouterr().out
        assert "VERDICT: refused_by_ingest" in out
        assert "try the next candidate" in out

    def test_the_rejected_candidate_does_not_linger(self, wired):
        wired["state"]["ingest_stdout"] = "REFUSED  calm_pill_two.mp3"
        run(wired)
        assert list(wired["candidates"].glob("*.mp3")) == []

    def test_unless_you_ask_to_keep_it(self, wired):
        wired["state"]["ingest_stdout"] = "REFUSED  calm_pill_two.mp3"
        run(wired, "--keep-refused")
        assert list(wired["candidates"].glob("*.mp3"))

    def test_a_licence_refusal_and_an_ingest_refusal_are_distinguishable(
            self, wired, capsys):
        """Both exit 1, so the VERDICT line is what a shortlist loop reads.
        One means 'never offer this item again', the other means 'the music
        was wrong'."""
        wired["state"]["metadata"] = item(BY_NC)
        run(wired)
        first = capsys.readouterr().out
        wired["state"]["metadata"] = item(CC0)
        wired["state"]["ingest_stdout"] = "REFUSED  x.mp3"
        run(wired)
        second = capsys.readouterr().out
        assert "refused_licence" in first and "refused_by_ingest" not in first
        assert "refused_by_ingest" in second and \
            "refused_licence" not in second


class TestScreeningAShortlistIsCheap:
    def test_dry_run_reads_the_licence_and_stops(self, wired, capsys):
        assert run(wired, "--dry-run") == 0
        out = capsys.readouterr().out
        assert "VERDICT: allowed_not_fetched" in out
        assert wired["asked"] == ["https://archive.org/metadata/CalmPills"]

    def test_so_a_stage_can_screen_ten_items_for_ten_small_requests(
            self, wired, capsys):
        """The reason --dry-run exists: a shortlist is screened before any
        of it is fetched, which is what makes a per-candidate loop cheap
        enough for a stage with thirty turns."""
        for _ in range(10):
            run(wired, "--dry-run")
        assert all(u.startswith("https://archive.org/metadata/")
                   for u in wired["asked"])
        assert len(wired["asked"]) == 10


class TestTheStageIsToldItExists:
    """Three gates in this repository have been shipped with no consumer and
    revoked rather than waived. A download tool the assets stage has never
    heard of is the same defect: the stage would reach for curl again, be
    refused again, and report the same blocker a third time."""

    RUNNER = (ROOT / "scripts" / "run_weekly.sh").read_text()
    SETTINGS = json.loads(
        (ROOT / ".claude" / "settings.json").read_text())

    def test_the_assets_stage_is_given_the_command(self):
        assert "scripts/fetch_bed.py --project $SLUG" in self.RUNNER

    def test_and_told_not_to_reach_for_curl_or_webfetch(self):
        assert "DO NOT REACH FOR curl OR WebFetch" in self.RUNNER

    def test_and_told_how_to_read_the_verdict(self):
        for verdict in ("ingested", "refused_licence", "refused_by_ingest",
                        "allowed_not_fetched"):
            assert verdict in self.RUNNER, verdict

    def test_and_to_screen_a_shortlist_before_fetching_it(self):
        assert "--dry-run reads the licence and stops" in self.RUNNER

    def test_the_exact_invocation_is_allow_listed(self):
        allow = self.SETTINGS["permissions"]["allow"]
        assert "Bash(.venv/bin/python scripts/fetch_bed.py:*)" in allow

    def test_the_stage_is_not_asked_to_build_the_lexicon_at_all(self):
        """IT USED TO BE TOLD TO, four stages after the moment the script
        itself says is the right one. On 2026-12-16 the assets stage read
        build_narration_lexicon.py, worked out that a re-run would erase the
        owner's ruling on eleven Japanese names, and refused — correctly. The
        warning that a re-run is now safe was the first fix; moving the step
        out of the stage entirely, on 2026-12-17, is the real one."""
        assert "THE LEXICON IS ALREADY BUILT" in self.RUNNER
        assert "Do\nnot run scripts/build_narration_lexicon.py" in self.RUNNER
        code = "\n".join(ln for ln in self.RUNNER.splitlines()
                         if not ln.strip().startswith("#"))
        assert code.count("build_narration_lexicon.py") == 2, (
            "the lexicon should be invoked once by the runner and named once "
            "in the prompt that is told not to run it")
