"""`bank_subjects.json` is designed to carry comment keys. Both readers of it
have to know that.

`scripts/build_asset_bank.py:70` filters keys starting with `_` — "A spec may
carry comment keys. `_why` next to ten subjects is where the reason for an
unusual pass belongs, and build() iterates every key." The category probe,
reading the SAME file, did not.

So on 2026-12-16 the bakumatsu assets stage wrote a spec with
`_resolution_floors` and `_why` in it, exactly as designed, and the probe
died on `TypeError: string indices must be integers`. It could not probe its
categories, so it built no `asset_bank.json`, so the film has no pictures.
It worked around the crash by writing a filtered copy to `probe_spec.json`;
the 2026-11-20 pearl-harbor stage left three such files behind and never
reported why. Two readers of one file disagreeing about its shape is the
bug, and a workaround nobody reports is how it survived two films.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "lib"))

import probe_bank_categories as P  # noqa: E402

#: A spec the way a stage is meant to write one: subjects, and prose about
#: them sitting alongside under `_`-prefixed keys.
SPEC = {
    "_why": "The ten subjects below cover all 84 sourced subject_family "
            "values; the other 111 slots are authored graphics.",
    "_resolution_floors": {"still": 1600, "footage": 1280},
    "harbour": {"categories": ["ports"], "terms": ["harbour", "wharf"]},
    "portrait": {"categories": ["people"], "terms": ["portrait"],
                 "exclude": ["statue"]},
}


@pytest.fixture()
def spec_file(tmp_path, monkeypatch):
    path = tmp_path / "bank_subjects.json"
    path.write_text(json.dumps(SPEC, indent=1))
    monkeypatch.setattr(P, "category_files",
                        lambda category: [f"{category}/one.jpg",
                                          f"{category}/two.jpg"])
    monkeypatch.setattr(P, "filename_has_term",
                        lambda f, terms, exclude=None: f.endswith("one.jpg"))
    return path


class TestACommentKeyDoesNotCrashTheProbe:
    def test_it_runs_to_the_end(self, spec_file):
        assert P.main(["--spec", str(spec_file)]) == 0

    def test_it_probes_the_real_subjects(self, spec_file, capsys):
        P.main(["--spec", str(spec_file)])
        out = capsys.readouterr().out
        assert "harbour: 2 files, 1 on-term" in out
        assert "portrait: 2 files, 1 on-term" in out

    def test_and_says_nothing_about_the_comment_keys(self, spec_file,
                                                     capsys):
        P.main(["--spec", str(spec_file)])
        out = capsys.readouterr().out
        assert "_why" not in out
        assert "_resolution_floors" not in out


class TestTheControl:
    """The crash must stay reachable, or this test passes for the wrong
    reason once somebody changes the spec's shape."""

    def test_iterating_every_key_is_what_broke(self, spec_file):
        spec = json.loads(spec_file.read_text())
        with pytest.raises(TypeError, match="string indices"):
            for _subject, cfg in spec.items():
                _ = cfg["categories"]

    def test_the_two_readers_now_filter_the_same_way(self):
        """Not a list of the keys that exist today: the rule is the prefix,
        and both files must state it."""
        probe = (ROOT / "scripts" / "probe_bank_categories.py").read_text()
        build = (ROOT / "scripts" / "build_asset_bank.py").read_text()
        for source in (probe, build):
            assert 'startswith("_")' in source
