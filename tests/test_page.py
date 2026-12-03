"""Page builder tests. Every row, name and place here is MADE UP, for the made-up example trip."""

import re
from datetime import date

import pytest
import yaml

from fareboard import page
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
    best = re.search(r'fb-best-name">([^<]+)</p><p class="fb-best-total">(\$[\d,.]+)', out)
    assert best
    totals = [float(t.replace(",", "")) for t in re.findall(r"<td>\$([\d,.]+)</td>", out)]
    assert totals and float(best.group(2)[1:].replace(",", "")) == min(totals)
    assert "for 4 travelers" in words


def test_every_line_names_its_source_with_a_link_and_the_day_it_was_read():
    out = page.build_page(settings(), full_rows(), TODAY)
    lines = re.findall(r'<li class="fb-line">(.*?)</li>', out)
    assert lines
    for line in lines:
        assert 'class="fb-line-source"><a href="https://' in line
    assert "read Jun 10, 2027" in out


def test_an_option_with_a_missing_price_shows_collecting_and_no_total():
    rows = [r for r in full_rows() if r["cost_item"] != "airfare"]
    out = page.build_page(settings(), rows, TODAY)
    fly = re.search(r'<tr[^>]*><th scope="row">Fly</th><td>(.*?)</td></tr>', out).group(1)
    assert "Collecting" in fly and "Airfare" in fly and "$" not in fly
    assert "still collecting prices, so a cheaper one may appear" in text_of(out)


def test_with_no_prices_at_all_the_page_still_builds_and_shows_no_total():
    out = page.build_page(settings(), [], TODAY)
    assert "No option has every price yet" in out
    assert "fb-best-total" not in out and "fb-option-total" not in out
    assert "<td>$" not in out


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
    assert "older than 14 days" in out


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
    assert "fb-friends" not in out and "fb-view-friends" not in out
    out = page.build_page(settings(friends=True), full_rows(), TODAY)
    assert out.count('id="fb-friends"') == 1
    # Off when the page opens: the box is not ticked.
    assert "checked>" not in out and 'checked="' not in out
    family, friends = out.split('<div class="fb-view fb-view-friends">')
    assert "minivan" in family
    assert "minivan" not in friends.split('<section class="fb-notes">')[0]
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
    assert page._change_text(None, "yesterday") == ""


def test_notes_from_the_settings_are_shown_as_text():
    out = page.build_page(settings({"notes": ["A <b>made-up</b> note."]}), full_rows(), TODAY)
    assert "A &lt;b&gt;made-up&lt;/b&gt; note." in out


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
