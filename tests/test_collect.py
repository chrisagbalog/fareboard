from datetime import date
from pathlib import Path

import pytest
import yaml

from fareboard import collect, storage
from fareboard.collectors import flights
from fareboard.config import ConfigError, parse_settings
from tests.test_flights import SAMPLE as FLIGHTS
from tests.test_hotels import SAMPLE as HOTELS

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "trip.example.yaml"
EXAMPLE_TEXT = EXAMPLE.read_text(encoding="utf-8")
# The example trip's event is on 2028-03-12. These are days well before it.
A_MONDAY = date(2027, 6, 7)
A_TUESDAY = date(2027, 6, 8)

# The only lines a run with settings may ever print. Run logs are public.
FINISHED = "::notice title=Daily run::Finished. Details are saved privately, not in this public log.\n"
FAILED = "::error title=Daily run::Something could not be read or saved. Details are kept out of this public log.\n"
CRASHED = "::error title=Daily run::The run stopped on an unexpected fault. Details are kept out of this public log.\n"


@pytest.fixture
def raw():
    return yaml.safe_load(EXAMPLE_TEXT)


@pytest.fixture
def world(monkeypatch):
    """Fake feed and database that record what was asked of them."""
    seen = {"searches": [], "saved": [], "saves": 0, "notes": []}

    def fake_search(params, timeout=60):
        seen["searches"].append(params)
        return HOTELS if params["engine"] == "google_hotels" else FLIGHTS

    def fake_save(rows):
        for row in rows:
            storage.check_row(row)
        seen["saved"].extend(rows)
        seen["saves"] += 1
        return rows

    monkeypatch.setattr(flights, "search", fake_search)
    monkeypatch.setattr(storage, "save", fake_save)
    monkeypatch.setattr(storage, "save_notes", lambda notes: seen["notes"].extend(notes))
    return seen


def note(world, source):
    return next(n for n in world["notes"] if n["source"] == source)


def test_no_settings_means_nothing_is_searched(monkeypatch, world, capsys):
    monkeypatch.delenv(collect.SETTINGS_ENV, raising=False)
    assert collect.main([]) == 0
    assert world["searches"] == [] and world["saved"] == []
    assert "No trip settings found" in capsys.readouterr().out


def test_settings_come_from_the_secret(monkeypatch, world):
    monkeypatch.setenv(collect.SETTINGS_ENV, EXAMPLE_TEXT)
    monkeypatch.setattr(collect, "run", lambda settings, hotels_mode: 0 if settings.trip.travelers == 4 else 1)
    assert collect.main([]) == 0


def test_a_weekday_run_reads_flights_only(raw, world):
    assert collect.run(parse_settings(raw), today=A_TUESDAY) == 0
    assert [p["engine"] for p in world["searches"]] == ["google_flights"]
    assert {row["cost_item"] for row in world["saved"]} == {"airfare"}
    assert note(world, "flights")["status"] == "ok" and note(world, "flights")["prices_read"] == 2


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
    raw["options"]["fly"]["home_airports"] = ["AAA", "CCC", "AAA"]      # a repeat is searched once
    collect.run(parse_settings(raw), today=A_TUESDAY)
    assert [p["departure_id"] for p in world["searches"]] == ["AAA", "CCC"]
    first = world["searches"][0]
    assert first["adults"] == "4" and first["stops"] == "1"
    assert first["outbound_date"] == "2028-03-11" and first["return_date"] == "2028-03-19"


def test_too_many_home_airports_are_refused_before_any_search(raw, world):
    raw["options"]["fly"]["home_airports"] = ["AAA", "BBB", "CCC", "DDD", "EEE"]
    with pytest.raises(ConfigError):
        collect.run(parse_settings(raw), today=A_TUESDAY)
    assert world["searches"] == []


def test_a_run_never_spends_more_than_the_cap(raw, world, monkeypatch):
    monkeypatch.setattr(collect, "MAX_SEARCHES_PER_RUN", 3)
    raw["options"]["fly"]["home_airports"] = ["AAA", "BBB", "CCC", "DDD"]
    collect.run(parse_settings(raw), hotels_mode="always", today=A_TUESDAY)
    assert len(world["searches"]) == 3


def test_only_the_cheapest_few_results_are_kept(raw, world, monkeypatch):
    monkeypatch.setattr(collect, "ROWS_KEPT_PER_SEARCH", 1)
    collect.run(parse_settings(raw), today=A_TUESDAY)
    assert [row["price"] for row in world["saved"]] == [180]


