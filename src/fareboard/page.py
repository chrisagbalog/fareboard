"""Build the page: one block of HTML with the day's totals already written in.

The page is built by the private daily run and sent to the website. A
visitor's browser never talks to the price history, and the page needs no
script to work.

Three rules shape everything here:

1. Nothing is guessed. A total appears only when the cost model has every
   part of it. Otherwise the page says what is still being collected.
2. Every value is escaped. Vendor names, notes and links come from a feed or
   a file, so they are treated as untrusted text. "Escaping" means turning
   characters such as < and " into harmless codes, so a vendor name can never
   become markup or script on the page. A link is used only if it is a plain
   https address.
3. The page shows only what the 'page' section of the trip settings allows.
   The starting point from the trip settings is never shown; dates are shown
   only when 'show_dates' is true.

build_page() returns text and prints nothing. Its result holds the real
trip's prices, so it must never be printed in a public run log or saved to
the repository.
"""

from __future__ import annotations

import html
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fareboard import cost_model
from fareboard.config import Settings
from fareboard.cost_model import Line, OptionTotal

NAMES = {
    "fly": "Fly",
    "auto_train": "Train with your car",
    "rental_van_round_trip": "Rental, round trip",
    "rental_van_one_way": "Rental, two one-ways",
    "own_vehicle": "Your own vehicle",
}
SIZES = {"15_passenger": "15-passenger van", "12_passenger": "12-passenger van", "minivan": "minivan"}

# Only what the friends switch needs to work without script. The look of the
# page is a separate stylesheet, added in the design step.
SWITCH_STYLE = (
    "<style>"
    "#fb-friends:not(:checked)~.fb-view-friends{display:none}"
    "#fb-friends:checked~.fb-view-family{display:none}"
    "</style>"
)

STEPS = (
    "Every morning a scheduled job collects flight and hotel prices from a licensed feed.",
    "About once a week a person reads the train and rental prices, because those sites do not allow "
    "automated reading.",
    "The cost model adds up each option, or says what is missing. It never fills a gap.",
    "This page is rebuilt from the stored prices and published.",
)


def esc(value: Any) -> str:
    """Any value as text that is safe inside HTML, including inside an attribute."""
    return html.escape("" if value is None else str(value), quote=True)


def money(amount: float) -> str:
    return f"${amount:,.2f}"


def day_text(value: date | str) -> str:
    """A day as 'Jan 5, 2028', or "" if it is not a real day."""
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value)
        except ValueError:
            return ""
    return f"{value.strftime('%b')} {value.day}, {value.year}"


def title(result: OptionTotal) -> str:
    name = NAMES.get(result.option, result.option)
    size = SIZES.get(result.vehicle_size or "", result.vehicle_size)
    return f"{name}, {size}" if size else name


def _key(result: OptionTotal) -> tuple[str, str | None]:
    return (result.option, result.vehicle_size)


def _sorted(results: list[OptionTotal]) -> list[OptionTotal]:
    """Complete options first, cheapest first; then the ones still collecting."""
    return sorted(results, key=lambda r: (r.total is None, r.total or 0, title(r)))


# ---- Change since an earlier day -------------------------------------------

def rows_as_of(rows: list[dict[str, Any]], day: date) -> list[dict[str, Any]]:
    """The rows that had been saved by the end of a given day."""
    kept = []
    for row in rows:
        try:
            saved = datetime.fromisoformat(str(row.get("collected_at")).replace("Z", "+00:00")).date()
        except ValueError:
            continue
        if saved <= day:
            kept.append(row)
    return kept


def change_since(settings: Settings, rows: list[dict[str, Any]], result: OptionTotal,
                 friends: bool, today: date, days_back: int) -> float | None:
    """How much an option's total moved over some days, or None if it had no total then.

    The earlier total is worked out the same way as today's, from only the
    rows that existed that day. Nothing is carried back or filled in.
    """
    if result.total is None:
        return None
    then = today - timedelta(days=days_back)
    earlier = cost_model.build_all(settings, rows_as_of(rows, then), friends=friends, today=then)
    for old in earlier:
        if _key(old) == _key(result) and old.total is not None:
            return round(result.total - old.total, 2)
    return None


