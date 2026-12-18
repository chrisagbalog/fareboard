"""Cost model tests. Every row here is MADE UP, for the made-up example trip."""

import os
from datetime import date
from pathlib import Path

import pytest
import yaml

from fareboard import compare, cost_model
from fareboard.config import ConfigError, parse_settings

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "trip.example.yaml"
TODAY = date(2027, 6, 15)
LABEL = "Example family reunion in Denver"


def settings_with(**extra):
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    raw["options"]["auto_train"]["enabled"] = True
    raw["assumptions"].update({
        "drive_miles": {"total": 1000, "by_region": {"midwest": 600, "rocky_mountain": 400},
                        "source_url": "https://route.example.com/a"},
        "auto_train_drive_miles": {"value": 50, "source_url": "https://route.example.com/b"},
        "van_mpg": {"12_passenger": {"value": 15, "source_url": "https://maker.example.com/12"},
                    "minivan": {"value": 25, "source_url": "https://maker.example.com/mv"}},
        "meal_days": {"fly": 2, "auto_train": 2, "rental_van_round_trip": 3,
                      "rental_van_one_way": 3, "own_vehicle": 3},
    })
    raw["assumptions"].update(extra)
    # The second group's size is known, so the friends split can be worked out
    # when a test asks for it. The switch itself stays off, as in the example.
    raw["shared_van"] = {"enabled": False, "extra_travelers": 4}
    return parse_settings(raw)


_ids = iter(range(1, 10_000))


def row(option, item, price, vendor="Example Vendor", read_by="person", read_on="2027-06-10",
        trip=LABEL, travelers=4, url="https://vendor.example.com/book", **details):
    d = {"trip": trip, **details}
    if item == "hotel_stay":
        # A made-up hotel is good enough to count unless a test says otherwise.
        d = {"stars": 3, "rating": 4.3, **d}
    if read_by == "person":
        d.update(read_by="person", read_on=read_on)
    return {
        "id": next(_ids), "trip_option": option, "cost_item": item, "vendor": vendor, "price": price,
        "travelers": travelers, "source_url": url, "collected_at": f"{read_on}T12:00:00+00:00", "details": d,
    }


def full_rows():
    """A made-up price for everything every option needs."""
    return [
        row("fly", "airfare", 1200, vendor="Example Air", read_by="feed"),
        row("fly", "airfare", 1500, vendor="Sample Air", read_by="feed"),
        row("fly", "hotel_stay", 180, vendor="Example Inn", read_by="feed", check_in="2028-03-11"),
        row("fly", "bag_fees", 140),
        row("fly", "airport_parking", 90),
        row("fly", "airport_ride", 60, vendor="Example Rides"),
        row("fly", "airport_transfer", 120),
        row("auto_train", "coach_fares", 400, leg="outbound"),
        row("auto_train", "coach_fares", 420, leg="return"),
        row("auto_train", "vehicle_fee", 250, leg="outbound"),
        row("auto_train", "vehicle_fee", 260, leg="return"),
        row("rental_van_round_trip", "rental_total", 900, vehicle_size="12_passenger", leg="round_trip"),
        row("rental_van_round_trip", "rental_total", 700, vehicle_size="minivan", leg="round_trip"),
        row("rental_van_round_trip", "rental_total", 1000, vehicle_size="15_passenger", leg="round_trip"),
        row("rental_van_one_way", "rental_total", 300, vehicle_size="12_passenger", leg="outbound"),
        row("rental_van_one_way", "rental_total", 320, vehicle_size="12_passenger", leg="return"),
        row("rental_van_one_way", "rental_total", 200, vehicle_size="minivan", leg="outbound"),
        row("rental_van_one_way", "rental_total", 210, vehicle_size="minivan", leg="return"),
        row("rental_van_one_way", "ride", 30, leg="outbound"),
        row("rental_van_one_way", "ride", 35, leg="return"),
        row("shared", "port_parking", 20, vendor="Example Port", unit="per_day"),
        row("shared", "gas_price", 3.0, vendor="Example Energy Office", unit="per_gallon", region="midwest"),
        row("shared", "gas_price", 3.5, vendor="Example Energy Office", unit="per_gallon", region="rocky_mountain"),
        row("shared", "meal_allowance", 50, vendor="Example Allowance Office", unit="per_person_day"),
        row("shared", "tolls", 45),
    ]


def find(results, option, size=None):
    return next(r for r in results if r.option == option and r.vehicle_size == size)


def test_every_option_is_complete_with_full_data():
    # The 15-passenger van has no published fuel economy in these settings;
    # that case has its own test below.
    results = [r for r in cost_model.build_all(settings_with(), full_rows(), today=TODAY)
               if r.vehicle_size != "15_passenger"]
    assert results and all(r.complete for r in results), [(r.option, r.vehicle_size, r.missing) for r in results]


def test_fly_total_adds_every_line():
    r = find(cost_model.build_all(settings_with(), full_rows(), today=TODAY), "fly")
    # cheapest airfare 1200, hotel 180, bags 140, cheaper of parking/ride 60,
    # transfer 120, meals 50 x 4 travelers x 2 days
    assert r.total == 1200 + 180 + 140 + 60 + 120 + 400