def test_fares_not_on_sale_yet_is_no_data_not_a_failure(raw, world, monkeypatch, capsys):
    monkeypatch.setattr(flights, "search", lambda params, timeout=60: {"error": "too far in the future"})
    assert collect.run(parse_settings(raw), today=A_TUESDAY) == 0
    assert world["saved"] == []
    assert note(world, "flights")["status"] == "no data"
    assert note(world, "flights")["reason"] == collect.SAID_NOTHING     # fixed words, not the feed's
    assert capsys.readouterr().out == FINISHED


def test_a_broken_source_fails_the_run_but_keeps_what_was_read(raw, world, monkeypatch, capsys):
    def flaky(params, timeout=60):
        if params["engine"] == "google_hotels":
            raise flights.FlightSourceError("The feed answered with HTTP 500.")
        return FLIGHTS

    monkeypatch.setattr(flights, "search", flaky)
    assert collect.run(parse_settings(raw), today=A_MONDAY) == 1
    assert {row["cost_item"] for row in world["saved"]} == {"airfare"}
    assert note(world, "hotels")["status"] == "fault"
    assert capsys.readouterr().out == FAILED


def test_each_source_is_saved_before_the_next_is_read(raw, world, monkeypatch):
    # Found by the phase 1 security review: a late fault threw away flights already read.
    def crash_on_hotels(params, timeout=60):
        if params["engine"] == "google_hotels":
            raise RuntimeError("anything unexpected")
        return FLIGHTS

    monkeypatch.setattr(flights, "search", crash_on_hotels)
    assert collect.run(parse_settings(raw), today=A_MONDAY) == 1
    assert [row["cost_item"] for row in world["saved"]] == ["airfare", "airfare"]
    assert note(world, "hotels")["reason"] == "unexpected fault: RuntimeError"


def test_one_bad_row_does_not_cost_the_rest(raw, world, monkeypatch):
    real = storage.flight_row

    def one_bad(quote, run_id, label):
        row = real(quote, run_id, label)
        if row["price"] == 180:
            row["vendor"] = ""
        return row

    monkeypatch.setattr(storage, "flight_row", one_bad)
    assert collect.run(parse_settings(raw), today=A_TUESDAY) == 0
    assert [row["price"] for row in world["saved"]] == [240]
    assert "1 rows failed the storage checks" in note(world, "flights")["reason"]


def test_a_database_fault_fails_the_run(raw, world, monkeypatch, capsys):
    def down(rows):
        raise storage.StorageError("The database answered with HTTP 503.")

    monkeypatch.setattr(storage, "save", down)
    assert collect.run(parse_settings(raw), today=A_TUESDAY) == 1
    assert capsys.readouterr().out == FAILED


def test_notes_that_cannot_be_saved_fail_the_run(raw, world, monkeypatch, capsys):
    def down(notes):
        raise storage.StorageError("The database answered with HTTP 404.")

    monkeypatch.setattr(storage, "save_notes", down)
    assert collect.run(parse_settings(raw), today=A_TUESDAY) == 1
    assert capsys.readouterr().out == FAILED


def test_nothing_is_searched_once_the_trip_has_started(raw, world):
    assert collect.run(parse_settings(raw), hotels_mode="always", today=date(2028, 3, 11)) == 0
    assert world["searches"] == []
    assert note(world, "flights")["reason"] == collect.PAST


def test_the_public_log_is_the_same_line_whatever_happens(raw, world, capfd, monkeypatch):
    """Run logs are public. Before the trip, on the travel day, with prices and
    without, the log must be identical, so it cannot date the trip or show a
    place, a price or a count. Both stdout and stderr are checked."""
    raw["trip"]["label"] = "Zzyzx family reunion"
    raw["trip"]["destination"] = "Quuxville Harbor"
    raw["options"]["fly"]["home_airports"] = ["QQQ"]
    raw["options"]["fly"]["destination_airports"] = ["XQZ"]
    raw["assumptions"]["hotel_names"] = ["Sample Suites Quuxville", "Hotel That Is Not There"]
    settings = parse_settings(raw)

    outputs = []
    for today in (A_MONDAY, A_TUESDAY, date(2028, 3, 10), date(2028, 3, 11), date(2028, 3, 12), date(2029, 1, 1)):
        for mode in ("weekly", "always", "never"):
            assert collect.run(settings, hotels_mode=mode, today=today) == 0
            outputs.append(capfd.readouterr())
    monkeypatch.setattr(flights, "search", lambda params, timeout=60: {"error": "Nothing for Quuxville on 2028-03-11"})
    assert collect.run(settings, hotels_mode="always", today=A_TUESDAY) == 0
    outputs.append(capfd.readouterr())

    assert {out.out for out in outputs} == {FINISHED}
    assert {out.err for out in outputs} == {""}


