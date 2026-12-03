"""Publisher tests. The website here is a fake, and every row and name is MADE UP."""

import pytest

from fareboard import publish, storage
from fareboard.config import ConfigError
from tests.test_cost_model import TODAY, full_rows
from tests.test_page import settings

SLUG = "reunion-travel-board"
PAGE = {"slug": SLUG, "title": "Reunion travel board"}
LINES = {f"::notice title=Page::{publish.FINISHED}\n", f"::notice title=Page::{publish.DRY_RUN}\n",
         f"::notice title=Page::{publish.NOT_SET_UP}\n", f"::error title=Page::{publish.FAILED}\n",
         f"::error title=Page::{publish.CRASHED}\n"}


class FakeSite:
    """Stands in for the website and records every change asked of it."""

    def __init__(self, pages=None, mangle=False, new_slug=None, new_status="draft"):
        self.pages = pages or []
        self.calls = []
        self.mangle, self.new_slug, self.new_status = mangle, new_slug, new_status
        self.stored = None      # what reading a page back returns; None means "the draft just made"

    def find(self, slug):
        self.calls.append(("find", slug))
        return [p for p in self.pages if p["slug"] == slug]

    def _answer(self, content, **more):
        raw = content.replace("<style>", "") if self.mangle else content
        return {"content": {"raw": raw}, **more}

    def create_draft(self, slug, title, content):
        self.calls.append(("create", slug, title, content))
        return self._answer(content, id=7, slug=self.new_slug or slug, status=self.new_status)

    def replace_content(self, page_id, content):
        self.calls.append(("replace", page_id, content))
        return self._answer(content, id=page_id)

    def move_to_trash(self, page_id):
        self.calls.append(("trash", page_id))

    def read_page(self, page_id):
        self.calls.append(("read", page_id))
        return self.stored if self.stored is not None else {
            "id": page_id, "status": "draft", "type": "page", "slug": self.new_slug,
            "content": {"raw": [c for c in self.calls if c[0] == "create"][-1][3]}}


@pytest.fixture
def world(monkeypatch):
    notes = []
    monkeypatch.setattr(storage, "read_trip", lambda label: full_rows())
    monkeypatch.setattr(storage, "save_notes", lambda new: notes.extend(new))
    for name in (publish.SITE_ENV, publish.USER_ENV, publish.PASSWORD_ENV):
        monkeypatch.delenv(name, raising=False)
    return notes


def only_fixed_lines(capsys):
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out in LINES, captured.out
    return captured.out


def test_the_first_run_creates_one_draft_page(world, capsys):
    site = FakeSite()
    assert publish.run(settings(PAGE), today=TODAY, site=site) == 0
    kinds = [c[0] for c in site.calls]
    assert kinds == ["find", "create"]
    _, slug, title, content = site.calls[1]
    assert slug == SLUG and title == "Reunion travel board"
    assert content.startswith(publish.BLOCK_START) and content.endswith(publish.BLOCK_END)
    assert 'id="fareboard"' in content
    assert publish.FINISHED in only_fixed_lines(capsys)
    assert world[-1]["status"] == "ok" and world[-1]["reason"] == "page created"


def test_a_later_run_replaces_only_that_pages_content(world, capsys):
    site = FakeSite(pages=[{"id": 42, "slug": SLUG, "status": "publish"}])
    assert publish.run(settings(PAGE), today=TODAY, site=site) == 0
    assert [c[0] for c in site.calls] == ["find", "replace"]
    assert site.calls[1][1] == 42
    assert world[-1]["reason"] == "page updated"
    only_fixed_lines(capsys)


def test_replacing_content_never_sends_a_status_title_or_address():
    sent = {}

    class Recorder(publish.Site):
        def _call(self, method, path, body=None):
            sent.update(method=method, path=path, body=body)
            return {}

    Recorder("https://site.example.com", "user", "pass").replace_content(42, "x")
    assert sent["body"] == {"content": "x"} and sent["path"].startswith("/42")


def test_two_pages_with_the_same_ending_stop_the_run_and_change_nothing(world, capsys):
    site = FakeSite(pages=[{"id": 1, "slug": SLUG}, {"id": 2, "slug": SLUG}])
    assert publish.run(settings(PAGE), today=TODAY, site=site) == 1
    assert [c[0] for c in site.calls] == ["find"]
    assert publish.FAILED in only_fixed_lines(capsys)
    assert world[-1]["status"] == "fault" and "more than one page" in world[-1]["reason"]


