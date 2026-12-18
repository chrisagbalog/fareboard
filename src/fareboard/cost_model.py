"""Add stored prices up into one door-to-door total per travel option.

This is plain arithmetic on real rows. Nothing here fetches a price, guesses
one, or fills a gap: when a needed price or figure is missing, the option is
marked incomplete and says what is missing, and no total is given.

Every line in a total keeps the vendor or publisher, a link where the price
can be booked or checked, and when it was read. The link is only kept if it is
a plain https address; text from a feed or a file is never trusted as a link.

The cost items each option needs:

  fly                    airfare, hotel_stay, checked bags, home airport parking
                         or ride (airport_parking / airport_ride),
                         airport_transfer, meals
  auto_train             coach_fares and vehicle_fee for each leg, hotel_stay,
                         local driving at the mileage rate, parking, meals
  rental_van_round_trip  rental_total (per size), gas, tolls, parking,
                         meals
  rental_van_one_way     rental_total out and back (per size), hotel_stay,
                         ride out and back, gas, tolls, meals
  own_vehicle            miles at the mileage rate, tolls, parking, meals

Published figures used by several options are filed under 'shared':
port_parking (per_day), gas_price (per_gallon, one row per region),
meal_allowance (per_person_day), bag_fee (per_bag, one row per airline, saved
under the airline name the flight feed uses) and tolls (total).

Checked bags: with 'checked_bags_per_traveler' in the settings, each fare is
priced with its own airline's published bag fee, and the cheapest fare plus
bags wins. Without it, a 'bag_fees' total quoted for the trip is used.

Meals: an option listed in 'meal_budget' uses that flat amount, set by the
owner and labelled as theirs. Otherwise meals are the published daily
allowance times the days in 'meal_days'.

Tolls can instead be set in the trip settings, with a source link. That is
the only way to say a route has none: the price history refuses a price of
zero, so "no tolls" cannot be stored there as a row.
"""

from __future__ import annotations

import math
import urllib.parse
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from fareboard.config import RENTAL_OPTIONS, VEHICLE_SIZES, Settings

STALE_DAYS = 14
# Prices from the daily feed. Past the first number of days a price is flagged
# as old; past the second it is no longer counted, and the option shows as
# incomplete. Without this a fare the feed stopped offering would stay
# "today's price" for ever. Airfare is read daily, so a fare is flagged from
# its second day with no newer reading; hotels are read once a week.
FEED_LIMITS = {"airfare": (1, 7), "hotel_stay": (10, 21)}
FEED_LIMITS_DEFAULT = (10, 21)
# How many people each rental size carries. The smallest common minivan is used.
SEATS = {"15_passenger": 15, "12_passenger": 12, "minivan": 7}
# The unit a stored figure must carry to be used as a rate.
RATE_UNITS = {"port_parking": "per_day", "gas_price": "per_gallon", "meal_allowance": "per_person_day",
              "bag_fee": "per_bag"}
# How many other good hotels are listed beside the one counted in a total.
OTHER_HOTELS = 2
# The friends switch only applies to vans that can carry two families.
SHAREABLE_SIZES = ("15_passenger", "12_passenger")
TEST_TRIP = "example-trip-check"
# The start of the note on every line whose cost is split between families.
# shared_amount() finds those lines by it, so the wording lives in one place.
SPLIT_NOTE = "Split evenly between"


@dataclass(frozen=True)
class Line:
    """One part of a total, with where it came from."""

    label: str
    amount: float
    vendor: str
    link: str
    read_on: str          # the day the price or figure was read, as 2028-01-15
    stale: bool = False
    stale_after: int = STALE_DAYS    # the number of days after which this kind of price is flagged
    note: str = ""
    # Where a figure inside the note was published (a vehicle's fuel economy).
    # The page shows it as a short link, never as a web address in the text.
    note_link: str = ""
    # The full link as stored. PRIVATE: it can hold the search itself, so the
    # page never shows it. Only the private compare command prints it.
    private_link: str = ""
    # True for a figure anyone can look up (gas, meals, parking, a mileage
    # rate, a toll listing). False for a price quoted for this trip. Only trip
    # prices count as readings when the record of an option is worked out.
    published: bool = False
    # Other choices shown beside this line, cheapest first: (name, amount, link).
    # They never change a total. Used for the next cheapest good hotels.
    others: tuple[tuple[str, float, str], ...] = ()


@dataclass
class OptionTotal:
    option: str
    vehicle_size: str | None
    lines: list[Line] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    shared_with_friends: bool = False

    @property
    def complete(self) -> bool:
        return not self.missing

    @property
    def total(self) -> float | None:
        """The door-to-door total, or None while anything is missing."""
        if self.missing:
            return None
        return round(sum(line.amount for line in self.lines), 2)

    @property
    def stale(self) -> bool:
        return any(line.stale for line in self.lines)


# ---- Reading rows ---------------------------------------------------------