def test_what_happened_goes_to_the_private_notes(raw, world):
    raw["assumptions"]["hotel_names"] = ["Sample Suites Example City", "Hotel That Is Not There"]
    collect.run(parse_settings(raw), hotels_mode="always", today=A_TUESDAY)
    assert note(world, "hotels")["prices_read"] == 2
    assert note(world, "named hotels")["reason"] == "1 of 2 named hotels had no matching price"
    assert note(world, "run")["reason"] == "4 searches used"
    assert note(world, "run")["prices_read"] == len(world["saved"]) == 5
    for one in world["notes"]:
        assert one["status"] in storage.NOTE_STATUSES and one["run_id"].startswith("daily-")


def test_results_that_all_fail_the_checks_are_counted_in_the_notes(raw, world, monkeypatch):
    unpriced = {
        "search_metadata": HOTELS["search_metadata"],
        "properties": [{"type": "hotel", "name": "No Rate Yet Inn"}, {"type": "hotel", "name": "Also No Rate"}],
    }
    monkeypatch.setattr(
        flights, "search", lambda p, timeout=60: unpriced if p["engine"] == "google_hotels" else FLIGHTS
    )
    assert collect.run(parse_settings(raw), hotels_mode="always", today=A_TUESDAY) == 0
    assert note(world, "hotels")["reason"] == "2 results came back but none passed the checks"


def test_an_empty_answer_is_named_as_empty_in_the_notes(raw, world, monkeypatch):
    empty = {"search_metadata": HOTELS["search_metadata"], "properties": []}
    monkeypatch.setattr(
        flights, "search", lambda p, timeout=60: empty if p["engine"] == "google_hotels" else FLIGHTS
    )
    collect.run(parse_settings(raw), hotels_mode="always", today=A_TUESDAY)
    assert note(world, "hotels")["reason"] == collect.EMPTY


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


def test_bad_settings_in_the_secret_are_reported_without_quoting_them(monkeypatch, world, capfd):
    monkeypatch.setenv(collect.SETTINGS_ENV, EXAMPLE_TEXT.replace("2028-03-12T11:00", "Quuxday"))
    assert collect.main([]) == 1
    seen = capfd.readouterr()
    assert "failed a check" in seen.out and "Quuxday" not in seen.out + seen.err
    assert world["searches"] == []


@pytest.mark.parametrize(
    "text",
    [
        "trip: [Quuxville\n  label: {",                                   # not YAML
        "trip:\n  must_arrive_by: 2028-02-31\n",                          # an impossible date
        "trip:\n  travelers: !!int Quuxville\n",                          # a tag the parser rejects
        "[" * 5000,                                                       # very deep nesting
        EXAMPLE_TEXT.replace("assumptions:", "assumptions: [Quuxville]\nold:"),
        EXAMPLE_TEXT.replace('home_airports: ["CMH"]', "home_airports: [123, Quuxville]"),
        EXAMPLE_TEXT.replace("options:", "options:\n  ? [Quuxville]\n  : {enabled: true}"),
    ],
)
def test_broken_settings_never_print_a_traceback_or_a_value(text, monkeypatch, world, capfd):
    """Found by the phase 1 security review: several settings faults escaped as
    crashes, and a traceback can show values from the settings."""
    monkeypatch.setenv(collect.SETTINGS_ENV, text)
    assert collect.main([]) == 1
    seen = capfd.readouterr()
    assert "Quuxville" not in seen.out + seen.err
    assert "Traceback" not in seen.out + seen.err and seen.err == ""
    assert world["searches"] == []


def test_an_unexpected_fault_prints_one_fixed_line(monkeypatch, world, capfd):
    monkeypatch.setenv(collect.SETTINGS_ENV, EXAMPLE_TEXT)

    def boom(settings, hotels_mode):
        raise RuntimeError("Quuxville 2028-03-11")

    monkeypatch.setattr(collect, "run", boom)
    assert collect.main([]) == 1
    seen = capfd.readouterr()
    assert seen.out == CRASHED and seen.err == ""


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


@pytest.mark.parametrize("value", ["Sample Suites", ["a", "b", "c", "d"], ["abc"], [42], ["x" * 121]])
def test_bad_named_hotel_settings_are_rejected(raw, value):
    raw["assumptions"]["hotel_names"] = value
    with pytest.raises(ConfigError):
        collect.named_hotels(parse_settings(raw))
