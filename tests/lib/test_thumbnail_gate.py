"""Showing the thumbnail must not be able to delay the film.

The script gate blocks on purpose: nothing after it means anything until a
person has read the script. This one is the opposite shape. The thumbnail
is the last thing made, the schedule is the one thing that cannot slip, and
a reply that arrives on Sunday must not decide whether a film goes out on
Monday. So it is posted at delivery, the upload proceeds, and silence
resolves to SETTING IT — because a generated thumbnail beats YouTube's
auto-frame and the worst case of never replying should be the thumbnail you
were shown.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

import thumbnail_gate as T  # noqa: E402


class TestTheDeadline:
    """Sunday 20:00 before a Monday 09:00 publish: a whole weekend of
    asking, and thirteen hours in hand."""

    def test_a_monday_publish_falls_back_to_the_sunday_before(self):
        # king-tut's real publish: 2026-11-09T14:00Z = Monday 09:00 EST.
        got = T.deadline_for("2026-11-09T14:00:00+00:00",
                             now=datetime(2026, 11, 6, 20, 0))
        assert got == datetime(2026, 11, 8, 20, 0)

    def test_it_is_before_the_publish_and_after_the_delivery(self):
        delivered = datetime(2026, 11, 6, 23, 0)        # Friday night
        got = T.deadline_for("2026-11-09T14:00:00+00:00", now=delivered)
        assert delivered < got
        assert got < datetime(2026, 11, 9, 9, 0)

    def test_it_is_never_in_the_past(self):
        """A film delivered after its own Sunday — a late re-render — must
        not get a deadline that has already gone, which would set the
        thumbnail before anyone could look at it."""
        late = datetime(2026, 11, 9, 8, 0)              # Monday morning
        got = T.deadline_for("2026-11-09T14:00:00+00:00", now=late)
        assert got > late

    def test_without_a_publish_date_it_is_the_next_sunday(self):
        got = T.deadline_for(None, now=datetime(2026, 11, 4, 12, 0))
        assert got == datetime(2026, 11, 8, 20, 0)
        assert got.weekday() == T.DEADLINE_WEEKDAY


class TestReadingTheReply:
    @pytest.mark.parametrize("word", ["ok", "OK", " okay ", "yes", "y", "good"])
    def test_approval(self, word):
        assert T.classify(word) == "ok"

    @pytest.mark.parametrize("word", ["no", "No", "nope", "n"])
    def test_refusal(self, word):
        assert T.classify(word) == "no"

    def test_anything_else_is_notes(self):
        assert T.classify("title on the right please") == "notes"
        assert T.classify("use the sarcophagus shot") == "notes"

    def test_silence_is_not_approval(self):
        """The deadline is what resolves silence, not this."""
        assert T.classify("") == "none"
        assert T.classify(None) == "none"


class TestResolving:
    @pytest.fixture
    def pending(self, tmp_path, monkeypatch):
        slug = "a-film"
        art = tmp_path / "projects" / slug / "artifacts"
        art.mkdir(parents=True)
        monkeypatch.setattr(T, "ROOT", tmp_path)
        (art / "thumbnail_gate.json").write_text(json.dumps({
            "slug": slug, "state": "waiting", "attempt": 0,
            "variant": {}, "from_cut": "c001", "path": "x.jpg", "offset": 7,
            "posted": "2026-11-06T23:00:00",
            "deadline": "2026-11-08T20:00:00"}))
        return slug, art

    def _telegram(self, monkeypatch, text: str | None):
        class Fake:
            @staticmethod
            def updates(offset=None, timeout=50):
                return ([{"update_id": 8, "message": {"text": text}}]
                        if text is not None else [])

            @staticmethod
            def send(*a, **k):
                return None

            @staticmethod
            def escape(t):
                return t
        monkeypatch.setitem(sys.modules, "telegram", Fake)

    def test_ok_sets_it(self, pending, monkeypatch):
        slug, art = pending
        self._telegram(monkeypatch, "ok")
        calls = []
        monkeypatch.setattr(T, "set_on_video",
                            lambda s, why, record=None:
                            calls.append(why) or True)
        assert T.resolve(slug) == "set"
        assert "you said ok" in calls[0]
        assert json.loads((art / "thumbnail_gate.json").read_text())["state"] == "set"

    def test_no_regenerates_rather_than_giving_up(self, pending, monkeypatch):
        slug, _ = pending
        self._telegram(monkeypatch, "no")
        posted = []
        monkeypatch.setattr(T, "post", lambda s, attempt=0, notes=None:
                            posted.append((attempt, notes))
                            or {"attempt": attempt})
        assert "regenerated" in T.resolve(slug)
        assert posted == [(1, None)]

    def test_notes_are_carried_into_the_next_attempt(self, pending, monkeypatch):
        slug, _ = pending
        self._telegram(monkeypatch, "title on the right")
        posted = []
        monkeypatch.setattr(T, "post", lambda s, attempt=0, notes=None:
                            posted.append((attempt, notes))
                            or {"attempt": attempt})
        T.resolve(slug)
        assert posted == [(1, "title on the right")]

    def test_before_the_deadline_silence_waits(self, pending, monkeypatch):
        slug, _ = pending
        self._telegram(monkeypatch, None)
        monkeypatch.setattr(T, "set_on_video",
                            lambda *a: pytest.fail("set it too early"))
        assert "waiting" in T.resolve(slug, now=datetime(2026, 11, 7, 12, 0))

    def test_at_the_deadline_silence_sets_it_anyway(self, pending, monkeypatch):
        """The whole point: not replying costs the film nothing."""
        slug, _ = pending
        self._telegram(monkeypatch, None)
        said = []
        monkeypatch.setattr(T, "set_on_video",
                            lambda s, why, record=None:
                            said.append(why) or True)
        assert T.resolve(slug, now=datetime(2026, 11, 8, 20, 1)) == "set"
        assert "no reply" in said[0] and "auto-frame" in said[0]

    def test_a_resolved_gate_is_not_resolved_twice(self, pending, monkeypatch):
        slug, art = pending
        record = json.loads((art / "thumbnail_gate.json").read_text())
        record["state"] = "set"
        (art / "thumbnail_gate.json").write_text(json.dumps(record))
        monkeypatch.setattr(T, "set_on_video",
                            lambda *a: pytest.fail("set twice"))
        assert T.resolve(slug) == "set"


class TestItCannotDelayTheFilm:
    SOURCE = (ROOT / "scripts" / "render_film.py").read_text()

    def test_delivery_posts_it(self):
        assert "from thumbnail_gate import post_quietly" in self.SOURCE

    def test_delivery_does_not_wait_for_an_answer(self):
        after = self.SOURCE[self.SOURCE.index("post_quietly"):]
        for waiting in ("resolve(", "await_reply", "input(", "sleep("):
            assert waiting not in after, (
                f"delivery waits on {waiting!r} — the upload must not depend "
                f"on a reply")

    def test_delivery_calls_the_guarded_entry_point(self):
        assert "from thumbnail_gate import post_quietly" in self.SOURCE
        assert "post_quietly(args.project)" in self.SOURCE


class TestAFailedPostCannotTakeTheFilmDown:
    """THIS WAS A SHAPE TEST AND IT PASSED WHILE THE BEHAVIOUR WAS WRONG.

    It asserted that the source contained `try:` and `except Exception`,
    which it did — and `SystemExit` inherits from `BaseException`, so the
    guard did not catch the most likely failure on this path. Measured: a
    two-minute slice rendered every pass, passed all seven gates, printed
    FILM DELIVERY: PASS, and then exited non-zero because the slice's label
    is not a real project and `build_thumbnail` raises `SystemExit` for
    that. `stage_assets` raises it too, when an asset the props name has
    moved — which is a real film's failure, not a slice's.

    So these call the thing and look at what happens."""

    @pytest.mark.parametrize("error", [
        SystemExit("no render_props.json in any worktree"),
        SystemExit("4 asset(s) in the props do not exist"),
        RuntimeError("telegram is down"),
        OSError("disk full"),
    ], ids=["systemexit-no-props", "systemexit-missing-assets",
            "runtime", "oserror"])
    def test_the_film_survives_it(self, error, monkeypatch):
        def raising(slug, **kw):
            raise error
        monkeypatch.setattr(T, "post", raising)
        said = T.post_quietly("a-film")
        assert "the film is unaffected" in said
        assert type(error).__name__ in said

    def test_a_keyboard_interrupt_still_stops_the_render(self, monkeypatch):
        """Stopping a render by hand must stop it. KeyboardInterrupt is a
        BaseException too, and catching it here would make ctrl-c print a
        note and carry on."""
        def interrupted(slug, **kw):
            raise KeyboardInterrupt()
        monkeypatch.setattr(T, "post", interrupted)
        with pytest.raises(KeyboardInterrupt):
            T.post_quietly("a-film")

    def test_a_working_post_is_reported(self, monkeypatch):
        monkeypatch.setattr(T, "post", lambda slug, **kw: {
            "from_cut": "c001", "deadline": "2026-11-08T20:00:00"})
        said = T.post_quietly("a-film")
        assert "c001" in said and "2026-11-08T20:00:00" in said
        assert "did not run" not in said

    def test_it_only_runs_when_the_film_passed(self):
        source = (ROOT / "scripts" / "render_film.py").read_text()
        assert ("if not problems:\n        from thumbnail_gate import "
                "post_quietly" in source), (
            "a film that FAILED its gates must not post a thumbnail for "
            "approval")


class TestAFilmThatIsAlreadyLive:
    """A weekend is the right deadline for a film nobody can see yet.

    The gate's record is written at DELIVERY, hours before the upload, so
    its deadline is computed without knowing how the film will go out. Film
    #6 was delivered at 10:42 on 2026-11-23 with a deadline of Sunday the
    29th at 20:00, and went PUBLIC at 15:48 the same day — so the record sat
    in `waiting` for six days over a video the audience was already
    watching. The worst case of not replying is supposed to be the
    thumbnail you were shown, not a week of the wrong one.
    """

    def test_a_scheduled_film_still_gets_its_weekend(self):
        """THE RULE THAT MUST NOT CHANGE: nothing is live before Monday."""
        when = T.deadline_for("2026-11-30T09:00:00-05:00",
                               now=datetime(2026, 11, 23, 10, 42))
        assert (when.weekday(), when.hour) == (T.DEADLINE_WEEKDAY,
                                               T.DEADLINE_HOUR)
        assert when == datetime(2026, 11, 29, 20, 0)

    def test_a_film_that_is_public_now_gets_two_hours(self):
        when = T.deadline_for(None, now=datetime(2026, 11, 23, 15, 48),
                               public_now=True)
        assert when == datetime(2026, 11, 23, 17, 48)
        assert T.PUBLIC_NOW_HOURS == 2

    def test_the_stored_deadline_is_recomputed_once_the_film_is_live(
            self, tmp_path, monkeypatch):
        """FILM #6's EXACT CASE. The record was written before the upload,
        so the fix cannot live only in the writer."""
        monkeypatch.setattr(T, "ROOT", tmp_path)
        art = tmp_path / "projects" / "film" / "artifacts"
        art.mkdir(parents=True)
        (art / "publish.json").write_text(json.dumps({
            "video_id": "pff-hxdkuiI",
            "public_immediately": True,
            "uploaded": "2026-11-23T15:48:03+00:00",
            "publish_at": "2026-11-23T15:48:03+00:00"}))
        record = {"state": "waiting", "posted": "2026-11-23T10:42:40",
                  "deadline": "2026-11-29T20:00:00"}
        when = T.effective_deadline("film", record,
                                     now=datetime(2026, 11, 23, 16, 0))
        assert when < datetime(2026, 11, 23, 18, 30), when
        assert when < datetime.fromisoformat(record["deadline"])

    def test_a_scheduled_films_record_is_left_alone(self, tmp_path,
                                                    monkeypatch):
        monkeypatch.setattr(T, "ROOT", tmp_path)
        art = tmp_path / "projects" / "film" / "artifacts"
        art.mkdir(parents=True)
        (art / "publish.json").write_text(json.dumps({
            "video_id": "x", "publish_at": "2026-11-30T09:00:00-05:00"}))
        record = {"state": "waiting", "posted": "2026-11-23T10:42:40",
                  "deadline": "2026-11-29T20:00:00"}
        assert T.effective_deadline(
            "film", record, now=datetime(2026, 11, 23, 16, 0)
        ) == datetime(2026, 11, 29, 20, 0)

    def test_a_scheduled_film_whose_moment_has_passed_counts_as_public(
            self, tmp_path, monkeypatch):
        monkeypatch.setattr(T, "ROOT", tmp_path)
        art = tmp_path / "projects" / "film" / "artifacts"
        art.mkdir(parents=True)
        (art / "publish.json").write_text(json.dumps({
            "video_id": "x", "publish_at": "2026-11-23T09:00:00-05:00"}))
        assert T.is_public("film", now=datetime(2026, 11, 23, 16, 0))

    def test_no_publish_record_is_not_public(self, tmp_path, monkeypatch):
        monkeypatch.setattr(T, "ROOT", tmp_path)
        (tmp_path / "projects" / "film" / "artifacts").mkdir(parents=True)
        assert not T.is_public("film")


class TestWhatWasPostedIsWhatIsSet:
    """The picture you approved is the picture that goes up.

    `renders/thumbnail.jpg` is a WORKING path. The delivery stage rewrites
    it on every render and a "no" regenerates it in place, while the reply
    arrives hours later in another process. A gate that uploads "whatever
    is at that path now" shows one picture and sets another.

    Measured 2026-11-25 on film #6: delivery regenerated the thumbnail at
    18:52:39, the gate posted it, the owner replied ok at 18:53:13, and the
    published image was restored over that path at 18:54. The right image
    went up because the upload happened to run afterwards. This pins it.
    """

    POSTED = b"\xff\xd8POSTED-BYTES\xff\xd9"
    REGENERATED = b"\xff\xd8SOMETHING-ELSE-ENTIRELY\xff\xd9"

    @pytest.fixture
    def film(self, tmp_path, monkeypatch):
        slug = "a-film"
        art = tmp_path / "projects" / slug / "artifacts"
        renders = tmp_path / "projects" / slug / "renders"
        art.mkdir(parents=True)
        renders.mkdir(parents=True)
        (art / "publish.json").write_text(json.dumps({"video_id": "vid1"}))
        monkeypatch.setattr(T, "ROOT", tmp_path)

        working = renders / "thumbnail.jpg"

        def fake_build(_slug, out, **_variant):
            Path(out).write_bytes(self.POSTED)
            return {"path": str(out), "from_cut": "c001"}

        import types
        monkeypatch.setitem(sys.modules, "build_thumbnail",
                            types.SimpleNamespace(build=fake_build))
        return slug, art, working

    def _telegram(self, monkeypatch, text):
        sent = []

        class Fake:
            @staticmethod
            def updates(offset=None, timeout=50):
                return ([{"update_id": 9, "message": {"text": text}}]
                        if text is not None else [])

            @staticmethod
            def send(message, **k):
                sent.append(message)

            @staticmethod
            def send_photo(*a, **k):
                return None

            @staticmethod
            def escape(t):
                return t
        monkeypatch.setitem(sys.modules, "telegram", Fake)
        return sent

    def _uploads(self, monkeypatch):
        """Capture the bytes handed to thumbnails.set."""
        uploaded = []
        import googleapiclient.http as H

        class FakeMedia:
            def __init__(self, filename, *a, **k):
                uploaded.append(Path(filename).read_bytes())
        monkeypatch.setattr(H, "MediaFileUpload", FakeMedia)

        class FakeYT:
            def thumbnails(self):
                return self

            def set(self, **_kw):
                return self

            def execute(self):
                return {}
        sys.path.insert(0, str(ROOT / "scripts"))
        import publish_doc as P
        monkeypatch.setattr(P, "client", lambda: FakeYT())
        return uploaded

    def test_posting_pins_the_bytes_beside_the_record(self, film, monkeypatch):
        slug, art, _working = film
        self._telegram(monkeypatch, None)
        record = T.post(slug)
        kept = Path(record["posted_file"])
        assert kept.exists() and kept.parent == art
        assert kept.read_bytes() == self.POSTED
        assert record["sha256"] == T.digest(kept)

    def test_a_variant_regenerated_in_between_is_not_what_goes_up(
            self, film, monkeypatch):
        """The whole case, end to end: post, regenerate the working file,
        reply ok, and check the bytes that reached the API."""
        slug, art, working = film
        self._telegram(monkeypatch, None)
        T.post(slug)

        working.write_bytes(self.REGENERATED)          # a new variant lands
        assert working.read_bytes() != self.POSTED

        self._telegram(monkeypatch, "ok")
        uploaded = self._uploads(monkeypatch)
        assert T.resolve(slug) == "set"
        assert uploaded == [self.POSTED]
        assert self.REGENERATED not in uploaded

    def test_the_deadline_path_sets_the_posted_bytes_too(self, film,
                                                         monkeypatch):
        """Silence resolves to setting it — the one that was SHOWN."""
        slug, _art, working = film
        self._telegram(monkeypatch, None)
        T.post(slug)
        working.write_bytes(self.REGENERATED)
        uploaded = self._uploads(monkeypatch)
        assert T.resolve(slug, now=datetime(2030, 1, 1)) == "set"
        assert uploaded == [self.POSTED]

    def test_a_pinned_file_whose_bytes_changed_is_refused(self, film,
                                                          monkeypatch):
        """The pin is checked, not trusted: a copy that was overwritten in
        place is not the picture anyone saw."""
        slug, _art, _working = film
        self._telegram(monkeypatch, None)
        record = T.post(slug)
        Path(record["posted_file"]).write_bytes(self.REGENERATED)

        sent = self._telegram(monkeypatch, "ok")
        uploaded = self._uploads(monkeypatch)
        assert T.resolve(slug) == "failed"
        assert uploaded == []
        assert any("not the file that was posted" in m for m in sent), sent

    def test_a_missing_pinned_file_is_refused_and_said(self, film,
                                                       monkeypatch):
        slug, _art, _working = film
        self._telegram(monkeypatch, None)
        record = T.post(slug)
        Path(record["posted_file"]).unlink()

        sent = self._telegram(monkeypatch, "ok")
        uploaded = self._uploads(monkeypatch)
        assert T.resolve(slug) == "failed"
        assert uploaded == []
        assert any("is gone from" in m for m in sent), sent

    def test_an_older_record_without_a_pin_still_works_and_says_so(
            self, film, monkeypatch):
        """Records written before this change name no posted file. They fall
        back to the working path — and the message says that is what
        happened, rather than claiming an approval it cannot prove."""
        slug, art, working = film
        working.write_bytes(self.REGENERATED)
        (art / "thumbnail_gate.json").write_text(json.dumps({
            "slug": slug, "state": "waiting", "attempt": 0, "variant": {},
            "from_cut": "c001", "path": str(working), "offset": 0,
            "posted": "2026-11-06T23:00:00",
            "deadline": "2026-11-08T20:00:00"}))
        sent = self._telegram(monkeypatch, "ok")
        uploaded = self._uploads(monkeypatch)
        assert T.resolve(slug) == "set"
        assert uploaded == [self.REGENERATED]
        assert any("before the posted file was pinned" in m for m in sent), sent


class TestTheDeadlineFollowsTheScheduledDate:
    """A film no longer goes out on the Monday after the Friday that made it.

    It takes the first Monday the ledger has free — see
    `publish_doc.next_free_monday` and
    tests/publish/test_schedule_a_free_monday.py. So "the next Sunday 20:00"
    is no longer a synonym for "the Sunday before this film", and both
    places that decide a deadline have to ask where the film is actually
    going: the gate when it posts at DELIVERY, before the upload exists, and
    `effective_deadline` every time the resolver reads the record back.

    Getting this wrong sets the thumbnail by deadline a WEEK before anyone
    can see the film — the same shape of error as film #6's six-day wait
    over a live video, pointing the other way.
    """

    def test_a_film_on_the_28th_gets_the_sunday_before_the_28th(self):
        when = T.deadline_for("2026-12-28T14:00:00+00:00",
                              now=datetime(2026, 12, 18, 23, 0))
        assert when == datetime(2026, 12, 27, 20, 0)

    def test_the_gate_posts_with_the_deadline_of_the_monday_it_is_going_to(
            self, tmp_path, monkeypatch):
        """THE GATE ITSELF, not its parts. At delivery `publish.json` does
        not exist, so `post()` has to ask the publisher where the film is
        going — and the record it writes is what every later read starts
        from.

        Clock-independent: the scheduled Monday is derived from now, and the
        expected deadline is the Sunday 20:00 before it.
        """
        import types

        slug = "film"
        art = tmp_path / "projects" / slug / "artifacts"
        renders = tmp_path / "projects" / slug / "renders"
        art.mkdir(parents=True)
        renders.mkdir(parents=True)
        monkeypatch.setattr(T, "ROOT", tmp_path)
        assert T._publish_at(slug) is None          # no upload yet

        def fake_build(_slug, out, **_variant):
            Path(out).write_bytes(b"\xff\xd8JPEG\xff\xd9")
            return {"path": str(out), "from_cut": "c001"}
        monkeypatch.setitem(sys.modules, "build_thumbnail",
                            types.SimpleNamespace(build=fake_build))
        monkeypatch.setitem(sys.modules, "telegram", types.SimpleNamespace(
            updates=lambda **k: [], send_photo=lambda *a, **k: None,
            send=lambda *a, **k: None, escape=lambda t: t))

        sys.path.insert(0, str(ROOT / "scripts"))
        import publish_doc as P
        # Two weeks out: not the next Monday, so "the next Sunday" cannot
        # pass by accident.
        going_to = P.next_monday() + timedelta(days=14)
        monkeypatch.setattr(P, "next_free_monday", lambda *a, **k: going_to)

        record = T.post(slug)

        local = going_to.astimezone().replace(tzinfo=None)
        expected = (local - timedelta(days=(local.weekday()
                                            - T.DEADLINE_WEEKDAY) % 7)
                    ).replace(hour=T.DEADLINE_HOUR, minute=0, second=0,
                              microsecond=0)
        assert datetime.fromisoformat(record["deadline"]) == expected
        assert expected < local
        assert (expected.weekday(), expected.hour) == (T.DEADLINE_WEEKDAY,
                                                       T.DEADLINE_HOUR)

    def test_the_gate_still_posts_when_the_publisher_cannot_answer(
            self, monkeypatch):
        """A deadline is not worth taking a film down for: `deadline_for`
        keeps its own fallback."""
        sys.path.insert(0, str(ROOT / "scripts"))
        import publish_doc as P

        def boom(*_a, **_k):
            raise RuntimeError("the ledger is being repaired")
        monkeypatch.setattr(P, "next_free_monday", boom)
        assert T._scheduled_publish_at() is None
        assert T.deadline_for(None, now=datetime(2026, 12, 18, 23, 0)) == \
            datetime(2026, 12, 20, 20, 0)

    def test_a_record_written_for_the_wrong_week_is_corrected_by_the_upload(
            self, tmp_path, monkeypatch):
        """THE CASE THE FIX IS FOR. The gate posted at delivery with the
        Sunday it could work out then; the upload landed the film a week
        later. The record is read many times after that, and every read must
        give the weekend before the film."""
        monkeypatch.setattr(T, "ROOT", tmp_path)
        art = tmp_path / "projects" / "film" / "artifacts"
        art.mkdir(parents=True)
        (art / "publish.json").write_text(json.dumps({
            "video_id": "x", "publish_at": "2026-12-28T14:00:00+00:00"}))
        record = {"state": "waiting", "posted": "2026-12-18T23:10:00",
                  "deadline": "2026-12-20T20:00:00"}        # a week early
        assert T.effective_deadline(
            "film", record, now=datetime(2026, 12, 19, 9, 0)
        ) == datetime(2026, 12, 27, 20, 0)

    def test_a_record_with_no_upload_keeps_what_it_was_written_with(
            self, tmp_path, monkeypatch):
        monkeypatch.setattr(T, "ROOT", tmp_path)
        (tmp_path / "projects" / "film" / "artifacts").mkdir(parents=True)
        record = {"state": "waiting", "posted": "2026-12-18T23:10:00",
                  "deadline": "2026-12-27T20:00:00"}
        assert T.effective_deadline(
            "film", record, now=datetime(2026, 12, 19, 9, 0)
        ) == datetime(2026, 12, 27, 20, 0)

    def test_a_live_film_still_wins_over_the_schedule(self, tmp_path,
                                                      monkeypatch):
        """The public-now rule is not softened by this: two hours from the
        moment the audience could see it, never later than what was
        promised."""
        monkeypatch.setattr(T, "ROOT", tmp_path)
        art = tmp_path / "projects" / "film" / "artifacts"
        art.mkdir(parents=True)
        (art / "publish.json").write_text(json.dumps({
            "video_id": "x", "public_immediately": True,
            "uploaded": "2026-12-18T20:48:00+00:00",
            "publish_at": "2026-12-18T20:48:00+00:00"}))
        record = {"state": "waiting", "posted": "2026-12-18T15:42:00",
                  "deadline": "2026-12-27T20:00:00"}
        when = T.effective_deadline("film", record,
                                    now=datetime(2026, 12, 18, 16, 0))
        assert when < datetime.fromisoformat(record["deadline"])
