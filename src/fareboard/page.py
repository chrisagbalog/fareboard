"""Build the page: one block of HTML with the day's totals already written in.

The page is built by the private daily run and sent to the website. A
visitor's browser never talks to the price history, and the page needs no
script to work.

The look of the page is the stylesheet in page_style.py.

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
from fareboard.facts import first_day, rows_as_of
from fareboard.page_style import FONTS_LINK, STYLE, THEME_CSS

NAMES = {
    "fly": "Fly",
    "auto_train": "Train with your car",
    "rental_van_round_trip": "Rental, round trip",
    "rental_van_one_way": "Rental, two one-ways",
    "own_vehicle": "Your own vehicle",
}
SIZES = {"15_passenger": "15-passenger van", "12_passenger": "12-passenger van", "minivan": "minivan"}

# The fewest days of history before a trend line is drawn. Fewer than this and
# a line would suggest a trend that is not there yet.
MIN_TREND_DAYS = 7
MAX_TREND_DAYS = 90

STEPS = (
    "Every morning a scheduled job collects flight and hotel prices from a licensed feed.",
    "About once a week a person reads the train and rental prices, because those sites do not allow "
    "automated reading.",
    "The cost model adds up each option, or says what is missing. It never fills a gap.",
    "This page is rebuilt from the stored prices and published.",
)


def esc(value: Any) -> str:
    """Any value as text that is safe inside HTML, including inside an attribute.

    Square brackets are turned into codes too. WordPress reads words in square
    brackets in a page's content as shortcodes, which are commands it runs, so
    a vendor name must never be able to carry one.
    """
    text = html.escape("" if value is None else str(value), quote=True)
    return text.replace("[", "&#91;").replace("]", "&#93;")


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
        return f'<li class="fb-change">Since {esc(since)}: collecting</li>'
    if amount == 0:
        return f'<li class="fb-change fb-flat">No change since {esc(since)}</li>'
    word, cls = ("Up", "fb-up") if amount > 0 else ("Down", "fb-down")
    return f'<li class="fb-change {cls}">{word} {esc(money(abs(amount)))} since {esc(since)}</li>'


# ---- Pieces of the page ------------------------------------------------------

def _head(number: int, text: str) -> str:
    return (f'<div class="fb-head"><span class="fb-num" aria-hidden="true">{number:02d}</span>'
            f'<h2 class="fb-label">{esc(text)}</h2></div>')


def _source(line: Line) -> str:
    """Where a figure came from: the vendor, linked when the link is safe, and the day it was read."""
    vendor = esc(line.vendor) or "Source"
    link = cost_model.safe_link(line.link)
    if link:
        vendor = f'<a href="{esc(link)}" rel="noopener noreferrer nofollow" target="_blank">{vendor}</a>'
    read = day_text(line.read_on)
    parts = [f"Source: {vendor}"]
    if read:
        parts.append(f"read {esc(read)}")
    if line.stale:
        days = line.stale_after
        parts.append(f'<span class="fb-stale">not read again for over {days} day{"" if days == 1 else "s"}</span>')
    return ", ".join(parts)


def _note_link(line: Line) -> str:
    """A short link to where a figure in the note was published, named by its site, or "" if there is none."""
    link = cost_model.safe_link(line.note_link)
    name = cost_model.site_name(link)
    if not link or not name:
        return ""
    return (f' Fuel economy from <a href="{esc(link)}" rel="noopener noreferrer nofollow" '
            f'target="_blank">{esc(name)}</a>.')


def _others(line: Line) -> str:
    """Other choices listed beside a line (the next good hotels), each linked to its own page."""
    if not line.others:
        return ""
    items = []
    for name, amount, link in line.others:
        text = esc(name)
        safe = cost_model.safe_link(link)
        if safe:
            text = f'<a href="{esc(safe)}" rel="noopener noreferrer nofollow" target="_blank">{text}</a>'
        items.append(f"{text} {esc(money(amount))}")
    joined = " \u00b7 ".join(items)
    return f'<span class="fb-line-note">Also good: {joined}.</span>'


def _total_label(result: OptionTotal, people: int) -> str:
    """What a total covers. With the friends switch on it is one family's share, not everyone's."""
    return f"Your family's share, for {people}" if result.shared_with_friends else f"Total for {people}"


def _other_family(result: OptionTotal) -> str:
    """What the other family pays toward the shared van, so a friend can see their number too.

    Only the shared costs are known. The other family's meals depend on how
    many of them there are, and are not worked out here.
    """
    shared = cost_model.shared_amount(result)
    if shared is None:
        return ""
    return (f" The other family pays the same {esc(money(shared))} toward the van costs. "
            "Their own meals are not counted here.")


def _breakdown(result: OptionTotal, people: int, is_open: bool) -> str:
    out = [f'<details class="fb-option"{" open" if is_open else ""}>',
           f'<summary><span class="fb-option-row"><span class="fb-option-name">{esc(title(result))}</span> ']
    if result.total is not None:
        out.append(f'<span class="fb-option-total">{esc(money(result.total))}</span>')
    else:
        out.append('<span class="fb-collecting">Collecting</span>')
    out.append("</span></summary>")
    if result.shared_with_friends:
        out.append('<p class="fb-flag">Van costs are split evenly between two families, and this is '
                   f"your family's share. Meals are for your own family.{_other_family(result)}</p>")
    if result.lines:
        out.append('<ul class="fb-lines">')
        for line in result.lines:
            note = f'<span class="fb-line-note">{esc(line.note)}{_note_link(line)}</span>' if line.note else ""
            out.append('<li class="fb-line"><span class="fb-line-main">'
                       f'<span class="fb-line-label">{esc(line.label)}</span>{note}{_others(line)}'
                       f'<span class="fb-line-source">{_source(line)}</span></span>'
                       f'<span class="fb-line-amount">{esc(money(line.amount))}</span></li>')
        out.append("</ul>")
    if result.total is not None:
        out.append(f'<p class="fb-sum"><span>{_total_label(result, people)}</span>'
                   f"<span>{esc(money(result.total))}</span></p>")
    if result.missing:
        out.append('<p class="fb-missing-head">Still collecting, so there is no total yet:</p>'
                   '<ul class="fb-missing">')
        out.extend(f"<li>{esc(item)}</li>" for item in result.missing)
        out.append("</ul>")
    out.append("</details>")
    return "".join(out)


def _card(result: OptionTotal, best: OptionTotal | None) -> str:
    """One option in the comparison: its total and how far it is from the cheapest, or what it needs."""
    is_best = best is not None and result is best
    if result.total is not None:
        detail = " · ".join(dict.fromkeys(line.label.split(",")[0] for line in result.lines))
        total = f'<span class="fb-card-total">{esc(money(result.total))}</span>'
        rank = "Cheapest" if is_best else f"+{money(result.total - best.total)}"
        side = f'{total}<span class="fb-rank fb-mono">{esc(rank)}</span>'
    else:
        detail = "Needs: " + " · ".join(result.missing)
        side = '<span class="fb-collecting">Collecting</span>'
    return (f'<li class="fb-card{" fb-card-best" if is_best else ""}"><span class="fb-card-main">'
            f'<span class="fb-card-name">{esc(title(result))}</span>'
            f'<span class="fb-card-detail fb-mono">{esc(detail)}</span></span>'
            f'<span class="fb-card-side">{side}</span></li>')


def _why(best: OptionTotal, results: list[OptionTotal]) -> str:
    """Why this option is the one named at the top, in words, from the totals alone.

    It gives the reason the page actually used: the lowest complete total. It
    then says how far ahead it is and what its largest cost is. Nothing here
    is a judgement about comfort or time, because the page has no figures for
    those.
    """
    complete = [r for r in results if r.total is not None]
    others = sorted((r for r in complete if r is not best), key=lambda r: (r.total, title(r)))
    if not others:
        reason = ("it is the only option with every price in so far, so there is nothing "
                  "to compare it with yet.")
    else:
        gap = round(others[0].total - best.total, 2)
        reason = f"it has the lowest total of the {len(complete)} options with every price in. "
        if gap == 0:
            reason += f"It ties with {title(others[0])}."
        else:
            reason += f"It is {money(gap)} less than the next cheapest, {title(others[0])}."
    out = f'<p class="fb-why"><strong>Why this one:</strong> {esc(reason)}'
    # Lines of one kind are added together (fares out and back, gas in two
    # regions), so the amount named is the whole of that kind of cost.
    kinds: dict[str, float] = {}
    for line in best.lines:
        kind = line.label.split(",")[0]
        kinds[kind] = kinds.get(kind, 0.0) + line.amount
    if kinds:
        kind, amount = max(kinds.items(), key=lambda item: (item[1], item[0]))
        out += (f' Its largest cost is {esc(kind.lower())}, '
                f'{esc(money(round(amount, 2)))} of the {esc(money(best.total))}.')
    return out + " Price is the only thing compared: not travel time or comfort.</p>"


# ---- Price history -----------------------------------------------------------

def daily_totals(settings: Settings, rows: list[dict[str, Any]], friends: bool, today: date,
                 max_days: int | None = MAX_TREND_DAYS) -> dict[tuple, list[tuple[date, float]]]:
    """Each option's total on each day there was one, worked out from the rows that existed that day.

    The trend lines show the most recent max_days. With max_days of None,
    every day since the first price was saved is worked out.
    """
    start = first_day(settings, rows, today)
    series: dict[tuple, list[tuple[date, float]]] = {}
    if start is None:
        return series
    day = start if max_days is None else max(start, today - timedelta(days=max_days - 1))
    while day <= today:
        for result in cost_model.build_all(settings, rows_as_of(rows, day), friends=friends, today=day):
            if result.total is not None:
                series.setdefault(_key(result), []).append((day, result.total))
        day += timedelta(days=1)
    return series


def _record(best: OptionTotal, series: dict[tuple, list[tuple[date, float]]]) -> str:
    """What the stored history says about the cheapest option, with no forecast.

    Every figure is a real daily total. Before there are enough days it says
    how short the record is instead of naming a trend, and it never says what
    a price will do next.
    """
    points = series.get(_key(best), [])
    if not points:
        return ""
    days = len(points)
    since = day_text(points[0][0])
    low_day, low = min(points, key=lambda p: (p[1], p[0]))
    high_day, high = max(points, key=lambda p: (p[1], -p[0].toordinal()))
    now = points[-1][1]
    # On how many of those days was it the cheapest option that had a total?
    led = 0
    for day, total in points:
        rivals = [t for pts in series.values() for d, t in pts if d == day]
        led += total <= min(rivals)
    # Count the days honestly: an option can lose its total for a while (a
    # fare ages out), and those days are not part of its record.
    span = (points[-1][0] - points[0][0]).days + 1
    if days == span:
        text = f"tracked for {days} {'day' if days == 1 else 'days'}, since {since}. "
    else:
        text = f"it had a total on {days} of the {span} days since {since}. "
    if low == high:
        text += f"Its total has been {money(low)} on every one of them. "
    else:
        text += (f"Its total has ranged from {money(low)} on {day_text(low_day)} "
                 f"to {money(high)} on {day_text(high_day)}. ")
    if days >= MIN_TREND_DAYS:
        moved = round(now - points[0][1], 2)
        if moved == 0:
            text += "Today it is the same as on the first day. "
        else:
            text += f"Today it is {money(abs(moved))} {'higher' if moved > 0 else 'lower'} than on the first day. "
        text += f"It was the cheapest complete option on {led} of those {days} days."
    else:
        text += (f"It was the cheapest complete option on {led} of them. That is too short a record "
                 f"to call a trend; one is named here after {MIN_TREND_DAYS} days.")
    return f'<p class="fb-why"><strong>The record so far:</strong> {esc(text)}</p>'


def sparkline(points: list[tuple[date, float]]) -> str:
    """A small line of an option's total over time, drawn from real daily totals only."""
    width, height, pad = 120, 36, 4
    first, last = points[0][0], points[-1][0]
    span = max((last - first).days, 1)
    low, high = min(p[1] for p in points), max(p[1] for p in points)
    spread = (high - low) or 1.0
    coords = []
    for day, total in points:
        x = pad + (width - 2 * pad) * (day - first).days / span
        y = height / 2 if high == low else pad + (height - 2 * pad) * (1 - (total - low) / spread)
        coords.append(f"{x:.1f},{y:.1f}")
    label = (f"Total from {money(points[0][1])} on {day_text(first)} "
             f"to {money(points[-1][1])} on {day_text(last)}")
    end_x, end_y = coords[-1].split(",")
    return (f'<svg class="fb-spark" role="img" aria-label="{esc(label)}" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}"><polyline fill="none" stroke="#2C7196" stroke-width="2" '
            f'stroke-linejoin="round" stroke-linecap="round" points="{" ".join(coords)}"/>'
            f'<circle cx="{end_x}" cy="{end_y}" r="3.5" fill="#2C7196"/></svg>')


