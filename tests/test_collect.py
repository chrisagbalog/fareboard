from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest
import yaml

from fareboard import collect, storage
from fareboard.collectors import flights, hotels
from fareboard.config import ConfigError, parse_settings
from tests.test_flights import SAMPLE as FLIGHTS
from tests.test_hotels import SAMPLE as HOTELS

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "trip.example.yaml"
EXAMPLE_TEXT = EXAMPLE.read_text(encoding="utf-8")
# The example trip's event is on 2028-03-12. These are days well before it.
A_MONDAY = date(2027, 6, 7)
A_TUESDAY = date(2027, 6, 8)


@pytest.fixture
def raw():
    return yaml.safe_load(EXAMPLE_TEXT)


@pytest.fixture
def world(monkeypatch):
    """Fake feed and database that record what was asked of them."""
    seen = {"searches": [], "saved": None}

    def fake_search(params, timeout=60):
        seen["searches"].append(params)
        return HOTELS if params["engine"] == "google_hotels" else FLIGHTS

    def fake_save(rows):
        for row in rows:
            storage.check_row(row)
        seen["saved"] = rows
        return rows

    monkeypatch.setattr(flights, "search", fake_search)
    monkeypatch.setattr(storage, "save", fake_save)
    return seen


def test_no_settings_means_nothing_is_searched(monkeypatch, world, capsys):
    monkeypatch.delenv(collect.SETTINGS_ENV, raising=False)
    assert collect.main([]) == 0
    assert world["searches"] == [] and world["saved"] is None
    assert "No trip settings found" in capsys.readouterr().out


def test_settings_come_from_the_secret(monkeypatch, world):
    monkeypatch.setenv(collect.SETTINGS_ENV, EXAMPLE_TEXT)
    monkeypatch.setattr(collect, "run", lambda settings, hotels_mode: 0 if settings.trip.travelers == 4 else 1)
    assert collect.main([]) == 0


def test_a_weekday_run_reads_flights_only(raw, world):
    assert collect.run(parse_settings(raw), today=A_TUESDAY) == 0
    assert [p["engine"] for p in world["searches"]] == ["google_flights"]
    assert {row["cost_item"] for row in world["saved"]} == {"airfare"}


def test_the_weekly_run_also_reads_hotels(raw, world):
    assert collect.run(parse_settings(raw), today=A_MONDAY) == 0
    assert [p["engine"] for p in world["searches"]] == ["google_flights", "google_hotels"]
    assert {row["cost_item"] for row in world["saved"]} == {"airfare", "hotel_stay"}
    hotel = world["searches"][1]
    # The example trip flies in one day early, so the stay is the night before.
    assert hotel["check_in_date"] == "2028-03-11" and hotel["check_out_date"] == "2028-03-12"
    assert hotel["adults"] == "4" and hotel["hotel_class"] == "3,4,5"


def test_hotels_can_be_forced_or_skipped(raw, world):
    collect.run(parse_settings(raw), hotels_mode="always", today=A_TUESDAY)
    assert len(world["searches"]) == 2
    world["searches"].clear()
    collect.run(parse_settings(raw), hotels_mode="never", today=A_MONDAY)
    assert len(world["searches"]) == 1


def test_one_flight_search_per_home_airport_for_the_whole_group(raw, world):
    raw["options"]["fly"]["home_airports"] = ["AAA", "CCC"]
    collect.run(parse_settings(raw), today=A_TUESDAY)
    assert [p["departure_id"] for p in world["searches"]] == ["AAA", "CCC"]
    first = world["searches"][0]
    assert first["adults"] == "4" and first["stops"] == "1"
    assert first["outbound_date"] == "2028-03-11" and first["return_date"] == "2028-03-19"


def test_a_run_never_spends_more_than_the_cap(raw, world):
    raw["options"]["fly"]["home_airports"] = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG", "HHH"]
    collect.run(parse_settings(raw), hotels_mode="always", today=A_TUESDAY)
    assert len(world["searches"]) == collect.MAX_SEARCHES_PER_RUN