def test_round_trip_van_adds_gas_parking_and_tolls():
    r = find(cost_model.build_all(settings_with(), full_rows(), today=TODAY),
             "rental_van_round_trip", "12_passenger")
    gas = 600 / 15 * 3.0 + 400 / 15 * 3.5
    parking = 20 * 8  # arrive and leave days both counted
    meals = 50 * 4 * 3
    assert r.total == round(900 + gas + 45 + parking + meals, 2)


def test_one_way_has_hotel_and_rides_but_no_parking():
    r = find(cost_model.build_all(settings_with(), full_rows(), today=TODAY),
             "rental_van_one_way", "minivan")
    labels = [line.label for line in r.lines]
    assert "Hotel night" in labels and "Ride, hotel to destination" in labels
    assert "Parking at the destination" not in labels


def test_own_vehicle_uses_mileage_rate_and_adds_no_gas():
    r = find(cost_model.build_all(settings_with(), full_rows(), today=TODAY), "own_vehicle")
    assert not any(line.label.startswith("Gas") for line in r.lines)
    driving = next(line for line in r.lines if line.label == "Driving (gas and wear)")
    assert driving.amount == round(1000 * 0.76, 2)


def test_missing_price_means_no_total():
    rows = [r for r in full_rows() if r["cost_item"] != "bag_fees"]
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "fly")
    assert r.total is None and "Checked bags" in r.missing


def test_size_without_published_mpg_is_incomplete_not_guessed():
    r = find(cost_model.build_all(settings_with(), full_rows(), today=TODAY),
             "rental_van_round_trip", "15_passenger")
    assert r.total is None
    assert any("no published fuel economy" in m for m in r.missing)


def test_unset_count_is_reported_not_assumed():
    s = settings_with(meal_days={})
    r = find(cost_model.build_all(s, full_rows(), today=TODAY), "fly")
    assert any("Meals" in m and "not set" in m for m in r.missing)


def test_test_rows_and_other_trips_are_ignored():
    rows = full_rows() + [
        row("fly", "airfare", 1, vendor="Test", read_by="feed", trip="example-trip-check"),
        row("fly", "airfare", 2, vendor="Other", read_by="feed", trip="Someone else's trip"),
    ]
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "fly")
    assert next(line for line in r.lines if line.label == "Airfare").amount == 1200


def test_only_the_newest_feed_day_counts():
    rows = full_rows() + [row("fly", "airfare", 500, vendor="Gone Air", read_by="feed", read_on="2027-06-01")]
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "fly")
    assert next(line for line in r.lines if line.label == "Airfare").vendor == "Example Air"


def test_newer_hand_reading_replaces_older_one():
    rows = full_rows() + [row("fly", "bag_fees", 99, read_on="2027-06-01")]
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "fly")
    assert next(line for line in r.lines if line.label == "Checked bags").amount == 140


def test_two_vehicles_from_one_vendor_on_one_day_are_both_kept():
    rows = [r for r in full_rows() if not (r["cost_item"] == "rental_total" and r["details"].get("vehicle_size") == "minivan"
                                          and r["details"].get("leg") == "round_trip")]
    rows += [row("rental_van_round_trip", "rental_total", 650, vehicle_size="minivan", leg="round_trip"),
             row("rental_van_round_trip", "rental_total", 720, vehicle_size="minivan", leg="round_trip")]
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "rental_van_round_trip", "minivan")
    assert next(line for line in r.lines if line.label.startswith("Van rental")).amount == 650


def test_old_hand_reading_is_flagged_stale_but_counted():
    rows = [r for r in full_rows() if r["cost_item"] != "bag_fees"]
    rows.append(row("fly", "bag_fees", 140, read_on="2027-05-01"))
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "fly")
    assert r.complete and r.stale


def test_hotel_must_be_for_the_right_night():
    rows = [r for r in full_rows() if r["cost_item"] != "hotel_stay"]
    rows.append(row("fly", "hotel_stay", 150, read_by="feed", check_in="2028-03-10"))
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "fly")
    assert "Hotel night" in r.missing


def test_airfare_for_the_wrong_party_size_is_not_used():
    rows = [r for r in full_rows() if r["cost_item"] != "airfare"]
    rows.append(row("fly", "airfare", 600, read_by="feed", travelers=2))
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "fly")
    assert r.total is None


def test_friends_split_van_costs_and_hide_the_minivan():
    s = settings_with()
    alone = find(cost_model.build_all(s, full_rows(), today=TODAY), "rental_van_round_trip", "12_passenger")
    shared = cost_model.build_all(s, full_rows(), friends=True, today=TODAY)
    assert all(r.vehicle_size != "minivan" for r in shared)
    r = find(shared, "rental_van_round_trip", "12_passenger")
    assert r.shared_with_friends
    meals = 50 * 4 * 3
    assert r.total == pytest.approx((alone.total - meals) / 2 + meals, abs=0.02)


