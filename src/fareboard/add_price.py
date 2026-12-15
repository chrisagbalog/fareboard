"""Save prices that a person read by hand.

Some sources may not be read by a program. Amtrak's terms bar any robot or
other device from retrieving its site, and the big rental companies bar
scraping. For those, a person looks the price up once a week and saves it
here, with the vendor, a link and the time. fareboard has no scraper for
these sites and should never get one.

The same rules apply as for every other price: it must be a real quote from a
named vendor with a link a person can open. This command checks each price and
then adds it to the history. It cannot change or delete anything.

Run on your own machine, with the database secrets set:

  python -m fareboard.add_price --config config/trip.yaml \\
      --option auto_train --item coach_fares --vendor "Example Rail" \\
      --price 480 --source-url https://example.com/fares

Or save several at once from a file holding a list of prices:

  python -m fareboard.add_price --config config/trip.yaml --file prices.json

What this prints is safe for a public log: counts only, never a price or a
link, and never anything from the trip settings.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fareboard import storage
from fareboard.collect import read_settings, say
from fareboard.config import STORED_OPTIONS, VEHICLE_SIZES, ConfigError, Settings
from fareboard.cost_model import safe_link

MAX_PRICES_PER_RUN = 40
ITEM_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,39}$")
LEGS = ("round_trip", "outbound", "return")
# How a published figure is counted. "total" is a whole price; the others are
# rates the cost model multiplies by miles, days or travelers.
UNITS = ("total", "per_gallon", "per_day", "per_person_day", "per_bag")
REGION_PATTERN = re.compile(r"^[a-z][a-z_]{1,29}$")
# The only fields a hand-read price may carry.
ALLOWED = {
    "option", "item", "vendor", "price", "source_url", "travelers",
    "vehicle_size", "leg", "note", "read_on", "unit", "region", "withdrawn",
}


class EntryError(ValueError):
    """A hand-read price failed a check. The message names the field, not the value."""


def _text(value: Any, field: str, limit: int, required: bool = True) -> str:
    if value is None or value == "":
        if required:
            raise EntryError(f"'{field}' is required.")
        return ""
    if not isinstance(value, str):
        raise EntryError(f"'{field}' must be text.")
    cleaned = " ".join("".join(ch for ch in value if ch.isprintable()).split())
    if not cleaned or len(cleaned) > limit:
        raise EntryError(f"'{field}' must be 1 to {limit} characters.")
    return cleaned


def build_row(entry: dict[str, Any], settings: Settings, run_id: str) -> dict[str, Any]:
    """Check one hand-read price and turn it into a history row."""
    if not isinstance(entry, dict):
        raise EntryError("Each price must be a set of named fields.")
    unknown = set(entry) - ALLOWED
    if unknown:
        # Field names come from the file, so only plain ones are repeated.
        plain = sorted(k for k in unknown if isinstance(k, str) and re.fullmatch(r"[a-z_]{1,30}", k))
        named = f": {', '.join(plain)}" if len(plain) == len(unknown) else ""
        raise EntryError(f"{len(unknown)} unknown field(s){named}.")

    option = entry.get("option")
    if option not in STORED_OPTIONS:
        raise EntryError(f"'option' must be one of: {', '.join(STORED_OPTIONS)}.")
    item = entry.get("item")
    if not isinstance(item, str) or not ITEM_PATTERN.match(item):
        raise EntryError("'item' must be a short name in lower case, like coach_fares or rental_total.")

    price = entry.get("price")
    if isinstance(price, bool) or not isinstance(price, (int, float)) or not 0.01 <= price < 100_000:
        raise EntryError("'price' must be a number from 0.01 to below 100,000.")

    source_url = _text(entry.get("source_url"), "source_url", 2000)
    try:
        host = urllib.parse.urlsplit(source_url).hostname
    except ValueError:
        host = None
    if not source_url.startswith("https://") or not host or "." not in host or any(c in source_url for c in '"<> '):
        raise EntryError("'source_url' must be a plain https link to a real site.")
    if not safe_link(source_url):
        # The page uses the same check. A price saved with a link the page
        # refuses would be stored and then never counted, with no warning.
        raise EntryError("'source_url' must not hold '@', a backslash, '..' or letters outside plain English ones.")

    travelers = entry.get("travelers", settings.trip.travelers)
    if isinstance(travelers, bool) or not isinstance(travelers, int) or travelers < 1:
        raise EntryError("'travelers' must be a whole number of 1 or more.")

    size = entry.get("vehicle_size")
    if size is not None and size not in VEHICLE_SIZES:
        raise EntryError(f"'vehicle_size' must be one of: {', '.join(VEHICLE_SIZES)}.")
    leg = entry.get("leg")
    if leg is not None and leg not in LEGS:
        raise EntryError(f"'leg' must be one of: {', '.join(LEGS)}.")
    unit = entry.get("unit", "total")
    if unit not in UNITS:
        raise EntryError(f"'unit' must be one of: {', '.join(UNITS)}.")
    # Money is whole cents. Gas is the one exception: it is published to a
    # tenth of a cent a gallon, and rounding it would change the figure.
    places = 3 if unit == "per_gallon" else 2
    if round(price, places) != price:
        raise EntryError("'price' has too many decimal places: cents, or a tenth of a cent for a per-gallon price.")
    region = entry.get("region")
    if region is not None and (not isinstance(region, str) or not REGION_PATTERN.match(region)):
        raise EntryError("'region' must be a short name in lower case, like east_coast.")

    read_on = entry.get("read_on")
    if read_on is not None:
        try:
            read_day = datetime.fromisoformat(str(read_on)).date()
        except ValueError:
            raise EntryError("'read_on' must be a date like 2028-01-15.") from None
        # A price cannot have been read in the future. One day of slack covers time zones.
        if (read_day - datetime.now(timezone.utc).date()).days > 1:
            raise EntryError("'read_on' cannot be a day in the future.")
        read_on = read_day.isoformat()

    withdrawn = entry.get("withdrawn", False)
    if not isinstance(withdrawn, bool):
        raise EntryError("'withdrawn' must be true or false.")

    vendor = _text(entry.get("vendor"), "vendor", 80)
    row = {
        "run_id": run_id,
        "trip_option": option,
        "cost_item": item,
        "vendor": vendor,
        "price": price,
        "currency": "USD",
        "travelers": travelers,
        "source": f"{vendor}, read by a person",
        "source_url": source_url,
        "details": {
            "trip": settings.trip.label,
            "read_by": "person",
            "vehicle_size": size,
            "leg": leg,
            "note": _text(entry.get("note"), "note", 300, required=False),
            "read_on": read_on,
            "unit": unit,
            "region": region,
        },
    }
    if withdrawn:
        # Takes back the figure saved earlier for the same vendor, item, size,
        # leg and region. Rows are never changed, so a wrong figure is stopped
        # from counting by saving it once more, marked like this.
        row["details"]["withdrawn"] = True
    storage.check_row(row)
    return row


def build_rows(entries: Any, settings: Settings, run_id: str) -> list[dict[str, Any]]:
    """Check every price. One bad price stops the whole batch, so nothing is half-saved."""
    if not isinstance(entries, list) or not entries:
        raise EntryError("Give at least one price.")
    if len(entries) > MAX_PRICES_PER_RUN:
        raise EntryError(f"At most {MAX_PRICES_PER_RUN} prices can be saved at once.")
    rows = []
    for number, entry in enumerate(entries, start=1):
        try:
            rows.append(build_row(entry, settings, run_id))
        except (EntryError, storage.StorageError) as exc:
            raise EntryError(f"Price {number} of {len(entries)}: {exc}") from None
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Save prices that a person read by hand.")
    parser.add_argument("--config", help="Path to a settings file. Default: the TRIP_SETTINGS variable.")
    parser.add_argument("--file", help="A JSON file holding a list of prices.")
    parser.add_argument("--option", choices=STORED_OPTIONS)
    parser.add_argument("--item")
    parser.add_argument("--vendor")
    parser.add_argument("--price", type=float)
    parser.add_argument("--source-url")
    parser.add_argument("--vehicle-size", choices=VEHICLE_SIZES)
    parser.add_argument("--leg", choices=LEGS)
    parser.add_argument("--unit", choices=UNITS)
    parser.add_argument("--region")
    parser.add_argument("--note")
    parser.add_argument("--read-on", help="The day the price was read, if not today. Like 2028-01-15.")
    parser.add_argument("--withdrawn", action="store_true",
                        help="Take back the figure saved earlier for the same vendor, item, size, leg and region.")
    parser.add_argument("--check-only", action="store_true", help="Check the prices but do not save them.")
    args = parser.parse_args(argv)
    try:
        return _main(args)
    except Exception:  # noqa: BLE001
        # No traceback may reach a public log: it can show prices or settings.
        say("error", "Hand-read prices", "Stopped on an unexpected fault. Nothing was saved.")
        return 1


def _main(args: argparse.Namespace) -> int:
    try:
        settings = read_settings(args.config)
        if settings is None:
            say("error", "Hand-read prices", "No trip settings found. Use --config or set TRIP_SETTINGS.")
            return 1
        if args.file:
            entries = json.loads(Path(args.file).read_text(encoding="utf-8"))
        else:
            single = {
                "option": args.option, "item": args.item, "vendor": args.vendor,
                "price": args.price, "source_url": args.source_url,
                "vehicle_size": args.vehicle_size, "leg": args.leg,
                "note": args.note, "read_on": args.read_on,
                "unit": args.unit, "region": args.region, "withdrawn": args.withdrawn,
            }
            entries = [{key: value for key, value in single.items() if value is not None}]
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        run_id = f"hand-{os.environ.get('GITHUB_RUN_ID', 'local')}-{stamp}"
        rows = build_rows(entries, settings, run_id)
    except (OSError, json.JSONDecodeError):
        say("error", "Hand-read prices", "The prices file could not be read as JSON.")
        return 1
    except ConfigError:
        say("error", "Trip settings", "The trip settings failed a check.")
        return 1
    except EntryError as exc:
        # EntryError names the field that failed, never its value.
        say("error", "Hand-read prices", str(exc))
        return 1

    if args.check_only:
        say("notice", "Hand-read prices", f"{len(rows)} prices passed the checks. Nothing was saved.")
        return 0
    try:
        saved = storage.save(rows)
    except storage.StorageError as exc:
        say("error", "Price history", str(exc))
        return 1
    say("notice", "Hand-read prices", f"{len(saved)} prices saved.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
