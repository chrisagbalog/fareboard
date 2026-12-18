"""Page builder tests. Every row, name and place here is MADE UP, for the made-up example trip."""

import re
from datetime import date

import pytest
import yaml

from fareboard import cost_model, page
from fareboard.config import ConfigError, parse_settings
from tests.test_cost_model import EXAMPLE, TODAY, full_rows, row, settings_with


def settings(page_section=None, friends=False, **assumptions):
    base = settings_with(**assumptions)
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    raw["options"] = base.options
    raw["assumptions"] = base.assumptions
    if friends:
        raw["shared_van"] = {"enabled": True, "extra_travelers": 4}
    if page_section is not None:
        raw["page"] = page_section
    return parse_settings(raw)


def text_of(markup):
    """The words a visitor reads, with the tags taken out."""
    return re.sub(r"\s+", " ", re.sub(r"<style>.*?</style>|<[^>]+>", " ", markup))


def test_shows_the_cheapest_complete_option_and_its_total():
    out = page.build_page(settings(), full_rows(), TODAY)
    words = text_of(out)
    assert "Cheapest way there today" in words
    best = re.search(r'fb-best-name">([^<]+)\.</span></h1><p class="fb-best-total">(\$[\d,.]+)', out)
    assert best
    totals = [float(t.replace(",", "")) for t in re.findall(r'fb-card-total">\$([\d,.]+)<', out)]
    assert totals and float(best.group(2)[1:].replace(",", "")) == min(totals)
    assert "Door to door, for 4" in words
    # The cheapest card is marked, and every other one says how much more it costs.
    assert out.count('class="fb-card fb-card-best"') == 1 and ">Cheapest<" in out
    assert len(re.findall(r'fb-rank fb-mono">\+\$', out)) == len(totals) - 1


def test_the_cheapest_option_says_why_it_was_picked():
    out = page.build_page(settings(), full_rows(), TODAY)
    why = text_of(re.search(r'<p class="fb-why">(.*?)</p>', out).group(1))
    totals = sorted(float(t.replace(",", "")) for t in re.findall(r'fb-card-total">\$([\d,.]+)<', out))
    assert f"lowest total of the {len(totals)} options with every price in" in why
    # The gap named is the real gap to the runner-up, and the largest cost is a real line.
    assert f"${totals[1] - totals[0]:,.2f} less than the next cheapest" in why
    assert "Its largest cost is" in why and "Price is the only thing compared" in why


def test_a_lone_complete_option_says_there_is_nothing_to_compare_yet():
    base = settings()
    for name in base.options:
        base.options[name]["enabled"] = name == "fly"
    out = page.build_page(base, full_rows(), TODAY)
    assert "the only option with every price in so far" in text_of(out)
    assert "less than the next cheapest" not in out


def test_every_line_names_its_source_with_a_link_and_the_day_it_was_read():
    out = page.build_page(settings(), full_rows(), TODAY)
    lines = re.findall(r'<li class="fb-line">(.*?)</li>', out)
    assert lines
    for line in lines:
        assert 'class="fb-line-source">Source: <a href="https://' in line
    assert "read Jun 10, 2027" in out


def test_an_option_with_a_missing_price_shows_collecting_and_no_total():
    rows = [r for r in full_rows() if r["cost_item"] != "airfare"]
    out = page.build_page(settings(), rows, TODAY)
    fly = re.search(r'<li class="fb-card"><span class="fb-card-main"><span class="fb-card-name">Fly</span>(.*?)</li>', out).group(1)
    assert "Collecting" in fly and "Needs: Airfare" in fly and "$" not in fly
    assert "still collecting prices, so a cheaper one may appear" in text_of(out)


def test_with_no_prices_at_all_the_page_still_builds_and_shows_no_total():
    out = page.build_page(settings(), [], TODAY)
    assert "No option has every price yet" in out
    assert 'class="fb-best-total"' not in out and 'class="fb-option-total"' not in out
    assert 'class="fb-card-total"' not in out and 'class="fb-sum"' not in out
    assert "Collecting" in text_of(out) and "<svg" not in out


def test_hostile_text_from_a_vendor_cannot_become_markup():
    nasty = '<script>alert(1)</script><img src=x onerror=alert(2)>"\'>'
    rows = full_rows() + [row("fly", "airfare", 5, vendor=nasty, read_by="feed")]
    out = page.build_page(settings(), rows, TODAY)
    assert "<script" not in out and "<img" not in out and "onerror=alert(2)>" not in out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in out


