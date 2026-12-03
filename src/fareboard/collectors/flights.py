"""Flight prices from SerpApi's Google Flights feed.

Rules this module follows:
- Every quote is a real fare returned by the feed, kept with its airline, the
  time it was collected and a link a person can open to see the same search.
- Nothing is estimated. A fare that fails a check is dropped, never repaired.
- Text from the feed is treated as data. It is never executed or followed.
- The API key is read from the environment and never written to logs.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

ENDPOINT = "https://serpapi.com/search.json"
# An answer larger than this is not a real search result.
MAX_ANSWER_BYTES = 5_000_000


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse to follow a redirect, so a key is never sent on to another host."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def open_without_redirects(request: Any, timeout: int) -> Any:
    return urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout)
KEY_ENV = "SERPAPI_API_KEY"

# A fare outside this range is far more likely to be a parsing fault than a
# real price, so it is rejected.
MIN_FARE = 20
MAX_FARE = 20_000


class FlightSourceError(RuntimeError):
    """The feed could not be read. The message never contains the API key."""


class NoFlightPrices(FlightSourceError):
    """The feed answered, but said it has nothing for this search.

    This is the normal answer when fares for the dates are not on sale yet,
    so callers can treat it as "no data today" and not as a fault.
    """


@dataclass(frozen=True)
class FlightQuote:
    price: int                 # as returned by the feed, in `currency`
    currency: str
    airlines: tuple[str, ...]
    flight_numbers: tuple[str, ...]
    nonstop: bool
    departs: str               # local time at the first airport, as given
    origin: str
    destination: str
    trip_type: str
    travelers: int
    source: str                # who supplied the number
    source_url: str            # a link a person can open
    search_id: str
    collected_at: str          # UTC, ISO 8601


@dataclass(frozen=True)
class FlightSearchResult:
    quotes: tuple[FlightQuote, ...]
    rejected: int
    insights: dict[str, Any] = field(default_factory=dict)
    source_url: str = ""
    search_id: str = ""


def build_params(
    origins: list[str],
    destinations: list[str],
    outbound: date,
    returning: date | None,
    travelers: int = 1,
    nonstop_only: bool = False,
    currency: str = "USD",
) -> dict[str, str]:
    """Build the request for one search. Does not include the API key."""
    if not origins or not destinations:
        raise ValueError("At least one origin and one destination airport are needed.")
    for code in [*origins, *destinations]:
        if not (len(code) == 3 and code.isalpha() and code.isupper()):
            raise ValueError(f"Airport codes must be 3 capital letters, got {code!r}.")
    if travelers < 1:
        raise ValueError("travelers must be 1 or more.")
    if returning is not None and returning < outbound:
        raise ValueError("The return date is before the outbound date.")

    params = {
        "engine": "google_flights",
        "departure_id": ",".join(origins),
        "arrival_id": ",".join(destinations),
        "outbound_date": outbound.isoformat(),
        "type": "1" if returning else "2",   # 1 = round trip, 2 = one way
        "adults": str(travelers),
        "stops": "1" if nonstop_only else "0",  # 1 = nonstop only, 0 = any
        "currency": currency,
        "hl": "en",
        "gl": "us",
        "sort_by": "2",                       # 2 = price
    }
    if returning:
        params["return_date"] = returning.isoformat()
    return params


def _clean_text(value: Any, limit: int = 80) -> str:
    """Keep feed text as short plain data."""
    text = str(value) if value is not None else ""
    return "".join(ch for ch in text if ch.isprintable())[:limit]


def parse_response(
    payload: dict[str, Any], travelers: int, currency: str = "USD"
) -> FlightSearchResult:
    """Turn the feed's JSON into checked quotes."""
    if not isinstance(payload, dict):
        raise FlightSourceError("The feed returned something that is not a JSON object.")
    if payload.get("error"):
        raise NoFlightPrices(f"The feed reported: {_clean_text(payload['error'], 200)}")

    meta = payload.get("search_metadata")
    meta = meta if isinstance(meta, dict) else {}
    source_url = _clean_text(meta.get("google_flights_url"), 2000)
    # Only a Google Flights page is accepted as the link, and nothing that
    # could break out of a link when it is shown on a web page.
    if not source_url.startswith("https://www.google.com/travel/") or any(c in source_url for c in '"<> '):
        source_url = ""
    elif any(c in source_url for c in "@\\") or ".." in source_url or not source_url.isascii():
        # The price is real, but this link would be refused when shown. Keep
        # the price and point at the source's front page instead.
        source_url = "https://www.google.com/travel/flights"
    search_id = _clean_text(meta.get("id"), 64)
    collected_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    quotes: list[FlightQuote] = []
    rejected = 0
    for group in ("best_flights", "other_flights"):
        listed = payload.get(group)
        for item in listed if isinstance(listed, list) else []:
            price = item.get("price") if isinstance(item, dict) else None
            legs = item.get("flights") if isinstance(item, dict) else None
            valid_price = (
                isinstance(price, int)
                and not isinstance(price, bool)
                and MIN_FARE <= price <= MAX_FARE
            )
            if not valid_price or not isinstance(legs, list) or not legs:
                rejected += 1
                continue
            try:
                first, last = legs[0], legs[-1]
                quote = FlightQuote(
                    price=price,
                    currency=currency,
                    airlines=tuple(dict.fromkeys(_clean_text(leg["airline"]) for leg in legs)),
                    flight_numbers=tuple(_clean_text(leg["flight_number"], 12) for leg in legs),
                    nonstop=len(legs) == 1,
                    departs=_clean_text(first["departure_airport"]["time"], 20),
                    origin=_clean_text(first["departure_airport"]["id"], 3),
                    destination=_clean_text(last["arrival_airport"]["id"], 3),
                    trip_type=_clean_text(item.get("type"), 20),
                    travelers=travelers,
                    source="Google Flights via SerpApi",
                    source_url=source_url,
                    search_id=search_id,
                    collected_at=collected_at,
                )
            except (KeyError, TypeError, AttributeError):
                rejected += 1
                continue
            # Every price must name who sells it.
            if not all(quote.airlines) or not quote.origin or not quote.destination:
                rejected += 1
                continue
            quotes.append(quote)

    quotes.sort(key=lambda q: q.price)
    insights_raw = payload.get("price_insights")
    insights = insights_raw if isinstance(insights_raw, dict) else {}
    return FlightSearchResult(
        quotes=tuple(quotes),
        rejected=rejected,
        insights={
            key: insights[key]
            for key in ("lowest_price", "price_level", "typical_price_range")
            if key in insights
        },
        source_url=source_url,
        search_id=search_id,
    )


