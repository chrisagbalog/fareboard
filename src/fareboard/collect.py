"""The daily run: read today's prices for the trip and add them to the history.

Where the trip settings come from, in order:
1. `--config PATH`, for running on your own machine.
2. The `TRIP_SETTINGS` environment variable, holding the whole settings file
   as text. On GitHub Actions this is a secret, so the real trip never
   appears in the repository.
If neither is there, the run stops without spending a search.

What this run prints is public when it runs on GitHub Actions. So it prints
counts and plain statuses only: never a place, a date, a price, the trip's
label or anything else from the settings, and never the text of an error
that could repeat one of those.

Run with:  python -m fareboard.collect
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any

import yaml

from fareboard import storage
from fareboard.collectors import flights, hotels
from fareboard.config import ConfigError, Settings, load_settings, parse_settings

SETTINGS_ENV = "TRIP_SETTINGS"

# Guards on spending. The free plan allows 250 searches a month.
MAX_SEARCHES_PER_RUN = 8
# Hotels a person names are searched one at a time, so the list is kept short.
MAX_NAMED_HOTELS = 3
# Only the cheapest few results of each search are kept, so the history stays
# small. The cheapest real price is what the cost model needs.
ROWS_KEPT_PER_SEARCH = 10
# Hotel rates move slowly, so they are read once a week. 0 = Monday (UTC).
HOTEL_WEEKDAY = 0

OK, NO_DATA, FAULT = "ok", "no data", "fault"


def say(level: str, title: str, message: str) -> None:
    # On GitHub Actions this line becomes a note attached to the run.
    # Titles must not contain commas: GitHub cuts the title at the first one.
    print(f"::{level} title={title}::{message}")


class Budget:
    """Counts searches so one run can never spend more than the cap."""

    def __init__(self, limit: int = MAX_SEARCHES_PER_RUN) -> None:
        self.limit = limit
        self.used = 0

    def spend(self) -> bool:
        if self.used >= self.limit:
            return False
        self.used += 1
        return True


def read_settings(config_path: str | None) -> Settings | None:
    """Load the trip settings, or None when there are none to load."""
    if config_path:
        return load_settings(config_path)
    text = os.environ.get(SETTINGS_ENV, "")
    if not text.strip():
        return None
    try:
        # safe_load reads data only. It cannot run code hidden in the settings.
        raw = yaml.safe_load(text)
    except yaml.YAMLError:
        # The parser's own message can quote the settings, so it is not shown.
        raise ConfigError("The settings are not valid YAML.") from None
    return parse_settings(raw)


def trip_dates(settings: Settings, option: str) -> tuple[date, date, date]:
    """Travel-out day, the day of the event, and the day the trip home starts."""
    early = settings.options[option].get("arrive_days_early", 0)
    if isinstance(early, bool) or not isinstance(early, int) or not 0 <= early <= 7:
        raise ConfigError(f"'arrive_days_early' for '{option}' must be a whole number from 0 to 7.")
    event_day = settings.trip.must_arrive_by.date()
    return event_day - timedelta(days=early), event_day, settings.trip.return_starts.date()


def hotel_guests(settings: Settings) -> tuple[int, list[int]]:
    """Adults and children's ages for the hotel search."""
    assumptions = settings.assumptions
    ages = assumptions.get("hotel_children_ages") or []
    if not isinstance(ages, list):
        raise ConfigError("'hotel_children_ages' must be a list of ages, for example [6, 9].")
    adults = assumptions.get("hotel_adults", settings.trip.travelers - len(ages))
    if isinstance(adults, bool) or not isinstance(adults, int) or adults < 1:
        raise ConfigError("'hotel_adults' must be a whole number of 1 or more.")
    return adults, ages


def named_hotels(settings: Settings) -> list[str]:
    """Hotels the person asked to track by name, from 'hotel_names'."""
    names = settings.assumptions.get("hotel_names") or []
    if not isinstance(names, list) or len(names) > MAX_NAMED_HOTELS:
        raise ConfigError(f"'hotel_names' must be a list of up to {MAX_NAMED_HOTELS} hotel names.")
    cleaned = []
    for name in names:
        if not isinstance(name, str) or not 4 <= len(name.strip()) <= 120:
            raise ConfigError("Each entry in 'hotel_names' must be a hotel name of 4 to 120 characters.")
        cleaned.append(name.strip())
    return cleaned


def collect_flights(
    settings: Settings, run_id: str, budget: Budget, today: date
) -> tuple[str, list[dict[str, Any]]]:
    """One search per home airport, so each airport's best fare is kept."""
    fly = settings.options["fly"]
    outbound, _, returning = trip_dates(settings, "fly")
    if outbound <= today:
        return NO_DATA, []
    homes, destinations = fly.get("home_airports"), fly.get("destination_airports")
    if not isinstance(homes, list) or not isinstance(destinations, list):
        raise ConfigError("'fly' needs 'home_airports' and 'destination_airports' lists.")

    rows: list[dict[str, Any]] = []
    status = NO_DATA
    for home in homes:
        if not budget.spend():
            break
        try:
            params = flights.build_params(
                [home],
                destinations,
                outbound,
                returning,
                travelers=settings.trip.travelers,
                nonstop_only=bool(fly.get("nonstop_only")),
            )
        except ValueError:
            raise ConfigError("The 'fly' settings failed a check (airport codes or dates).") from None
        try:
            result = flights.parse_response(flights.search(params), settings.trip.travelers)
        except flights.NoFlightPrices:
            continue                          # usually: fares not on sale yet
        except flights.FlightSourceError:
            status = FAULT
            continue
        for quote in result.quotes[:ROWS_KEPT_PER_SEARCH]:
            if quote.source_url:              # a price with no link cannot be checked
                rows.append(storage.flight_row(quote, run_id, settings.trip.label))
    if rows and status != FAULT:
        status = OK
    return status, rows


