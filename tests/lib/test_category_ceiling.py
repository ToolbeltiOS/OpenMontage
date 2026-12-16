"""A category over the ceiling is measured, named, and never walked.

WHAT IT COST TO LEARN THIS

2026-12-16, the bakumatsu assets stage. `bank_build.log` stops dead at
17:26:35, mid-subject, on `manuscripts_and_records`, with its last two lines
reading:

    Category:Card catalogs: 25734 files
    414 on 40 titles; splitting

The stage was killed by its 60-minute wall cap at 17:52:30. Twenty-six
minutes, not one log line, and the bank stopped at 7 of 11 subjects. At 500
files a page and MIN_INTERVAL = 3.0 seconds between calls, listing 25,734
files is 52 calls and over two and a half minutes before the six
subcategories `descend` then walks are touched — and `Category:Card
catalogs` was never going to yield an on-term Japanese manuscript. The
2026-11-20 pearl-harbor stage lost its entire cap to subject 1 of 10 of the
same build.

The ceiling is cheap because `prop=categoryinfo` answers for up to fifty
titles in one call, so a subject's whole category list is measured in a
single request. The test that matters is the cost one: an oversized
category must cost ONE call and download nothing. A test on the return
value alone would pass on an implementation that walks all 25,734 titles
and then discards them.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

import asset_bank as AB  # noqa: E402

CARD_CATALOGS = "Category:Card catalogs"
SEALS = "Category:Seals (East Asia)"
WOODBLOCK = "Category:Woodblock printing in Japan"

#: The real sizes from that build log.
SIZES = {CARD_CATALOGS: 25734, SEALS: 405, WOODBLOCK: 43}


@pytest.fixture()
def api(monkeypatch):
    """Every API call recorded; nothing leaves the machine."""
    calls: list[dict] = []

    def fake_api(params):
        calls.append(params)
        if params.get("prop") == "categoryinfo":
            titles = params["titles"].split("|")
            return {"query": {"pages": [
                {"title": t, "categoryinfo": {"files": SIZES.get(t, 0)}}
                for t in titles]}}
        if params.get("list") == "categorymembers":
            title = params["cmtitle"]
            return {"query": {"categorymembers": [
                {"title": f"File:{title} {i}.jpg"}
                for i in range(min(SIZES.get(title, 0), 500))]}}
        raise AssertionError(f"unexpected call {params}")

    monkeypatch.setattr(AB, "api", fake_api)
    monkeypatch.setattr(AB, "_category_sizes", {})
    return calls


class TestTheCostOfAnOversizedCategory:
    def test_it_costs_exactly_one_api_call(self, api):
        """The whole point. One measurement, no paging."""
        assert AB.category_files(CARD_CATALOGS) == []
        assert len(api) == 1, api
        assert api[0]["prop"] == "categoryinfo"

    def test_and_nothing_is_listed_or_downloaded(self, api):
        AB.category_files(CARD_CATALOGS)
        assert not any(c.get("list") == "categorymembers" for c in api)

    def test_it_is_reported_by_name_and_size(self, api, capsys):
        AB.category_files(CARD_CATALOGS)
        out = capsys.readouterr().out
        assert "SKIPPED" in out
        assert CARD_CATALOGS in out
        assert "25734" in out
        assert "5000" in out
        assert len(out.strip().splitlines()) == 1, "one line, not a paragraph"

    def test_the_ceiling_is_where_it_says_it_is(self, api, monkeypatch):
        monkeypatch.setitem(SIZES, "Category:Exactly", AB.CATEGORY_FILE_CEILING)
        monkeypatch.setitem(SIZES, "Category:OneOver",
                            AB.CATEGORY_FILE_CEILING + 1)
        assert AB.category_files("Category:Exactly") != []
        assert AB.category_files("Category:OneOver") == []


class TestASensiblyLargeCategoryStillWorks:
    def test_it_is_measured_and_then_walked(self, api):
        titles = AB.category_files(SEALS, descend=False)
        assert len(titles) == 405
        assert api[0]["prop"] == "categoryinfo"
        assert any(c.get("list") == "categorymembers" for c in api)

    def test_a_small_one_too(self, api):
        assert len(AB.category_files(WOODBLOCK, descend=False)) == 43


class TestMeasuringIsCheap:
    def test_a_whole_subject_is_measured_in_one_call(self, api):
        sizes = AB.category_sizes([CARD_CATALOGS, SEALS, WOODBLOCK])
        assert sizes == SIZES
        assert len(api) == 1

    def test_and_a_size_is_never_asked_for_twice(self, api):
        """Three seconds a call, so asking twice is three seconds nobody
        gets back."""
        AB.category_sizes([SEALS])
        AB.category_files(SEALS, descend=False)
        AB.category_files(SEALS, descend=False)
        assert len([c for c in api if c.get("prop") == "categoryinfo"]) == 1

    def test_a_category_the_api_does_not_answer_for_reads_as_zero(self, api):
        """Missing or normalised-away, recorded as 0 rather than asked for
        again on every later call."""
        assert AB.category_sizes(["Category:Does not exist"]) == \
            {"Category:Does not exist": 0}
        AB.category_files("Category:Does not exist", descend=False)
        assert len([c for c in api if c.get("prop") == "categoryinfo"]) == 1

    def test_fifty_at_a_time(self, api):
        many = [f"Category:C{i}" for i in range(120)]
        AB.category_sizes(many)
        info = [c for c in api if c.get("prop") == "categoryinfo"]
        assert len(info) == 3
        assert all(len(c["titles"].split("|")) <= 50 for c in info)


class TestTheControl:
    """The stall must stay reachable, or this passes for the wrong reason."""

    def test_without_the_ceiling_it_would_page_through_the_lot(self, api,
                                                               monkeypatch):
        monkeypatch.setattr(AB, "CATEGORY_FILE_CEILING", 10 ** 9)
        AB.category_files(CARD_CATALOGS, descend=False)
        listings = [c for c in api if c.get("list") == "categorymembers"]
        assert listings, "the control no longer reproduces the walk"

    def test_and_the_throttle_is_what_makes_that_expensive(self):
        """52 pages at MIN_INTERVAL seconds is not a rounding error."""
        assert AB.MIN_INTERVAL >= 3.0
        pages = -(-SIZES[CARD_CATALOGS] // 500)
        assert pages * AB.MIN_INTERVAL > 150
