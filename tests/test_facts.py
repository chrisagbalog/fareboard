"""Tests for the record of each option. Every row, name and place here is MADE UP."""

from datetime import date, timedelta

from fareboard import cost_model, facts
from tests.test_cost_model import TODAY, full_rows, row, settings_with
from tests.test_page import settings, spread


def find(found, option, size=None):
    return next(f for f in found if f.option == option and f.vehicle_size == size)


def test_with_no_prices_every_option_has_an_empty_record():
    found = facts.build_facts(settings(), [], False, TODAY)
    assert found
    for f in found:
        assert f.total is None and f.days_tracked == 0 and f.readings == 0
        assert f.first_day is None and f.low is None and f.high is None
        assert f.change_7 is None and f.change_30 is None
        assert not f.at_low and not f.at_high


def test_the_record_is_the_real_daily_totals():
    first = date(2027, 6, 6)
    fly = find(facts.build_facts(settings(), spread(full_rows(), first, 10), False, TODAY), "fly")
    # The made-up airfare rises 10 a day for 10 days, from a total of 2,100.
    assert fly.days_tracked == 10 and fly.first_day == first and fly.last_day == TODAY
    assert (fly.low, fly.low_day) == (2100, first)
    assert (fly.high, fly.high_day) == (2190, TODAY)
    assert fly.total == 2190 and fly.change_7 == 70 and fly.change_30 is None
    assert (fly.moves_up, fly.moves_down) == (9, 0)
    assert fly.at_high and not fly.at_low


def test_a_total_that_never_moved_is_at_its_low_and_not_called_a_high():
    rv = find(facts.build_facts(settings(), spread(full_rows(), date(2027, 6, 6), 10), False, TODAY),
              "rental_van_round_trip", "minivan")
    assert rv.low == rv.high == rv.total and (rv.moves_up, rv.moves_down) == (0, 0)
    assert rv.at_low and not rv.at_high and rv.change_7 == 0


def test_an_earlier_day_uses_only_the_rows_that_existed_then():
    rows = spread(full_rows(), date(2027, 6, 13), 3)
    # A far cheaper fare is saved today. Yesterday's total must not change.
    rows.append({**row("fly", "airfare", 500, vendor="Example Air", read_by="feed"),
                 "collected_at": f"{TODAY.isoformat()}T13:00:00+00:00", "run_id": "made-up-late"})
    fly = find(facts.build_facts(settings(), rows, False, TODAY), "fly")
    assert fly.high_day < TODAY and fly.low_day == TODAY
    assert fly.total == fly.low and fly.moves_down == 1 and fly.at_low


def test_a_day_with_no_total_is_absent_and_never_filled_in():
    first = date(2027, 6, 6)
    rows = spread(full_rows(), first, 10)
    # Take the airfare away on the third day only: that day the option is incomplete.
    gap = first + timedelta(days=2)
    rows = [r for r in rows if not (r["cost_item"] == "airfare" and r["collected_at"].startswith(gap.isoformat()))]
    history = facts.daily_results(settings(), rows, False, TODAY)
    fly_on_gap = next(r for r in history[gap] if r.option == "fly")
    # The fare from the day before still counts on the gap day (it is one day old), so
    # the option keeps a total. Remove every earlier fare too and the day goes missing.
    assert fly_on_gap.total is not None
    rows = [r for r in rows if not (r["cost_item"] == "airfare" and r["collected_at"][:10] <= gap.isoformat())]
    fly = find(facts.build_facts(settings(), rows, False, TODAY), "fly")
    assert fly.first_day == gap + timedelta(days=1) and fly.days_tracked == 7
    # Seven days ago is the day before the first total, so there is nothing to compare with.
    assert fly.change_7 is None and fly.change_30 is None and fly.moves_up == 6


def test_readings_count_days_a_trip_price_was_read_and_not_published_figures():
    base = full_rows()
    rows = []
    for read_on in ("2027-05-25", "2027-06-01", "2027-06-08"):
        for r in base:
            d = dict(r["details"])
            if d.get("read_by") == "person":
                d["read_on"] = read_on
            rows.append({**r, "details": d, "collected_at": f"{read_on}T12:00:00+00:00", "run_id": read_on})
    # Gas alone is read again on another day. That is a published figure, not a reading.
    for r in base:
        if r["cost_item"] == "gas_price":
            rows.append({**r, "details": {**r["details"], "read_on": "2027-06-12"},
                         "collected_at": "2027-06-12T12:00:00+00:00", "run_id": "gas-only"})
    found = facts.build_facts(settings(), rows, False, TODAY)
    rv = find(found, "rental_van_round_trip", "minivan")
    assert rv.readings == 3 and rv.last_reading == date(2027, 6, 8) and rv.trip_prices == 1
    # Your own vehicle is priced from published figures only: it has no trip prices to read.
    own = find(found, "own_vehicle")
    assert own.total is not None and own.trip_prices == 0 and own.readings == 0 and own.last_reading is None


def test_days_cheapest_counts_the_days_no_other_option_was_lower():
    found = facts.build_facts(settings(), spread(full_rows(), date(2027, 6, 6), 10), False, TODAY)
    complete = [f for f in found if f.total is not None]
    best = min(complete, key=lambda f: f.total)
    assert best.days_cheapest == 10
    assert all(f.days_cheapest == 0 for f in complete if f.total > best.total)


def test_days_to_the_trip_come_from_the_day_you_must_arrive():
    s = settings()
    found = facts.build_facts(s, full_rows(), False, TODAY)
    assert {f.days_to_trip for f in found} == {(s.trip.must_arrive_by.date() - TODAY).days}


def test_lines_say_whether_they_are_published_figures():
    results = cost_model.build_all(settings_with(), full_rows(), today=TODAY)
    rv = next(r for r in results if r.option == "rental_van_round_trip" and r.vehicle_size == "minivan")
    assert any(line.published for line in rv.lines) and any(not line.published for line in rv.lines)
    own = next(r for r in results if r.option == "own_vehicle")
    assert all(line.published for line in own.lines)


def test_the_friends_setting_is_passed_through():
    family = facts.build_facts(settings(friends=True), full_rows(), False, TODAY)
    friends = facts.build_facts(settings(friends=True), full_rows(), True, TODAY)
    # A minivan holds one family, so it has no record under the friends setting.
    assert any(f.vehicle_size == "minivan" for f in family)
    assert not any(f.vehicle_size == "minivan" for f in friends)


def test_building_the_facts_prints_nothing(capsys):
    facts.build_facts(settings(), spread(full_rows(), date(2027, 6, 6), 10), False, TODAY)
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""
