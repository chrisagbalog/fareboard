"""Save price observations to the database and read them back.

The history is append-only: this module can add rows and read rows. It has no
way to change or delete one, and the database key is not allowed to either.

The database address and key are read from the environment and never written
to logs or error messages.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from fareboard.config import KNOWN_OPTIONS

URL_ENV = "SUPABASE_URL"
KEY_ENV = "SUPABASE_SECRET_KEY"
TABLE = "price_observations"

REQUIRED = ("run_id", "trip_option", "cost_item", "vendor", "price", "travelers", "source", "source_url")


class StorageError(RuntimeError):
    """The database could not be used. The message never contains the key or address."""


def check_row(row: dict[str, Any]) -> None:
    """Refuse a row that is not a real, sourced price. Mirrors the database's own checks."""
    for name in REQUIRED:
        if row.get(name) in (None, ""):
            raise StorageError(f"A price row is missing '{name}'.")
    if row["trip_option"] not in KNOWN_OPTIONS:
        raise StorageError(f"Unknown trip option {row['trip_option']!r}.")
    price = row["price"]
    if isinstance(price, bool) or not isinstance(price, (int, float)) or not 0 < price < 100_000:
        raise StorageError("A price must be a number above 0 and below 100,000.")
    if not str(row["source_url"]).startswith("https://"):
        raise StorageError("Every price needs an https source link.")
    if isinstance(row["travelers"], bool) or not isinstance(row["travelers"], int) or row["travelers"] < 1:
        raise StorageError("'travelers' must be a whole number of 1 or more.")


def _settings() -> tuple[str, str]:
    base = os.environ.get(URL_ENV, "").strip().rstrip("/")
    key = os.environ.get(KEY_ENV, "").strip()
    if not base or not key:
        raise StorageError(f"Database settings are missing. Set the {URL_ENV} and {KEY_ENV} secrets.")
    if not base.startswith("https://"):
        raise StorageError(f"{URL_ENV} must start with https://.")
    return base, key


def _request(method: str, query: str, body: Any = None, timeout: int = 30) -> Any:
    base, key = _settings()
    request = urllib.request.Request(
        f"{base}/rest/v1/{TABLE}{query}",
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        method=method,
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            raw = json.loads(exc.read().decode("utf-8"))
            detail = "".join(ch for ch in str(raw.get("message", "")) if ch.isprintable())[:200]
        except Exception:  # noqa: BLE001
            pass
        # Never include the request, its headers or its address: they hold the key.
        raise StorageError(f"The database answered with HTTP {exc.code}. {detail}".strip()) from None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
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


def read_run(run_id: str) -> list[dict[str, Any]]:
    """Read back the rows saved by one run."""
    query = "?" + urllib.parse.urlencode({"run_id": f"eq.{run_id}", "select": "*", "order": "id.asc"})
    rows = _request("GET", query)
    return rows if isinstance(rows, list) else []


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