def safe_link(value: Any) -> str:
    """A plain https link, or "" if the value is not one."""
    if not isinstance(value, str) or not value.startswith("https://"):
        return ""
    # Refused as well: '@' and a backslash, which can make an address look
    # like one site while going to another; '..', which can walk to another
    # part of a site; and letters from other alphabets that imitate a name.
    # Square brackets too: they are how a numeric address is written, and
    # WordPress reads them as the start of a command.
    if any(c in value for c in '"<> \n\r\t@\\[]') or ".." in value or not value.isascii() or not value.isprintable():
        return ""
    try:
        host = urllib.parse.urlsplit(value).hostname
    except ValueError:
        return ""
    return value if host and "." in host else ""


def site_link(value: Any) -> str:
    """Only the front door of the site a link points to, or "" if the link is not safe.

    A link to a search result carries the search inside it: the airports, the
    dates and who is travelling. The page is public, so for a trip's own
    prices it links the vendor's site and nothing more. The full link stays
    in the private price history.
    """
    link = safe_link(value)
    if not link:
        return ""
    host = urllib.parse.urlsplit(link).hostname
    return f"https://{host}/"


def site_name(value: Any) -> str:
    """A short name for the site a link points to, like example.gov, or "" if the link is not safe."""
    link = safe_link(value)
    if not link:
        return ""
    host = urllib.parse.urlsplit(link).hostname or ""
    return host[4:] if host.startswith("www.") else host


def _count(value: float) -> str:
    """A quantity for reading: whole numbers as they are, anything else to one decimal place."""
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.1f}"


def _rate_money(value: float) -> str:
    """A published rate as money. Gas is published to a tenth of a cent, so a third decimal is kept when there is one."""
    text = f"{value:,.3f}"
    return "$" + (text[:-1] if text.endswith("0") else text)


def _details(row: dict[str, Any]) -> dict[str, Any]:
    details = row.get("details")
    return details if isinstance(details, dict) else {}


def _read_day(row: dict[str, Any]) -> date | None:
    """The day a person read the price, or the day the feed was read.

    Only a hand-read row may say which day it was read. A feed row is dated
    by when it was saved, so a row cannot claim to be newer than it is.
    """
    by_hand = _details(row).get("read_by") == "person"
    for value in ((_details(row).get("read_on"), row.get("collected_at")) if by_hand else (row.get("collected_at"),)):
        if value:
            try:
                return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
            except ValueError:
                continue
    return None


# The price history refuses a price at or above this. The same limit is
# applied when reading, so a row that got past it another way never counts.
PRICE_LIMIT = 100_000

# Set on a row whose price cannot be used. See checked_rows().
UNUSABLE = "_unusable"


def checked_rows(rows: list[dict[str, Any]], trip_label: str) -> list[dict[str, Any]]:
    """Rows for this trip only, each marked if its price cannot be used.

    A row with a bad price is kept, marked, and never counted. It is kept
    because of what it may replace: rows are never changed, so a correction or
    a withdrawal is a newer save of the same figure. If that newer save were
    thrown away here for having a bad price, the older figure it was meant to
    replace would quietly count again. Marked rows take part in choosing the
    newest save (see _latest) and are dropped straight after.

    A row that cannot be placed at all is dropped here: one for another trip,
    one with no readable time, or one whose option, item, vendor, leg, size,
    region or unit is not plain text. Such a row cannot say which figure it
    belongs to, so it can neither count nor replace anything.
    """
    kept = []
    for row in rows:
        trip = _details(row).get("trip")
        if trip == TEST_TRIP or trip != trip_label:
            continue
        if _read_day(row) is None:
            continue
        try:
            # Every stored row has the time it was saved. One without a readable
            # time cannot be placed in the history, so it is not counted at all.
            datetime.fromisoformat(str(row.get("collected_at")).replace("Z", "+00:00"))
        except ValueError:
            continue
        # A row is matched and sorted on these values. One that holds anything
        # but plain text there is dropped, so a single odd row cannot stop the page.
        if not all(isinstance(row.get(k), str) for k in ("trip_option", "cost_item", "vendor")):
            continue
        if not all(_details(row).get(k) is None or isinstance(_details(row).get(k), str)
                   for k in ("leg", "vehicle_size", "region", "read_by", "unit")):
            continue
        price = row.get("price")
        # A price must already be a number. Text or a yes/no value is never
        # turned into a number.
        usable = not isinstance(price, bool) and isinstance(price, (int, float))
        if usable:
            try:
                price = float(price)
            except (TypeError, ValueError, OverflowError):
                usable = False
        if usable:
            usable = math.isfinite(price) and 0 < price < PRICE_LIMIT
        kept.append({**row, "price": price if usable else None, UNUSABLE: not usable})
    return kept


def usable_rows(rows: list[dict[str, Any]], trip_label: str) -> list[dict[str, Any]]:
    """Rows for this trip only whose price can be used. Never the example trip's test rows."""
    return [r for r in checked_rows(rows, trip_label) if not r[UNUSABLE]]


def _matches(row: dict[str, Any], option: str, items: tuple[str, ...], **want: Any) -> bool:
    if row.get("trip_option") != option or row.get("cost_item") not in items:
        return False
    details = _details(row)
    return all(details.get(key) == value for key, value in want.items())


