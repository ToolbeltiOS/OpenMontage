"""A re-run of the lexicon builder must not erase what a person decided.

WHAT THIS IS ABOUT

On 2026-12-16 the owner ruled on bakumatsu's eleven unresolved Japanese
names. Neither probe pass could promote any of them, and the reason was the
metric rather than the respellings: `distance_ratio` divides a Levenshtein
distance by the longer string, so a CLEAN verdict (< 0.10) needs a
normalised target longer than ten characters, and these normalise to three
to seven. `Ezo` becomes `eso`; one wrong letter is 0.333. So the three-way
classifier collapses to two-way on short romaji — an exact spell-back or
"misheard" — and the eleven were settled on phonetic grounds instead, each
entry carrying `verified: "phonetic judgement, not ear"` so the record never
claims a listening judgement that was not made.

Then the assets stage was told to re-run `build_narration_lexicon.py`. It
read the code, saw that the script rebuilt its payload from scratch and
would silently drop the ruling, and REFUSED to run it. That refusal was
correct, and a tool that has to be disobeyed to avoid destroying an hour of
somebody's work is the defect — not the stage.

These tests hold the fix: a word a person has settled is not re-probed, a
settled entry outranks a freshly derived one, and every key the script does
not itself author survives.
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "lib"))

import build_narration_lexicon as B  # noqa: E402

#: The eleven, with the respelling the owner picked for each.
RULED = {
    "Ansei": "ansay", "Enomoto": "ehnomoto", "Ezo": "ehzo",
    "Iemochi": "eeyemochee", "Imai": "eemye", "Kido": "keedo",
    "Nakaoka": "nahkaoka", "Naosuke": "nahosookeh", "Shoin": "shoeen",
    "Takeaki": "takeakee",
}
VERIFIED = "phonetic judgement, not ear"

#: What a fresh probe would hear for each, if it were allowed to run. None
#: of them classifies CLEAN against its name, so an unguarded re-run writes
#: no entry for any of them and the ruling is lost.
#:
#: KIDO'S STRING IS THE ONE THAT WAS ACTUALLY MEASURED. It read "The name is
#: Kaido." here until 2026-12-17 — an invented reading, in a fixture whose
#: header calls itself hypothetical — and the lexicon artifact records the
#: real one as "The name is Keto." (ratio 0.5). The invented one is a single
#: inserted vowel, which is the one short-name case nothing structural can
#: decide, so it classifies UNCERTAIN under the short-name rule and this
#: file was the only thing asserting otherwise. A test fixture is not
#: evidence; the artifact is.
WOULD_HEAR = {
    "Ansei": "The name is Anse.", "Enomoto": "The name is in a Moto.",
    "Ezo": "The name is Azo.", "Iemochi": "The name is Imachi.",
    "Imai": "The name is Amai.", "Kido": "The name is Keto.",
    "Nakaoka": "The name is Nakeyokka.", "Naosuke": "The name is Naya Sukh.",
    "Shoin": "The name is Shine.", "Takeaki": "The name is Tay Kaki.",
    "nai": "The name is Nye.",
    # a name nobody has ruled on: this one SHOULD still be probed
    "Yoshida": "The name is Yoshida.",
}


def ruled_lexicon() -> dict:
    """The artifact as the ruling left it."""
    return {
        "version": 1,
        "project": "film",
        "note": "derived, then ruled on",
        "shared_lexicon_covered": [],
        "probe_speed": 0.89,
        "whisper_model": "base.en",
        "detector": "capitalisation",
        "thresholds": {"clean_below": 0.1, "misheard_at": 0.2},
        "entries": [
            {"word": word, "say": say, "respelled": True,
             "misheard_as": WOULD_HEAR[word],
             "why": "romaji syllables; the guide's digraphs were voiced",
             "verified": VERIFIED}
            for word, say in RULED.items()
        ],
        # `nai` was ruled correct as written — a resolution, not an entry.
        "read_correctly": [
            {"word": "nai", "heard": "The name is Nye.",
             "ruled": "no respelling: 'Nye' IS the correct reading",
             "ruled_by": VERIFIED},
        ],
        "uncertain": [],
        "unresolved": [],
        "classifier_limit": "short romaji cannot clear CLEAN_BELOW",
        "ruling": {"by": "owner", "verified": VERIFIED,
                   "picks": {w: "p2" for w in RULED}},
    }


@pytest.fixture()
def film(tmp_path, monkeypatch):
    """A project whose script names every ruled word, plus one new one."""
    project = tmp_path / "projects" / "film"
    (project / "artifacts").mkdir(parents=True)
    names = list(RULED) + ["nai", "Yoshida"]
    text = " ".join(f"The name is {n}." for n in names)
    (project / "artifacts" / "script.json").write_text(json.dumps({
        "sections": [{"id": "act1", "text": text,
                      "pronunciation_guides": [
                          {"word": n, "phonetic": "pro-NOUN-ced"}
                          for n in names]}]}))
    (project / "artifacts" / "lexicon.json").write_text(
        json.dumps(ruled_lexicon(), indent=1))

    monkeypatch.setattr(B, "ROOT", tmp_path)
    monkeypatch.setattr(B, "SHARED", tmp_path / "no_shared_lexicon.json")

    # No synthesiser and no transcriber: `say` writes a file and the fake
    # whisper returns whatever WOULD_HEAR says for the word in the tag.
    def fake_run(cmd, **_kw):
        Path(cmd[cmd.index("--output") + 1]).write_bytes(b"RIFF")
        return types.SimpleNamespace(stdout="", stderr="", returncode=0)

    monkeypatch.setattr(B.subprocess, "run", fake_run)

    class FakeWhisper:
        def __init__(self, *a, **k):
            pass

        def transcribe(self, path, **_kw):
            stem = Path(path).stem
            for word, heard in WOULD_HEAR.items():
                if stem.endswith(word) or f"_{word}_" in stem:
                    return ([types.SimpleNamespace(text=heard)], None)
            return ([types.SimpleNamespace(text="The name is something.")],
                    None)

    monkeypatch.setitem(sys.modules, "faster_whisper",
                        types.SimpleNamespace(WhisperModel=FakeWhisper))
    return project


def rerun(project) -> dict:
    B.main(["--project", "film", "--backend", "capitalisation"])
    return json.loads((project / "artifacts" / "lexicon.json").read_text())


class TestTheRulingSurvivesARerun:
    def test_all_eleven_are_still_there(self, film):
        after = rerun(film)
        words = {e["word"]: e for e in after["entries"]}
        for word, say in RULED.items():
            assert word in words, f"{word} was dropped by the re-run"
            assert words[word]["say"] == say
            assert words[word]["verified"] == VERIFIED
        assert any(r["word"] == "nai" for r in after["read_correctly"])

    def test_the_ruling_block_is_carried_forward(self, film):
        after = rerun(film)
        assert after["ruling"]["by"] == "owner"
        assert after["ruling"]["verified"] == VERIFIED
        assert len(after["ruling"]["picks"]) == len(RULED)

    def test_a_key_the_script_does_not_author_is_kept(self, film):
        """Listing what we DO author is what makes this hold for the NEXT
        key somebody adds, rather than only for `ruling`."""
        extra = ruled_lexicon()
        extra["something_nobody_has_invented_yet"] = {"keep": "me"}
        (film / "artifacts" / "lexicon.json").write_text(json.dumps(extra))
        after = rerun(film)
        assert after["something_nobody_has_invented_yet"] == {"keep": "me"}
        assert after["classifier_limit"]

    def test_none_of_them_come_back_as_unresolved(self, film):
        """The route by which the ruling would have been undone even if the
        entries were merged: a re-probe hears 'Azo' again, calls Ezo
        misheard, and the artifact ends up claiming an open problem that a
        person already closed."""
        after = rerun(film)
        unresolved = {r["word"] for r in after["unresolved"]}
        assert unresolved.isdisjoint(set(RULED) | {"nai"}), unresolved

    def test_a_settled_name_is_not_probed_again(self, film, capsys):
        """Cheapest proof it is skipped rather than re-derived-and-restored:
        no audio is rendered for it. Fourteen seconds of TTS per name is
        also the difference between a re-run that costs nothing and one
        nobody will risk."""
        rerun(film)
        probes = {p.stem for p in
                  (film / "artifacts" / "_lexicon_probe").glob("*.wav")}
        for word in RULED:
            assert f"probe_{word}" not in probes, \
                f"{word} was re-probed despite being settled"
        assert "probe_Yoshida" in probes, \
            "a name nobody has ruled on must still be probed"
        assert "already settled by hand" in capsys.readouterr().out


class TestTheControl:
    """Without the guard the re-run is destructive. These tests assert the
    DAMAGE is still reachable, so they fail if the fixture stops
    reproducing the conditions rather than if the fix stops working."""

    def test_a_fresh_probe_gets_none_of_them_right(self):
        """NOT "every one is misheard" — "none is clean". The difference is
        the point: a reading that is UNCERTAIN also writes no entry, and
        pinning the stronger verdict made this file the only thing asserting
        that an invented transcript was a mishearing."""
        import narration_lexicon as NL
        for word in RULED:
            assert NL.classify(word, WOULD_HEAR[word]) != "clean", word

    def test_and_so_an_unguarded_build_writes_no_entry_for_them(self):
        """`NL.build` on its own — the thing the old code wrote straight to
        disk — produces nothing for these names at all."""
        import narration_lexicon as NL
        out = NL.build(
            list(RULED), {w: "pro-NOUN-ced" for w in RULED},
            say=lambda text, tag: None,
            transcribe=lambda tag: WOULD_HEAR[
                next(w for w in RULED if f"_{w}" in f"_{tag}")])
        assert out["entries"] == []
        assert {r["word"] for r in out["unresolved"]} | \
            {r["word"] for r in out["uncertain"]} == set(RULED)
