import json
from datetime import date
from pathlib import Path

import pytest

from fareboard import storage
from fareboard.collectors import flights, hotels

SAMPLE = json.loads((Path(__file__).parent / "fixtures" / "hotels_sample.json").read_text())
IN, OUT = date(2028, 3, 11), date(2028, 3, 12)


def parse():
    return hotels.parse_response(SAMPLE, IN, OUT, adults=2, children=2)


def test_build_params_with_children_and_stars():
    params = hotels.build_params("hotels near  Example Port", IN, OUT, 2, [6, 9], min_stars=3)
    assert params["engine"] == "google_hotels"
    assert params["q"] == "hotels near Example Port"
    assert params["check_in_date"] == "2028-03-11" and params["check_out_date"] == "2028-03-12"
    assert params["adults"] == "2"
    assert params["children"] == "2" and params["children_ages"] == "6,9"
    assert params["hotel_class"] == "3,4,5"
    assert params["sort_by"] == "3"
    assert "api_key" not in params


def test_build_params_without_children_or_stars_leaves_them_out():
    params = hotels.build_params("hotels near Example Port", IN, OUT, 4)
    assert "children" not in params and "children_ages" not in params
    assert "hotel_class" not in params


def test_one_star_minimum_means_no_filter():
    assert "hotel_class" not in hotels.build_params("x", IN, OUT, 1, min_stars=1)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"query": ""},
        {"query": "x" * 201},
        {"check_out": IN},
        {"adults": 0},
        {"adults": True},
        {"children_ages": [0]},
        {"children_ages": [18]},
        {"children_ages": ["6"]},
        {"min_stars": 6},
        {"min_stars": 0},
    ],
)
def test_bad_search_settings_are_rejected(kwargs):
    args = {"query": "hotels near Example Port", "check_in": IN, "check_out": OUT, "adults": 2, **kwargs}
    with pytest.raises(ValueError):
        hotels.build_params(**args)


def test_parse_keeps_valid_hotels_cheapest_first():
    result = parse()
    assert [(q.name, q.total) for q in result.quotes] == [
        ("Example Harbor Hotel", 119.0),
        ("Sample Suites", 150.0),
    ]
    suites = result.quotes[1]
    assert suites.stars == 3 and suites.rating == 4.2
    assert suites.nightly == 150.0 and suites.total_before_taxes == 128.0
    assert suites.hotel_url == "https://sample-suites.example/"
    assert suites.check_in == "2028-03-11" and suites.check_out == "2028-03-12"
    assert suites.adults == 2 and suites.children == 2


def test_parse_rejects_bad_rates_instead_of_guessing():
    # A nightly rate with no stay total, a price that is text, a price below
    # the sane range, a hotel with no name, and an entry that is not a record.
    assert parse().rejected == 5


def test_total_is_never_worked_out_from_the_nightly_rate():
    assert "Nightly Rate Only Lodge" not in [q.name for q in parse().quotes]


def test_vacation_rentals_and_adverts_are_left_out():
    names = [q.name for q in parse().quotes]
    assert "Made-up Beach House" not in names and "Advert Inn" not in names


def test_out_of_range_details_are_dropped_not_repaired():
    harbor = parse().quotes[0]
    assert harbor.stars is None and harbor.rating is None
    assert harbor.hotel_url == ""        # an http link is not kept
    assert harbor.sponsored is True


def test_every_quote_carries_source_and_time():
    for quote in parse().quotes:
        assert quote.source == "Google Hotels via SerpApi"
        assert quote.source_url.startswith("https://www.google.com/")
        assert quote.collected_at.endswith("+00:00")
        assert quote.search_id


def test_no_search_link_means_no_quotes():
    payload = {**SAMPLE, "search_metadata": {"id": "x", "google_hotels_url": "https://elsewhere.example/"}}
    result = hotels.parse_response(payload, IN, OUT, adults=2)
    assert result.quotes == () and result.rejected == 7


def test_feed_error_means_no_prices():
    with pytest.raises(hotels.NoHotelPrices, match="no results"):
        hotels.parse_response({"error": "Google Hotels hasn't returned any results: no results"}, IN, OUT, 2)


def test_not_json_object_is_an_error():
    with pytest.raises(hotels.HotelSourceError):
        hotels.parse_response(["nope"], IN, OUT, 2)


def test_search_errors_never_leak_the_key(monkeypatch):
    secret = "serp_key_do_not_leak_0123456789"

    def boom(params, timeout):
        raise flights.FlightSourceError("The feed answered with HTTP 401.")

    monkeypatch.setenv(flights.KEY_ENV, secret)
    monkeypatch.setattr(flights, "search", boom)
    with pytest.raises(hotels.HotelSourceError) as caught:
        hotels.search({"engine": "google_hotels"})
    assert secret not in str(caught.value)
    assert caught.value.__cause__ is None


def test_hotel_quote_becomes_a_valid_row():
    row = storage.hotel_row(parse().quotes[1], "run-9", "example-trip-check")
    storage.check_row(row)
    assert row["trip_option"] == "fly" and row["cost_item"] == "hotel_stay"
    assert row["vendor"] == "Sample Suites" and row["price"] == 150.0
    assert row["travelers"] == 4
    assert row["details"]["rooms"] == 1


def test_a_single_hotel_record_is_read_as_a_list_of_one():
    record = {**SAMPLE["properties"][0], "search_metadata": SAMPLE["search_metadata"]}
    result = hotels.parse_response(record, IN, OUT, adults=2)
    assert [q.name for q in result.quotes] == ["Sample Suites"]


@pytest.mark.parametrize(
    "wanted, found",
    [
        ("Sample Suites", "Sample Suites"),
        ("sample suites, Example City", "Sample Suites"),     # person adds the city
        ("Example Harbor", "Example Harbor Hotel"),           # feed's name is longer
        ("Another Hotel Entirely", None),
        ("Sam", None),                                        # too short to trust
    ],
)
def test_pick_named_only_returns_the_hotel_asked_for(wanted, found):
    quote = hotels.pick_named(parse(), wanted)
    assert (quote.name if quote else None) == found


def test_named_row_records_what_was_asked_for():
    row = storage.hotel_row(parse().quotes[1], "run-9", "t", requested="Sample Suites Example City")
    storage.check_row(row)
    assert row["details"]["requested_hotel"] == "Sample Suites Example City"