def _feed_limits(row: dict[str, Any]) -> tuple[int, int]:
    return FEED_LIMITS.get(str(row.get("cost_item")), FEED_LIMITS_DEFAULT)


def _latest(rows: list[dict[str, Any]], today: date | None = None) -> list[dict[str, Any]]:
    """Keep the newest reading of each price.

    A feed price (flights, hotels) counts only from the newest day the feed
    was read, so a fare that has gone away does not linger. A hand-read price
    is kept per vendor, size and leg until a newer day's reading replaces it.
    """
    feed = [r for r in rows if _details(r).get("read_by") != "person"]
    hand = [r for r in rows if _details(r).get("read_by") == "person"]
    kept: list[dict[str, Any]] = []
    if feed:
        # The newest day is taken from every feed row, marked ones included, so
        # an older fare cannot come back because the newest reading was bad.
        newest_day = max(_read_day(r) for r in feed)
        # A withdrawn row is never a price, whoever or whatever saved it.
        fresh = [r for r in feed if _read_day(r) == newest_day and not r.get(UNUSABLE) and not _withdrawn(r)]
        # A feed price past its limit is not counted at all.
        kept += [r for r in fresh if today is None or (today - newest_day).days <= _feed_limits(r)[1]]
    # For each key, only the newest save counts. A save is one run of the
    # entry command, so every reading saved together is kept: one vendor can
    # list two vehicles in the same size class (a 7- and an 8-seat minivan).
    # A figure saved again later, even on the same day, replaces the earlier
    # one. Rows are never changed, so a correction is always a new save.
    newest: dict[tuple, dict[str, Any]] = {}
    for row in hand:
        key = _hand_key(row)
        if key not in newest or _save_order(row) > _save_order(newest[key]):
            newest[key] = row
    # A figure can be taken back by saving it again marked as withdrawn. Rows
    # are never changed or removed, so this is the only way to stop a wrong
    # figure from counting.
    # A withdrawn row is never a price itself. When the newest save of a
    # figure is a withdrawal, nothing counts for that figure: not that row,
    # and not anything saved before it or with it.
    # The same goes when the newest save has a price that cannot be used: it
    # still replaces what came before, and nothing counts for that figure.
    def counts(row: dict[str, Any]) -> bool:
        return not _withdrawn(row) and not row.get(UNUSABLE)

    return kept + [r for r in hand if _same_save(r, newest[_hand_key(r)])
                   and counts(r) and counts(newest[_hand_key(r)])]


def _withdrawn(row: dict[str, Any]) -> bool:
    """True if a row takes a figure back. Any mark other than a plain 'false' counts."""
    # 'is', not '==': in Python 0 == False, so a mark of 0 would otherwise read as "not withdrawn".
    value = _details(row).get("withdrawn")
    return not (value is None or value is False)


def _save_order(row: dict[str, Any]) -> tuple:
    """Sorts saves oldest to newest, by when each was saved.

    The day a price was read does not decide the order: a correction saved
    today must win even if it is dated earlier than the row it corrects.
    """
    row_id = row.get("id")
    try:
        saved = datetime.fromisoformat(str(row.get("collected_at")).replace("Z", "+00:00"))
        if saved.tzinfo is None:
            saved = saved.replace(tzinfo=timezone.utc)
    except ValueError:
        saved = datetime.min.replace(tzinfo=timezone.utc)
    return (saved, row_id if isinstance(row_id, int) and not isinstance(row_id, bool) else 0)


def _same_save(row: dict[str, Any], newest: dict[str, Any]) -> bool:
    """True if a reading was saved in the same run as the newest one."""
    if row.get("run_id") != newest.get("run_id"):
        return False
    # Rows with no run name are only "together" if saved at the same moment.
    return row.get("run_id") is not None or row.get("collected_at") == newest.get("collected_at")


def _hand_key(row: dict[str, Any]) -> tuple:
    d = _details(row)
    # "Example Vendor" and "example  vendor" are the same vendor.
    vendor = " ".join(str(row.get("vendor", "")).lower().split())
    return (row.get("cost_item"), vendor, d.get("vehicle_size"), d.get("leg"), d.get("region"))


def current_prices(rows: list[dict[str, Any]], option: str, items: tuple[str, ...], today: date | None = None,
                   travelers: int | None = None, keep: Callable[[dict[str, Any]], bool] | None = None,
                   **want: Any) -> list[dict[str, Any]]:
    """Every current price for an item, cheapest first.

    'travelers', when given, keeps only prices quoted for that many people, so
    a fare for one person can never stand in for the whole party's. 'unit' in
    'want' may be a tuple of units that are acceptable. 'keep', when given,
    is one more test a current price must pass (a hotel's quality bar).
    """
    units = want.pop("unit", None)
    # First work out which rows are current, from every row for this figure.
    # Only then apply the unit, party and link checks. Done the other way
    # round, a newer save that fails a check would be thrown away before it
    # could replace or withdraw the older one, and the old figure would live on.
    candidates = _latest([r for r in rows if _matches(r, option, items, **want)], today)
    if units is not None:
        candidates = [r for r in candidates if _details(r).get("unit") in units]
    if travelers is not None:
        candidates = [r for r in candidates if r.get("travelers") == travelers]
    candidates = [r for r in candidates if safe_link(r.get("source_url"))]
    if keep is not None:
        candidates = [r for r in candidates if keep(r)]
    return sorted(candidates, key=lambda r: (r["price"], str(r.get("vendor"))))


