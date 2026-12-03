"""Hotel prices from SerpApi's Google Hotels feed.

Rules this module follows (the same ones as the flight collector):
- Every quote is a real rate returned by the feed, kept with the hotel's name,
  the time it was collected and a link a person can open to see the search.
- Nothing is estimated. The total for the stay is the feed's own total; it is
  never worked out from a nightly rate. A rate that fails a check is dropped.
- Text from the feed is treated as data. It is never executed or followed.
- The API key is read from the environment and never written to logs.

The feed prices one room for the guests given. It has no setting for the
number of rooms, so a group that needs two rooms needs two searches.
"""

from __future__ import annotations

import math
import urllib.parse
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from fareboard.collectors import flights

# A stay total outside this range is far more likely to be a parsing fault
# than a real price, so it is rejected.
MIN_TOTAL = 20
MAX_TOTAL = 20_000

SOURCE = "Google Hotels via SerpApi"


class HotelSourceError(RuntimeError):
    """The feed could not be read. The message never contains the API key."""


class NoHotelPrices(HotelSourceError):
    """The feed answered, but said it has nothing for this search."""


@dataclass(frozen=True)
class HotelQuote:
    name: str
    total: float                   # whole stay, one room, as returned by the feed
    nightly: float | None          # the feed's own nightly figure, if given
    total_before_taxes: float | None
    currency: str
    stars: int | None              # hotel class, 1 to 5, if given
    rating: float | None           # guest rating out of 5, if given
    sponsored: bool
    hotel_url: str                 # the hotel's own page, https only, or ""
    check_in: str
    check_out: str
    adults: int
    children: int
    source: str
    source_url: str
    search_id: str
    collected_at: str              # UTC, ISO 8601


@dataclass(frozen=True)
class HotelSearchResult:
    quotes: tuple[HotelQuote, ...]
    rejected: int
    source_url: str = ""
    search_id: str = ""


def build_params(
    query: str,
    check_in: date,
    check_out: date,
    adults: int,
    children_ages: list[int] | None = None,
    min_stars: int | None = None,
    currency: str = "USD",
) -> dict[str, str]:
    """Build the request for one search. Does not include the API key."""
    query = " ".join(str(query).split())
    if not query or len(query) > 200:
        raise ValueError("The hotel search text must be 1 to 200 characters.")
    if check_out <= check_in:
        raise ValueError("Check-out must be after check-in.")
    if isinstance(adults, bool) or not isinstance(adults, int) or adults < 1:
        raise ValueError("adults must be a whole number of 1 or more.")
    ages = list(children_ages or [])
    for age in ages:
        if isinstance(age, bool) or not isinstance(age, int) or not 1 <= age <= 17:
            raise ValueError("Each child's age must be a whole number from 1 to 17.")

    params = {
        "engine": "google_hotels",
        "q": query,
        "check_in_date": check_in.isoformat(),
        "check_out_date": check_out.isoformat(),
        "adults": str(adults),
        "currency": currency,
        "hl": "en",
        "gl": "us",
        "sort_by": "3",                      # 3 = lowest price
    }
    if ages:
        # The feed requires the number of ages to match the number of children.
        params["children"] = str(len(ages))
        params["children_ages"] = ",".join(str(age) for age in ages)
    if min_stars is not None:
        if isinstance(min_stars, bool) or not isinstance(min_stars, int) or not 1 <= min_stars <= 5:
            raise ValueError("min_stars must be a whole number from 1 to 5.")
        if min_stars >= 2:                   # the feed's filter starts at 2 stars
            params["hotel_class"] = ",".join(str(n) for n in range(min_stars, 6))
    return params


