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

    monkeypatch.setattr(flights.urllib.request, "urlopen", boom)
    with pytest.raises(flights.FlightSourceError) as caught:
        flights.search({"engine": "google_flights"})
    assert secret not in str(caught.value)
    assert "401" in str(caught.value)
    assert caught.value.__cause__ is None
