"""Save price observations to the database and read them back.

The history is append-only: this module can add rows and read rows. It has no
way to change or delete one, and the database key is not allowed to either.

The database address and key are read from the environment and never written
to logs or error messages.
"""

from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

from fareboard.collectors.flights import open_without_redirects
from fareboard.config import STORED_OPTIONS

URL_ENV = "SUPABASE_URL"
KEY_ENV = "SUPABASE_SECRET_KEY"
TABLE = "price_observations"
NOTES_TABLE = "run_notes"
NOTE_STATUSES = ("ok", "no data", "fault")
# Reading the history: rows asked for per answer, and the most answers per run.
PAGE_ROWS = 500
MAX_PAGES = 400

REQUIRED = ("run_id", "trip_option", "cost_item", "vendor", "price", "travelers", "source", "source_url")


class StorageError(RuntimeError):
    """The database could not be used. The message never contains the key or address."""


def check_row(row: dict[str, Any]) -> None:
    """Refuse a row that is not a real, sourced price. Mirrors the database's own checks."""
    for name in REQUIRED:
        if row.get(name) in (None, ""):
            raise StorageError(f"A price row is missing '{name}'.")
    if row["trip_option"] not in STORED_OPTIONS:
        raise StorageError(f"Unknown trip option {row['trip_option']!r}.")
    price = row["price"]
    if (
        isinstance(price, bool)
        or not isinstance(price, (int, float))
        or not math.isfinite(price)
        or not 0.01 <= price < 100_000
    ):
        raise StorageError("A price must be a number from 0.01 to below 100,000.")
    link = str(row["source_url"])
    try:
        host = urllib.parse.urlsplit(link).hostname
    except ValueError:
        host = None
    if not link.startswith("https://") or not host or "." not in host or any(c in link for c in '"<> '):
        raise StorageError("Every price needs a plain https source link.")
    # These are shown on a web page later. Markup is refused here as a second
    # line of defence; the page must still escape everything it shows.
    for name in ("vendor", "source", "cost_item"):
        if any(c in str(row[name]) for c in "<>[]") or not str(row[name]).isprintable():
            raise StorageError(f"'{name}' holds characters that are not allowed.")
    if isinstance(row["travelers"], bool) or not isinstance(row["travelers"], int) or row["travelers"] < 1:
        raise StorageError("'travelers' must be a whole number of 1 or more.")


def _settings() -> tuple[str, str]:
    base = os.environ.get(URL_ENV, "").strip().rstrip("/")
    key = os.environ.get(KEY_ENV, "").strip()
    if not base or not key:
        raise StorageError(f"Database settings are missing. Set the {URL_ENV} and {KEY_ENV} secrets.")
    try:
        parts = urllib.parse.urlsplit(base)
        host = parts.hostname
    except ValueError:
        host = None
    plain = base.isprintable() and not any(c.isspace() for c in base)
    if not base.startswith("https://") or not host or not plain or parts.path or parts.query:
        # The value itself is never shown: it is the database address.
        raise StorageError(f"{URL_ENV} must be a plain https address with no path.")
    return base, key