@pytest.mark.parametrize("bad", ["javascript:alert(1)", "http://plain.example.com", 'https://x.example.com/"><b>',
                                 "https://nodot/", None])
def test_only_plain_https_links_are_kept(bad):
    assert cost_model.safe_link(bad) == ""


def test_a_row_without_a_safe_link_is_not_used():
    rows = [r for r in full_rows() if r["cost_item"] != "tolls"]
    rows.append(row("shared", "tolls", 10, url="javascript:alert(1)"))
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "own_vehicle")
    assert "Tolls" in r.missing


def test_every_line_names_a_vendor_and_link():
    for r in cost_model.build_all(settings_with(), full_rows(), today=TODAY):
        for line in r.lines:
            assert line.vendor and line.link.startswith("https://")


def test_compare_refuses_to_run_in_github_actions(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert compare.main(["--config", str(EXAMPLE)]) == 1
    out = capsys.readouterr().out
    assert "does not run in GitHub Actions" in out


def test_render_lists_missing_items_and_cheapest():
    text = compare.render(cost_model.build_all(settings_with(), full_rows(), today=TODAY))
    assert text.startswith("Cheapest complete option:")
    assert "missing" in text  # the 15-passenger van has no published mpg


def test_a_later_save_replaces_an_earlier_one_on_the_same_day():
    rows = [r for r in full_rows() if r["cost_item"] != "meal_allowance"]
    first = row("shared", "meal_allowance", 40, vendor="Example Allowance Office", unit="per_person_day")
    second = row("shared", "meal_allowance", 60, vendor="Example Allowance Office", unit="per_person_day")
    first.update(run_id="hand-a", collected_at="2027-06-10T09:00:00+00:00")
    second.update(run_id="hand-b", collected_at="2027-06-10T11:00:00+00:00")
    r = find(cost_model.build_all(settings_with(), rows + [second, first], today=TODAY), "own_vehicle")
    meals = next(line for line in r.lines if line.label == "Meals")
    assert meals.amount == 60 * 4 * 3   # the cheaper, earlier figure no longer wins


def test_readings_saved_together_are_all_kept():
    rows = [r for r in full_rows() if not (r["cost_item"] == "rental_total" and r["details"].get("vehicle_size") == "minivan")]
    seven = row("rental_van_round_trip", "rental_total", 650, vehicle_size="minivan", leg="round_trip")
    eight = row("rental_van_round_trip", "rental_total", 720, vehicle_size="minivan", leg="round_trip")
    for r in (seven, eight):
        r.update(run_id="hand-a")
    kept = cost_model._latest([seven, eight])
    assert len(kept) == 2


def test_a_newer_day_still_replaces_an_older_day():
    old = row("shared", "tolls", 45, read_on="2027-06-01")
    new = row("shared", "tolls", 50, read_on="2027-06-10")
    old.update(run_id="hand-a"); new.update(run_id="hand-b")
    assert cost_model._latest([old, new]) == [new]


def test_no_tolls_can_be_set_in_the_settings_with_a_source():
    rows = [r for r in full_rows() if r["cost_item"] != "tolls"]
    s = settings_with(tolls={"value": 0, "source_url": "https://tolls.example.com/route", "read_on": "2027-06-01"})
    r = find(cost_model.build_all(s, rows, today=TODAY), "own_vehicle")
    assert r.complete
    tolls = next(line for line in r.lines if line.label == "Tolls")
    assert tolls.amount == 0 and tolls.link == "https://tolls.example.com/route"
    assert tolls.read_on == "2027-06-01" and "No tolls" in tolls.note


def test_settings_tolls_are_split_for_a_shared_van():
    rows = [r for r in full_rows() if r["cost_item"] != "tolls"]
    s = settings_with(tolls={"value": 30, "source_url": "https://tolls.example.com/route"})
    r = find(cost_model.build_all(s, rows, friends=True, today=TODAY), "rental_van_round_trip", "12_passenger")
    assert next(line for line in r.lines if line.label == "Tolls").amount == 15


@pytest.mark.parametrize("bad", [
    {"value": 0},                                                   # no source
    {"value": 0, "source_url": "http://plain.example.com"},         # not https
    {"value": -5, "source_url": "https://tolls.example.com/route"},
    {"value": True, "source_url": "https://tolls.example.com/route"},
    {"value": "0", "source_url": "https://tolls.example.com/route"},
    {"value": float("nan"), "source_url": "https://tolls.example.com/route"},
])
def test_a_settings_tolls_figure_that_fails_a_check_is_never_used(bad):
    # Even with a good row in the history, a bad settings figure is not quietly skipped.
    r = find(cost_model.build_all(settings_with(tolls=bad), full_rows(), today=TODAY), "own_vehicle")
    assert not r.complete and any(m.startswith("Tolls") for m in r.missing)


def test_gas_alone_is_noted_beside_the_mileage_figure_without_changing_the_total():
    plain = find(cost_model.build_all(settings_with(), full_rows(), today=TODAY), "own_vehicle")
    s = settings_with(own_vehicle_mpg={"value": 25, "source_url": "https://maker.example.com/own"})
    noted = find(cost_model.build_all(s, full_rows(), today=TODAY), "own_vehicle")
    assert noted.total == plain.total
    note = next(line for line in noted.lines if line.label == "Driving (gas and wear)").note
    # 600 miles / 25 mpg x 3.00 + 400 miles / 25 mpg x 3.50
    assert "On gas alone this drive would cost about $128.00, at 25 mpg" in note
    assert "On gas alone" not in next(l for l in plain.lines if l.label == "Driving (gas and wear)").note


@pytest.mark.parametrize("change", ["no_source", "bad_mpg", "missing_region_price"])
def test_gas_alone_says_nothing_when_anything_is_missing(change):
    rows = full_rows()
    mpg = {"value": 25, "source_url": "https://maker.example.com/own"}
    if change == "no_source":
        mpg = {"value": 25}
    if change == "bad_mpg":
        mpg = {"value": 0, "source_url": "https://maker.example.com/own"}
    if change == "missing_region_price":
        rows = [r for r in rows if r["details"].get("region") != "midwest"]
    r = find(cost_model.build_all(settings_with(own_vehicle_mpg=mpg), rows, today=TODAY), "own_vehicle")
    assert all("On gas alone" not in line.note for line in r.lines)


# ---- Security gate, Phases 2 and 3 ----

def test_a_figure_saved_with_the_wrong_unit_is_never_multiplied():
    rows = [r for r in full_rows() if r["cost_item"] != "port_parking"]
    rows.append(row("shared", "port_parking", 160, vendor="Example Port", unit="total"))
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "own_vehicle")
    assert not r.complete and "Parking at the destination" in r.missing