def search(params: dict[str, str], timeout: int = 60) -> dict[str, Any]:
    """Run one search. Each successful call uses one search from the monthly plan."""
    key = os.environ.get(KEY_ENV, "").strip()
    if not key:
        raise FlightSourceError(f"No API key found. Set the {KEY_ENV} secret.")
    url = ENDPOINT + "?" + urllib.parse.urlencode({**params, "api_key": key})
    try:
        with open_without_redirects(url, timeout) as response:
            raw = response.read(MAX_ANSWER_BYTES + 1)
        if len(raw) > MAX_ANSWER_BYTES:
            raise FlightSourceError("The feed's answer was too large to be a search result.")
        return json.loads(raw.decode("utf-8"))
    except FlightSourceError:
        raise
    except urllib.error.HTTPError as exc:
        # Do not include exc.url or the request: both contain the key.
        detail = ""
        try:
            detail = _clean_text(json.loads(exc.read().decode("utf-8")).get("error"), 200)
        except Exception:  # noqa: BLE001
            pass
        raise FlightSourceError(f"The feed answered with HTTP {exc.code}. {detail}".strip()) from None
    except Exception as exc:  # noqa: BLE001
        # Any other fault (network, encoding, bad JSON, deep nesting). Only the
        # kind of fault is reported: its own text can contain the request.
        raise FlightSourceError(f"The feed could not be read: {type(exc).__name__}.") from None
