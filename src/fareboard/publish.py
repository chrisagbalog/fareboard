"""Publish the page: build it from the stored prices and send it to the website.

  PYTHONPATH=src python -m fareboard.publish             # build and send
  PYTHONPATH=src python -m fareboard.publish --dry-run   # build, send nothing

The website is WordPress. This signs in with an application password (a
password WordPress makes for one program, separate from the user's own) and
uses WordPress's REST API, which is its built-in way for a program to read
and change pages.

What it will and will not do:

- It keeps exactly one page, found by the address ending in 'page.slug' in
  the trip settings. The first run creates that page as a draft. Every later
  run replaces that page's content and touches nothing else on the site.
- It never changes whether the page is a draft or published. The owner does
  that on the website.
- If two pages share the address ending, or the site gives the new page a
  different ending, it stops and changes nothing more.
- After sending, it reads the page back and checks the site kept the content
  as sent. A site that strips parts of the page would otherwise fail quietly.
- The password is only ever sent to the https address in WP_SITE_URL.
  Redirects are refused, so it cannot be passed on to another address.

Everything this prints is public, so it prints one fixed line and nothing
else: never the site, the address ending, a price or what the site answered.
Why a run failed is saved in the private run notes.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timezone
from typing import Any

from fareboard import page, storage
from fareboard.collect import SETTINGS_ENV, read_settings, say
from fareboard.config import PAGE_SLUG, ConfigError, Settings

SITE_ENV, USER_ENV, PASSWORD_ENV = "WP_SITE_URL", "WP_USERNAME", "WP_APP_PASSWORD"
TITLE = "Page"
# A page in any of these states still owns its address ending.
STATES = "publish,draft,pending,private,future"
# WordPress leaves the inside of this block alone instead of reformatting it.
BLOCK_START, BLOCK_END = "<!-- wp:html -->", "<!-- /wp:html -->"
MAX_ANSWER = 5_000_000

FINISHED = "Finished. The page was built and sent. Its content is not shown in this public log."
DRY_RUN = "Dry run finished. The page was built and nothing was sent."
NOT_SET_UP = "Publishing is not set up, so nothing was sent."
FAILED = "The page could not be published. Details are kept out of this public log."
CRASHED = "The run stopped on an unexpected fault. Details are kept out of this public log."


class PublishError(RuntimeError):
    """Publishing stopped. The message is a fixed sentence: never the site, the login or the site's answer."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:  # noqa: D102
        return None


def site_address(value: str) -> str:
    """The site's address, checked: https only, a real host, nothing after the host but a path."""
    try:
        parts = urllib.parse.urlsplit(value.strip())
        host = parts.hostname
        port = parts.port
    except ValueError:
        raise PublishError("the site address is not a valid address") from None
    if (parts.scheme != "https" or not host or "." not in host or parts.username or parts.password
            or parts.query or parts.fragment or port not in (None, 443)):
        raise PublishError("the site address must be a plain https address")
    return f"https://{host}{parts.path.rstrip('/')}"


class Site:
    """The few things this program asks of the website."""

    def __init__(self, address: str, user: str, password: str, timeout: int = 30) -> None:
        self.base = site_address(address) + "/wp-json/wp/v2/pages"
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        self._headers = {"Authorization": f"Basic {token}", "Accept": "application/json",
                         "User-Agent": "fareboard-publisher"}
        self._opener = urllib.request.build_opener(_NoRedirects)
        self._timeout = timeout

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        headers = dict(self._headers)
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=self._timeout) as answer:
                text = answer.read(MAX_ANSWER + 1)
        except urllib.error.HTTPError as exc:
            # Only the status number is kept. The site's own message is never shown or saved.
            reasons = {401: "the site refused the login", 403: "the site blocked the request",
                       404: "the site has no pages address at that location"}
            if 300 <= exc.code < 400:
                raise PublishError("the site sent a redirect, which is refused") from None
            raise PublishError(reasons.get(exc.code, f"the site answered with status {exc.code}")) from None
        except Exception:  # noqa: BLE001
            raise PublishError("the site could not be reached") from None
        if len(text) > MAX_ANSWER:
            raise PublishError("the site's answer was too large")
        try:
            return json.loads(text)
        except ValueError:
            raise PublishError("the site's answer was not in the expected format") from None

    def find(self, slug: str) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode({"slug": slug, "status": STATES, "context": "edit",
                                        "per_page": "10", "_fields": "id,slug,status"})
        found = self._call("GET", "?" + query)
        if not isinstance(found, list) or not all(isinstance(p, dict) for p in found):
            raise PublishError("the site's answer was not in the expected format")
        # The site matches loosely, so only an exact ending counts.
        return [p for p in found if p.get("slug") == slug]

    def create_draft(self, slug: str, title: str, content: str) -> dict[str, Any]:
        return self._call("POST", "?context=edit", {"slug": slug, "title": title, "content": content,
                                                    "status": "draft", "comment_status": "closed",
                                                    "ping_status": "closed"})

    def read_page(self, page_id: int) -> Any:
        return self._call("GET", f"/{page_id}?context=edit")

    def move_to_trash(self, page_id: int) -> None:
        # Used for one thing only: a page this run has just created that the
        # site gave the wrong address. The trash can be emptied or restored by
        # the owner; nothing is deleted for good.
        self._call("DELETE", f"/{page_id}")

    def replace_content(self, page_id: int, content: str) -> dict[str, Any]:
        # Only the content is sent, so the title, the address and whether the
        # page is a draft or published stay as the owner left them.
        return self._call("POST", f"/{page_id}?context=edit", {"content": content})