def test_a_rate_is_never_read_as_a_whole_price():
    rows = [r for r in full_rows() if r["cost_item"] != "bag_fees"]
    rows.append(row("fly", "bag_fees", 35, unit="per_day"))
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "fly")
    assert not r.complete and "Checked bags" in r.missing


def test_an_old_feed_price_is_flagged_then_dropped():
    s = settings_with()
    flagged = find(cost_model.build_all(s, full_rows(), today=date(2027, 6, 15)), "fly")    # 5 days old
    air = next(line for line in flagged.lines if line.label == "Airfare")
    assert flagged.complete and air.stale and air.stale_after == 1
    dropped = find(cost_model.build_all(s, full_rows(), today=date(2027, 6, 20)), "fly")    # 10 days old
    assert not dropped.complete and "Airfare" in dropped.missing
    fresh = [dict(r, collected_at="2027-06-14T12:00:00+00:00") if r["cost_item"] == "airfare" else r for r in full_rows()]
    line = next(l for l in find(cost_model.build_all(s, fresh, today=TODAY), "fly").lines if l.label == "Airfare")
    assert not line.stale


def test_a_correction_saved_later_wins_even_if_dated_earlier():
    rows = [r for r in full_rows() if r["cost_item"] != "bag_fees"]
    typo = dict(row("fly", "bag_fees", 14, read_on="2027-06-12"), run_id="hand-a", collected_at="2027-06-12T09:00:00+00:00")
    fix = dict(row("fly", "bag_fees", 140, read_on="2027-06-11"), run_id="hand-b", collected_at="2027-06-12T10:00:00+00:00")
    r = find(cost_model.build_all(settings_with(), rows + [fix, typo], today=TODAY), "fly")
    assert next(line for line in r.lines if line.label == "Checked bags").amount == 140


def test_a_vendors_name_is_matched_whatever_its_capitals_or_spacing():
    rows = [r for r in full_rows() if r["cost_item"] != "bag_fees"]
    old = dict(row("fly", "bag_fees", 14, vendor="example  vendor", read_on="2027-03-01"), run_id="hand-a")
    new = dict(row("fly", "bag_fees", 140, vendor="Example Vendor", read_on="2027-06-10"), run_id="hand-b")
    r = find(cost_model.build_all(settings_with(), rows + [old, new], today=TODAY), "fly")
    assert next(line for line in r.lines if line.label == "Checked bags").amount == 140


def test_a_withdrawn_figure_stops_counting():
    rows = [r for r in full_rows() if r["cost_item"] != "bag_fees"]
    wrong = dict(row("fly", "bag_fees", 14), run_id="hand-a", collected_at="2027-06-10T09:00:00+00:00")
    taken_back = dict(row("fly", "bag_fees", 14, withdrawn=True), run_id="hand-b", collected_at="2027-06-10T10:00:00+00:00")
    r = find(cost_model.build_all(settings_with(), rows + [wrong, taken_back], today=TODAY), "fly")
    assert not r.complete and "Checked bags" in r.missing


def test_a_price_for_fewer_people_never_stands_in_for_the_party():
    rows = [r for r in full_rows() if r["cost_item"] != "hotel_stay"]
    rows.append(row("fly", "hotel_stay", 90, vendor="Example Inn", read_by="feed", check_in="2028-03-11", travelers=1))
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "fly")
    assert not r.complete and "Hotel night for 4 travelers" in r.missing
    # A cheaper fare for one person does not hide the party's real fare.
    rows = full_rows() + [row("fly", "airfare", 300, vendor="Example Air", read_by="feed", travelers=1)]
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "fly")
    assert next(line for line in r.lines if line.label == "Airfare").amount == 1200