def collect_hotels(
    settings: Settings, run_id: str, budget: Budget, today: date
) -> tuple[str, list[dict[str, Any]]]:
    """The night or nights before the event, for options that arrive early."""
    check_in, check_out, _ = trip_dates(settings, "fly")
    if check_in == check_out or check_in <= today:
        return NO_DATA, []
    adults, ages = hotel_guests(settings)
    query = settings.assumptions.get("hotel_search") or f"hotels near {settings.trip.destination}"
    try:
        params = hotels.build_params(
            query, check_in, check_out, adults, ages, settings.assumptions.get("hotel_min_stars")
        )
    except ValueError:
        raise ConfigError("The hotel settings failed a check (search text, guests or stars).") from None
    if not budget.spend():
        return NO_DATA, []
    try:
        result = hotels.parse_response(hotels.search(params), check_in, check_out, adults, len(ages))
    except hotels.NoHotelPrices:
        return NO_DATA, []
    except hotels.HotelSourceError:
        return FAULT, []
    rows = [
        storage.hotel_row(quote, run_id, settings.trip.label)
        for quote in result.quotes[:ROWS_KEPT_PER_SEARCH]
    ]
    return (OK if rows else NO_DATA), rows


def collect_named_hotels(
    settings: Settings, run_id: str, budget: Budget, today: date
) -> tuple[str, list[dict[str, Any]]]:
    """One search per hotel the person named. Same night and guests as above."""
    names = named_hotels(settings)
    check_in, check_out, _ = trip_dates(settings, "fly")
    if not names or check_in == check_out or check_in <= today:
        return NO_DATA, []
    adults, ages = hotel_guests(settings)

    rows: list[dict[str, Any]] = []
    status = NO_DATA
    for name in names:
        try:
            # No star filter here: the person chose this hotel on purpose.
            params = hotels.build_params(name, check_in, check_out, adults, ages)
        except ValueError:
            raise ConfigError("The hotel settings failed a check (hotel name or guests).") from None
        if not budget.spend():
            break
        try:
            result = hotels.parse_response(hotels.search(params), check_in, check_out, adults, len(ages))
        except hotels.NoHotelPrices:
            continue
        except hotels.HotelSourceError:
            status = FAULT
            continue
        quote = hotels.pick_named(result, name)
        if quote is not None:
            rows.append(storage.hotel_row(quote, run_id, settings.trip.label, requested=name))
    if rows and status != FAULT:
        status = OK
    return status, rows


def run(settings: Settings, hotels_mode: str = "weekly", today: date | None = None) -> int:
    today = today or datetime.now(timezone.utc).date()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"daily-{os.environ.get('GITHUB_RUN_ID', 'local')}-{stamp}"
    budget = Budget()

    jobs: list[tuple[str, Any]] = []
    if settings.options.get("fly", {}).get("enabled"):
        jobs.append(("flights", collect_flights))
        hotels_due = hotels_mode == "always" or (
            hotels_mode == "weekly" and today.weekday() == HOTEL_WEEKDAY
        )
        if hotels_due:
            jobs.append(("hotels", collect_hotels))
            if named_hotels(settings):
                jobs.append(("named hotels", collect_named_hotels))

    rows: list[dict[str, Any]] = []
    faults = 0
    for name, job in jobs:
        status, found = job(settings, run_id, budget, today)
        rows.extend(found)
        if status == FAULT:
            faults += 1
            say("error", f"{name} source", "The source could not be read. Details are kept out of this public log.")
        elif status == NO_DATA:
            say("warning", f"{name} source", "No prices available today. Nothing was saved for this source.")
        else:
            say("notice", f"{name} source", f"{len(found)} prices read.")

    try:
        saved = storage.save(rows)
    except storage.StorageError as exc:
        # StorageError messages are written to be free of the key and address.
        say("error", "Price history", str(exc))
        return 1
    say("notice", "Daily run", f"{len(saved)} prices saved. {budget.used} searches used.")
    return 1 if faults else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect today's prices for the trip.")
    parser.add_argument("--config", help="Path to a settings file. Default: the TRIP_SETTINGS variable.")
    parser.add_argument(
        "--hotels",
        choices=("weekly", "always", "never"),
        default="weekly",
        help="When to read hotel rates. Default: once a week.",
    )
    args = parser.parse_args(argv)

    try:
        settings = read_settings(args.config)
        if settings is None:
            say(
                "notice",
                "Daily run",
                f"No trip settings found. Add the {SETTINGS_ENV} secret to start collecting. "
                "Nothing was searched or saved.",
            )
            return 0
        return run(settings, hotels_mode=args.hotels)
    except ConfigError as exc:
        if args.config:
            # Running on your own machine: the full message is safe to show.
            say("error", "Trip settings", str(exc))
        else:
            say(
                "error",
                "Trip settings",
                "The trip settings failed a check. To see which one, run "
                "'python -m fareboard.collect --config config/trip.yaml' on your own machine.",
            )
        return 1


if __name__ == "__main__":
    sys.exit(main())