def test_only_a_plain_https_link_is_ever_used():
    for bad in ("javascript:alert(1)", "http://vendor.example.com/x", 'https://a.example.com/"onmouseover="x'):
        line = page.Line(label="Airfare", amount=10, vendor="Example Air", link=bad, read_on="2027-06-10")
        assert "<a " not in page._source(line)
    out = page.build_page(settings(), full_rows(), TODAY)
    hrefs = re.findall(r'href="([^"]*)"', out)
    assert hrefs and all(h.startswith("https://") for h in hrefs)


def test_the_page_needs_no_script_and_loads_nothing_from_elsewhere():
    out = page.build_page(settings(friends=True), full_rows(), TODAY).lower()
    for banned in ("<script", "<iframe", "<img", "<link", "<form", "javascript:", " onclick", "@import", "url("):
        assert banned not in out


def test_a_stale_hand_read_price_is_marked():
    rows = [r for r in full_rows() if r["cost_item"] != "bag_fees"] + [row("fly", "bag_fees", 140, read_on="2027-05-01")]
    out = page.build_page(settings(), rows, TODAY)
    assert "not read again for over 14 days" in out


def test_an_old_fare_is_marked_from_its_second_day():
    from datetime import timedelta
    from fareboard import cost_model
    # The fake fares were read on 2027-06-10. Two days later they are flagged.
    out = page.build_page(settings(), full_rows(), date(2027, 6, 12))
    assert "not read again for over 1 day<" in out
    assert cost_model.FEED_LIMITS["airfare"] == (1, 7)


def test_the_starting_point_is_never_shown_unless_the_page_section_gives_one():
    out = page.build_page(settings(), full_rows(), TODAY)
    assert "Columbus" not in out
    assert "To Denver, CO" in out
    out = page.build_page(settings({"origin_label": "Central Ohio", "destination_label": "Denver"}), full_rows(), TODAY)
    assert "Central Ohio to Denver" in out and "Columbus" not in out


def test_dates_are_hidden_unless_asked_for():
    out = page.build_page(settings(), full_rows(), TODAY)
    assert "7 nights" in out and "2028" not in text_of(out).replace("Jun 10, 2027", "")
    out = page.build_page(settings({"show_dates": True}), full_rows(), TODAY)
    assert "Mar 12, 2028 to Mar 19, 2028" in out


def test_the_friends_switch_appears_only_when_a_second_group_is_set_up():
    out = page.build_page(settings(), full_rows(), TODAY)
    assert 'id="fb-friends"' not in out and 'class="fb-view fb-view-friends"' not in out and "fb-toggle\"" not in out
    out = page.build_page(settings(friends=True), full_rows(), TODAY)
    assert out.count('id="fb-friends"') == 1
    # Off when the page opens: the box is not ticked.
    assert "checked>" not in out and 'checked="' not in out
    family, friends = out.split('<div class="fb-view fb-view-friends">')
    assert "minivan" in family
    assert "minivan" not in friends.split('<section class="fb-section fb-notes">')[0]
    assert out.count('<label for="fb-friends"') == 2
    assert "split evenly between two families" in friends.lower()


def test_change_since_yesterday_uses_only_rows_that_existed_then():
    old = row("rental_van_round_trip", "rental_total", 800, vehicle_size="minivan", leg="round_trip",
              read_on="2027-06-01")
    rows = [r for r in full_rows() if not (r["cost_item"] == "rental_total" and r["details"].get("vehicle_size") == "minivan"
                                           and r["details"].get("leg") == "round_trip")]
    rows = [{**r, "collected_at": "2027-06-01T12:00:00+00:00", "details": {**r["details"], "read_on": "2027-06-01"}
             if r["details"].get("read_by") == "person" else r["details"]} for r in rows]
    new = row("rental_van_round_trip", "rental_total", 700, vehicle_size="minivan", leg="round_trip",
              read_on="2027-06-15")
    s = settings()
    results = page.cost_model.build_all(s, rows + [old, new], today=TODAY)
    minivan = next(r for r in results if r.option == "rental_van_round_trip" and r.vehicle_size == "minivan")
    assert page.change_since(s, rows + [old, new], minivan, False, TODAY, 1) == -100
    # With no rows a week ago there was no total then, so no change is claimed.
    assert page.change_since(s, rows + [old, new], minivan, False, date(2027, 6, 2), 7) is None