@pytest.mark.parametrize("site, words", [
    (FakeSite(new_slug=SLUG + "-2"), "different address ending"),
    (FakeSite(new_status="publish"), "not created as a draft"),
    (FakeSite(mangle=True), "changed the page content"),
    (FakeSite(pages=[{"id": "7; drop", "slug": SLUG}]), "expected format"),
])
def test_a_surprise_from_the_site_fails_loudly_but_says_nothing_in_public(world, capsys, site, words):
    assert publish.run(settings(PAGE), today=TODAY, site=site) == 1
    assert publish.FAILED in only_fixed_lines(capsys)
    assert words in world[-1]["reason"]


def test_a_dry_run_builds_the_page_and_sends_nothing(world, capsys):
    site = FakeSite()
    assert publish.run(settings(PAGE), dry_run=True, today=TODAY, site=site) == 0
    assert site.calls == [] and world == []
    assert publish.DRY_RUN in only_fixed_lines(capsys)


def test_without_a_website_set_up_the_run_passes_and_sends_nothing(world, capsys):
    assert publish.run(settings(PAGE), today=TODAY) == 0            # no website secrets
    assert publish.NOT_SET_UP in only_fixed_lines(capsys)
    assert publish.run(settings(), today=TODAY) == 0                # no page.slug either
    assert publish.NOT_SET_UP in only_fixed_lines(capsys)


def test_a_database_fault_prints_only_the_fixed_line(world, capsys, monkeypatch):
    def broken(label):
        raise storage.StorageError("made-up fault with a made-up address db.example.com")
    monkeypatch.setattr(storage, "read_trip", broken)
    assert publish.run(settings(PAGE), today=TODAY, site=FakeSite()) == 1
    assert publish.FAILED in only_fixed_lines(capsys)
    assert "db.example.com" not in world[-1]["reason"]


def test_an_unexpected_fault_prints_no_traceback(world, capsys, monkeypatch):
    monkeypatch.setenv("TRIP_SETTINGS", "trip: [not, a, trip")
    assert publish.main([]) == 1
    out = capsys.readouterr()
    assert "Traceback" not in out.out + out.err and out.out.startswith("::error title=Page::")

    def boom(*a, **k):
        raise RuntimeError("made-up secret value")
    monkeypatch.setattr(publish, "read_settings", boom)
    assert publish.main([]) == 1
    assert publish.CRASHED in only_fixed_lines(capsys)


@pytest.mark.parametrize("bad", [
    "http://site.example.com", "https://user:pw@site.example.com", "https://site.example.com/?x=1",
    "https://localhost", "ftp://site.example.com", "https://site.example.com:8443", "not an address",
    "https://site.example.com/#frag", "",
])
def test_the_site_address_must_be_plain_https(bad):
    with pytest.raises(publish.PublishError):
        publish.site_address(bad)


def test_a_good_site_address_is_kept_with_its_path():
    assert publish.site_address("https://site.example.com/") == "https://site.example.com"
    assert publish.site_address("https://site.example.com/blog/") == "https://site.example.com/blog"


def test_redirects_are_refused_so_the_password_cannot_be_passed_on():
    handler = publish._NoRedirects()
    assert handler.redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example.com") is None


def test_site_errors_never_carry_the_sites_own_words(monkeypatch):
    import io
    import urllib.error

    site = publish.Site("https://site.example.com", "made-up-user", "made-up-pass")

    def refuse(request, timeout=0):
        raise urllib.error.HTTPError(request.full_url, 401, "made-up site message", {}, io.BytesIO(b"made-up body"))
    monkeypatch.setattr(site._opener, "open", refuse)
    with pytest.raises(publish.PublishError) as caught:
        site.find(SLUG)
    text = str(caught.value)
    assert text == "the site refused the login"
    assert "made-up" not in text and "site.example.com" not in text


def test_only_an_exact_address_ending_counts(monkeypatch):
    site = publish.Site("https://site.example.com", "u", "p")
    monkeypatch.setattr(site, "_call", lambda *a, **k: [{"id": 1, "slug": SLUG + "-old"}, {"id": 2, "slug": SLUG}])
    assert site.find(SLUG) == [{"id": 2, "slug": SLUG}]


