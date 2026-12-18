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

    monkeypatch.setattr(storage, "open_without_redirects", fake)
    stored = storage.save([GOOD])
    assert stored[0]["id"] == 7
    assert seen["method"] == "POST"
    assert seen["url"] == f"{ADDRESS}/rest/v1/price_observations"
    assert seen["body"] == [GOOD]
    assert seen["apikey"] == SECRET


def test_a_bad_row_stops_the_whole_save(env, monkeypatch):
    def never(request, timeout):
        raise AssertionError("nothing should be sent")

    monkeypatch.setattr(storage, "open_without_redirects", never)
    with pytest.raises(storage.StorageError):
        storage.save([GOOD, {**GOOD, "price": -1}])


def test_unconfirmed_rows_are_an_error(env, monkeypatch):
    monkeypatch.setattr(storage, "open_without_redirects", lambda r, timeout: FakeResponse(b"[]"))
    with pytest.raises(storage.StorageError, match="confirm"):
        storage.save([GOOD])


def test_errors_never_leak_the_key_or_address(env, monkeypatch):
    def boom(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"message":"Invalid API key"}')
        )

    monkeypatch.setattr(storage, "open_without_redirects", boom)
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

    monkeypatch.setattr(storage, "open_without_redirects", fake)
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


# ---- Added after the phase 1 security review ----

def test_only_adding_and_reading_are_possible(env, monkeypatch):
    """Append-only is checked by ability, not by function names."""
    def never(request, timeout):
        raise AssertionError("nothing should be sent")

    monkeypatch.setattr(storage, "open_without_redirects", never)
    for method in ("DELETE", "PATCH", "PUT"):
        with pytest.raises(storage.StorageError, match="Only adding and reading"):
            storage._request(method, "?id=gt.0")


def test_database_error_text_is_never_repeated(env, monkeypatch):
    def boom(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 400, "Bad Request", {},
            io.BytesIO(b'{"message":"Failing row contains (Quuxville, 2028-03-11, 480)"}'),
        )

    monkeypatch.setattr(storage, "open_without_redirects", boom)
    with pytest.raises(storage.StorageError) as caught:
        storage.save([GOOD])
    assert str(caught.value) == "The database answered with HTTP 400."


@pytest.mark.parametrize(
    "address",
    [
        "https://project-ref-do-not-leak .supabase.co",
        "https://project-ref-do-not-leak.supabase.co/rest/v1",
        "https://project-ref-do-not-leak.supabase.co?x=1",
        "https://",
        "ftp://project-ref-do-not-leak.supabase.co",
    ],
)
def test_a_mistyped_address_is_refused_without_showing_it(monkeypatch, address):
    monkeypatch.setenv(storage.URL_ENV, address)
    monkeypatch.setenv(storage.KEY_ENV, SECRET)
    with pytest.raises(storage.StorageError) as caught:
        storage.save([GOOD])
    assert "do-not-leak" not in str(caught.value) and SECRET not in str(caught.value)


def test_any_network_fault_becomes_a_fixed_error(env, monkeypatch):
    import http.client

    for fault in (http.client.InvalidURL("project-ref-do-not-leak"), ConnectionResetError(), UnicodeDecodeError("utf-8", b"", 0, 1, "x")):
        def boom(request, timeout, fault=fault):
            raise fault

        monkeypatch.setattr(storage, "open_without_redirects", boom)
        with pytest.raises(storage.StorageError) as caught:
            storage.save([GOOD])
        assert "do-not-leak" not in str(caught.value)
        assert caught.value.__cause__ is None


def test_the_key_is_never_sent_on_to_another_host():
    """A redirect from the database must not carry the key to a second host."""
    import http.server
    import threading

    seen = []

    class Second(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(dict(self.headers))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"[]")

        def log_message(self, *args):
            pass

    second = http.server.HTTPServer(("127.0.0.1", 0), Second)

    class First(Second):
        def do_POST(self):
            self.send_response(307)
            self.send_header("Location", f"http://127.0.0.1:{second.server_port}/rest/v1/x")
            self.end_headers()

    first = http.server.HTTPServer(("127.0.0.1", 0), First)
    for server in (first, second):
        threading.Thread(target=server.handle_request, daemon=True).start()
    request = urllib.request.Request(
        f"http://127.0.0.1:{first.server_port}/rest/v1/x", data=b"[]", method="POST",
        headers={"apikey": SECRET, "Authorization": f"Bearer {SECRET}"},
    )
    with pytest.raises(urllib.error.HTTPError):
        storage.open_without_redirects(request, 5)
    first.server_close()
    second.server_close()
    assert seen == []


@pytest.mark.parametrize(
    "field, value",
    [
        ("price", float("nan")),
        ("price", float("inf")),
        ("price", 1e-9),
        ("vendor", "<img src=x onerror=alert(1)>"),
        ("vendor", "Example\nAir"),
        ("source_url", "https://"),
        ("source_url", 'https://evil.example/"onmouseover="x'),
        ("source_url", "https://localhost"),
    ],
)
def test_values_unsafe_to_store_or_show_are_refused(field, value):
    with pytest.raises(storage.StorageError):
        storage.check_row({**GOOD, field: value})