def test_change_wording():
    assert "Down $100.00 since yesterday" in page._change_text(-100, "yesterday")
    assert "Up $5.50 since last week" in page._change_text(5.5, "last week")
    assert "No change" in page._change_text(0, "yesterday")
    assert "Since yesterday: collecting" in page._change_text(None, "yesterday")


def test_notes_from_the_settings_are_shown_as_text():
    out = page.build_page(settings({"notes": ['A "made-up" note & more.']}), full_rows(), TODAY)
    assert "A &quot;made-up&quot; note &amp; more." in out


def test_the_code_link_must_be_plain_https():
    assert "Read the code" in page.build_page(settings({"code_url": "https://code.example.com/x"}), [], TODAY)
    assert "Read the code" not in page.build_page(settings({"code_url": "javascript:alert(1)"}), [], TODAY)


@pytest.mark.parametrize("bad", [
    {"origin_label": "x" * 81}, {"origin_label": 5}, {"show_dates": "yes"}, {"notes": "one"},
    {"notes": ["ok"] * 9}, {"notes": ["line\nbreak"]}, {"title": ""},
])
def test_a_bad_page_section_is_refused(bad):
    with pytest.raises(ConfigError):
        settings(bad)


def test_building_the_page_prints_nothing(capsys):
    page.build_page(settings(friends=True), full_rows(), TODAY)
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def spread(rows, first, days):
    """The same made-up rows saved again on each of several days, with the airfare moving."""
    out = []
    for n in range(days):
        day = (first + page.timedelta(days=n)).isoformat()
        for r in rows:
            d = dict(r["details"])
            if d.get("read_by") == "person":
                d["read_on"] = day
            price = r["price"] + (10 * n if r["cost_item"] == "airfare" else 0)
            out.append({**r, "price": price, "collected_at": f"{day}T12:00:00+00:00", "details": d,
                        "run_id": f"made-up-{n}"})
    return out


def test_no_trend_line_is_drawn_before_there_are_enough_days():
    rows = spread(full_rows(), date(2027, 6, 12), 4)
    out = page.build_page(settings(), rows, TODAY)
    assert "<svg" not in out
    assert "Collecting since Jun 12, 2027" in out


def test_trend_lines_use_only_real_daily_totals():
    first = date(2027, 6, 6)
    rows = spread(full_rows(), first, 10)
    s = settings()
    series = page.daily_totals(s, rows, False, TODAY)
    fly = series[("fly", None)]
    assert [d for d, _ in fly] == [first + page.timedelta(days=n) for n in range(10)]
    assert [t for _, t in fly] == [2100 + 10 * n for n in range(10)]
    out = page.build_page(s, rows, TODAY)
    assert out.count("<svg") >= 1 and "10 days · low $2,100.00 · high $2,190.00 · now $2,190.00" in out
    assert 'aria-label="Total from $2,100.00 on Jun 6, 2027 to $2,190.00 on Jun 15, 2027"' in out
    # An option that never had a total gets no line.
    assert ("rental_van_round_trip", "15_passenger") not in series


def test_a_short_record_is_stated_but_not_called_a_trend():
    rows = spread(full_rows(), date(2027, 6, 12), 4)
    record = text_of(re.search(r'The record so far:</strong>(.*?)</p>', page.build_page(settings(), rows, TODAY)).group(1))
    assert "tracked for 4 days, since Jun 12, 2027" in record
    assert "too short a record to call a trend; one is named here after 7 days" in record
    assert "than on the first day" not in record


def test_a_long_record_gives_the_real_range_and_never_a_forecast():
    first = date(2027, 6, 6)
    s = settings()
    for name in s.options:
        s.options[name]["enabled"] = name == "fly"
    out = page.build_page(s, spread(full_rows(), first, 10), TODAY)
    record = text_of(re.search(r'The record so far:</strong>(.*?)</p>', out).group(1))
    assert "tracked for 10 days, since Jun 6, 2027" in record
    assert "ranged from $2,100.00 on Jun 6, 2027 to $2,190.00 on Jun 15, 2027" in record
    assert "Today it is $90.00 higher than on the first day" in record
    assert "cheapest complete option on 10 of those 10 days" in record
    for word in ("will", "likely", "expect", "should", "predict"):
        assert word not in record.lower().split()


