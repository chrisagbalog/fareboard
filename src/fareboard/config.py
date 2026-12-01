"""Load and check trip settings.

Settings are plain data. Nothing in a settings file is ever executed, and a
file that fails any check is rejected with a message that says what to fix.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

KNOWN_OPTIONS = (
    "fly",
    "auto_train",
    "rental_van_round_trip",
    "rental_van_one_way",
    "own_vehicle",
)

# Where a price row may be filed: every travel option, plus 'shared' for a
# published figure that several options use (port parking, gas, meals).
STORED_OPTIONS = KNOWN_OPTIONS + ("shared",)

# Rental vehicle sizes, largest first. Hand-read rental prices use the same names.
VEHICLE_SIZES = ("15_passenger", "12_passenger", "minivan")
RENTAL_OPTIONS = ("rental_van_round_trip", "rental_van_one_way")


class ConfigError(ValueError):
    """The settings file is missing something or holds an invalid value."""


@dataclass(frozen=True)
class Trip:
    label: str
    origin: str
    destination: str
    must_arrive_by: datetime
    return_starts: datetime
    travelers: int


@dataclass(frozen=True)
class Settings:
    trip: Trip
    options: dict[str, dict[str, Any]]
    assumptions: dict[str, Any]
    shared_van: dict[str, Any]
    alerts: dict[str, Any]

    def enabled_options(self) -> list[str]:
        return [name for name, opt in self.options.items() if opt.get("enabled")]


def _require(mapping: dict[str, Any], key: str, where: str) -> Any:
    if not isinstance(mapping, dict) or key not in mapping:
        raise ConfigError(f"Missing '{key}' in {where}.")
    return mapping[key]


def _parse_time(value: Any, key: str) -> datetime:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise ConfigError(
            f"'{key}' must look like 2028-03-12T11:00, got {value!r}."
        ) from exc


def _check_vehicle_sizes(name: str, opt: dict[str, Any]) -> None:
    """A rental option lists which van sizes to price."""
    if "seats" in opt:
        # The old single 'seats' number was replaced so one option can price
        # several sizes. Say so rather than quietly ignoring it.
        raise ConfigError(
            f"Option '{name}' uses 'seats', which was replaced by 'vehicle_sizes'. "
            f"List the sizes to price, from: {', '.join(VEHICLE_SIZES)}."
        )
    sizes = opt.get("vehicle_sizes")
    if not opt["enabled"] and sizes is None:
        return
    if (
        not isinstance(sizes, list)
        or not sizes
        or not all(isinstance(s, str) for s in sizes)
        or len(set(sizes)) != len(sizes)
        or not set(sizes) <= set(VEHICLE_SIZES)
    ):
        raise ConfigError(
            f"Option '{name}' needs 'vehicle_sizes': a list of one or more of "
            f"{', '.join(VEHICLE_SIZES)}, each listed once."
        )


def parse_settings(raw: Any) -> Settings:
    """Turn the loaded YAML into checked settings."""
    if not isinstance(raw, dict):
        raise ConfigError("The settings file must be a set of named sections.")

    trip_raw = _require(raw, "trip", "the settings file")
    if not isinstance(trip_raw, dict):
        raise ConfigError("'trip' must be a set of named values.")
    arrive = _parse_time(_require(trip_raw, "must_arrive_by", "trip"), "must_arrive_by")
    leave = _parse_time(_require(trip_raw, "return_starts", "trip"), "return_starts")
    if leave <= arrive:
        raise ConfigError("'return_starts' must be after 'must_arrive_by'.")

    travelers = _require(trip_raw, "travelers", "trip")
    if not isinstance(travelers, int) or isinstance(travelers, bool) or travelers < 1:
        raise ConfigError("'travelers' must be a whole number of 1 or more.")

    trip = Trip(
        label=str(_require(trip_raw, "label", "trip")),
        origin=str(_require(trip_raw, "origin", "trip")),
        destination=str(_require(trip_raw, "destination", "trip")),
        must_arrive_by=arrive,
        return_starts=leave,
        travelers=travelers,
    )

    options = _require(raw, "options", "the settings file")
    if not isinstance(options, dict):
        raise ConfigError("'options' must be a set of named travel options.")
    if not all(isinstance(name, str) for name in options):
        raise ConfigError("Every travel option needs a plain name.")
    unknown = sorted(set(options) - set(KNOWN_OPTIONS))
    if unknown:
        raise ConfigError(
            f"Unknown travel option(s): {', '.join(unknown)}. "
            f"Known options: {', '.join(KNOWN_OPTIONS)}."
        )
    for name, opt in options.items():
        if not isinstance(opt, dict) or not isinstance(opt.get("enabled"), bool):
            raise ConfigError(f"Option '{name}' needs 'enabled: true' or 'enabled: false'.")
    if not any(opt["enabled"] for opt in options.values()):
        raise ConfigError("At least one travel option must be enabled.")
    for name in RENTAL_OPTIONS:
        if name in options:
            _check_vehicle_sizes(name, options[name])

    assumptions = raw.get("assumptions") or {}
    shared_van = raw.get("shared_van") or {"enabled": False}
    alerts = raw.get("alerts") or {}
    for name, section in (("assumptions", assumptions), ("shared_van", shared_van), ("alerts", alerts)):
        if not isinstance(section, dict):
            raise ConfigError(f"'{name}' must be a set of named values.")
    rate = assumptions.get("own_vehicle_rate_per_mile")
    if options.get("own_vehicle", {}).get("enabled") and (
        not isinstance(rate, (int, float)) or isinstance(rate, bool) or rate <= 0
    ):
        raise ConfigError(
            "'own_vehicle_rate_per_mile' must be a positive number when own_vehicle is enabled."
        )

    return Settings(
        trip=trip,
        options=options,
        assumptions=assumptions,
        shared_van=shared_van,
        alerts=alerts,
    )


def load_settings(path: str | Path) -> Settings:
    """Read a settings file from disk and check it."""
    file = Path(path)
    if not file.is_file():
        raise ConfigError(
            f"No settings file at {file}. Copy config/trip.example.yaml to "
            "config/trip.yaml and fill in your trip."
        )
    # safe_load reads data only. It cannot run code hidden in a settings file.
    return parse_settings(yaml.safe_load(file.read_text(encoding="utf-8")))