def test_only_the_cheapest_few_results_are_kept(raw, world, monkeypatch):
    monkeypatch.setattr(collect, "ROWS_KEPT_PER_SEARCH", 1)
    collect.run(parse_settings(raw), today=A_TUESDAY)
    assert [row["price"] for row in world["saved"]] == [180]


def test_fares_not_on_sale_yet_is_no_data_not_a_failure(raw, world, monkeypatch, capsys):
    monkeypatch.setattr(flights, "search", lambda params, timeout=60: {"error": "too far in the future"})
    assert collect.run(parse_settings(raw), today=A_TUESDAY) == 0
    assert world["saved"] == []
    out = capsys.readouterr().out
    assert "No prices available today" in out and "too far" not in out


def test_a_broken_source_fails_the_run_but_keeps_what_was_read(raw, world, monkeypatch):
    def flaky(params, timeout=60):
        if params["engine"] == "google_hotels":
            raise flights.FlightSourceError("The feed answered with HTTP 500.")
        return FLIGHTS

    monkeypatch.setattr(flights, "search", flaky)
    assert collect.run(parse_settings(raw), today=A_MONDAY) == 1
    assert {row["cost_item"] for row in world["saved"]} == {"airfare"}


def test_a_database_fault_fails_the_run(raw, world, monkeypatch):
    def down(rows):
        raise storage.StorageError("The database answered with HTTP 503.")

    monkeypatch.setattr(storage, "save", down)
    assert collect.run(parse_settings(raw), today=A_TUESDAY) == 1


def test_nothing_is_searched_once_the_trip_has_started(raw, world):
    assert collect.run(parse_settings(raw), hotels_mode="always", today=date(2028, 3, 11)) == 0
    assert world["searches"] == []


def test_the_public_log_never_repeats_the_trip(raw, world, capsys):
    """Run logs are public. Nothing from the settings or the prices may appear."""
    raw["trip"]["label"] = "Zzyzx family reunion"
    raw["trip"]["destination"] = "Quuxville Harbor"
    raw["options"]["fly"]["home_airports"] = ["QQQ"]
    raw["options"]["fly"]["destination_airports"] = ["XQZ"]
    collect.run(parse_settings(raw), hotels_mode="always", today=A_TUESDAY)
    out = capsys.readouterr().out
    for private in ("Zzyzx", "Quuxville", "QQQ", "XQZ", "2028", "180", "240", "119", "150", "Sample", "Example"):
        assert private not in out, private
    assert "prices saved" in out


def test_bad_settings_in_the_secret_are_reported_without_quoting_them(monkeypatch, world, capsys):
    monkeypatch.setenv(collect.SETTINGS_ENV, EXAMPLE_TEXT.replace("2028-03-12T11:00", "Quuxday"))
    assert collect.main([]) == 1
    out = capsys.readouterr().out
    assert "failed a check" in out and "Quuxday" not in out
    assert world["searches"] == []


def test_settings_that_are_not_yaml_are_reported_without_quoting_them(monkeypatch, world, capsys):
    monkeypatch.setenv(collect.SETTINGS_ENV, "trip: [Quuxville\n  label: {")
    assert collect.main([]) == 1
    assert "Quuxville" not in capsys.readouterr().out


def test_local_runs_show_the_full_settings_message(tmp_path, world, capsys):
    assert collect.main(["--config", str(tmp_path / "trip.yaml")]) == 1
    assert "trip.example.yaml" in capsys.readouterr().out


@pytest.mark.parametrize(
    "key, value",
    [("hotel_children_ages", "6"), ("hotel_adults", 0), ("hotel_adults", True)],
)
def test_bad_hotel_guest_settings_are_rejected(raw, key, value):
    raw["assumptions"][key] = value
    with pytest.raises(ConfigError):
        collect.hotel_guests(parse_settings(raw))


def test_children_come_out_of_the_adult_count_by_default(raw):
    raw["assumptions"]["hotel_children_ages"] = [6, 9]
    assert collect.hotel_guests(parse_settings(raw)) == (2, [6, 9])


def test_arrive_days_early_must_be_sane(raw):
    raw["options"]["fly"]["arrive_days_early"] = 30
    with pytest.raises(ConfigError):
        collect.trip_dates(parse_settings(raw), "fly")