def cheapest(rows: list[dict[str, Any]], option: str, items: tuple[str, ...], today: date | None = None,
             travelers: int | None = None, keep: Callable[[dict[str, Any]], bool] | None = None,
             **want: Any) -> dict[str, Any] | None:
    """The cheapest current price for an item, or None. See current_prices()."""
    found = current_prices(rows, option, items, today=today, travelers=travelers, keep=keep, **want)
    return found[0] if found else None


def _stale_after(row: dict[str, Any]) -> int:
    return STALE_DAYS if _details(row).get("read_by") == "person" else _feed_limits(row)[0]


def _is_stale(row: dict[str, Any], today: date) -> bool:
    day = _read_day(row)
    return day is None or (today - day).days > _stale_after(row)


def _line(row: dict[str, Any], label: str, today: date, amount: float | None = None, note: str = "",
          note_link: str = "", link: str | None = None,
          others: tuple[tuple[str, float, str], ...] = ()) -> Line:
    day = _read_day(row)
    # A published figure (gas, meals, parking) links to its page in full. A
    # price for this trip links only to the vendor's site: see site_link().
    # A stored toll figure is for one route, so its link is treated as the trip's own.
    published = row.get("trip_option") == "shared" and row.get("cost_item") != "tolls"
    return Line(
        label=label,
        amount=round(row["price"] if amount is None else amount, 2),
        vendor=str(row.get("vendor", "")),
        link=(safe_link(link) if link is not None
              else safe_link(row.get("source_url")) if published else site_link(row.get("source_url"))),
        private_link=safe_link(row.get("source_url")),
        read_on=day.isoformat() if day else "",
        stale=_is_stale(row, today),
        stale_after=_stale_after(row),
        note=note,
        note_link=safe_link(note_link),
        # A stored toll figure keeps a short link (above), but it is still a
        # listing anyone can look up, so it does not count as a reading.
        published=row.get("trip_option") == "shared",
        others=others,
    )


# ---- Building totals ------------------------------------------------------

class _Builder:
    def __init__(self, result: OptionTotal, rows: list[dict[str, Any]], today: date, split: int = 1,
                 travelers: int | None = None):
        self.result = result
        self.rows = rows
        self.today = today
        self.split = split
        self.travelers = travelers

    def quote(self, label: str, option: str, items: tuple[str, ...], shared_cost: bool = False,
              note: str = "", **want: Any) -> None:
        """Add the cheapest current price for an item, or note it as missing."""
        # A price for the trip itself must be a whole amount quoted for this
        # party. A per-day or per-gallon figure is never read as a total.
        party = None if option == "shared" else self.travelers
        row = cheapest(self.rows, option, items, today=self.today, travelers=party, unit=(None, "total"), **want)
        if row is None:
            other = cheapest(self.rows, option, items, today=self.today, unit=(None, "total"), **want)
            self.result.missing.append(f"{label} for {party} travelers" if other is not None and party else label)
            return
        amount = row["price"]
        if shared_cost and self.split > 1:
            amount = amount / self.split
            note = (note + " " if note else "") + f"{SPLIT_NOTE} {self.split} families."
        self.result.lines.append(_line(row, label, self.today, amount, note))

    def rate(self, label: str, item: str, quantity: float | None, quantity_text: str,
             shared_cost: bool = False, note: str = "", note_link: str = "", **want: Any) -> None:
        """Add a published rate times a quantity, or note what is missing."""
        if quantity is None:
            self.result.missing.append(f"{label} ({quantity_text} not set)")
            return
        # The figure must be stored as the kind of rate this line multiplies.
        row = cheapest(self.rows, "shared", (item,), today=self.today, unit=(RATE_UNITS[item],), **want)
        if row is None:
            self.result.missing.append(label)
            return
        amount = row["price"] * quantity
        if shared_cost and self.split > 1:
            amount = amount / self.split
            note = (note + " " if note else "") + f"{SPLIT_NOTE} {self.split} families."
        # The amount is worked out from the exact quantity; only the text is rounded.
        text = f"{quantity_text}: {_count(quantity)} at {_rate_money(row['price'])}."
        self.result.lines.append(_line(row, label, self.today, amount, f"{text} {note}".strip(), note_link))


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        return None
    return float(value)


def _figure(settings: Settings, key: str) -> dict[str, Any]:
    value = settings.assumptions.get(key)
    return value if isinstance(value, dict) else {}


def parking_days(settings: Settings) -> int:
    """Days parked at the destination, counting the day you arrive and the day you leave."""
    return (settings.trip.return_starts.date() - settings.trip.must_arrive_by.date()).days + 1