def _request(method: str, query: str, body: Any = None, timeout: int = 30, table: str = TABLE) -> Any:
    # This module only ever adds rows and reads rows.
    if method not in ("GET", "POST"):
        raise StorageError("Only adding and reading rows is allowed.")
    base, key = _settings()
    try:
        data = json.dumps(body, allow_nan=False).encode("utf-8") if body is not None else None
    except ValueError:
        raise StorageError("A row holds a number that cannot be stored.") from None
    request = urllib.request.Request(
        f"{base}/rest/v1/{table}{query}",
        data=data,
        method=method,
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        },
    )
    try:
        # Redirects are refused, so the key is never sent on to another host.
        with open_without_redirects(request, timeout) as response:
            return json.loads(response.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as exc:
        # Only the status is reported. The database's own message could repeat
        # a stored value, and the request and its address hold the key.
        raise StorageError(f"The database answered with HTTP {exc.code}.") from None
    except Exception as exc:  # noqa: BLE001
        # Any other fault. Only its kind is reported: its text can hold the address.
        raise StorageError(f"The database could not be reached: {type(exc).__name__}.") from None


def save(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add rows to the history. Returns the rows as stored."""
    if not rows:
        return []
    for row in rows:
        check_row(row)
    stored = _request("POST", "", rows)
    if not isinstance(stored, list) or len(stored) != len(rows):
        raise StorageError("The database did not confirm every row.")
    return stored


def save_notes(notes: list[dict[str, Any]]) -> None:
    """Add private notes about a run: what each source did, and why.

    These live in the database and not in the run's log, because the log of a
    public repository is public and even "prices appeared today" says
    something about when the trip is.
    """
    if not notes:
        return
    for note in notes:
        if note.get("status") not in NOTE_STATUSES:
            raise StorageError("A run note has an unknown status.")
        count = note.get("prices_read")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise StorageError("A run note needs a count of 0 or more.")
        for name in ("run_id", "source"):
            if not note.get(name):
                raise StorageError(f"A run note is missing '{name}'.")
    _request("POST", "", notes, table=NOTES_TABLE)


def latest_search_times(days: int = 14, ok_only: bool = False) -> dict[str, datetime]:
    """When each source last ran without a fault, from the private run notes.

    Used to decide whether the weekly hotel search is due and whether a backup
    start should stand down because the day's run already happened. Only the
    last `days` days are read. A note with a time that cannot be read is skipped.

    With `ok_only`, only runs that saved prices count ("ok"), not runs where the
    source answered with nothing ("no data"). That is how the daily run tells
    when fares were last saved.
    """
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    query = "?" + urllib.parse.urlencode(
        {
            "select": "source,status,noted_at",
            "noted_at": f"gte.{since}",
            "status": "eq.ok" if ok_only else "neq.fault",
            "order": "noted_at.desc",
            "limit": "500",
        }
    )
    notes = _request("GET", query, table=NOTES_TABLE)
    latest: dict[str, datetime] = {}
    for note in notes if isinstance(notes, list) else []:
        if not isinstance(note, dict) or not isinstance(note.get("source"), str):
            continue
        try:
            when = datetime.fromisoformat(str(note.get("noted_at")))
        except ValueError:
            continue
        if when.tzinfo is None:
            continue
        source = note["source"]
        if source not in latest or when > latest[source]:
            latest[source] = when
    return latest


def read_run(run_id: str) -> list[dict[str, Any]]:
    """Read back the rows saved by one run."""
    query = "?" + urllib.parse.urlencode({"run_id": f"eq.{run_id}", "select": "*", "order": "id.asc"})
    rows = _request("GET", query)
    return rows if isinstance(rows, list) else []


def read_trip(trip_label: str) -> list[dict[str, Any]]:
    """Read every row saved for one trip, oldest first.

    Rows are matched on the trip label kept in each row's details, so test
    rows from the made-up example trip never come back for a real trip.
    """
    # The database gives back at most so many rows per answer, and that cap
    # can be lower than what is asked for. So the history is read in pages
    # until a page comes back empty. Stopping at the first short page would
    # quietly lose the newest prices once the history outgrew the cap.
    # Each page asks for rows after the last one already read, by row number,
    # so no row is read twice. A row being saved at the very moment of reading
    # may be picked up by the next run instead.
    rows: list[dict[str, Any]] = []
    last_id = 0
    for _ in range(MAX_PAGES):
        query = "?" + urllib.parse.urlencode({
            "details->>trip": f"eq.{trip_label}", "id": f"gt.{last_id}", "select": "*", "order": "id.asc",
            "limit": str(PAGE_ROWS),
        })
        page = _request("GET", query)
        if not isinstance(page, list) or not all(isinstance(row, dict) for row in page):
            raise StorageError("The database's answer was not a list of rows.")
        if not page:
            return rows
        ids = [row.get("id") for row in page]
        # Check the kind of value first: comparing a number with text or with
        # nothing would stop the run with the wrong kind of fault.
        if not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
            raise StorageError("The database's answer was out of order.")
        rising = all(a < b for a, b in zip(ids, ids[1:]))     # strictly: the same row twice is refused too
        if not rising or ids[0] <= last_id:
            raise StorageError("The database's answer was out of order.")
        last_id = ids[-1]
        rows.extend(page)
    # Never hand back part of the history as if it were all of it.
    raise StorageError("The price history is too long to read in one run.")


def flight_row(quote: Any, run_id: str, trip_label: str) -> dict[str, Any]:
    """Turn one flight quote into a history row."""
    return {
        "run_id": run_id,
        "trip_option": "fly",
        "cost_item": "airfare",
        "vendor": ", ".join(quote.airlines),
        "price": quote.price,
        "currency": quote.currency,
        "travelers": quote.travelers,
        "source": quote.source,
        "source_url": quote.source_url,
        "details": {
            "trip": trip_label,
            "flight_numbers": list(quote.flight_numbers),
            "origin": quote.origin,
            "destination": quote.destination,
            "departs": quote.departs,
            "nonstop": quote.nonstop,
            "trip_type": quote.trip_type,
            "search_id": quote.search_id,
            "quote_collected_at": quote.collected_at,
        },
    }


def hotel_row(
    quote: Any, run_id: str, trip_label: str, trip_option: str = "fly", requested: str = ""
) -> dict[str, Any]:
    """Turn one hotel quote into a history row.

    A hotel night belongs to whichever travel option needs it. It is filed
    under `trip_option`, and the cost model can reuse it for other options
    that stay the same night. `requested` is the name a person asked to track,
    when the quote came from a search for one named hotel.
    """
    return {
        "run_id": run_id,
        "trip_option": trip_option,
        "cost_item": "hotel_stay",
        "vendor": quote.name,
        "price": quote.total,
        "currency": quote.currency,
        "travelers": quote.adults + quote.children,
        "source": quote.source,
        "source_url": quote.source_url,
        "details": {
            "trip": trip_label,
            "check_in": quote.check_in,
            "check_out": quote.check_out,
            "adults": quote.adults,
            "children": quote.children,
            "rooms": 1,
            "nightly": quote.nightly,
            "total_before_taxes": quote.total_before_taxes,
            "stars": quote.stars,
            "rating": quote.rating,
            "sponsored": quote.sponsored,
            "hotel_url": quote.hotel_url,
            "requested_hotel": requested,
            "search_id": quote.search_id,
            "quote_collected_at": quote.collected_at,
        },
    }
