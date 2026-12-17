"""A film goes out on the first Monday with no film on it.

WHAT THIS REPLACED. Every film took `next_monday()` — the first Monday after
the Friday that made it. That published what had just been finished and left
nothing behind it: a run that failed, slipped, or was still rendering on
Sunday was a Monday with an empty channel, and there was never a week in
hand to absorb one.

THE RULE NOW: the first Monday the LEDGER has no film on, scheduled or
published. Bakumatsu was uploaded on 2026-12-17 and scheduled for Monday the
21st, and is in the ledger as `published: 2026-12-21` — a date in the future,
because that field is written as the day the film goes PUBLIC. So the film
made on Friday the 18th sees the 21st taken and goes out on the 28th, and the
channel carries one finished film of buffer from then on.

The cost is a week of patience. The thing it buys is that a bad week costs
the buffer instead of the channel.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "lib"))

import publish_doc as P  # noqa: E402
import shared_state  # noqa: E402

TORONTO = ZoneInfo("America/Toronto")

#: The run that makes next week's film: Friday 2026-12-18, late evening.
FRIDAY = datetime(2026, 12, 18, 22, 30, tzinfo=TORONTO)

#: The ledger as it stands after bakumatsu was uploaded and scheduled.
THE_21ST_IS_TAKEN = [
    {"project": "attack-on-pearl-harbor", "video_id": "L_yGD4t8SXo",
     "published": "2026-11-23"},
    {"project": "bakumatsu", "video_id": "mO29w43jOd8",
     "published": "2026-12-21"},
]


def local(when: datetime) -> datetime:
    return when.astimezone(TORONTO)


class TestTheControl:
    """The two cases the rule was specified by."""

    def test_with_the_twenty_first_taken_a_friday_publish_picks_the_28th(self):
        when = P.next_free_monday(now=FRIDAY, films=THE_21ST_IS_TAKEN)
        assert local(when).date().isoformat() == "2026-12-28"
        assert (local(when).hour, local(when).minute) == (9, 0)

    def test_with_nothing_taken_it_is_next_monday(self):
        when = P.next_free_monday(now=FRIDAY, films=[])
        assert local(when).date().isoformat() == "2026-12-21"
        assert when == P.next_monday(now=FRIDAY)


class TestTheBuffer:
    def test_each_film_lands_a_week_behind_the_last(self):
        """Three Fridays in a row, each one adding its own row: the gap
        between delivery and publication grows to a week and stays there,
        which IS the buffer."""
        films: list[dict] = []
        picked = []
        friday = FRIDAY
        for _ in range(3):
            when = P.next_free_monday(now=friday, films=films)
            picked.append(local(when).date().isoformat())
            films.append({"video_id": f"v{len(films)}",
                          "published": local(when).date().isoformat()})
            friday += timedelta(days=7)
        assert picked == ["2026-12-21", "2026-12-28", "2027-01-04"]

    def test_a_skipped_week_is_absorbed_not_published_into(self):
        """The week the buffer is for. Nothing was delivered on the 25th, so
        the 28th's film is already up and the next run — a fortnight after
        the last one — takes the 4th, not a date in the past."""
        films = list(THE_21ST_IS_TAKEN) + [{"video_id": "v2",
                                            "published": "2026-12-28"}]
        when = P.next_free_monday(now=datetime(2027, 1, 1, 22, 30,
                                               tzinfo=TORONTO), films=films)
        assert local(when).date().isoformat() == "2027-01-04"


class TestTheFloorStillHolds:
    """Everything `next_monday` guaranteed, a free Monday must guarantee too."""

    def test_it_is_a_monday_at_nine_in_toronto_returned_as_utc(self):
        when = P.next_free_monday(now=FRIDAY, films=THE_21ST_IS_TAKEN)
        assert when.tzinfo == timezone.utc
        assert local(when).weekday() == 0
        assert (local(when).hour, local(when).minute) == (9, 0)

    def test_a_run_that_finishes_on_monday_still_waits_a_week(self):
        """Next, not this — even when this Monday is free. A film cannot be
        scheduled for four hours' time."""
        monday = datetime(2026, 12, 21, 6, 0, tzinfo=TORONTO)
        when = P.next_free_monday(now=monday, films=[])
        assert local(when).date().isoformat() == "2026-12-28"
        assert when > monday

    def test_it_is_never_in_the_past(self):
        when = P.next_free_monday(now=FRIDAY, films=THE_21ST_IS_TAKEN)
        assert when > FRIDAY

    def test_nine_local_survives_a_dst_change(self):
        """A week is added to the LOCAL clock, not to UTC. Spring 2027: the
        8th is 09:00 EST (14:00Z) and the 15th is 09:00 EDT (13:00Z), and a
        walk that added 7×24h to the UTC instant would land at 08:00."""
        when = P.next_free_monday(
            now=datetime(2027, 3, 5, 22, 0, tzinfo=TORONTO),
            films=[{"video_id": "v", "published": "2027-03-08"}])
        assert local(when).date().isoformat() == "2027-03-15"
        assert (local(when).hour, local(when).minute) == (9, 0)
        assert when.isoformat() == "2027-03-15T13:00:00+00:00"


