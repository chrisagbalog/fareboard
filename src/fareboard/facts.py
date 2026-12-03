"""The record of each option, worked out from the stored prices.

This module holds facts only. It says what each option's total has been:
how long it has been tracked, its lowest and highest total, how it has moved,
and how many times its prices were read. It makes no judgement and no
forecast. The buy-or-wait call is a separate step that applies written rules
to these facts.

Three rules shape it:

1. Every figure is a real daily total. A day's total is worked out from only
   the rows that had been saved by the end of that day, the same way today's
   is. Nothing is carried back, smoothed or filled in.
2. A day with no total is simply absent. An option that was incomplete on
   some day has no total for it, and no fact pretends otherwise.
3. Readings are counted, not days. Train and rental prices are read by a
   person about once a week, so a total can stay the same for days only
   because nobody looked. A "reading" is a day on which a price quoted for
   this trip was read. Published figures (gas, meals, parking) do not count.

Nothing here prints. The facts hold the real trip's prices, so they must
never reach a public run log.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from fareboard import cost_model
from fareboard.config import Settings
from fareboard.cost_model import OptionTotal

Key = tuple[str, str | None]


@dataclass(frozen=True)
class OptionFacts:
    """What the price history says about one option, as of one day."""

    option: str
    vehicle_size: str | None
    total: float | None            # today's total, or None while anything is missing
    stale: bool                    # today's total uses a price not read again for a while
    trip_prices: int               # how many lines of today's total are prices quoted for this trip
    days_tracked: int              # days on which the option had a total
    first_day: date | None         # the first of those days
    last_day: date | None          # the latest of those days
    low: float | None              # its lowest total, and the first day it was that low
    low_day: date | None
    high: float | None             # its highest total, and the latest day it was that high
    high_day: date | None
    change_7: float | None         # today's total less the total 7 days ago; None if either is absent
    change_30: float | None        # the same over 30 days
    moves_up: int                  # times the total rose from one tracked day to the next
    moves_down: int                # times it fell
    days_cheapest: int             # tracked days on which no other option had a lower total
    readings: int                  # distinct days on which a price for this trip was read
    last_reading: date | None      # the latest of those days
    days_to_trip: int              # days from today until the day you must arrive

    @property
    def at_low(self) -> bool:
        """Today's total is the lowest it has been while tracked."""
        return self.total is not None and self.low is not None and self.total <= self.low

    @property
    def at_high(self) -> bool:
        """Today's total is the highest it has been while tracked, and it has moved at all."""
        return (self.total is not None and self.high is not None and self.low != self.high
                and self.total >= self.high)


def key_of(result: OptionTotal) -> Key:
    return (result.option, result.vehicle_size)


def _saved_day(row: dict[str, Any]) -> date | None:
    try:
        return datetime.fromisoformat(str(row.get("collected_at")).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def rows_as_of(rows: list[dict[str, Any]], day: date) -> list[dict[str, Any]]:
    """The rows that had been saved by the end of a given day."""
    kept = []
    for row in rows:
        saved = _saved_day(row)
        if saved is not None and saved <= day:
            kept.append(row)
    return kept


def first_day(settings: Settings, rows: list[dict[str, Any]], today: date) -> date | None:
    """The first day any price for this trip was saved, or None if there are none."""
    days = [_saved_day(row) for row in rows_as_of(cost_model.usable_rows(rows, settings.trip.label), today)]
    return min(days) if days else None


def daily_results(settings: Settings, rows: list[dict[str, Any]], friends: bool, today: date,
                  max_days: int | None = None) -> dict[date, list[OptionTotal]]:
    """Every option as it stood on each day since tracking began, oldest day first.

    Each day is built from only the rows that existed that day. With max_days,
    only that many of the most recent days are worked out.
    """
    start = first_day(settings, rows, today)
    out: dict[date, list[OptionTotal]] = {}
    if start is None:
        return out
    day = start if max_days is None else max(start, today - timedelta(days=max_days - 1))
    while day <= today:
        out[day] = cost_model.build_all(settings, rows_as_of(rows, day), friends=friends, today=day)
        day += timedelta(days=1)
    return out


def _read_days(result: OptionTotal) -> set[date]:
    """The days on which this option's trip prices were read."""
    days = set()
    for line in result.lines:
        if line.published or not line.read_on:
            continue
        try:
            days.add(date.fromisoformat(line.read_on))
        except ValueError:
            continue
    return days


def build_facts(settings: Settings, rows: list[dict[str, Any]], friends: bool,
                today: date) -> list[OptionFacts]:
    """The record of every enabled option as of today, in the order the cost model lists them."""
    history = daily_results(settings, rows, friends, today)
    current = history.get(today) or cost_model.build_all(settings, rows, friends=friends, today=today)
    days_to_trip = (settings.trip.must_arrive_by.date() - today).days

    # Each option's total on each day it had one, and the lowest total anyone had that day.
    series: dict[Key, list[tuple[date, float]]] = {}
    lowest_that_day: dict[date, float] = {}
    read_days: dict[Key, set[date]] = {}
    for day, results in history.items():
        for result in results:
            if result.total is None:
                continue
            series.setdefault(key_of(result), []).append((day, result.total))
            lowest_that_day[day] = min(result.total, lowest_that_day.get(day, result.total))
            read_days.setdefault(key_of(result), set()).update(d for d in _read_days(result) if d <= day)

    facts = []
    for result in current:
        key = key_of(result)
        points = series.get(key, [])
        by_day = dict(points)
        low_day, low = min(points, key=lambda p: (p[1], p[0])) if points else (None, None)
        high_day, high = max(points, key=lambda p: (p[1], p[0])) if points else (None, None)
        ups = sum(1 for (_, a), (_, b) in zip(points, points[1:]) if b > a)
        downs = sum(1 for (_, a), (_, b) in zip(points, points[1:]) if b < a)

        def change(days_back: int) -> float | None:
            then = by_day.get(today - timedelta(days=days_back))
            if result.total is None or then is None:
                return None
            return round(result.total - then, 2)

        reads = read_days.get(key, set())
        facts.append(OptionFacts(
            option=result.option,
            vehicle_size=result.vehicle_size,
            total=result.total,
            stale=result.stale,
            trip_prices=sum(1 for line in result.lines if not line.published),
            days_tracked=len(points),
            first_day=points[0][0] if points else None,
            last_day=points[-1][0] if points else None,
            low=low, low_day=low_day, high=high, high_day=high_day,
            change_7=change(7), change_30=change(30),
            moves_up=ups, moves_down=downs,
            days_cheapest=sum(1 for day, total in points if total <= lowest_that_day[day]),
            readings=len(reads),
            last_reading=max(reads) if reads else None,
            days_to_trip=days_to_trip,
        ))
    return facts