def test_a_vehicle_too_small_for_the_group_has_no_total():
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    raw["trip"]["travelers"] = 9
    raw["assumptions"].update(settings_with().assumptions)
    s = parse_settings(raw)
    rows = [dict(r, travelers=9) for r in full_rows()]
    results = cost_model.build_all(s, rows, today=TODAY)
    mini = find(results, "rental_van_round_trip", "minivan")
    assert mini.total is None and mini.missing == ["Seats (this size carries 7; the group is 9)"]
    assert find(results, "rental_van_round_trip", "12_passenger").complete


def test_the_second_family_counts_toward_the_seats():
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    raw["trip"]["travelers"] = 8
    raw["shared_van"] = {"enabled": True, "extra_travelers": 6}
    raw["assumptions"].update(settings_with().assumptions)
    s = parse_settings(raw)
    rows = [dict(r, travelers=8) for r in full_rows()]
    twelve = find(cost_model.build_all(s, rows, friends=True, today=TODAY), "rental_van_round_trip", "12_passenger")
    assert twelve.total is None and "the group is 14" in twelve.missing[0]
    assert find(cost_model.build_all(s, rows, friends=False, today=TODAY), "rental_van_round_trip", "12_passenger").complete


# ---- Re-test findings ----

def _bags(*extra):
    rows = [r for r in full_rows() if r["cost_item"] != "bag_fees"] + list(extra)
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "fly")
    return [line.amount for line in r.lines if line.label == "Checked bags"], r.missing


def test_a_withdrawn_row_is_never_itself_counted():
    gone = dict(row("fly", "bag_fees", 5, withdrawn=True), run_id="hand-a")
    right = dict(row("fly", "bag_fees", 140), run_id="hand-a")
    assert _bags(gone, right)[0] == [140]          # withdraw the wrong one, then give the right one
    first = dict(row("fly", "bag_fees", 140), run_id="hand-b")
    last = dict(row("fly", "bag_fees", 5, withdrawn=True), run_id="hand-b")
    amounts, missing = _bags(first, last)          # the withdrawal is the newest: nothing counts
    assert amounts == [] and "Checked bags" in missing


@pytest.mark.parametrize("mark", [True, "true", 1, "yes"])
def test_any_withdrawn_mark_takes_the_figure_back(mark):
    old = dict(row("fly", "bag_fees", 140), run_id="hand-a", collected_at="2027-06-10T09:00:00+00:00")
    back = dict(row("fly", "bag_fees", 140, withdrawn=mark), run_id="hand-b", collected_at="2027-06-10T10:00:00+00:00")
    amounts, missing = _bags(old, back)
    assert amounts == [] and "Checked bags" in missing


def test_a_newer_save_replaces_the_old_one_even_if_it_then_fails_a_check():
    old = dict(row("fly", "bag_fees", 140), run_id="hand-a", collected_at="2027-06-10T09:00:00+00:00")
    for newer in (row("fly", "bag_fees", 150, travelers=2), row("fly", "bag_fees", 150, unit="per_day"),
                  row("fly", "bag_fees", 150, url="https://ok.example.com@evil.example/")):
        newer = dict(newer, run_id="hand-b", collected_at="2027-06-10T10:00:00+00:00")
        amounts, missing = _bags(old, newer)
        assert amounts == [], newer                 # the old 140 does not live on
        assert any(m.startswith("Checked bags") for m in missing)


def test_a_withdrawal_works_whatever_unit_or_party_it_is_saved_with():
    rows = [r for r in full_rows()]
    back = dict(row("shared", "gas_price", 3.0, vendor="Example Energy Office", region="midwest", unit="total",
                    withdrawn=True, travelers=1), run_id="hand-z", collected_at="2027-06-11T10:00:00+00:00")
    r = find(cost_model.build_all(settings_with(), rows + [back], today=TODAY), "rental_van_round_trip", "minivan")
    assert not r.complete and "Gas, Midwest" in r.missing


def test_a_feed_row_cannot_claim_a_later_day_than_it_was_saved():
    rows = [r for r in full_rows() if r["cost_item"] != "airfare"]
    liar = row("fly", "airfare", 1, vendor="Example Air", read_by="feed")
    liar["details"]["read_on"] = "2031-01-01"
    real = dict(row("fly", "airfare", 1300, vendor="Example Air", read_by="feed"), collected_at="2027-06-14T12:00:00+00:00")
    r = find(cost_model.build_all(settings_with(), rows + [liar, real], today=TODAY), "fly")
    assert next(line for line in r.lines if line.label == "Airfare").amount == 1300


BAD_PRICES = [True, "1_000", "140", 10**400, None, float("inf"), float("nan"), 0, -5, 100_000, 1e308]


