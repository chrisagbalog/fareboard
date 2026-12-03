"""Load and check trip settings.

Settings are plain data. Nothing in a settings file is ever executed, and a
file that fails any check is rejected with a message that says what to fix.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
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
# published figure that several options use (parking, gas, meals).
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
    # What the published page may show. Nothing about the trip appears on the
    # page unless this section says so.
    page: dict[str, Any] = field(default_factory=dict)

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


PAGE_TEXT_KEYS = ("title", "tagline", "site_name", "home_url", "origin_label", "destination_label", "code_url")
PAGE_NAV_MAX = 6
# Website themes the page knows how to sit inside without the theme's own title showing twice.
PAGE_THEMES = ("divi",)
PAGE_TEXT_LIMIT = 80
PAGE_NOTE_LIMIT = 400
PAGE_NOTES_MAX = 8
# The ending of the page's address on the website, such as "trip-costs".
PAGE_SLUG = re.compile(r"(?=.{3,60}$)[a-z0-9]+(-[a-z0-9]+)*")


def _has_markup(text: str) -> bool:
    """True if text holds an angle or square bracket, which a website could read as markup or a command."""
    return any(c in text for c in "<>[]")


def _check_page(page: Any) -> dict[str, Any]:
    """The optional 'page' section: short plain text, one yes/no, a few notes."""
    if not isinstance(page, dict):
        raise ConfigError("'page' must be a set of named values.")
    for key in PAGE_TEXT_KEYS:
        value = page.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > PAGE_TEXT_LIMIT
                                  or not value.isprintable() or _has_markup(value)):
            raise ConfigError(
                f"'page.{key}' must be plain text of at most {PAGE_TEXT_LIMIT} characters, "
                "with no angle or square brackets."
            )
    slug = page.get("slug")
    if slug is not None and (not isinstance(slug, str) or not PAGE_SLUG.fullmatch(slug)):
        raise ConfigError(
            "'page.slug' must be 3 to 60 lower-case letters and digits, with single hyphens only between them."
        )
    for key in ("show_dates", "web_fonts"):
        if key in page and not isinstance(page[key], bool):
            raise ConfigError(f"'page.{key}' must be true or false.")
    if page.get("theme") not in (None,) + PAGE_THEMES:
        raise ConfigError(f"'page.theme' must be one of: {', '.join(PAGE_THEMES)}. Leave it out for any other theme.")
    nav = page.get("nav", [])
    if (not isinstance(nav, list) or len(nav) > PAGE_NAV_MAX
            or not all(isinstance(item, dict) and set(item) == {"label", "url"}
                       and all(isinstance(v, str) and v.strip() and v.isprintable() and not _has_markup(v)
                               for v in item.values())
                       and len(item["label"]) <= 24 and len(item["url"]) <= 200 for item in nav)):
        raise ConfigError(
            f"'page.nav' must be a list of at most {PAGE_NAV_MAX} links, each with a short 'label' and a 'url'."
        )
    notes = page.get("notes", [])
    if (not isinstance(notes, list) or len(notes) > PAGE_NOTES_MAX
            or not all(isinstance(n, str) and n.strip() and len(n) <= PAGE_NOTE_LIMIT and n.isprintable()
                       and not _has_markup(n) for n in notes)):
        raise ConfigError(
            f"'page.notes' must be a list of at most {PAGE_NOTES_MAX} plain-text notes, "
            f"each at most {PAGE_NOTE_LIMIT} characters."
        )
    return page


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
    if "enabled" in shared_van and not isinstance(shared_van["enabled"], bool):
        raise ConfigError("'shared_van.enabled' must be true or false.")
    if shared_van.get("enabled") is True:
        extra = shared_van.get("extra_travelers")
        if isinstance(extra, bool) or not isinstance(extra, int) or extra < 1:
            raise ConfigError("'shared_van.extra_travelers' must be a whole number of 1 or more when shared_van is enabled.")
    rate = assumptions.get("own_vehicle_rate_per_mile")
    if options.get("own_vehicle", {}).get("enabled") and (
        not isinstance(rate, (int, float)) or isinstance(rate, bool) or rate <= 0
    ):
        raise ConfigError(
            "'own_vehicle_rate_per_mile' must be a positive number when own_vehicle is enabled."
        )

    bar = assumptions.get("hotel_min_rating")
    if bar is not None and (isinstance(bar, bool) or not isinstance(bar, (int, float)) or not 0 < bar <= 5):
        raise ConfigError("'hotel_min_rating' must be a number above 0 and no more than 5, like 4.0.")

    page = _check_page(raw.get("page") or {})

    return Settings(
        trip=trip,
        options=options,
        assumptions=assumptions,
        shared_van=shared_van,
        alerts=alerts,
        page=page,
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