def test_the_record_covers_every_day_since_tracking_began_not_only_the_trend_window():
    first = TODAY - page.timedelta(days=99)
    s = settings()
    for name in s.options:
        s.options[name]["enabled"] = name == "own_vehicle"
    out = page.build_page(s, spread(full_rows(), first, 100), TODAY)
    record = text_of(re.search(r'The record so far:</strong>(.*?)</p>', out).group(1))
    assert f"tracked for 100 days, since {page.day_text(first)}" in record
    assert "cheapest complete option on 100 of those 100 days" in record


def test_the_record_says_so_when_some_days_had_no_total():
    first = date(2027, 6, 6)
    s = settings()
    for name in s.options:
        s.options[name]["enabled"] = name == "fly"
    rows = spread(full_rows(), first, 10)
    # The made-up bag fee is saved only on the first two days and the last two, and is
    # withdrawn in between, so the option has no total on the six days in the middle.
    rows = [r for r in rows if r["cost_item"] != "bag_fees" or r["run_id"] in ("made-up-0", "made-up-1", "made-up-8", "made-up-9")]
    gone = next(r for r in rows if r["cost_item"] == "bag_fees" and r["run_id"] == "made-up-1")
    rows.append({**gone, "details": {**gone["details"], "withdrawn": True, "read_on": "2027-06-08"},
                 "collected_at": "2027-06-08T12:00:00+00:00", "run_id": "made-up-take-back"})
    record = text_of(re.search(r'The record so far:</strong>(.*?)</p>', page.build_page(s, rows, TODAY)).group(1))
    assert "it had a total on 4 of the 10 days since Jun 6, 2027" in record
    assert "tracked for" not in record


def test_the_largest_cost_adds_lines_of_one_kind_together():
    s = settings()
    for name in s.options:
        s.options[name]["enabled"] = name == "auto_train"
    out = page.build_page(s, full_rows(), TODAY)
    why = text_of(re.search(r'<p class="fb-why">(.*?)</p>', out).group(1))
    # Made-up fares of 400 out and 420 back are one kind of cost: 820, not 420.
    assert "Its largest cost is train fares, $820.00 of the" in why


def test_the_friends_view_says_the_total_is_one_familys_share():
    s = settings(friends=True)
    out = page.build_page(s, full_rows(), TODAY)
    family, friends = out.split('<div class="fb-view fb-view-friends">')[0], out.split('<div class="fb-view fb-view-friends">')[1]
    people = s.trip.travelers
    # With the switch off every total is for the whole party and nothing mentions a share.
    assert f"Total for {people}" in family and "family's share" not in text_of(family)
    # With it on, a shared van's total is labelled as one family's share.
    assert f"Your family&#x27;s share, for {people}" in friends or f"Your family's share, for {people}" in text_of(friends)
    assert "The other family pays the same" in text_of(friends)


def test_the_other_familys_amount_is_this_familys_share_of_the_split_costs():
    s = settings(friends=True)
    results = cost_model.build_all(s, full_rows(), friends=True, today=TODAY)
    van = next(r for r in results if r.shared_with_friends and r.total is not None)
    alone = next(r for r in cost_model.build_all(s, full_rows(), friends=False, today=TODAY)
                 if (r.option, r.vehicle_size) == (van.option, van.vehicle_size))
    shared = cost_model.shared_amount(van)
    # Splitting saves what the other family now pays, to within a cent of rounding.
    assert shared == pytest.approx(alone.total - van.total, abs=0.011) and shared > 0
    assert f"The other family pays the same {page.money(shared)} toward the van costs" in text_of(page.build_page(s, full_rows(), TODAY))


def test_no_share_is_named_when_nothing_is_split_or_there_is_no_total():
    s = settings(friends=True)
    results = cost_model.build_all(s, full_rows(), friends=True, today=TODAY)
    own = next(r for r in results if r.option == "own_vehicle")
    assert cost_model.shared_amount(own) is None
    rows = [r for r in full_rows() if r["cost_item"] != "gas_price"]
    for r in cost_model.build_all(s, rows, friends=True, today=TODAY):
        if r.shared_with_friends:
            assert r.total is None and cost_model.shared_amount(r) is None


def test_a_sparkline_stays_inside_its_box_even_when_the_total_never_moves():
    flat = [(date(2027, 6, n), 500.0) for n in range(1, 9)]
    svg = page.sparkline(flat)
    ys = {float(pair.split(",")[1]) for pair in re.search(r'points="([^"]+)"', svg).group(1).split()}
    assert ys == {18.0}
    moving = page.sparkline([(date(2027, 6, n), 100.0 * n) for n in range(1, 9)])
    for pair in re.search(r'points="([^"]+)"', moving).group(1).split():
        x, y = map(float, pair.split(","))
        assert 0 <= x <= 120 and 0 <= y <= 36