def hotel_bar(settings: Settings) -> tuple[int | None, float | None]:
    """The owner's bar for a hotel worth counting: least stars and least guest rating, if set."""
    stars = settings.assumptions.get("hotel_min_stars")
    if isinstance(stars, bool) or not isinstance(stars, int) or not 1 <= stars <= 5:
        stars = None
    rating = _number(settings.assumptions.get("hotel_min_rating"))
    if rating is not None and rating > 5:
        rating = None
    return stars, rating


def _bar_text(stars: int | None, rating: float | None) -> str:
    parts = []
    if stars is not None:
        parts.append(f"{stars} stars")
    if rating is not None:
        parts.append(f"a guest rating of {rating:.1f}")
    return " and ".join(parts)


def meets_hotel_bar(row: dict[str, Any], stars: int | None, rating: float | None) -> bool:
    """True if a stored hotel price is for a hotel at or above the bar.

    A guest rating bar is strict: a hotel with no rating on record does not
    count, because nothing shows it is good. The star bar is already applied
    by the feed's own search, so here it only turns away a hotel whose stars
    are on record and too few (one asked for by name can be).
    """
    d = _details(row)
    if rating is not None:
        got = _number(d.get("rating"))
        if got is None or got > 5 or got < rating:
            return False
    if stars is not None:
        got_stars = d.get("stars")
        if isinstance(got_stars, int) and not isinstance(got_stars, bool) and got_stars < stars:
            return False
    return True


