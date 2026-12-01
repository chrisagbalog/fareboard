"""Live check that the flight feed, the hotel feed and the database all work.

Uses the made-up example trip and a date about two months out, so nothing
about a real trip appears in the public run log. Costs three searches, so it
is started by hand from the Actions tab and never runs by itself.

Its rows are marked 'example-trip-check' in the price history. They are test
rows for a made-up trip and must be left out of every real comparison.

What it does:
1. Reads real fares for the example trip from the flight feed.
2. Saves the cheapest one to the database, marked as an example-trip check.
3. Reads it back and confirms it matches.
4. Reads real hotel rates for the example trip and saves the cheapest one.
5. Searches for that same hotel by name, the way a named hotel is tracked.

Checked on 2026-12-01: the feed's price is the total for all travelers
(a search for two travelers returned exactly twice the one-traveler fare).

Run with:  python -m fareboard.check_sources
"""

from __future__ import annotations

import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fareboard import storage
from fareboard.collectors import flights, hotels
from fareboard.config import load_settings

EXAMPLE = Path(__file__).resolve().parents[2] / "config" / "trip.example.yaml"
EXAMPLE_TRIP_LABEL = "example-trip-check"


def notice(title: str, message: str) -> None:
    # On GitHub Actions this line becomes a note attached to the run.
    # Titles must not contain commas: GitHub cuts the title at the first one.
    print(f"::notice title={title}::{message}")


def fail(title: str, message: object) -> int:
    print(f"::error title={title}::{message}")
    return 1


def main() -> int:
    settings = load_settings(EXAMPLE)
    fly = settings.options["fly"]
    outbound = date.today() + timedelta(days=60)
    returning = outbound + timedelta(days=7)

    try:
        params = flights.build_params(
            fly["home_airports"],
            fly["destination_airports"],
            outbound,
            returning,
            travelers=1,
            nonstop_only=bool(fly.get("nonstop_only")),
        )
        result = flights.parse_response(flights.search(params), travelers=1)
    except flights.FlightSourceError as exc:
        return fail("Flight feed check failed", exc)

    route = f"{'/'.join(fly['home_airports'])} to {'/'.join(fly['destination_airports'])}"
    notice(
        "Flight feed",
        f"{route}, {outbound} to {returning}, nonstop={bool(fly.get('nonstop_only'))}: "
        f"{len(result.quotes)} fares read, {result.rejected} rejected by checks.",
    )
    if not result.quotes:
        return fail("Flight feed check failed", "The feed answered but returned no usable fares.")

    best = result.quotes[0]
    notice(
        "Cheapest fare for 1 traveler",
        f"{best.currency} {best.price} on {', '.join(best.airlines)} "
        f"({' '.join(best.flight_numbers)}), departs {best.departs}, {best.trip_type}.",
    )
    notice("Price insights", str(result.insights or "none returned"))

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"check-{os.environ.get('GITHUB_RUN_ID', 'local')}-{stamp}"
    try:
        stored = storage.save([storage.flight_row(best, run_id, EXAMPLE_TRIP_LABEL)])
        read_back = storage.read_run(run_id)
    except storage.StorageError as exc:
        return fail("Database check failed", exc)

    if len(read_back) != 1 or float(read_back[0]["price"]) != float(best.price):
        return fail("Database check failed", "The row read back does not match the row saved.")
    row = read_back[0]
    notice(
        "Database",
        f"Saved and read back 1 row (id {stored[0]['id']}): {row['trip_option']} / {row['cost_item']}, "
        f"{row['currency']} {row['price']} from {row['vendor']}, marked '{row['details']['trip']}'.",
    )

    # Hotels: the night before the example trip's outbound date, for one adult.
    check_in, check_out = outbound - timedelta(days=1), outbound
    query = f"hotels near {settings.trip.destination}"
    try:
        hotel_params = hotels.build_params(
            query, check_in, check_out, adults=1, min_stars=settings.assumptions.get("hotel_min_stars")
        )
        found = hotels.parse_response(hotels.search(hotel_params), check_in, check_out, adults=1)
    except hotels.HotelSourceError as exc:
        return fail("Hotel feed check failed", exc)
    notice(
        "Hotel feed",
        f"'{query}' for the night of {check_in}: {len(found.quotes)} rates read; "
        f"{found.rejected} rejected by checks.",
    )
    if not found.quotes:
        return fail("Hotel feed check failed", "The feed answered but returned no usable rates.")
    cheapest = found.quotes[0]
    notice(
        "Cheapest hotel for 1 adult",
        f"{cheapest.currency} {cheapest.total:.2f} total at {cheapest.name}; "
        f"nightly {cheapest.nightly}; before taxes {cheapest.total_before_taxes}; "
        f"stars {cheapest.stars}; rating {cheapest.rating}.",
    )
    try:
        stored_hotel = storage.save([storage.hotel_row(cheapest, run_id, EXAMPLE_TRIP_LABEL)])
    except storage.StorageError as exc:
        return fail("Database check failed", exc)
    notice("Database", f"Saved 1 hotel row (id {stored_hotel[0]['id']}), marked '{EXAMPLE_TRIP_LABEL}'.")

    # A hotel tracked by name: look up the hotel just found, by its name.
    try:
        named_params = hotels.build_params(cheapest.name, check_in, check_out, adults=1)
        payload = hotels.search(named_params)
        named = hotels.parse_response(payload, check_in, check_out, adults=1)
    except hotels.HotelSourceError as exc:
        return fail("Named hotel check failed", exc)
    match = hotels.pick_named(named, cheapest.name)
    shape = "one hotel's own record" if "properties" not in payload else "a list of hotels"
    if match is None:
        # Field names come from the feed, so they are cleaned before printing.
        fields = " ".join(sorted(flights._clean_text(key, 30).replace(":", "") for key in payload)[:25])
        return fail(
            "Named hotel check failed",
            f"Searched for '{cheapest.name}' and got {shape} with {len(named.quotes)} usable rates; "
            f"none matched the name. Fields in the answer: {fields}",
        )
    notice(
        "Named hotel",
        f"Searched for '{cheapest.name}' and got {shape}: matched '{match.name}' "
        f"at {match.currency} {match.total:.2f} total.",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
