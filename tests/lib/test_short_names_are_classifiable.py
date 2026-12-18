"""Short names get a verdict, and the guard is what the evidence supports.

THE PROBLEM, recorded in the bakumatsu lexicon's own `classifier_limit`:

    `distance_ratio` divides a Levenshtein distance by the longer string, so
    a CLEAN verdict (< 0.10) needs a normalised target longer than ten
    characters for even one character of transcription difference to pass.
    These targets normalise to 3-7 characters, so the three-way classifier
    collapses to two-way on them: an exact spell-back, or "misheard".

Eleven names went to a human who should not have seen most of them, and the
thresholds were measured on king-tut, whose hard names are long —
Tutankhamun normalises to ten.

THE OWNER'S RULE, 2026-12-17, and where this differs from it. As given:
"distance <= 1 is clean for normalised targets under ten characters unless
the single edit is a vowel-for-vowel substitution; ratio for longer names."
Applied literally to the normalised forms, "clean at distance one"
reclassifies FOUR MEASURED READINGS:

    Gould     heard "good"      guld -> gud        a consonant dropped
    Weigall   heard "Uyghal"    wigal -> uigal     w said as u
    Kido      heard "Kaido"     kido -> kaido      a syllable added
    Fellowes  heard "Fellows"   felowes -> felows  a vowel dropped

The first three are mishearings, and a reading called clean is a reading
nobody is asked about — so the film would say the wrong name with nobody
consulted. They are caught by naming the guard the evidence needs: A SINGLE
EDIT THAT TOUCHES A CONSONANT IS MISHEARD, because a consonant in the name
and not in the reading is a sound that was not said.

That leaves one undecidable case, a vowel added or dropped, where Fellowes is
right and Kido/"Kaido" is wrong and nothing structural separates them. It is
UNCERTAIN, and the names gate asks by ear. The gate never blocks, so asking
costs a Telegram — which is what makes "uncertain" the cheap answer now
rather than the expensive one it was.

WHAT ACTUALLY FIXED THE BAKUMATSU NAMES was not the threshold at all. A bare
`h` is spelling noise, like every h-digraph already was, so Imai heard as
"Imahi" is distance ZERO and clean outright.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

import narration_lexicon as NL  # noqa: E402


class TestTheOwnersFourRows:
    """All four, from the bakumatsu film, with the readings that were
    actually recorded in its lexicon artifact."""

    @pytest.mark.parametrize("name,heard,verdict", [
        ("Kido", "The name is Keto.", "misheard"),
        ("Imai", "The name is Imahi.", "clean"),
        ("Ezo", "The name is Azo.", "misheard"),
        ("Ansei", "The name is Anse.", "misheard"),
    ])
    def test_each_row(self, name, heard, verdict):
        assert NL.classify(name, heard) == verdict, (
            name, heard, NL.closest_window(name, heard))

    def test_kido_is_two_edits_away_not_one(self):
        """"Keto" changes a vowel AND a consonant. No short-name rule of any
        shape lets it through."""
        target, window, gap = NL.closest_window("Kido", "The name is Keto.")
        assert (target, window, gap) == ("kido", "keto", 2)

    def test_imai_is_clean_at_distance_zero_not_one(self):
        """The `h` the transcriber wrote to mark a syllable break is gone in
        normalise(), so this is not a tolerance at all — it is the same
        sound, spelled differently, which is what normalise() is for."""
        target, window, gap = NL.closest_window("Imai", "The name is Imahi.")
        assert (target, window, gap) == ("imai", "imai", 0)

    @pytest.mark.parametrize("name,heard", [("Ezo", "The name is Azo."),
                                            ("Ansei", "The name is Anse.")])
    def test_the_two_guarded_rows_are_vowel_for_vowel(self, name, heard):
        target, window, _ = NL.closest_window(name, heard)
        assert NL.vowel_for_vowel(target, window) is True


class TestTheRawCleanControl:
    """A name clean on the raw reading never enters the candidate pass.

    IT ALWAYS DID — `build()` continues before touching a guide — and it is
    asserted here because it was nearly 'fixed'. Siq reads back as "Sik",
    which normalises to the same three characters, and it is in
    `read_correctly` for exactly that reason. Deir is the control for the
    control: it was tested against a hypothetical "Dear", but the real probe
    heard "DARE", which is two edits away and genuinely misheard.
    """

    def test_siq_is_clean_on_the_raw_reading(self):
        assert NL.classify("Siq", "The name is Sik.") == "clean"

    def test_deir_is_not_clean_and_the_real_probe_is_why(self):
        assert NL.classify("Deir", "The name is DARE.") == "misheard"
        assert NL.closest_window("Deir", "The name is DARE.")[2] == 2

    def test_a_clean_name_never_reaches_a_candidate(self):
        """The negative proof: the guide is never consulted, so no candidate
        is ever rendered. Thirty seconds of audio per candidate is the cost
        of getting this wrong."""
        said = []
        out = NL.build(["Siq"], {"Siq": "SEEK"},
                       say=lambda text, tag: said.append(tag),
                       transcribe=lambda tag: "The name is Sik.")
        assert said == ["probe_Siq"], said
        assert [r["word"] for r in out["clean"]] == ["Siq"]
        assert out["entries"] == [] and out["unresolved"] == []


class TestTheGuardTheEvidenceForced:
    """Three measured mishearings that a literal reading would pass."""

    @pytest.mark.parametrize("name,heard", [
        ("Gould", "The death of good was reported"),
        ("Weigall", "The Uyghal of the Daily Mail"),
        ("Iemochi", "The name is Imachi."),
    ])
    def test_it_is_still_misheard(self, name, heard):
        assert NL.classify(name, heard) == "misheard"

    def test_a_dropped_consonant_is_a_sound_that_was_not_said(self):
        assert NL.touches_a_consonant("guld", "gud") is True
        assert NL.vowel_for_vowel("guld", "gud") is False

    def test_a_consonant_said_as_a_vowel_counts_too(self):
        assert NL.touches_a_consonant("wigal", "uigal") is True

    def test_a_moved_vowel_does_not_touch_a_consonant(self):
        assert NL.touches_a_consonant("felowes", "felows") is False
        assert NL.only_a_vowel_moved("felowes", "felows") is True

    def test_two_edits_are_never_clean_whatever_they_are(self):
        assert NL.classify("Abc", "The name is Axyc.") == "misheard"


class TestTheUndecidableCase:
    @pytest.mark.parametrize("name,heard", [
        ("Fellowes", "Colonel Aubrey Fellows died"),
        ("Kido", "The name is Kaido."),
    ])
    def test_a_lone_vowel_shift_is_uncertain(self, name, heard):
        """One of these is right and one is wrong, and nothing structural
        tells them apart. That is the same finding as the module's own
        docstring, which is why there are three answers and not two."""
        assert NL.classify(name, heard) == "uncertain"

    def test_an_uncertain_name_writes_nothing_and_reaches_the_gate(self):
        out = NL.build(["Kido"], {"Kido": "KEE-doh"},
                       say=lambda text, tag: None,
                       transcribe=lambda tag: "The name is Kaido.")
        assert out["entries"] == []
        assert out["uncertain"][0]["word"] == "Kido"


class TestTheLongNamesAreUntouched:
    """The ratio still decides anything from ten normalised characters up,
    which is where the thresholds were measured."""

    def test_the_boundary_is_ten(self):
        assert NL.SHORT_TARGET_CHARS == 10
        assert len(NL.normalise("Tutankhamun")) == 10
        assert len(NL.normalise("Aspergillus")) == 10

    @pytest.mark.parametrize("name,heard,verdict", [
        ("Tutankhamun", "the tomb of two Tenkamun", "misheard"),
        ("Aspergillus", "a spergulus was found", "uncertain"),
        ("Saqqara", "The pyramid at Sakara", "clean"),
        ("haematopoietic", "hematopoietic tissue", "clean"),
    ])
    def test_each_long_case(self, name, heard, verdict):
        assert NL.classify(name, heard) == verdict

    def test_the_bands_still_cannot_be_collapsed(self):
        """Aspergillus was really said "a spergulus", which is WRONG, and it
        scores NEARER its name than Fellowes -> "Fellows" does, which is
        RIGHT. The reason there are three answers, restated for the record
        because the short-name rule did not change it."""
        assert NL.distance_ratio("Aspergillus", "a spergulus was found") \
            <= NL.distance_ratio("Fellowes", "Colonel Aubrey Fellows died")


class TestTheHIsSpellingNoise:
    def test_a_bare_h_is_dropped(self):
        assert NL.normalise("Imahi") == NL.normalise("Imai") == "imai"

    def test_the_digraphs_were_already_handled(self):
        """ph/gh/ck/ch/th/wh are converted BEFORE the bare h is dropped, so
        dropping it cannot eat one of them."""
        assert NL.normalise("Shoin") == "soin"
        assert NL.normalise("photograph") == "fotograf"
        assert NL.normalise("Khazneh") == "kasne"  # z -> s too

    def test_an_h_only_ever_disappears_and_that_is_the_claim(self):
        """Hejaz and Ejaz normalise alike. That is not an accident this
        test is tolerating — it is what dropping a bare `h` MEANS, and the
        reason it is safe is that the transcriber is the thing being
        compared against: a transcriber that writes "Ejaz" for Hejaz heard
        the name, and one that heard "Edges" did not and is two edits away.
        """
        assert NL.normalise("Hejaz") == NL.normalise("Ejaz")
        assert NL.classify("Hejaz", "The name is Edges.") == "misheard"