def test_named_hotels_are_searched_one_each_and_matched_by_name(raw, world):
    raw["assumptions"]["hotel_names"] = ["Sample Suites Example City", "Hotel That Is Not There"]
    assert collect.run(parse_settings(raw), today=A_MONDAY) == 0
    hotel_searches = [p for p in world["searches"] if p["engine"] == "google_hotels"]
    assert [p["q"] for p in hotel_searches[1:]] == ["Sample Suites Example City", "Hotel That Is Not There"]
    # The person chose these hotels, so the star filter is not applied to them.
    assert "hotel_class" in hotel_searches[0] and "hotel_class" not in hotel_searches[1]
    named = [row for row in world["saved"] if row["details"].get("requested_hotel")]
    # Only the hotel that was found by name is saved. The other is never
    # replaced by a different hotel's price.
    assert [(row["vendor"], row["details"]["requested_hotel"]) for row in named] == [
        ("Sample Suites", "Sample Suites Example City")
    ]


def test_named_hotels_follow_the_weekly_hotel_schedule(raw, world):
    raw["assumptions"]["hotel_names"] = ["Sample Suites Example City"]
    collect.run(parse_settings(raw), today=A_TUESDAY)
    assert [p["engine"] for p in world["searches"]] == ["google_flights"]


def test_named_hotels_stay_out_of_the_public_log(raw, world, capsys):
    raw["assumptions"]["hotel_names"] = ["Sample Suites Quuxville"]
    collect.run(parse_settings(raw), hotels_mode="always", today=A_TUESDAY)
    out = capsys.readouterr().out
    assert "named hotels source" in out
    for private in ("Sample", "Quuxville", "150"):
        assert private not in out


@pytest.mark.parametrize("value", ["Sample Suites", ["a", "b", "c", "d"], ["abc"], [42], ["x" * 121]])
def test_bad_named_hotel_settings_are_rejected(raw, value):
    raw["assumptions"]["hotel_names"] = value
    with pytest.raises(ConfigError):
        collect.named_hotels(parse_settings(raw))


def test_the_log_says_why_a_source_had_nothing_in_fixed_words(raw, world, monkeypatch, capsys):
    monkeypatch.setattr(flights, "search", lambda params, timeout=60: {"error": "Nothing for Quuxville on 2028-03-11"})
    collect.run(parse_settings(raw), hotels_mode="always", today=A_TUESDAY)
    out = capsys.readouterr().out
    assert out.count(collect.SAID_NOTHING) == 2          # flights and hotels
    assert "Quuxville" not in out and "2028" not in out   # the feed's own words never appear


def test_results_that_all_fail_the_checks_are_counted(raw, world, monkeypatch, capsys):
    unpriced = {
        "search_metadata": HOTELS["search_metadata"],
        "properties": [{"type": "hotel", "name": "No Rate Yet Inn"}, {"type": "hotel", "name": "Also No Rate"}],
    }

    def fake(params, timeout=60):
        return unpriced if params["engine"] == "google_hotels" else FLIGHTS

    monkeypatch.setattr(flights, "search", fake)
    assert collect.run(parse_settings(raw), hotels_mode="always", today=A_TUESDAY) == 0
    out = capsys.readouterr().out
    assert "2 results came back but none passed the checks" in out
    assert "No Rate" not in out


def test_an_empty_answer_is_named_as_empty(raw, world, monkeypatch, capsys):
    empty = {"search_metadata": HOTELS["search_metadata"], "properties": []}
    monkeypatch.setattr(
        flights, "search", lambda p, timeout=60: empty if p["engine"] == "google_hotels" else FLIGHTS
    )
    collect.run(parse_settings(raw), hotels_mode="always", today=A_TUESDAY)
    assert collect.EMPTY in capsys.readouterr().out


def test_a_missing_named_hotel_is_counted_not_named(raw, world, capsys):
    raw["assumptions"]["hotel_names"] = ["Sample Suites Example City", "Hotel That Is Not There"]
    collect.run(parse_settings(raw), hotels_mode="always", today=A_TUESDAY)
    out = capsys.readouterr().out
    assert "1 of 2 named hotels had no matching price" in out
    assert "Not There" not in out