def _number(value: Any) -> float | None:
    """A plain, finite number, or None. Text and true/false are never turned into numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _money(value: Any) -> float | None:
    """A price inside the sane range, or None. Out-of-range figures are dropped."""
    number = _number(value)
    return number if number is not None and MIN_TOTAL <= number <= MAX_TOTAL else None


def _https(value: Any, must_start_with: str = "https://") -> str:
    """A plain https link with a host, or "". Feed links may end up on a web page."""
    text = flights._clean_text(value, 2000)
    if not text.startswith(must_start_with) or any(c in text for c in '"<>\\ \''):
        return ""
    try:
        host = urllib.parse.urlsplit(text).hostname
    except ValueError:
        return ""
    return text if host and "." in host else ""


def parse_response(
    payload: dict[str, Any],
    check_in: date,
    check_out: date,
    adults: int,
    children: int = 0,
    currency: str = "USD",
) -> HotelSearchResult:
    """Turn the feed's JSON into checked quotes, cheapest first."""
    if not isinstance(payload, dict):
        raise HotelSourceError("The feed returned something that is not a JSON object.")
    if payload.get("error"):
        raise NoHotelPrices(f"The feed reported: {flights._clean_text(payload['error'], 200)}")

    meta = payload.get("search_metadata")
    meta = meta if isinstance(meta, dict) else {}
    raw_link = flights._clean_text(meta.get("google_hotels_url"), 2000)
    source_url = _https(raw_link, "https://www.google.com/travel/")
    odd = any(c in raw_link for c in "@\\'") or ".." in raw_link or not raw_link.isascii()
    if raw_link.startswith("https://www.google.com/travel/") and odd and not any(c in raw_link for c in '"<> '):
        # The price is real, but this link would be refused when shown. Keep
        # the price and point at the source's front page instead.
        source_url = "https://www.google.com/travel/hotels"
    search_id = flights._clean_text(meta.get("id"), 64)
    collected_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    quotes: list[HotelQuote] = []
    rejected = 0
    properties = payload.get("properties")
    if not isinstance(properties, list):
        # A search for one hotel by name can come back as that hotel's own
        # record instead of a list. Treat it as a list of one.
        properties = [payload] if payload.get("name") and payload.get("total_rate") else []
    for item in properties:
        if not isinstance(item, dict):
            rejected += 1
            continue
        if item.get("type") != "hotel":      # vacation rentals are a different product
            continue
        total_raw = item.get("total_rate")
        nightly_raw = item.get("rate_per_night")
        total_raw = total_raw if isinstance(total_raw, dict) else {}
        nightly_raw = nightly_raw if isinstance(nightly_raw, dict) else {}

        name = flights._clean_text(item.get("name"), 120).strip()
        total = _money(total_raw.get("extracted_lowest"))
        # A link is required so a person can check the price. Without the
        # search link the quote cannot be verified, so it is not kept.
        if not name or total is None or not source_url:
            rejected += 1
            continue

        stars = item.get("extracted_hotel_class")
        if isinstance(stars, bool) or not isinstance(stars, int) or not 1 <= stars <= 5:
            stars = None
        rating = _number(item.get("overall_rating"))
        if rating is not None and not 0 <= rating <= 5:
            rating = None

        quotes.append(
            HotelQuote(
                name=name,
                total=total,
                nightly=_money(nightly_raw.get("extracted_lowest")),
                total_before_taxes=_money(total_raw.get("extracted_before_taxes_fees")),
                currency=currency,
                stars=stars,
                rating=rating,
                sponsored=item.get("sponsored") is True,
                hotel_url=_https(item.get("link")),
                check_in=check_in.isoformat(),
                check_out=check_out.isoformat(),
                adults=adults,
                children=children,
                source=SOURCE,
                source_url=source_url,
                search_id=search_id,
                collected_at=collected_at,
            )
        )

    quotes.sort(key=lambda q: q.total)
    return HotelSearchResult(
        quotes=tuple(quotes), rejected=rejected, source_url=source_url, search_id=search_id
    )


def _words(text: str) -> str:
    """Lower-case letters and digits only, single-spaced, for comparing names."""
    kept = "".join(ch.lower() if ch.isalnum() else " " for ch in str(text))
    return " ".join(kept.split())


def pick_named(result: HotelSearchResult, wanted: str) -> HotelQuote | None:
    """The quote for the hotel the person asked for, or None.

    A search by name also returns nearby hotels, so the match is strict. The
    feed's name must be the name asked for, or every word of the feed's name
    must be a whole word of the name asked for (people add the city). A hotel
    whose name is only one word must match exactly. If nothing matches, or two
    different hotels match, the answer is "no price today". Another hotel's
    price is never used in its place.
    """
    target = _words(wanted)
    target_words = set(target.split())
    if len(target) < 4:
        return None
    matches: dict[str, HotelQuote] = {}
    for quote in result.quotes:
        name = _words(quote.name)
        words = name.split()
        exact = name == target
        contained = len(words) >= 2 and set(words) <= target_words
        if exact or contained:
            matches.setdefault(name, quote)      # quotes are cheapest first
    if len(matches) != 1:
        return None
    return next(iter(matches.values()))


def search(params: dict[str, str], timeout: int = 60) -> dict[str, Any]:
    """Run one search. Each successful call uses one search from the monthly plan."""
    try:
        return flights.search(params, timeout=timeout)
    except flights.FlightSourceError as exc:
        # The flight module's message is already free of the key and the request.
        raise HotelSourceError(str(exc)) from None
