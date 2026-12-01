import io
import json
import urllib.error

import pytest

from fareboard import storage
from fareboard.collectors import flights
from tests.test_flights import SAMPLE

GOOD = {
    "run_id": "test-1",
    "trip_option": "fly",
    "cost_item": "airfare",
    "vendor": "Example Air",
    "price": 240,
    "currency": "USD",
    "travelers": 1,
    "source": "Google Flights via SerpApi",
    "source_url": "https://www.google.com/travel/flights",
    "details": {},
}

SECRET = "sb_secret_do_not_leak_0123456789"
ADDRESS = "https://project-ref-do-not-leak.supabase.co"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv(storage.URL_ENV, ADDRESS)
    monkeypatch.setenv(storage.KEY_ENV, SECRET)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_good_row_passes():
    storage.check_row(GOOD)


@pytest.mark.parametrize(
    "field, value",
    [
        ("price", 0),
        ("price", -5),
        ("price", "240"),
        ("price", True),
        ("price", 100_000),
        ("source_url", "http://insecure.example"),
        ("source_url", ""),
        ("vendor", ""),
        ("trip_option", "teleport"),
        ("travelers", 0),
        ("run_id", None),
    ],
)
def test_bad_rows_are_refused(field, value):
    with pytest.raises(storage.StorageError):
        storage.check_row({**GOOD, field: value})


def test_missing_settings_give_a_clear_error(monkeypatch):
    monkeypatch.delenv(storage.URL_ENV, raising=False)
    monkeypatch.delenv(storage.KEY_ENV, raising=False)
    with pytest.raises(storage.StorageError, match="SUPABASE_URL"):
        storage.save([GOOD])


def test_save_sends_rows_and_returns_what_was_stored(env, monkeypatch):
    seen = {}

    def fake(request, timeout):
        seen["url"] = request.full_url
        seen["method"] = request.get_method()
        seen["body"] = json.loads(request.data)
        seen["apikey"] = request.get_header("Apikey")
        return FakeResponse(json.dumps([{**GOOD, "id": 7}]).encode())

    monkeypatch.setattr(storage.urllib.request, "urlopen", fake)
    stored = storage.save([GOOD])
    assert stored[0]["id"] == 7
    assert seen["method"] == "POST"
    assert seen["url"] == f"{ADDRESS}/rest/v1/price_observations"
    assert seen["body"] == [GOOD]
    assert seen["apikey"] == SECRET


def test_a_bad_row_stops_the_whole_save(env, monkeypatch):
    def never(request, timeout):
        raise AssertionError("nothing should be sent")

    monkeypatch.setattr(storage.urllib.request, "urlopen", never)
    with pytest.raises(storage.StorageError):
        storage.save([GOOD, {**GOOD, "price": -1}])


def test_unconfirmed_rows_are_an_error(env, monkeypatch):
    monkeypatch.setattr(storage.urllib.request, "urlopen", lambda r, timeout: FakeResponse(b"[]"))
    with pytest.raises(storage.StorageError, match="confirm"):
        storage.save([GOOD])


def test_errors_never_leak_the_key_or_address(env, monkeypatch):
    def boom(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"message":"Invalid API key"}')
        )

    monkeypatch.setattr(storage.urllib.request, "urlopen", boom)
    with pytest.raises(storage.StorageError) as caught:
        storage.save([GOOD])
    text = str(caught.value)
    assert SECRET not in text and "do-not-leak" not in text
    assert "401" in text
    assert caught.value.__cause__ is None


def test_read_run_filters_by_run_id(env, monkeypatch):
    seen = {}

    def fake(request, timeout):
        seen["url"] = request.full_url
        return FakeResponse(json.dumps([{**GOOD, "id": 7}]).encode())

    monkeypatch.setattr(storage.urllib.request, "urlopen", fake)
    assert storage.read_run("test-1")[0]["id"] == 7
    assert "run_id=eq.test-1" in seen["url"]


def test_flight_quote_becomes_a_valid_row():
    quote = flights.parse_response(SAMPLE, travelers=1).quotes[0]
    row = storage.flight_row(quote, "run-9", "example-trip-check")
    storage.check_row(row)
    assert row["trip_option"] == "fly"
    assert row["vendor"] == "Example Air, Sample Jet"
    assert row["details"]["trip"] == "example-trip-check"
    assert row["details"]["nonstop"] is False


def test_storage_has_no_way_to_change_or_delete():
    names = [name for name in dir(storage) if not name.startswith("_")]
    assert not any(word in name.lower() for name in names for word in ("delete", "update", "remove"))