def _history(settings: Settings, rows: list[dict[str, Any]], results: list[OptionTotal],
             friends: bool, today: date) -> str:
    start = first_day(settings, rows, today)
    series = daily_totals(settings, rows, friends, today)
    drawn = []
    for result in results:
        points = series.get(_key(result), [])
        if len(points) >= MIN_TREND_DAYS:
            low, high = min(p[1] for p in points), max(p[1] for p in points)
            drawn.append('<li class="fb-trend">'
                         f'<span class="fb-trend-name">{esc(title(result))}</span>{sparkline(points)}'
                         f'<span class="fb-trend-text fb-mono">{len(points)} days · low {esc(money(low))} · '
                         f"high {esc(money(high))} · now {esc(money(points[-1][1]))}</span></li>")
    if drawn:
        return f'<ul class="fb-trends">{"".join(drawn)}</ul>'
    since = f"Collecting since {day_text(start)}" if start else "Collecting"
    return ('<div class="fb-wait">'
            f'<p class="fb-wait-head fb-mono">{esc(since)}</p>'
            f'<p class="fb-wait-text">A line for each option appears here once it has {MIN_TREND_DAYS} days '
            "of totals. Until then a line would suggest a trend that is not there yet.</p></div>")


# ---- The page ----------------------------------------------------------------