def test_run_notes_are_checked_and_sent_to_their_own_table(env, monkeypatch):
    seen = {}

    def fake(request, timeout):
        seen["url"] = request.full_url
        seen["method"] = request.get_method()
        return FakeResponse(b"[]")

    monkeypatch.setattr(storage, "open_without_redirects", fake)
    good = {"run_id": "daily-1", "source": "flights", "status": "ok", "prices_read": 2, "reason": ""}
    storage.save_notes([good])
    assert seen == {"url": f"{ADDRESS}/rest/v1/run_notes", "method": "POST"}
    for bad in ({**good, "status": "great"}, {**good, "prices_read": -1}, {**good, "source": ""}):
        with pytest.raises(storage.StorageError):
            storage.save_notes([bad])


def test_the_whole_history_is_read_even_when_the_database_caps_each_answer(monkeypatch):
    stored = [{"id": n, "price": n} for n in range(1, 2301)]
    asked = []

    def capped(method, query, body=None, timeout=30, table=storage.TABLE):
        after = int(query.split("id=gt.")[1].split("&")[0])
        asked.append(after)
        return [r for r in stored if r["id"] > after][:300]   # a cap lower than the 500 asked for

    monkeypatch.setattr(storage, "_request", capped)
    rows = storage.read_trip("Made-up trip")
    assert [r["id"] for r in rows] == list(range(1, 2301))   # the newest rows are there
    assert asked[-1] == 2300                                 # it stopped on an empty answer, not a short one


def test_a_history_too_long_to_read_fails_instead_of_returning_part(monkeypatch):
    monkeypatch.setattr(storage, "MAX_PAGES", 3)
    counter = iter(range(1, 10_000))
    monkeypatch.setattr(storage, "_request", lambda *a, **k: [{"id": next(counter)} for _ in range(10)])
    with pytest.raises(storage.StorageError, match="too long"):
        storage.read_trip("Made-up trip")


def test_an_answer_that_is_not_a_list_of_rows_is_refused(monkeypatch):
    monkeypatch.setattr(storage, "_request", lambda *a, **k: {"message": "made-up"})
    with pytest.raises(storage.StorageError):
        storage.read_trip("Made-up trip")


@pytest.mark.parametrize("name", ["vendor", "source", "cost_item"])
def test_square_brackets_are_refused_in_stored_text(name):
    with pytest.raises(storage.StorageError):
        storage.check_row({**GOOD, name: "Example [gallery ids=1]"})


def test_an_answer_out_of_order_or_repeating_rows_is_refused(monkeypatch):
    monkeypatch.setattr(storage, "_request", lambda *a, **k: [{"id": 5}, {"id": 4}])
    with pytest.raises(storage.StorageError, match="out of order"):
        storage.read_trip("Made-up trip")
    answers = iter([[{"id": 1}, {"id": 2}], [{"id": 2}, {"id": 3}], []])
    monkeypatch.setattr(storage, "_request", lambda *a, **k: next(answers))
    with pytest.raises(storage.StorageError, match="out of order"):
        storage.read_trip("Made-up trip")


@pytest.mark.parametrize("ids", [[None, 1], [1, "2"], ["a", "b"], [1, None], [True, 2]])
def test_row_numbers_of_the_wrong_kind_are_refused_as_a_storage_fault(monkeypatch, ids):
    """Comparing a number with text or nothing must not stop the run with a different kind of fault."""
    monkeypatch.setattr(storage, "_request", lambda *a, **k: [{"id": i} for i in ids])
    with pytest.raises(storage.StorageError, match="out of order"):
        storage.read_trip("Made-up trip")


def test_the_same_row_twice_in_one_answer_is_refused(monkeypatch):
    monkeypatch.setattr(storage, "_request", lambda *a, **k: [{"id": 5}, {"id": 5}])
    with pytest.raises(storage.StorageError, match="out of order"):
        storage.read_trip("Made-up trip")



def test_latest_search_times_reads_good_runs_from_the_notes(env, monkeypatch):
    seen = {}
    answer = [
        {"source": "hotels", "status": "ok", "noted_at": "2026-12-07T23:53:53.42573+00:00"},
        {"source": "hotels", "status": "no data", "noted_at": "2026-12-01T15:59:46+00:00"},
        {"source": "run", "status": "ok", "noted_at": "2026-12-07T23:53:53+00:00"},
        {"source": "run", "status": "ok", "noted_at": "not a time"},
        {"source": "run", "status": "ok", "noted_at": "2026-12-08T01:00:00"},
        {"source": 7, "status": "ok", "noted_at": "2026-12-08T01:00:00+00:00"},
        "junk",
    ]

    def fake(request, timeout):
        seen["url"] = request.full_url
        seen["method"] = request.get_method()
        return FakeResponse(json.dumps(answer).encode())

    monkeypatch.setattr(storage, "open_without_redirects", fake)
    latest = storage.latest_search_times(days=14)
    assert seen["method"] == "GET" and "/rest/v1/run_notes?" in seen["url"]
    assert "status=neq.fault" in seen["url"]
    assert latest["hotels"].isoformat() == "2026-12-07T23:53:53.425730+00:00"
    assert latest["run"].isoformat() == "2026-12-07T23:53:53+00:00"
    assert set(latest) == {"hotels", "run"}


def test_latest_search_times_can_count_only_runs_that_saved_prices(env, monkeypatch):
    seen = {}

    def fake(request, timeout):
        seen["url"] = request.full_url
        return FakeResponse(b"[]")

    monkeypatch.setattr(storage, "open_without_redirects", fake)
    assert storage.latest_search_times(days=60, ok_only=True) == {}
    assert "status=eq.ok" in seen["url"] and "neq.fault" not in seen["url"]