def test_the_stylesheet_is_scoped_to_the_page_and_loads_nothing():
    from fareboard.page_style import CSS
    for rule in re.findall(r"(?:^|})\s*([^{}@]+)\{", CSS):
        assert all(part.strip().startswith(("#fareboard", "#fb-friends")) for part in rule.split(",")), rule
    assert "url(" not in CSS and "@import" not in CSS and "<" not in CSS and "expression(" not in CSS


BAR = {"site_name": "EXAMPLE_SITE", "home_url": "https://www.example.com/",
       "nav": [{"label": "Home", "url": "https://www.example.com/#top"},
               {"label": "About", "url": "https://www.example.com/about"}]}


def test_the_top_bar_appears_only_when_set_up():
    assert 'class="fb-bar' not in page.build_page(settings(), [], TODAY)
    out = page.build_page(settings(BAR), [], TODAY)
    assert '<a class="fb-site" href="https://www.example.com/">EXAMPLE_SITE</a>' in out
    assert '<a href="https://www.example.com/#top">Home</a><a href="https://www.example.com/about">About</a>' in out


def test_a_top_bar_link_that_is_not_plain_https_is_left_out():
    bad = {**BAR, "home_url": "javascript:alert(1)",
           "nav": [{"label": "Bad", "url": "javascript:alert(1)"}, {"label": 'O"k', "url": "https://www.example.com/x"}]}
    out = page.build_page(settings(bad), [], TODAY)
    assert "javascript:" not in out and ">Bad<" not in out
    assert '<span class="fb-site">EXAMPLE_SITE</span>' in out
    assert "O&quot;k" in out


def test_the_page_names_itself():
    out = page.build_page(settings({"title": "Reunion travel board", "tagline": "A made-up tagline"}), [], TODAY)
    assert '<span class="fb-brand-name">Reunion travel board</span>' in out and "A made-up tagline" in out
    assert '<span class="fb-brand-name">FareBoard</span>' in page.build_page(settings(), [], TODAY)


def test_fonts_are_loaded_from_elsewhere_only_when_asked():
    assert "fonts.googleapis.com" not in page.build_page(settings(), [], TODAY)
    assert "fonts.googleapis.com" not in page.build_page(settings({"web_fonts": False}), [], TODAY)
    out = page.build_page(settings({"web_fonts": True}), [], TODAY)
    assert out.count("<link") == 1 and out.count("fonts.googleapis.com") == 1
    assert "<script" not in out


@pytest.mark.parametrize("bad", [
    {"web_fonts": "yes"}, {"nav": "Home"}, {"nav": [{"label": "Home"}]},
    {"nav": [{"label": "Home", "url": "https://www.example.com/", "extra": 1}]},
    {"nav": [{"label": "x" * 25, "url": "https://www.example.com/"}]},
    {"nav": [{"label": "Home", "url": "https://www.example.com/"}] * 7}, {"site_name": 5},
    {"title": "<img src=x onerror=alert(1)>"}, {"tagline": "[gallery ids=1]"}, {"notes": ["A [shortcode] note"]},
    {"nav": [{"label": "<b>Home</b>", "url": "https://www.example.com/"}]}, {"site_name": "A]B"},
])
def test_a_bad_top_bar_setting_is_refused(bad):
    with pytest.raises(ConfigError):
        settings(bad)


def test_theme_rules_are_added_only_for_a_named_theme():
    plain = page.build_page(settings(), [], TODAY)
    assert plain.count("<style>") == 1 and "#main-content" not in plain
    out = page.build_page(settings({"theme": "divi"}), [], TODAY)
    assert out.count("<style>") == 2 and "#main-content h1.main_title,#main-content h1.entry-title{display:none}" in out
    # The page's own headline must not carry a class the theme rule hides.
    assert "main_title" not in out.split("</style>")[-1] and "entry-title" not in out.split("</style>")[-1]
    with pytest.raises(ConfigError):
        settings({"theme": "body{display:none}"})


def test_the_mileage_line_says_it_covers_gas():
    out = page.build_page(settings(), full_rows(), TODAY)
    assert "Driving (gas and wear)" in out and "so no gas is added" in out