def _link(url: Any, text: Any, cls: str = "") -> str:
    """A link, or plain text when the address is not a plain https one."""
    safe = cost_model.safe_link(url)
    attr = f' class="{cls}"' if cls else ""
    if not safe:
        return f"<span{attr}>{esc(text)}</span>"
    return f'<a{attr} href="{esc(safe)}">{esc(text)}</a>'


def _bar(settings: Settings) -> str:
    """The bar across the top that ties the page to the rest of the website. Shown only if set up."""
    page = settings.page
    name = page.get("site_name")
    links = [item for item in page.get("nav") or [] if cost_model.safe_link(item.get("url"))]
    if not name and not links:
        return ""
    out = ['<div class="fb-bar fb-mono">']
    if name:
        out.append(_link(page.get("home_url"), name, "fb-site"))
    if links:
        out.append('<nav class="fb-nav" aria-label="Site">'
                   + "".join(_link(item["url"], item["label"]) for item in links) + "</nav>")
    out.append("</div>")
    return "".join(out)


def _brand(settings: Settings) -> str:
    """The page's own name, so a visitor knows what they are looking at."""
    page = settings.page
    tag = page.get("tagline") or "Door-to-door trip costs, updated every morning"
    return (f'<p class="fb-brand"><span class="fb-brand-name">{esc(page.get("title") or "FareBoard")}</span>'
            f'<span class="fb-brand-tag fb-mono">{esc(tag)}</span></p>')