@pytest.mark.parametrize("price", BAD_PRICES)
def test_a_price_that_cannot_be_used_is_never_counted(price):
    # Saved alongside a good price from another vendor: the good one counts, the bad one never.
    bad = dict(row("fly", "bag_fees", 140, vendor="Sample Bags"), price=price, run_id="hand-b")
    good = dict(row("fly", "bag_fees", 150), run_id="hand-a")
    assert _bags(good, bad)[0] == [150]
    # By itself it is not a price at all.
    amounts, missing = _bags(bad)
    assert amounts == [] and "Checked bags" in missing


# ---- Third review findings ----

@pytest.mark.parametrize("price", BAD_PRICES)
@pytest.mark.parametrize("withdrawn", [None, True])
def test_a_newer_save_with_a_bad_price_still_replaces_the_old_one(price, withdrawn):
    """A correction or a withdrawal must not be thrown away for having a bad price.

    If it were, the older figure it was meant to replace would quietly count again.
    """
    old = dict(row("fly", "bag_fees", 140), run_id="hand-a", collected_at="2027-06-10T09:00:00+00:00")
    extra = {} if withdrawn is None else {"withdrawn": withdrawn}
    newer = dict(row("fly", "bag_fees", 140, **extra), price=price, run_id="hand-b",
                 collected_at="2027-06-11T10:00:00+00:00")
    amounts, missing = _bags(old, newer)
    assert amounts == [], price                 # the old 140 does not live on
    assert any(m.startswith("Checked bags") for m in missing)


def test_an_older_save_with_a_bad_price_does_not_hide_a_newer_good_one():
    old = dict(row("fly", "bag_fees", 140), price=None, run_id="hand-a", collected_at="2027-06-10T09:00:00+00:00")
    newer = dict(row("fly", "bag_fees", 150), run_id="hand-b", collected_at="2027-06-11T10:00:00+00:00")
    assert _bags(old, newer)[0] == [150]


def test_a_bad_newest_feed_reading_does_not_bring_back_an_older_fare():
    rows = [r for r in full_rows() if r["cost_item"] != "airfare"]
    old = dict(row("fly", "airfare", 1200, vendor="Example Air", read_by="feed"),
               collected_at="2027-06-13T12:00:00+00:00")
    bad = dict(row("fly", "airfare", 1200, vendor="Example Air", read_by="feed"), price=None,
               collected_at="2027-06-14T12:00:00+00:00")
    r = find(cost_model.build_all(settings_with(), rows + [old, bad], today=TODAY), "fly")
    assert not r.complete and any(m.startswith("Airfare") for m in r.missing)


@pytest.mark.parametrize("read_by", ["feed", "Person", "person ", None])
def test_a_withdrawn_row_never_counts_whoever_saved_it(read_by):
    """The withdrawn mark used to be honoured only on rows a person saved."""
    gone = row("fly", "bag_fees", 5, withdrawn=True)
    if read_by is None:
        gone["details"].pop("read_by")
    else:
        gone["details"]["read_by"] = read_by
    amounts, missing = _bags(gone)
    assert amounts == [] and "Checked bags" in missing


@pytest.mark.parametrize("mark", [0, 0.0, "", [], {}, "false", "no"])
def test_only_a_plain_false_or_nothing_means_not_withdrawn(mark):
    back = row("fly", "bag_fees", 5, withdrawn=mark)
    amounts, missing = _bags(back)
    assert amounts == [] and "Checked bags" in missing


def test_a_plain_false_mark_is_an_ordinary_price():
    assert _bags(row("fly", "bag_fees", 140, withdrawn=False))[0] == [140]


def test_usable_rows_never_hands_back_a_marked_row():
    bad = dict(row("fly", "bag_fees", 140), price="140")
    kept = cost_model.usable_rows([bad, row("fly", "bag_fees", 150)], LABEL)
    assert [r["price"] for r in kept] == [150]
    marked = cost_model.checked_rows([bad], LABEL)
    assert len(marked) == 1 and marked[0][cost_model.UNUSABLE] and marked[0]["price"] is None


@pytest.mark.parametrize("link", ["https://[::ffff:1.2.3.4]/x", "https://www.example.com/a[b]", "https://[www.example.com]/"])
def test_a_link_with_square_brackets_is_refused(link):
    assert cost_model.safe_link(link) == "" and cost_model.site_link(link) == ""


def test_a_stored_toll_link_shows_only_the_site():
    rows = [r for r in full_rows() if r["cost_item"] != "tolls"]
    rows.append(row("shared", "tolls", 45, url="https://tolls.example.com/calc?from=MADEUPSTART&to=MADEUPEND"))
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "own_vehicle")
    assert next(line for line in r.lines if line.label == "Tolls").link == "https://tolls.example.com/"


def test_the_friends_split_needs_the_second_groups_size():
    s = settings_with()
    s.shared_van.clear(); s.shared_van.update({"enabled": True})      # as if a check had been skipped
    r = find(cost_model.build_all(s, full_rows(), friends=True, today=TODAY), "rental_van_round_trip", "12_passenger")
    assert r.total is None and r.missing == ["Seats (the second group's size is not set)"]