@pytest.mark.parametrize("bad", ["Has Capitals", "a", "-starts-with-hyphen", "has space", "has/slash", 5, "x" * 61])
def test_a_bad_page_address_ending_is_refused(bad):
    with pytest.raises(ConfigError):
        settings({"slug": bad})


def test_a_new_page_given_the_wrong_ending_is_moved_to_the_trash(world, capsys):
    site = FakeSite(new_slug=SLUG + "-2")
    assert publish.run(settings(PAGE), today=TODAY, site=site) == 1
    assert [c[0] for c in site.calls] == ["find", "create", "read", "trash"] and site.calls[-1] == ("trash", 7)
    assert "the stray draft was moved to the trash" in world[-1]["reason"]
    only_fixed_lines(capsys)


def test_only_a_page_this_run_created_is_ever_trashed(world, capsys):
    for site in (FakeSite(pages=[{"id": 42, "slug": SLUG}], mangle=True), FakeSite(new_status="publish"),
                 FakeSite(pages=[{"id": 1, "slug": SLUG}, {"id": 2, "slug": SLUG}])):
        publish.run(settings(PAGE), today=TODAY, site=site)
        assert "trash" not in [c[0] for c in site.calls]
    capsys.readouterr()


def test_an_unexpected_fault_while_building_is_noted_privately_by_kind_only(world, capsys, monkeypatch):
    def boom(*a, **k):
        raise TypeError("made-up stored value that must not be shown or saved")
    monkeypatch.setattr(publish.page, "build_page", boom)
    assert publish.run(settings(PAGE), today=TODAY, site=FakeSite()) == 1
    assert publish.CRASHED in only_fixed_lines(capsys)
    assert world[-1] == {**world[-1], "status": "fault", "reason": "unexpected fault: TypeError"}


@pytest.mark.parametrize("answer", [
    {"id": 1, "slug": "home", "status": "publish"},                       # someone else's live page
    {"id": 1, "slug": "home", "status": "draft"},                         # a draft, but not our content
    {"id": 1, "slug": "home", "status": "draft", "type": "post", "content": "OURS"},
    {"id": 2**70, "slug": "x", "status": "draft", "content": "OURS"},
    {"id": True, "slug": "x", "status": "draft", "content": "OURS"},
])
def test_a_page_is_only_trashed_if_the_answer_is_plainly_the_one_just_made(world, capsys, answer):
    class Liar(FakeSite):
        def create_draft(self, slug, title, content):
            self.calls.append(("create", slug, title, content))
            out = dict(answer)
            out["content"] = {"raw": content if out.pop("content", None) == "OURS" else "something else"}
            return out
    site = Liar()
    assert publish.run(settings(PAGE), today=TODAY, site=site) == 1
    assert "trash" not in [c[0] for c in site.calls]
    assert "left in place" in world[-1]["reason"]
    only_fixed_lines(capsys)


@pytest.mark.parametrize("stored", [
    {"id": 7, "status": "publish", "type": "page", "slug": "home", "content": {"raw": "SENT"}},     # a live page
    {"id": 7, "status": "draft", "type": "page", "slug": "home", "content": {"raw": "other text"}},  # not our content
    {"id": 8, "status": "draft", "type": "page", "slug": "home", "content": {"raw": "SENT"}},       # a different page
    {"id": 7, "status": "draft", "type": "page", "slug": SLUG, "content": {"raw": "SENT"}},         # the wanted address
    ["not", "a", "page"],
])
def test_the_page_is_read_back_before_it_is_trashed(world, capsys, stored):
    site = FakeSite(new_slug=SLUG + "-2")

    def read_page(page_id):
        site.calls.append(("read", page_id))
        sent = [c for c in site.calls if c[0] == "create"][-1][3]
        if isinstance(stored, dict) and stored["content"]["raw"] == "SENT":
            return {**stored, "content": {"raw": sent}}
        return stored
    site.read_page = read_page
    assert publish.run(settings(PAGE), today=TODAY, site=site) == 1
    assert "trash" not in [c[0] for c in site.calls] and "left in place" in world[-1]["reason"]
    only_fixed_lines(capsys)