def wrap(markup: str) -> str:
    return f"{BLOCK_START}\n{markup}\n{BLOCK_END}"


def _kept(answer: Any, content: str) -> bool:
    try:
        return answer["content"]["raw"].strip() == content.strip()
    except (KeyError, TypeError, AttributeError):
        return False


def send(site: Any, slug: str, title: str, markup: str) -> str:
    """Create the one page as a draft, or replace its content. Returns 'created' or 'updated'."""
    content = wrap(markup)
    found = site.find(slug)
    if len(found) > 1:
        raise PublishError("more than one page has this address ending, so none was changed")
    if found:
        page_id = found[0].get("id")
        if isinstance(page_id, bool) or not isinstance(page_id, int) or page_id <= 0:
            raise PublishError("the site's answer was not in the expected format")
        answer, done = site.replace_content(page_id, content), "updated"
    else:
        answer, done = site.create_draft(slug, title, content), "created"
        if not isinstance(answer, dict) or answer.get("slug") != slug:
            # Something else on the site already holds this ending. Left alone,
            # every later run would create one more stray draft.
            tidied = "the stray draft was left in place and needs removing by hand"
            new_id = answer.get("id") if isinstance(answer, dict) else None
            # The id comes from the site's own answer, so it is only acted on
            # when the answer is plainly the page just made: a draft page
            # holding exactly the content that was sent. Anything else is left
            # alone, so a confused or hostile answer cannot get another page trashed.
            ours = (isinstance(answer, dict) and answer.get("status") == "draft"
                    and answer.get("type") in (None, "page") and _kept(answer, content)
                    and isinstance(new_id, int) and not isinstance(new_id, bool) and 0 < new_id < 2**31)
            if ours:
                try:
                    # The answer only says what the page is. Before anything is
                    # trashed, the page with that number is read back and must
                    # itself be a draft, hold exactly what was sent, and not be
                    # the page at the wanted address.
                    stored = site.read_page(new_id)
                    if (isinstance(stored, dict) and stored.get("id") == new_id and stored.get("status") == "draft"
                            and stored.get("type") in (None, "page") and stored.get("slug") != slug
                            and _kept(stored, content)):
                        site.move_to_trash(new_id)
                        tidied = "the stray draft was moved to the trash"
                except PublishError:
                    tidied = "the stray draft could not be moved to the trash"
            raise PublishError("the site gave the new page a different address ending, so something else "
                               f"on the site already uses it; {tidied}")
        if answer.get("status") != "draft":
            raise PublishError("the new page was not created as a draft")
    if not _kept(answer, content):
        raise PublishError("the site changed the page content as it was saved, "
                           "so the page may not look or work as built")
    return done


def _note(run_id: str, status: str, reason: str) -> None:
    """Save what happened to the private notes. A fault here never hides the real outcome."""
    try:
        storage.save_notes([{"run_id": run_id, "source": "page", "status": status,
                             "prices_read": 0, "reason": reason[:300]}])
    except Exception:  # noqa: BLE001
        pass


def run(settings: Settings, dry_run: bool = False, today: date | None = None, site: Any = None) -> int:
    run_id = f"page-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}"
    try:
        rows = storage.read_trip(settings.trip.label)
        markup = page.build_page(settings, rows, today)
        if dry_run:
            say("notice", TITLE, DRY_RUN)
            return 0
        slug = settings.page.get("slug")
        login = [os.environ.get(name, "").strip() for name in (SITE_ENV, USER_ENV, PASSWORD_ENV)]
        if site is None and (not slug or not all(login)):
            # A copy of this project with no website set up still runs cleanly.
            _note(run_id, "no data", "publishing is not set up: page.slug or a website secret is missing")
            say("notice", TITLE, NOT_SET_UP)
            return 0
        if not isinstance(slug, str) or not PAGE_SLUG.fullmatch(slug):
            raise PublishError("page.slug is not set in the trip settings")
        site = site or Site(*login)
        done = send(site, slug, settings.page.get("title") or "FareBoard", markup)
        _note(run_id, "ok", f"page {done}")
        say("notice", TITLE, FINISHED)
        return 0
    except (PublishError, storage.StorageError) as exc:
        reason = str(exc) if isinstance(exc, PublishError) else "the price history could not be read"
        _note(run_id, "fault", reason)
        say("error", TITLE, FAILED)
        return 1
    except Exception as exc:  # noqa: BLE001
        # Only the kind of fault is noted: its text could hold a stored value.
        _note(run_id, "fault", f"unexpected fault: {type(exc).__name__}")
        say("error", TITLE, CRASHED)
        return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the page and send it to the website.")
    parser.add_argument("--config", help="Path to a settings file. Default: the TRIP_SETTINGS variable.")
    parser.add_argument("--dry-run", action="store_true", help="Build the page and send nothing.")
    args = parser.parse_args(argv)
    try:
        settings = read_settings(args.config)
        if settings is None:
            say("notice", TITLE, f"No trip settings found. Add the {SETTINGS_ENV} secret. Nothing was sent.")
            return 0
        return run(settings, dry_run=args.dry_run)
    except ConfigError:
        say("error", TITLE, "The trip settings failed a check. Nothing was sent.")
        return 1
    except Exception:  # noqa: BLE001
        # Nothing unexpected may print a traceback into a public log.
        say("error", TITLE, CRASHED)
        return 1


if __name__ == "__main__":
    sys.exit(main())