def test_a_gas_line_reads_cleanly_and_keeps_its_source_as_a_link_not_text():
    """The note is for a person: region names capitalised, gallons to one decimal, the price as published."""
    rows = [r for r in full_rows() if not (r["cost_item"] == "gas_price" and r["details"].get("region") == "midwest")]
    rows.append(row("shared", "gas_price", 3.409, vendor="Example Energy Office", unit="per_gallon", region="midwest"))
    settings = settings_with(van_mpg={"minivan": {"value": 28, "source_url": "https://maker.example.com/mv"}})
    r = find(cost_model.build_all(settings, rows, today=TODAY), "rental_van_round_trip", "minivan")
    gas = {line.label: line for line in r.lines if line.label.startswith("Gas, ")}
    assert set(gas) == {"Gas, Midwest", "Gas, Rocky Mountain"}
    line = gas["Gas, Midwest"]
    assert line.note == "Gallons: 21.4 at $3.409. 600 miles at 28 mpg."
    assert "http" not in line.note and line.note_link == "https://maker.example.com/mv"
    # Only the text is rounded. The amount comes from the exact gallons and the exact price.
    assert line.amount == round(600 / 28 * 3.409, 2)
    assert gas["Gas, Rocky Mountain"].note.startswith("Gallons: 14.3 at $3.50.")


def test_the_gas_alone_note_carries_no_web_address():
    settings = settings_with(own_vehicle_mpg={"value": 20, "source_url": "https://maker.example.com/own"})
    r = find(cost_model.build_all(settings, full_rows(), today=TODAY), "own_vehicle", None)
    line = next(l for l in r.lines if l.label == "Driving (gas and wear)")
    assert "On gas alone" in line.note and "http" not in line.note
    assert line.note_link == "https://maker.example.com/own"


# ---- The bar for a hotel worth counting ----

def _hotel_rows(*hotels):
    return [r for r in full_rows() if r["cost_item"] != "hotel_stay"] + [
        row("fly", "hotel_stay", price, vendor=name, read_by="feed", check_in="2028-03-11", **extra)
        for name, price, extra in hotels]


def _hotel_line(rows, **assumptions):
    r = find(cost_model.build_all(settings_with(**assumptions), rows, today=TODAY), "fly")
    return next((line for line in r.lines if line.label == "Hotel night"), None), r.missing


def test_the_cheapest_hotel_is_the_cheapest_one_at_or_above_the_bar():
    rows = _hotel_rows(("Sample Motel", 90, {"stars": 3, "rating": 3.6}),
                       ("Example Inn", 150, {"stars": 3, "rating": 4.2}),
                       ("Example Grand", 210, {"stars": 4, "rating": 4.6}))
    line, _ = _hotel_line(rows)                    # the example settings ask for 3 stars and 4.0
    assert line.vendor == "Example Inn" and line.amount == 150
    assert line.note.startswith("3-star hotel, guest rating 4.2 of 5.")
    assert "at or above 3 stars and a guest rating of 4.0" in line.note
    # With a lower bar the cheaper hotel counts.
    line, _ = _hotel_line(rows, hotel_min_rating=3.5)
    assert line.vendor == "Sample Motel" and line.amount == 90


def test_a_hotel_exactly_on_the_bar_counts():
    line, _ = _hotel_line(_hotel_rows(("Example Inn", 150, {"rating": 4.0})))
    assert line.amount == 150


@pytest.mark.parametrize("rating", [None, "4.5", True, 9, -1, float("nan")])
def test_a_hotel_with_no_usable_rating_does_not_count_when_a_rating_is_asked_for(rating):
    line, missing = _hotel_line(_hotel_rows(("Sample Motel", 90, {"rating": rating})))
    assert line is None
    assert "Hotel night (no hotel in the latest search met your bar of 3 stars and a guest rating of 4.0)" in missing


def test_a_hotel_with_too_few_stars_on_record_does_not_count():
    line, missing = _hotel_line(_hotel_rows(("Sample Motel", 90, {"stars": 2, "rating": 4.8})))
    assert line is None and any(m.startswith("Hotel night (no hotel") for m in missing)


def test_with_no_bar_set_every_hotel_counts_and_no_bar_is_named():
    s = settings_with()
    s.assumptions.pop("hotel_min_rating")
    s.assumptions.pop("hotel_min_stars")
    r = find(cost_model.build_all(s, _hotel_rows(("Sample Motel", 90, {"stars": None, "rating": None})), today=TODAY), "fly")
    line = next(line for line in r.lines if line.label == "Hotel night")
    assert line.amount == 90 and "bar" not in line.note and "at or above" not in line.note


def test_the_bar_applies_to_every_option_that_needs_a_hotel():
    rows = _hotel_rows(("Sample Motel", 90, {"rating": 3.0}))
    for r in cost_model.build_all(settings_with(), rows, today=TODAY):
        if r.option in ("fly", "auto_train", "rental_van_one_way"):
            assert not r.complete and any(m.startswith("Hotel night (no hotel") for m in r.missing), r.option