def hotel_page(row: dict[str, Any]) -> str:
    """The hotel's own page, without the part after '?', or "" if there is none.

    A hotel's own page says nothing about who is travelling or when, so the
    public page can link it. The part after '?' is dropped: on a hotel link
    it is only tracking codes. The search link, which holds the dates and the
    party, stays private.
    """
    link = safe_link(_details(row).get("hotel_url"))
    if not link:
        return ""
    parts = urllib.parse.urlsplit(link)
    return safe_link(urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")))


def _hotel(b: "_Builder", settings: Settings, option: str, note: str = "") -> None:
    """Add the cheapest hotel night that meets the owner's bar, or say what is missing.

    The next cheapest good hotels are listed beside it, so there is a choice.
    """
    stars, rating = hotel_bar(settings)
    want = {"check_in": hotel_check_in(settings, option)}
    party = b.travelers
    found = current_prices(b.rows, "fly", ("hotel_stay",), today=b.today, travelers=party, unit=(None, "total"),
                           keep=lambda r: meets_hotel_bar(r, stars, rating), **want)
    row = found[0] if found else None
    bar = _bar_text(stars, rating)
    if row is None:
        any_for_party = cheapest(b.rows, "fly", ("hotel_stay",), today=b.today, travelers=party,
                                 unit=(None, "total"), **want)
        any_at_all = cheapest(b.rows, "fly", ("hotel_stay",), today=b.today, unit=(None, "total"), **want)
        if any_for_party is not None and bar:
            b.result.missing.append(f"Hotel night (no hotel in the latest search met your bar of {bar})")
        elif any_at_all is not None and party:
            b.result.missing.append(f"Hotel night for {party} travelers")
        else:
            b.result.missing.append("Hotel night")
        return
    d = _details(row)
    about = []
    got_stars, got_rating = d.get("stars"), _number(d.get("rating"))
    if isinstance(got_stars, int) and not isinstance(got_stars, bool) and 1 <= got_stars <= 5:
        about.append(f"{got_stars}-star hotel")
    if got_rating is not None and got_rating <= 5:
        about.append(f"guest rating {got_rating:.1f} of 5")
    text = (", ".join(about).capitalize() + ".") if about else ""
    if bar:
        text = f"{text} The cheapest found at or above {bar}.".strip()
    others: list[tuple[str, float, str]] = []
    seen = {" ".join(str(row.get("vendor", "")).lower().split())}
    for other in found[1:]:
        name = " ".join(str(other.get("vendor", "")).lower().split())
        if name in seen:
            continue
        seen.add(name)
        others.append((str(other.get("vendor", "")), round(other["price"], 2), hotel_page(other)))
        if len(others) == OTHER_HOTELS:
            break
    own_page = hotel_page(row)
    b.result.lines.append(_line(row, "Hotel night", b.today, None,
                                f"{text} {note}".strip(),
                                link=own_page or None, others=tuple(others)))


def hotel_check_in(settings: Settings, option: str) -> str:
    """The night a hotel is needed: the day the option arrives before the event.

    An option without 'arrive_days_early' arrives the day before, which is why
    it needs a hotel at all.
    """
    early = settings.options.get(option, {}).get("arrive_days_early", 1)
    if isinstance(early, bool) or not isinstance(early, int) or not 0 <= early <= 7:
        early = 1
    return (settings.trip.must_arrive_by.date() - timedelta(days=early)).isoformat()


def meal_days(settings: Settings, option: str) -> float | None:
    return _number(_figure(settings, "meal_days").get(option))


def meal_budget(settings: Settings, option: str) -> float | None:
    """A flat meal amount the owner set for an option, or None."""
    value = _number(_figure(settings, "meal_budget").get(option))
    return value if value is not None and value < PRICE_LIMIT else None


def _meals(b: _Builder, settings: Settings, option: str) -> None:
    budget = meal_budget(settings, option)
    if budget is not None:
        # The owner's own figure, not a published rate, and labelled as such.
        b.result.lines.append(Line(
            label="Meals", amount=round(budget, 2), vendor="Your own meal budget", link="", read_on="",
            note="A flat amount you set for meals on the way there and back, for your own family. "
                 "It is your figure, not a published rate.",
            published=True))
        return
    days = meal_days(settings, option)
    people = settings.trip.travelers
    people_days = None if days is None else days * people
    b.rate("Meals", "meal_allowance", people_days, f"{people} travelers \u00d7 {_count(days or 0)} days",
           note="Published daily meal allowance; your own family only.")


def _gas(b: _Builder, settings: Settings, size: str) -> None:
    """Gas for the drive: miles in each region / published mpg x that region's price."""
    miles = _figure(settings, "drive_miles").get("by_region")
    mpg_entry = _figure(settings, "van_mpg").get(size)
    mpg = _number(mpg_entry.get("value")) if isinstance(mpg_entry, dict) else None
    mpg_link = safe_link(mpg_entry.get("source_url")) if isinstance(mpg_entry, dict) else ""
    if mpg is None or not mpg_link:
        b.result.missing.append("Gas (no published fuel economy for this vehicle)")
        return
    if not isinstance(miles, dict) or not miles:
        b.result.missing.append("Gas (drive miles not set)")
        return
    for region, region_miles in miles.items():
        if not isinstance(region, str):
            b.result.missing.append("Gas (a region name in the settings is not plain text)")
            return
        gallons = None if _number(region_miles) is None else _number(region_miles) / mpg
        b.rate(f"Gas, {region.replace('_', ' ').title()}", "gas_price", gallons, "Gallons", shared_cost=True,
               note=f"{_count(_number(region_miles))} miles at {mpg:g} mpg.", note_link=mpg_link, region=region)


def bags_per_traveler(settings: Settings) -> int | None:
    """Checked bags per traveler from the settings (0 to 3), or None if not set."""
    value = settings.assumptions.get("checked_bags_per_traveler")
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 3:
        return None
    return value


def flight_link(row: dict[str, Any]) -> str:
    """The exact flight search on Google Flights, or the vendor's front page if the link is anything else.

    The owner chose (Dec 2026) to link the exact search for airfare, so a
    reader lands on the fare itself and can book it. That link shows the
    airports, the dates and the number of travelers.
    """
    link = safe_link(row.get("source_url"))
    if link.startswith("https://www.google.com/travel/flights"):
        return link
    return site_link(row.get("source_url"))


def _airline_key(name: Any) -> str:
    return " ".join(str(name or "").lower().split())


def _flight_count(row: dict[str, Any]) -> int:
    """Flights a fare covers: two for a round trip, one otherwise."""
    return 2 if "round" in str(_details(row).get("trip_type", "")).lower() else 1


def _flight_note(row: dict[str, Any]) -> str:
    d = _details(row)
    numbers = d.get("flight_numbers")
    parts = []
    if d.get("nonstop") is True:
        parts.append("Nonstop")
    if isinstance(d.get("origin"), str) and isinstance(d.get("destination"), str):
        parts.append(f"{d['origin']} to {d['destination']}")
    text = ", ".join(parts)
    if isinstance(numbers, list) and numbers and all(isinstance(n, str) for n in numbers):
        text += f"{'; ' if text else ''}flight {', '.join(numbers)}"
    departs = d.get("departs")
    if isinstance(departs, str) and " " in departs:
        text += f", departs {departs.split(' ', 1)[1]}"
    if text:
        text += "."
    if _flight_count(row) == 2:
        text += " Round trip for the whole party."
    return text.strip()


def _fare_and_bags(b: _Builder, settings: Settings) -> None:
    """The cheapest fare once its own airline's checked bag fees are added.

    Every airline sets its own bag fee, so the cheapest fare is not always the
    cheapest trip. Each fare is priced with the published fee of the airline
    that sells it. A fare whose airline has no published fee on file is left
    out, because its real cost is not known.
    """
    bags = bags_per_traveler(settings) or 0
    party = b.travelers
    fares = current_prices(b.rows, "fly", ("airfare",), today=b.today, travelers=party, unit=(None, "total"))
    if not fares:
        other = cheapest(b.rows, "fly", ("airfare",), today=b.today, unit=(None, "total"))
        b.result.missing.append(f"Airfare for {party} travelers" if other is not None and party else "Airfare")
        if bags:
            b.result.missing.append("Checked bags (waiting on a fare to know the airline)")
        return
    fees = {_airline_key(r.get("vendor")): r for r in current_prices(
        b.rows, "shared", ("bag_fee",), today=b.today, unit=(RATE_UNITS["bag_fee"],))}
    choices = []
    for fare in fares:
        count = bags * (party or 0) * _flight_count(fare)
        fee = fees.get(_airline_key(fare.get("vendor")))
        if count and fee is None:
            continue
        choices.append((fare["price"] + (count * fee["price"] if count else 0), fare, fee, count))
    if not choices:
        fare = fares[0]
        b.result.lines.append(_line(fare, "Airfare", b.today, note=_flight_note(fare),
                                    link=flight_link(fare)))
        airlines = ", ".join(dict.fromkeys(str(f.get("vendor", "")) for f in fares))
        b.result.missing.append(f"Checked bags (no published bag fee on file for {airlines})")
        return
    _, fare, fee, count = min(choices, key=lambda c: (c[0], str(c[1].get("vendor"))))
    b.result.lines.append(_line(fare, "Airfare", b.today, note=_flight_note(fare),
                                link=flight_link(fare)))
    if count and fee is not None:
        flights = _flight_count(fare)
        text = (f"{bags} bag each \u00d7 {party} travelers \u00d7 {flights} flight{'s' if flights > 1 else ''}: "
                f"{count} bags at {_rate_money(fee['price'])}, the airline's published fee.")
        b.result.lines.append(_line(fee, "Checked bags", b.today, count * fee["price"], text))


def build_option(settings: Settings, rows: list[dict[str, Any]], option: str,
                 size: str | None = None, friends: bool = False,
                 today: date | None = None) -> OptionTotal:
    """One total for one option (and one van size for the rental options)."""
    today = today or datetime.now(timezone.utc).date()
    shared_van = bool(friends and size in SHAREABLE_SIZES)
    result = OptionTotal(option=option, vehicle_size=size, shared_with_friends=shared_van)
    t = settings.trip.travelers
    b = _Builder(result, rows, today, split=2 if shared_van else 1, travelers=t)
    if size is not None:
        # A vehicle too small for the group is never offered as an answer.
        extra = 0
        if shared_van:
            extra = settings.shared_van.get("extra_travelers")
            if isinstance(extra, bool) or not isinstance(extra, int) or extra < 1:
                # Without the second group's size there is no knowing whether everyone fits.
                result.missing.append("Seats (the second group's size is not set)")
                return result
        seats = SEATS.get(size, 0)
        if t + extra > seats:
            result.missing.append(f"Seats (this size carries {seats}; the group is {t + extra})")
            return result
    days = parking_days(settings)
    irs = _number(settings.assumptions.get("own_vehicle_rate_per_mile"))

    if option == "fly":
        if bags_per_traveler(settings) is None:
            b.quote("Airfare", "fly", ("airfare",))
        _hotel(b, settings, "fly")
        if bags_per_traveler(settings) is None:
            b.quote("Checked bags", "fly", ("bag_fees",))
        else:
            _fare_and_bags(b, settings)
        b.quote("Home airport parking or ride", "fly", ("airport_parking", "airport_ride"))
        b.quote("Airport to destination and back", "fly", ("airport_transfer",))
        _meals(b, settings, option)

    elif option == "auto_train":
        for leg, word in (("outbound", "out"), ("return", "home")):
            b.quote(f"Train fares, {word}", "auto_train", ("coach_fares",), leg=leg)
            b.quote(f"Vehicle fee, {word}", "auto_train", ("vehicle_fee",), leg=leg)
        _hotel(b, settings, option,
               note="Hotel prices are collected once and shared by every option that stays that night.")
        local = _number(_figure(settings, "auto_train_drive_miles").get("value"))
        _mileage(b, settings, "Local driving (gas and wear)", local, irs)
        b.rate("Parking at the destination", "port_parking", days, "Days")
        _meals(b, settings, option)

    elif option == "rental_van_round_trip":
        b.quote("Van rental, round trip", option, ("rental_total",), shared_cost=True,
                vehicle_size=size, leg="round_trip")
        _gas(b, settings, size)
        _tolls(b, settings, shared_cost=True)
        b.rate("Parking at the destination", "port_parking", days, "Days", shared_cost=True)
        _meals(b, settings, option)

    elif option == "rental_van_one_way":
        b.quote("Van rental, out", option, ("rental_total",), shared_cost=True,
                vehicle_size=size, leg="outbound")
        b.quote("Van rental, home", option, ("rental_total",), shared_cost=True,
                vehicle_size=size, leg="return")
        _hotel(b, settings, option,
               note="Hotel prices are collected once and shared by every option that stays that night.")
        b.quote("Ride, hotel to destination", option, ("ride",), leg="outbound")
        b.quote("Ride, destination to rental counter", option, ("ride",), leg="return")
        _gas(b, settings, size)
        _tolls(b, settings, shared_cost=True)
        _meals(b, settings, option)

    elif option == "own_vehicle":
        miles = _number(_figure(settings, "drive_miles").get("total"))
        _mileage(b, settings, "Driving (gas and wear)", miles, irs, extra=_gas_alone(b, settings),
                 extra_link=_figure(settings, "own_vehicle_mpg").get("source_url"))
        _tolls(b, settings)
        b.rate("Parking at the destination", "port_parking", days, "Days")
        _meals(b, settings, option)

    else:
        raise ValueError(f"Unknown option {option!r}.")
    return result


def _tolls(b: _Builder, settings: Settings, shared_cost: bool = False) -> None:
    """Tolls for the whole trip: from the trip settings if set there, else from the price history.

    The settings may say a route has no tolls (value 0) as long as they give a
    link to where that can be checked. Nothing is assumed: with no settings
    figure and no stored row, tolls are missing and the option has no total.
    """
    figure = _figure(settings, "tolls")
    if "value" not in figure:
        b.quote("Tolls", "shared", ("tolls",), shared_cost=shared_cost)
        return
    value = figure.get("value")
    link = safe_link(figure.get("source_url"))
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            or not 0 <= value < 100_000 or not link):
        b.result.missing.append("Tolls (the settings figure or its source is not valid)")
        return
    amount = float(value)
    note = "No tolls on this route." if amount == 0 else "Tolls for the whole trip, from the trip settings."
    if shared_cost and b.split > 1 and amount > 0:
        amount = amount / b.split
        note += f" {SPLIT_NOTE} {b.split} families."
    read_on = ""
    try:
        read_on = date.fromisoformat(str(figure.get("read_on"))).isoformat()
    except ValueError:
        pass
    b.result.lines.append(Line(label="Tolls", amount=round(amount, 2), vendor="Published toll listing",
                               link=link, read_on=read_on, note=note, published=True))


