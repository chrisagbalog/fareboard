import json
from datetime import date
from pathlib import Path

import pytest

from fareboard.collectors import flights

SAMPLE = json.loads((Path(__file__).parent / "fixtures" / "flights_sample.json").read_text())


def test_build_params_round_trip_nonstop():
    params = flights.build_params(
        ["AAA", "CCC"], ["BBB"], date(2028, 3, 11), date(2028, 3, 19), travelers=4, nonstop_only=True
    )
    assert params["departure_id"] == "AAA,CCC"
    assert params["type"] == "1"
    assert params["stops"] == "1"
    assert params["adults"] == "4"
    assert params["return_date"] == "2028-03-19"
    assert "api_key" not in params


def test_build_params_one_way_has_no_return_date():
    params = flights.build_params(["AAA"], ["BBB"], date(2028, 3, 11), None)
    assert params["type"] == "2"
    assert "return_date" not in params


@pytest.mark.parametrize("bad", ["aaa", "AAAA", "A1A", ""])
def test_bad_airport_codes_are_rejected(bad):
    with pytest.raises(ValueError):
        flights.build_params([bad], ["BBB"], date(2028, 3, 11), None)


def test_return_before_outbound_is_rejected():
    with pytest.raises(ValueError):
        flights.build_params(["AAA"], ["BBB"], date(2028, 3, 11), date(2028, 3, 1))


def test_parse_keeps_valid_fares_cheapest_first():
    result = flights.parse_response(SAMPLE, travelers=1)
    assert [q.price for q in result.quotes] == [180, 240]
    assert result.quotes[0].nonstop is False
    assert result.quotes[0].airlines == ("Example Air", "Sample Jet")
    assert result.quotes[1].nonstop is True
    assert result.quotes[1].origin == "AAA" and result.quotes[1].destination == "BBB"


def test_parse_rejects_bad_fares_instead_of_guessing():
    # No flights listed, a price that is text, and a price below the sane range.
    assert flights.parse_response(SAMPLE, travelers=1).rejected == 3


def test_every_quote_carries_source_and_time():
    for quote in flights.parse_response(SAMPLE, travelers=1).quotes:
        assert quote.source == "Google Flights via SerpApi"
        assert quote.source_url.startswith("https://www.google.com/")
        assert quote.collected_at.endswith("+00:00")
        assert quote.search_id


def test_insights_keep_only_known_fields():
    insights = flights.parse_response(SAMPLE, travelers=1).insights
    assert insights == {"lowest_price": 180, "price_level": "typical", "typical_price_range": [170, 320]}


def test_feed_error_is_raised():
    with pytest.raises(flights.FlightSourceError, match="no results"):
        flights.parse_response({"error": "Google Flights hasn't returned any results: no results"}, 1)


def test_untrusted_source_link_is_dropped():
    payload = json.loads(json.dumps(SAMPLE))
    payload["search_metadata"]["google_flights_url"] = "https://evil.example/steal"
    assert flights.parse_response(payload, 1).source_url == ""


def test_missing_key_gives_a_clear_error(monkeypatch):
    monkeypatch.delenv(flights.KEY_ENV, raising=False)
    with pytest.raises(flights.FlightSourceError, match="SERPAPI_API_KEY"):
        flights.search({"engine": "google_flights"})


def test_http_error_never_leaks_the_key(monkeypatch):
    import io
    import urllib.error

    secret = "sk_test_do_not_leak_0123456789"
    monkeypatch.setenv(flights.KEY_ENV, secret)

    def boom(url, timeout):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, io.BytesIO(b'{"error":"Invalid API key."}'))

    monkeypatch.setattr(flights, "open_without_redirects", boom)
    with pytest.raises(flights.FlightSourceError) as caught:
        flights.search({"engine": "google_flights"})
    assert secret not in str(caught.value)
    assert "401" in str(caught.value)
    assert caught.value.__cause__ is None


# ---- Added after the phase 1 security review ----

@pytest.mark.parametrize(
    "payload",
    [
        {"search_metadata": ["not", "a", "record"], "best_flights": SAMPLE["best_flights"]},
        {"search_metadata": SAMPLE["search_metadata"], "best_flights": 7, "other_flights": "x"},
        {"search_metadata": SAMPLE["search_metadata"], "best_flights": [7, None, "x", {"price": 200, "flights": [7]}]},
    ],
)
def test_odd_feed_shapes_are_handled_without_a_crash(payload):
    result = flights.parse_response(payload, travelers=1)
    assert all(q.source_url == "" or q.source_url.startswith("https://www.google.com/travel/") for q in result.quotes)


def test_a_fare_with_no_airline_is_rejected():
    item = {
        "price": 200, "type": "Round trip",
        "flights": [{
            "departure_airport": {"id": "AAA", "time": "2028-03-11 08:00"},
            "arrival_airport": {"id": "BBB", "time": "2028-03-11 10:00"},
            "airline": None, "flight_number": "EX 1",
        }],
    }
    result = flights.parse_response({"search_metadata": SAMPLE["search_metadata"], "best_flights": [item]}, 1)
    assert result.quotes == () and result.rejected == 1


def test_a_redirecting_google_link_is_not_accepted_as_the_source():
    payload = {**SAMPLE, "search_metadata": {"id": "x", "google_flights_url": "https://www.google.com/url?q=https://evil.example"}}
    assert flights.parse_response(payload, 1).source_url == ""


def test_any_network_fault_becomes_a_fixed_error_without_the_key(monkeypatch):
    import http.client

    secret = "sk_test_do_not_leak_0123456789"
    monkeypatch.setenv(flights.KEY_ENV, secret)
    for fault in (
        http.client.IncompleteRead(b""), http.client.RemoteDisconnected("x"), ConnectionResetError(),
        UnicodeDecodeError("utf-8", b"", 0, 1, "x"), RecursionError(), http.client.InvalidURL(f"api_key={secret}"),
    ):
        def boom(url, timeout, fault=fault):
            raise fault

        monkeypatch.setattr(flights, "open_without_redirects", boom)
        with pytest.raises(flights.FlightSourceError) as caught:
            flights.search({"engine": "google_flights"})
        assert secret not in str(caught.value) and caught.value.__cause__ is None