@pytest.mark.parametrize("bad", [0, -1, 5.5, "4", True])
def test_a_rating_bar_that_makes_no_sense_is_refused(bad):
    raw = yaml.safe_load(EXAMPLE.read_text())
    raw["assumptions"]["hotel_min_rating"] = bad
    with pytest.raises(ConfigError, match="hotel_min_rating"):
        parse_settings(raw)


# ---- Checked bags priced per airline, meal budget, hotel choices (all MADE UP) ----

def _bag_rows(fares, fees):
    """Fly rows with the given fares (vendor, price) and bag fees (vendor, per bag)."""
    rows = [r for r in full_rows() if r["cost_item"] not in ("airfare", "bag_fees")]
    for vendor, price in fares:
        rows.append(row("fly", "airfare", price, vendor=vendor, read_by="feed", trip_type="Round trip",
                        url="https://www.google.com/travel/flights?tfs=MADEUP"))
    for vendor, fee in fees:
        rows.append(row("shared", "bag_fee", fee, vendor=vendor, unit="per_bag",
                        url=f"https://{vendor.lower().replace(' ', '')}.example.com/bags"))
    return rows


def test_bags_are_priced_with_the_fares_own_airline():
    s = settings_with(checked_bags_per_traveler=1)
    r = find(cost_model.build_all(s, _bag_rows([("Example Air", 1200)], [("Example Air", 40)]), today=TODAY), "fly")
    bags = next(l for l in r.lines if l.label == "Checked bags")
    # 1 bag x 4 travelers x 2 flights = 8 bags at $40.
    assert bags.amount == 320
    assert "8 bags at $40" in bags.note
    assert bags.published


def test_cheapest_fare_plus_bags_wins_over_cheapest_fare():
    s = settings_with(checked_bags_per_traveler=1)
    rows = _bag_rows([("Example Air", 1200), ("Sample Air", 1250)], [("Example Air", 50), ("Sample Air", 0.01)])
    r = find(cost_model.build_all(s, rows, today=TODAY), "fly")
    fare = next(l for l in r.lines if l.label == "Airfare")
    assert fare.vendor == "Sample Air"


def test_a_fare_with_no_bag_fee_on_file_is_left_out():
    s = settings_with(checked_bags_per_traveler=1)
    rows = _bag_rows([("Example Air", 900), ("Sample Air", 1200)], [("Sample Air", 40)])
    r = find(cost_model.build_all(s, rows, today=TODAY), "fly")
    assert next(l for l in r.lines if l.label == "Airfare").vendor == "Sample Air"


def test_no_bag_fee_for_any_airline_leaves_bags_missing():
    s = settings_with(checked_bags_per_traveler=1)
    r = find(cost_model.build_all(s, _bag_rows([("Example Air", 900)], []), today=TODAY), "fly")
    assert r.total is None
    assert any("no published bag fee on file for Example Air" in m for m in r.missing)


def test_zero_bags_needs_no_fee():
    s = settings_with(checked_bags_per_traveler=0)
    r = find(cost_model.build_all(s, _bag_rows([("Example Air", 900)], []), today=TODAY), "fly")
    assert not any(l.label == "Checked bags" for l in r.lines)
    assert not any("bag" in m.lower() for m in r.missing)


def test_airfare_links_the_exact_flight_search():
    s = settings_with(checked_bags_per_traveler=1)
    r = find(cost_model.build_all(s, _bag_rows([("Example Air", 900)], [("Example Air", 40)]), today=TODAY), "fly")
    assert next(l for l in r.lines if l.label == "Airfare").link == "https://www.google.com/travel/flights?tfs=MADEUP"


def test_meal_budget_replaces_the_allowance_and_is_labelled_as_the_owners():
    s = settings_with(meal_budget={"fly": 300})
    r = find(cost_model.build_all(s, full_rows(), today=TODAY), "fly")
    meals = next(l for l in r.lines if l.label == "Meals")
    assert meals.amount == 300
    assert "not a published rate" in meals.note
    # Other options still use the published allowance.
    own = find(cost_model.build_all(s, full_rows(), today=TODAY), "own_vehicle")
    assert "travelers ×" in next(l for l in own.lines if l.label == "Meals").note


def test_hotel_links_its_own_page_and_lists_other_good_hotels():
    rows = [r for r in full_rows() if r["cost_item"] != "hotel_stay"]
    for name, price in (("Example Inn", 180), ("Sample Lodge", 190), ("Made Up Suites", 200), ("Fourth Hotel", 210)):
        rows.append(row("fly", "hotel_stay", price, vendor=name, read_by="feed", check_in="2028-03-11",
                        url="https://www.google.com/travel/search?q=MADEUP",
                        hotel_url=f"https://{name.lower().replace(' ', '')}.example.com/stay?utm_source=x"))
    r = find(cost_model.build_all(settings_with(), rows, today=TODAY), "fly")
    hotel = next(l for l in r.lines if l.label == "Hotel night")
    assert hotel.link == "https://exampleinn.example.com/stay"
    assert [o[0] for o in hotel.others] == ["Sample Lodge", "Made Up Suites"]
    assert hotel.others[0][2] == "https://samplelodge.example.com/stay"