def _gas_alone(b: _Builder, settings: Settings) -> str:
    """A sentence saying what gas alone would cost for your own vehicle, or "" if it cannot be worked out.

    This is only a note beside the per-mile figure, so the reader can see how
    much of that figure is gas. It never changes a total. It needs the
    vehicle's published fuel economy in the settings ('own_vehicle_mpg') and
    a stored gas price for every region of the drive; with anything missing,
    nothing is said.
    """
    entry = _figure(settings, "own_vehicle_mpg")
    mpg, link = _number(entry.get("value")), safe_link(entry.get("source_url"))
    miles = _figure(settings, "drive_miles").get("by_region")
    if mpg is None or not link or not isinstance(miles, dict) or not miles:
        return ""
    total = 0.0
    for region, region_miles in miles.items():
        row = cheapest(b.rows, "shared", ("gas_price",), today=b.today, unit=("per_gallon",), region=region)
        if row is None or _number(region_miles) is None:
            return ""
        total += _number(region_miles) / mpg * row["price"]
    return (f"On gas alone this drive would cost about ${total:,.2f}, at {mpg:g} mpg "
            "and the same published gas prices used for the rentals. The per-mile rate is higher "
            "because it also counts wear, upkeep and the vehicle's loss of value.")


def _mileage(b: _Builder, settings: Settings, label: str, miles: float | None, rate: float | None,
             extra: str = "", extra_link: Any = "") -> None:
    """Miles at the published per-mile rate from the settings, which already covers gas and wear."""
    link = safe_link(settings.assumptions.get("own_vehicle_rate_source"))
    if miles is None:
        b.result.missing.append(f"{label} (miles not set)")
        return
    if rate is None or not link:
        b.result.missing.append(f"{label} (mileage rate or its source not set)")
        return
    b.result.lines.append(Line(
        label=label, amount=round(miles * rate, 2), vendor="Published mileage rate", link=link,
        read_on="", note=(f"{_count(miles)} miles at {_rate_money(rate)} a mile. Covers gas and wear, "
                          f"so no gas is added. {extra}").strip(),
        note_link=safe_link(extra_link) if extra else "",
        published=True,
    ))


