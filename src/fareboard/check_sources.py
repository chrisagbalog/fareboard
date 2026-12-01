"""Live check that the flight feed works.

Uses the made-up example trip and a date about two months out, so nothing
about a real trip appears in the public run log. Costs two searches.

Run with:  python -m fareboard.check_sources
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

from fareboard.collectors import flights
from fareboard.config import load_settings

EXAMPLE = Path(__file__).resolve().parents[2] / "config" / "trip.example.yaml"


def notice(title: str, message: str) -> None:
    # On GitHub Actions this line becomes a note attached to the run.
    print(f"::notice title={title}::{message}")


def main() -> int:
    settings = load_settings(EXAMPLE)
    fly = settings.options["fly"]
    outbound = date.today() + timedelta(days=60)
    returning = outbound + timedelta(days=7)

    results = {}
    try:
        for travelers in (1, 2):
            params = flights.build_params(
                fly["home_airports"],
                fly["destination_airports"],
                outbound,
                returning,
                travelers=travelers,
                nonstop_only=bool(fly.get("nonstop_only")),
            )
            results[travelers] = flights.parse_response(flights.search(params), travelers)
    except flights.FlightSourceError as exc:
        print(f"::error title=Flight feed check failed::{exc}")
        return 1

    one, two = results[1], results[2]
    route = f"{'/'.join(fly['home_airports'])} to {'/'.join(fly['destination_airports'])}"
    notice(
        "Flight feed",
        f"{route}, {outbound} to {returning}, nonstop={bool(fly.get('nonstop_only'))}: "
        f"{len(one.quotes)} fares read, {one.rejected} rejected by checks.",
    )
    if not one.quotes or not two.quotes:
        print("::error title=Flight feed check failed::The feed answered but returned no usable fares.")
        return 1

    best1, best2 = one.quotes[0], two.quotes[0]
    notice(
        "Cheapest fare, 1 traveler",
        f"{best1.currency} {best1.price} on {', '.join(best1.airlines)} "
        f"({' '.join(best1.flight_numbers)}), departs {best1.departs}, {best1.trip_type}.",
    )
    notice(
        "Cheapest fare, 2 travelers",
        f"{best2.currency} {best2.price} on {', '.join(best2.airlines)} "
        f"({' '.join(best2.flight_numbers)}). Ratio to the 1-traveler fare: "
        f"{best2.price / best1.price:.2f}.",
    )
    notice("Price insights, 1 traveler", str(one.insights or "none returned"))
    notice("Source link", one.source_url or "none returned")
    return 0


if __name__ == "__main__":
    sys.exit(main())
