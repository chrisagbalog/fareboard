"""Print the door-to-door comparison for your trip. PRIVATE: run it on your own machine.

  PYTHONPATH=src python -m fareboard.compare --config config/trip.yaml
  PYTHONPATH=src python -m fareboard.compare --config config/trip.yaml --friends

It prints real prices, vendors and dates for your trip, so it refuses to run
inside GitHub Actions, where the log of a public repository is public.
"""

from __future__ import annotations

import argparse
import os
import sys

from fareboard import cost_model, storage
from fareboard.collect import read_settings
from fareboard.config import ConfigError

NAMES = {
    "fly": "Fly",
    "auto_train": "Train with your car",
    "rental_van_round_trip": "Rental, round trip",
    "rental_van_one_way": "Rental, two one-ways",
    "own_vehicle": "Your own vehicle",
}
SIZES = {"15_passenger": "15-passenger van", "12_passenger": "12-passenger van", "minivan": "minivan"}


def title(result: cost_model.OptionTotal) -> str:
    name = NAMES.get(result.option, result.option)
    return f"{name}, {SIZES.get(result.vehicle_size, result.vehicle_size)}" if result.vehicle_size else name


def render(results: list[cost_model.OptionTotal]) -> str:
    out: list[str] = []
    best = cost_model.cheapest_complete(results)
    if best:
        out.append(f"Cheapest complete option: {title(best)}, ${best.total:,.2f}")
    else:
        out.append("No option is complete yet, so there is no cheapest total. Missing items are listed below.")
    for result in sorted(results, key=lambda r: (r.total is None, r.total or 0)):
        out.append("")
        if result.total is not None:
            head = f"${result.total:,.2f}"
        else:
            head = "incomplete"
        flags = []
        if result.stale:
            flags.append(f"has prices older than {cost_model.STALE_DAYS} days")
        if result.shared_with_friends:
            flags.append("van costs split with a second family")
        out.append(f"{title(result)}: {head}" + (f" ({'; '.join(flags)})" if flags else ""))
        for line in result.lines:
            when = f", read {line.read_on}" if line.read_on else ""
            stale = " STALE" if line.stale else ""
            out.append(f"  ${line.amount:>10,.2f}  {line.label}: {line.vendor}{when}{stale}")
            link = line.private_link or line.link
            if link:
                out.append(f"               {link}")
            if line.note:
                out.append(f"               {line.note}")
            if line.note_link:
                out.append(f"               {line.note_link}")
        for item in result.missing:
            out.append(f"  {'missing':>11}  {item}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print the door-to-door comparison. Private.")
    parser.add_argument("--config", help="Path to a settings file. Default: the TRIP_SETTINGS variable.")
    parser.add_argument("--friends", action="store_true", help="Price the vans for two families sharing.")
    args = parser.parse_args(argv)
    if os.environ.get("GITHUB_ACTIONS"):
        # A public run log would show the real trip's prices and dates.
        print("This command prints private trip details and does not run in GitHub Actions.")
        return 1
    try:
        settings = read_settings(args.config)
        if settings is None:
            print("No trip settings found. Use --config or set TRIP_SETTINGS.")
            return 1
        rows = storage.read_trip(settings.trip.label)
        print(render(cost_model.build_all(settings, rows, friends=args.friends)))
        return 0
    except ConfigError:
        print("The trip settings failed a check.")
        return 1
    except storage.StorageError as exc:
        print(str(exc))
        return 1
    except Exception:  # noqa: BLE001
        print("Stopped on an unexpected fault.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