def build_all(settings: Settings, rows: list[dict[str, Any]], friends: bool = False,
              today: date | None = None) -> list[OptionTotal]:
    """Totals for every enabled option, one per van size for the rental options."""
    rows = checked_rows(rows, settings.trip.label)
    results = []
    for option in settings.enabled_options():
        if option in RENTAL_OPTIONS:
            sizes = settings.options[option].get("vehicle_sizes") or []
            for size in sizes:
                if size not in VEHICLE_SIZES:
                    continue
                # A minivan holds one family, so the friends switch hides it.
                if friends and size not in SHAREABLE_SIZES:
                    continue
                results.append(build_option(settings, rows, option, size, friends, today))
        else:
            results.append(build_option(settings, rows, option, None, friends, today))
    return results


def shared_amount(result: OptionTotal) -> float | None:
    """This family's share of the costs it splits with the other family, or None.

    The split is even, so this is also what the other family pays toward the
    same costs. It is None when nothing is split, or when the option has no
    total yet: part of a sum would read as the whole of it.
    """
    if not result.shared_with_friends or result.total is None:
        return None
    return round(sum(line.amount for line in result.lines if SPLIT_NOTE in line.note), 2)


def cheapest_complete(results: list[OptionTotal]) -> OptionTotal | None:
    complete = [r for r in results if r.total is not None]
    return min(complete, key=lambda r: r.total) if complete else None