class TestWhatCountsAsTaken:
    def test_a_scheduled_film_counts_before_it_is_public(self):
        """The whole rule rests on this: bakumatsu's row says 2026-12-21
        four days BEFORE anyone can watch it."""
        assert P.taken_dates(THE_21ST_IS_TAKEN) == {"2026-11-23", "2026-12-21"}

    def test_a_row_with_no_date_is_not_a_claim_on_any_monday(self):
        assert P.taken_dates([{"video_id": "x"}]) == set()

    def test_a_timestamp_is_read_as_its_date(self):
        assert P.taken_dates(
            [{"published": "2026-12-21T14:00:00+00:00"}]) == {"2026-12-21"}

    def test_a_film_published_off_a_monday_shifts_nothing(self):
        """Film #1 went out by hand on Tuesday 2026-10-20. A Tuesday cannot
        occupy a Monday, and the rule must not read it as the week being
        gone."""
        when = P.next_free_monday(
            now=datetime(2026, 10, 16, 22, 0, tzinfo=TORONTO),
            films=[{"video_id": "smlOZ9v2jdM", "published": "2026-10-20"}])
        assert local(when).date().isoformat() == "2026-10-19"


class TestTheLedgerIsTheSource:
    def test_it_reads_the_shared_ledger_when_nobody_passes_films(
            self, tmp_path, monkeypatch):
        monkeypatch.setenv(shared_state.STATE_DIR_ENV, str(tmp_path))
        (tmp_path / "published.json").write_text(json.dumps(
            {"films": [{"video_id": "v", "published": "2026-12-21"}]}))
        when = P.next_free_monday(now=FRIDAY)
        assert local(when).date().isoformat() == "2026-12-28"

    def test_a_missing_ledger_is_a_fresh_machine_not_a_full_calendar(
            self, tmp_path, monkeypatch):
        monkeypatch.setenv(shared_state.STATE_DIR_ENV, str(tmp_path / "gone"))
        assert P.next_free_monday(now=FRIDAY) == P.next_monday(now=FRIDAY)

    def test_a_damaged_ledger_raises_rather_than_scheduling_blind(
            self, tmp_path, monkeypatch):
        """Reading damage as "nothing is taken" would stack this film on top
        of one already scheduled — the exact failure lib/shared_state.py
        exists to refuse. It must not be softened here."""
        monkeypatch.setenv(shared_state.STATE_DIR_ENV, str(tmp_path))
        (tmp_path / "published.json").write_text("{ this is not json")
        with pytest.raises(shared_state.LedgerDamaged):
            P.next_free_monday(now=FRIDAY)

    def test_it_gives_up_rather_than_looping_for_ever(self):
        """A ledger claiming every Monday is spoken for is a ledger to read,
        not a date to pick."""
        every = [{"video_id": str(i),
                  "published": (datetime(2026, 12, 21)
                                + timedelta(days=7 * i)).date().isoformat()}
                 for i in range(P.SEARCH_WEEKS + 2)]
        with pytest.raises(SystemExit) as caught:
            P.next_free_monday(now=FRIDAY, films=every)
        assert "free Monday" in str(caught.value)


class TestTheRunUsesIt:
    SOURCE = (ROOT / "scripts" / "publish_doc.py").read_text()

    def test_the_publisher_schedules_on_the_free_monday(self):
        line = "    publish_at = None if args.now else next_free_monday()"
        assert line in self.SOURCE, (
            "publish_doc.main must schedule with next_free_monday(); "
            "next_monday() is only the floor it starts from.")

    def test_nothing_still_calls_the_plain_next_monday_to_schedule(self):
        assert "else next_monday()" not in self.SOURCE