def _change_text(amount: float | None, since: str) -> str:
    if amount is None:
        return ""
    if amount == 0:
        return f'<li class="fb-change fb-flat">No change since {esc(since)}</li>'
    word, cls = ("up", "fb-up") if amount > 0 else ("down", "fb-down")
    return f'<li class="fb-change {cls}">{word.capitalize()} {esc(money(abs(amount)))} since {esc(since)}</li>'


# ---- Pieces of the page ------------------------------------------------------

def _source(line: Line) -> str:
    """Where a figure came from: the vendor, linked when the link is safe, and the day it was read."""
    vendor = esc(line.vendor) or "Source"
    link = cost_model.safe_link(line.link)
    if link:
        vendor = f'<a href="{esc(link)}" rel="noopener noreferrer nofollow" target="_blank">{vendor}</a>'
    read = day_text(line.read_on)
    parts = [vendor]
    if read:
        parts.append(f"read {esc(read)}")
    if line.stale:
        parts.append(f'<span class="fb-stale">older than {cost_model.STALE_DAYS} days</span>')
    return ", ".join(parts)


def _breakdown(result: OptionTotal) -> str:
    out = [f'<details class="fb-option" data-complete="{"yes" if result.complete else "no"}">',
           f'<summary><span class="fb-option-name">{esc(title(result))}</span> ']
    if result.total is not None:
        out.append(f'<span class="fb-option-total">{esc(money(result.total))}</span>')
    else:
        out.append('<span class="fb-collecting">Collecting</span>')
    out.append("</summary>")
    if result.shared_with_friends:
        out.append('<p class="fb-flag">Van costs are split evenly between two families. '
                   "Meals are for your own family.</p>")
    if result.lines:
        out.append('<ul class="fb-lines">')
        for line in result.lines:
            out.append('<li class="fb-line">'
                       f'<span class="fb-line-label">{esc(line.label)}</span> '
                       f'<span class="fb-line-amount">{esc(money(line.amount))}</span>'
                       f'<span class="fb-line-source">{_source(line)}</span>')
            if line.note:
                out.append(f'<span class="fb-line-note">{esc(line.note)}</span>')
            out.append("</li>")
        out.append("</ul>")
    if result.missing:
        out.append('<p class="fb-missing-head">Still collecting, so there is no total yet:</p>'
                   '<ul class="fb-missing">')
        out.extend(f"<li>{esc(item)}</li>" for item in result.missing)
        out.append("</ul>")
    out.append("</details>")
    return "".join(out)


def _view(settings: Settings, rows: list[dict[str, Any]], friends: bool, today: date) -> str:
    """The answer, the comparison and the breakdowns, for one setting of the friends switch."""
    results = _sorted(cost_model.build_all(settings, rows, friends=friends, today=today))
    best = cost_model.cheapest_complete(results)
    people = settings.trip.travelers
    cls = "fb-view-friends" if friends else "fb-view-family"
    out = [f'<div class="fb-view {cls}">', '<section class="fb-answer">',
           '<h2 class="fb-label">Cheapest way there today</h2>']
    if best is not None:
        out.append(f'<p class="fb-best-name">{esc(title(best))}</p>'
                   f'<p class="fb-best-total">{esc(money(best.total))} '
                   f'<span class="fb-best-for">for {people} {"traveler" if people == 1 else "travelers"}, '
                   "door to door</span></p>")
        changes = (_change_text(change_since(settings, rows, best, friends, today, 1), "yesterday")
                   + _change_text(change_since(settings, rows, best, friends, today, 7), "last week"))
        if changes:
            out.append(f'<ul class="fb-changes">{changes}</ul>')
        waiting = sum(1 for r in results if r.total is None)
        if waiting:
            out.append(f'<p class="fb-caveat">{waiting} of {len(results)} options {"is" if waiting == 1 else "are"} still collecting '
                       "prices, so a cheaper one may appear.</p>")
        if best.stale:
            out.append(f'<p class="fb-caveat">This total uses a hand-read price older than '
                       f"{cost_model.STALE_DAYS} days.</p>")
    else:
        out.append('<p class="fb-collecting">Collecting. No option has every price yet, '
                   "so there is no total to show. Nothing here is estimated.</p>")
    out.append("</section>")

    out.append('<section class="fb-compare"><h2 class="fb-label">Every option</h2>'
               '<table class="fb-table"><thead><tr><th scope="col">Option</th>'
               '<th scope="col">Total</th></tr></thead><tbody>')
    for result in results:
        best_mark = ' class="fb-row-best"' if best is not None and result is best else ""
        if result.total is not None:
            cell = esc(money(result.total))
        else:
            cell = ('<span class="fb-collecting">Collecting</span> '
                    f'<span class="fb-waiting-on">waiting on {esc(", ".join(result.missing))}</span>')
        out.append(f'<tr{best_mark}><th scope="row">{esc(title(result))}</th><td>{cell}</td></tr>')
    out.append("</tbody></table></section>")

    out.append('<section class="fb-breakdown"><h2 class="fb-label">Where each number comes from</h2>')
    out.extend(_breakdown(result) for result in results)
    out.append("</section></div>")
    return "".join(out)