def test_square_brackets_from_a_vendor_cannot_reach_the_page_as_a_shortcode():
    nasty = "[audio src=https://tracker.example.com/a.mp3 autoplay=1]"
    rows = full_rows() + [row("fly", "airfare", 5, vendor=nasty, read_by="feed")]
    out = page.build_page(settings(), rows, TODAY)
    body = out.split("</style>")[-1]
    assert "[" not in body and "]" not in body
    assert "&#91;audio src=https://tracker.example.com/a.mp3 autoplay=1&#93;" in out


def test_a_trip_price_links_to_the_vendors_site_and_never_to_the_search():
    search = "https://www.example-travel.com/flights?hl=en&tfs=MADEUPSEARCH&from=AAA&to=BBB&date=2028-03-11"
    rental = "https://cars.example.com/AAA/BBB/2028-03-11/2028-03-19?sort=price"
    rows = [r for r in full_rows() if r["cost_item"] not in ("airfare",)]
    rows += [row("fly", "airfare", 1200, vendor="Example Air", read_by="feed", url=search),
             row("rental_van_round_trip", "rental_total", 1, vehicle_size="minivan", leg="round_trip", url=rental,
                 read_on="2027-06-12")]
    out = page.build_page(settings(), rows, TODAY)
    assert "MADEUPSEARCH" not in out and "2028-03-11/2028-03-19" not in out and "AAA/BBB" not in out
    assert 'href="https://www.example-travel.com/"' in out and 'href="https://cars.example.com/"' in out
    # No link for a trip price carries a path or a search.
    for line in re.findall(r'<li class="fb-line">(.*?)</li>', out):
        label = re.search(r'fb-line-label">([^<]+)<', line).group(1)
        href = re.search(r'href="([^"]+)"', line)
        if href and not label.startswith(("Gas", "Meals", "Parking", "Tolls", "Driving", "Local driving")):
            assert re.fullmatch(r"https://[a-z0-9.-]+/", href.group(1)), (label, href.group(1))


def test_a_published_figure_keeps_its_full_link_and_the_private_link_is_kept_apart():
    s = settings()
    results = page.cost_model.build_all(s, full_rows(), today=TODAY)
    fly = next(r for r in results if r.option == "fly")
    air = next(l for l in fly.lines if l.label == "Airfare")
    assert air.link == "https://vendor.example.com/" and air.private_link == "https://vendor.example.com/book"
    meals = next(l for l in fly.lines if l.label == "Meals")
    assert meals.link == "https://vendor.example.com/book"


@pytest.mark.parametrize("bad", [
    "https://good.example.com@evil.example/", "https://good.example.com\\@evil.example/x",
    "https://www.example.com/travel/../url?q=https://evil.example", "https://ex\u0430mple.com/",
    "http://www.example.com/", "javascript:alert(1)", "//www.example.com/", "https://localhost/",
])
def test_look_alike_and_wandering_links_are_refused(bad):
    assert page.cost_model.safe_link(bad) == "" and page.cost_model.site_link(bad) == ""


def test_a_row_with_odd_values_is_dropped_and_the_page_still_builds():
    odd = [dict(row("fly", "airfare", 5, read_by="feed"), vendor=["a", "list"]),
           row("rental_van_round_trip", "rental_total", 5, vehicle_size="minivan", leg=["a", "list"]),
           dict(row("fly", "bag_fees", 5), details="not a dict"),
           dict(row("fly", "bag_fees", 5), collected_at="garbled")]
    plain = page.build_page(settings(), full_rows(), TODAY)
    assert page.build_page(settings(), full_rows() + odd, TODAY) == plain


def test_the_whole_page_holds_no_square_brackets_at_all():
    for s in (settings(), settings({"theme": "divi", "web_fonts": True, **BAR}, friends=True)):
        out = page.build_page(s, spread(full_rows(), date(2027, 6, 6), 10), TODAY)
        assert "[" not in out and "]" not in out


def test_a_fuel_economy_source_is_a_short_link_and_never_a_web_address_in_the_text():
    out = page.build_page(settings(), full_rows(), TODAY)
    assert ('Fuel economy from <a href="https://maker.example.com/mv" rel="noopener noreferrer nofollow" '
            'target="_blank">maker.example.com</a>.') in out
    words = text_of(out)
    assert "https://" not in words and "published at" not in words
    assert "Gas, Midwest" in words and "Gas, midwest" not in words