def _kicker(settings: Settings) -> str:
    """The line above the headline: only what the 'page' settings allow."""
    page = settings.page
    trip = settings.trip
    nights = (trip.return_starts.date() - trip.must_arrive_by.date()).days
    people = trip.travelers
    destination = page.get("destination_label") or trip.destination
    origin = page.get("origin_label")     # never trip.origin: that is the real starting point
    facts = [f"{origin} to {destination}" if origin else f"To {destination}"]
    if page.get("show_dates") is True:
        facts.append(f"{day_text(trip.must_arrive_by.date())} to {day_text(trip.return_starts.date())}")
    facts.append(f"{nights} {'night' if nights == 1 else 'nights'}")
    facts.append(f"{people} {'traveler' if people == 1 else 'travelers'}")
    return f'<p class="fb-kicker fb-mono">{esc(" // ".join(facts))}</p>'


def _best_for(best: OptionTotal, people: int) -> str:
    return f"Your family's share, for {people}" if best.shared_with_friends else f"Door to door, for {people}"


def _share_note(best: OptionTotal) -> str:
    """Under the headline total, when it is one family's share of a shared van."""
    if not best.shared_with_friends:
        return ""
    return ('<p class="fb-why"><strong>Two families, one van:</strong> the total above is your family\'s '
            f"share, with the van costs split evenly.{_other_family(best)}</p>")


def _toggle(friends: bool) -> str:
    state = "On" if friends else "Off"
    return ('<label for="fb-friends" class="fb-toggle"><span>Split van costs with a second family'
            f'<span class="fb-toggle-hint fb-mono">12- and 15-passenger vans only · {state}</span></span>'
            '<span class="fb-track" aria-hidden="true"><span class="fb-knob"></span></span></label>')