def _header(settings: Settings, today: date) -> str:
    page = settings.page
    trip = settings.trip
    nights = (trip.return_starts.date() - trip.must_arrive_by.date()).days
    people = trip.travelers
    destination = page.get("destination_label") or trip.destination
    origin = page.get("origin_label")     # never trip.origin: that is the real starting point
    route = f"{esc(origin)} to {esc(destination)}" if origin else f"To {esc(destination)}"
    facts = [f"{nights} {'night' if nights == 1 else 'nights'}",
             f"{people} {'traveler' if people == 1 else 'travelers'}"]
    if page.get("show_dates") is True:
        facts.insert(0, f"{day_text(trip.must_arrive_by.date())} to {day_text(trip.return_starts.date())}")
    return ('<header class="fb-header">'
            f'<h1 class="fb-title">{esc(page.get("title") or "FareBoard")}</h1>'
            f'<p class="fb-route">{route}</p>'
            f'<p class="fb-facts">{esc(" · ".join(facts))}</p>'
            f'<p class="fb-updated">Updated {esc(day_text(today))}</p>'
            "</header>")


def _notes(settings: Settings) -> str:
    notes: list[str] = []
    if settings.options.get("own_vehicle", {}).get("enabled"):
        notes.append("Your own vehicle is priced at a published per-mile rate. That rate already covers "
                     "gas and wear, so no gas is added on top.")
    notes.append("Train and rental prices are read by a person about once a week, because those sites do "
                 f"not allow automated reading. One older than {cost_model.STALE_DAYS} days is marked.")
    notes.append("Gas, parking and meal figures are published rates. Each one links to its source.")
    notes.append("A total is shown only when every part of it is a real price. Nothing is estimated.")
    notes.extend(settings.page.get("notes") or [])
    items = "".join(f"<li>{esc(note)}</li>" for note in notes)
    return f'<section class="fb-notes"><h2 class="fb-label">Notes</h2><ul>{items}</ul></section>'


def _how(settings: Settings) -> str:
    steps = "".join(f"<li>{esc(step)}</li>" for step in STEPS)
    code = cost_model.safe_link(settings.page.get("code_url"))
    link = (f'<p class="fb-code"><a href="{esc(code)}" rel="noopener noreferrer">Read the code</a></p>'
            if code else "")
    return f'<section class="fb-how"><h2 class="fb-label">How it works</h2><ol>{steps}</ol>{link}</section>'


def friends_switch_shown(settings: Settings) -> bool:
    """The switch appears only when a second group is set up and a van can hold both."""
    if settings.shared_van.get("enabled") is not True:
        return False
    for option in cost_model.RENTAL_OPTIONS:
        opt = settings.options.get(option, {})
        if opt.get("enabled") and set(opt.get("vehicle_sizes") or []) & set(cost_model.SHAREABLE_SIZES):
            return True
    return False


def build_page(settings: Settings, rows: list[dict[str, Any]], today: date | None = None) -> str:
    """The whole page as one block of HTML. Prints nothing."""
    today = today or datetime.now(timezone.utc).date()
    out = ['<div class="fb" id="fareboard">', _header(settings, today)]
    if friends_switch_shown(settings):
        # The switch is off when the page opens: your own family only.
        out.append(SWITCH_STYLE)
        out.append('<input type="checkbox" id="fb-friends" class="fb-switch">'
                   '<label for="fb-friends" class="fb-switch-label">Split the van with a second family</label>')
        out.append(_view(settings, rows, False, today))
        out.append(_view(settings, rows, True, today))
    else:
        out.append(_view(settings, rows, False, today))
    out.append(_notes(settings))
    out.append(_how(settings))
    out.append("</div>")
    return "".join(out)