def _view(settings: Settings, rows: list[dict[str, Any]], friends: bool, today: date, switch: bool) -> str:
    """Everything that depends on the friends switch, for one setting of it."""
    results = _sorted(cost_model.build_all(settings, rows, friends=friends, today=today))
    best = cost_model.cheapest_complete(results)
    people = settings.trip.travelers
    cls = "fb-view-friends" if friends else "fb-view-family"
    out = [f'<div class="fb-view {cls}">', '<header class="fb-hero">', _kicker(settings)]
    if best is not None:
        out.append('<h1 class="fb-headline">Cheapest way there today: '
                   f'<span class="fb-best-name">{esc(title(best))}.</span></h1>'
                   f'<p class="fb-best-total">{esc(money(best.total))}</p>'
                   f'<p class="fb-best-for fb-mono">{esc(_best_for(best, people))}</p>'
                   '<ul class="fb-changes fb-mono">'
                   + _change_text(change_since(settings, rows, best, friends, today, 1), "yesterday")
                   + _change_text(change_since(settings, rows, best, friends, today, 7), "last week")
                   + "</ul>" + _share_note(best) + _why(best, results)
                   + _record(best, daily_totals(settings, rows, friends, today, max_days=None)))
        waiting = sum(1 for r in results if r.total is None)
        if waiting:
            out.append(f'<p class="fb-caveat"><strong>{waiting} of {len(results)} options '
                       f'{"is" if waiting == 1 else "are"} still collecting prices,</strong> '
                       "so a cheaper one may appear.</p>")
        if best.stale:
            out.append('<p class="fb-caveat">This total uses a price that has not been read again '
                       "for a while. It is marked in the breakdown.</p>")
    else:
        out.append('<h1 class="fb-headline">Cheapest way there today: '
                   '<span class="fb-best-name">collecting.</span></h1>'
                   '<p class="fb-caveat"><strong>No option has every price yet,</strong> '
                   "so there is no total to show. Nothing here is estimated.</p>")
    out.append("</header>")

    out.append('<section class="fb-section fb-compare">' + _head(1, "Every way, compared"))
    if switch:
        out.append(_toggle(friends))
    out.append('<ul class="fb-cards">' + "".join(_card(r, best) for r in results) + "</ul></section>")

    out.append('<section class="fb-section fb-breakdown">' + _head(2, "Where each number comes from"))
    out.extend(_breakdown(r, people, is_open=(best is not None and r is best)) for r in results)
    out.append("</section>")

    out.append('<section class="fb-section fb-history">' + _head(3, "Price history")
               + _history(settings, rows, results, friends, today) + "</section></div>")
    return "".join(out)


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
    return (f'<section class="fb-section fb-notes">{_head(4, "Notes")}'
            f'<ul class="fb-notes-list">{items}</ul></section>')


def _how(settings: Settings) -> str:
    steps = "".join(f"<li>{esc(step)}</li>" for step in STEPS)
    code = cost_model.safe_link(settings.page.get("code_url"))
    link = (f'<p class="fb-code fb-mono"><a href="{esc(code)}" rel="noopener noreferrer">Read the code</a></p>'
            if code else "")
    return (f'<section class="fb-section fb-how">{_head(5, "How it works")}'
            f'<ol class="fb-steps">{steps}</ol>{link}</section>')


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
    switch = friends_switch_shown(settings)
    out = ['<div class="fb" id="fareboard">']
    if settings.page.get("web_fonts") is True:
        out.append(FONTS_LINK)
    out.append(STYLE)
    theme = THEME_CSS.get(settings.page.get("theme") or "")
    if theme:
        out.append(f"<style>{theme}</style>")
    out += [_bar(settings), _brand(settings)]
    if switch:
        # One checkbox, off when the page opens. The stylesheet shows the
        # family view or the friends view depending on whether it is ticked.
        out.append('<input type="checkbox" id="fb-friends" class="fb-switch" '
                   'aria-label="Split van costs with a second family">')
        out.append(_view(settings, rows, False, today, switch))
        out.append(_view(settings, rows, True, today, switch))
    else:
        out.append(_view(settings, rows, False, today, switch))
    out.append(_notes(settings))
    out.append(_how(settings))
    out.append(f'<p class="fb-foot fb-mono">Updated {esc(day_text(today))} · every number links to its source</p>')
    out.append("</div>")
    return "".join(out)
