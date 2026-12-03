import json
from pathlib import Path

import pytest

from fareboard import add_price, storage
from fareboard.config import load_settings

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "trip.example.yaml"
# Made-up prices from made-up vendors.
GOOD = {
    "option": "rental_van_round_trip",
    "item": "rental_total",
    "vendor": "Example Rentals",
    "price": 812.4,
    "source_url": "https://rentals.example/quote",
    "vehicle_size": "12_passenger",
    "leg": "round_trip",
    "note": "Unlimited miles",
}


@pytest.fixture
def settings():
    return load_settings(EXAMPLE)


@pytest.fixture
def saved(monkeypatch):
    seen = {}

    def fake_save(rows):
        seen["rows"] = rows
        return rows

    monkeypatch.setattr(storage, "save", fake_save)
    return seen


def test_a_good_price_becomes_a_valid_row(settings):
    row = add_price.build_row(GOOD, settings, "hand-1")
    storage.check_row(row)
    assert row["trip_option"] == "rental_van_round_trip" and row["cost_item"] == "rental_total"
    assert row["source"] == "Example Rentals, read by a person"
    assert row["travelers"] == 4                       # from the trip settings
    assert row["details"]["read_by"] == "person"
    assert row["details"]["vehicle_size"] == "12_passenger"


@pytest.mark.parametrize(
    "field, value",
    [
        ("option", "teleport"),
        ("item", "Rental Total"),
        ("item", "x"),
        ("vendor", ""),
        ("vendor", 7),
        ("price", 0),
        ("price", "812"),
        ("price", True),
        ("price", 100_000),
        ("source_url", "http://rentals.example/quote"),
        ("source_url", "https://rentals.example/a b"),
        ("travelers", 0),
        ("vehicle_size", "bus"),
        ("leg", "sideways"),
        ("read_on", "last Tuesday"),
        ("note", "x" * 301),
    ],
)
def test_bad_prices_are_refused(settings, field, value):
    with pytest.raises(add_price.EntryError):
        add_price.build_row({**GOOD, field: value}, settings, "hand-1")


def test_unknown_fields_are_refused(settings):
    with pytest.raises(add_price.EntryError, match="unknown field"):
        add_price.build_row({**GOOD, "discount_code": "abc"}, settings, "hand-1")


def test_one_bad_price_stops_the_whole_batch(settings):
    with pytest.raises(add_price.EntryError, match="Price 2 of 2"):
        add_price.build_rows([GOOD, {**GOOD, "price": -1}], settings, "hand-1")


def test_errors_name_the_field_but_never_repeat_the_value(settings):
    with pytest.raises(add_price.EntryError) as caught:
        add_price.build_rows([{**GOOD, "source_url": "ftp://quuxville.example/secret"}], settings, "h")
    assert "source_url" in str(caught.value) and "quuxville" not in str(caught.value)


def test_too_many_or_no_prices_are_refused(settings):
    with pytest.raises(add_price.EntryError):
        add_price.build_rows([], settings, "hand-1")
    with pytest.raises(add_price.EntryError):
        add_price.build_rows([GOOD] * (add_price.MAX_PRICES_PER_RUN + 1), settings, "hand-1")


def test_a_file_of_prices_is_saved_and_the_log_shows_counts_only(tmp_path, saved, capsys):
    prices = tmp_path / "prices.json"
    prices.write_text(json.dumps([GOOD, {**GOOD, "vehicle_size": "minivan", "price": 301}]))
    assert add_price.main(["--config", str(EXAMPLE), "--file", str(prices)]) == 0
    assert len(saved["rows"]) == 2
    out = capsys.readouterr().out
    assert "2 prices saved" in out
    for private in ("812", "301", "Example", "rentals.example", "Denver"):
        assert private not in out


def test_a_single_price_from_the_command_line(saved):
    code = add_price.main([
        "--config", str(EXAMPLE), "--option", "auto_train", "--item", "coach_fares",
        "--vendor", "Example Rail", "--price", "480", "--source-url", "https://rail.example/fares",
    ])
    assert code == 0
    assert saved["rows"][0]["vendor"] == "Example Rail" and saved["rows"][0]["price"] == 480.0


def test_check_only_saves_nothing(saved, tmp_path, capsys):
    prices = tmp_path / "prices.json"
    prices.write_text(json.dumps([GOOD]))
    assert add_price.main(["--config", str(EXAMPLE), "--file", str(prices), "--check-only"]) == 0
    assert "rows" not in saved
    assert "Nothing was saved" in capsys.readouterr().out


def test_a_bad_file_or_missing_settings_fail_cleanly(tmp_path, saved, monkeypatch, capsys):
    broken = tmp_path / "prices.json"
    broken.write_text("{not json")
    assert add_price.main(["--config", str(EXAMPLE), "--file", str(broken)]) == 1
    monkeypatch.delenv("TRIP_SETTINGS", raising=False)
    assert add_price.main(["--file", str(broken)]) == 1
    assert "rows" not in saved


# ---- Added after the phase 1 security review ----

@pytest.mark.parametrize(
    "field, value",
    [
        ("source_url", "https://"),
        ("source_url", "https://localhost/quote"),
        ("source_url", 'https://rentals.example/"x'),
        ("read_on", "2099-01-01"),
        ("price", 1e-9),
        ("vendor", "<b>Example</b>"),
    ],
)
def test_more_bad_prices_are_refused(settings, field, value):
    with pytest.raises((add_price.EntryError, storage.StorageError)):
        add_price.build_row({**GOOD, field: value}, settings, "hand-1")


def test_a_field_name_from_the_file_cannot_write_its_own_log_line(tmp_path, saved, capfd):
    prices = tmp_path / "prices.json"
    prices.write_text(json.dumps([{**GOOD, "x\n::warning title=Injected::from the file": 1}]))
    assert add_price.main(["--config", str(EXAMPLE), "--file", str(prices)]) == 1
    seen = capfd.readouterr()
    assert "Injected" not in seen.out + seen.err
    assert seen.out.count("\n") == 1 and "1 unknown field(s)" in seen.out


def test_plain_unknown_field_names_are_still_named(settings):
    with pytest.raises(add_price.EntryError, match="discount_code"):
        add_price.build_row({**GOOD, "discount_code": "abc"}, settings, "hand-1")


def test_an_unexpected_fault_prints_one_fixed_line(monkeypatch, capfd):
    def boom(args):
        raise RuntimeError("812.40 at rentals.example")

    monkeypatch.setattr(add_price, "_main", boom)
    assert add_price.main(["--config", str(EXAMPLE), "--check-only"]) == 1
    seen = capfd.readouterr()
    assert seen.err == "" and "812" not in seen.out and "Nothing was saved" in seen.out


# ---- Published figures filed under 'shared' ----

def test_shared_figure_with_unit_and_region(settings):
    from fareboard.add_price import build_row
    entry = {"option": "shared", "item": "gas_price", "vendor": "Example Energy Office", "price": 3.25,
             "source_url": "https://energy.example.com/weekly", "unit": "per_gallon", "region": "midwest"}
    row = build_row(entry, settings, "run-1")
    assert row["trip_option"] == "shared"
    assert row["details"]["unit"] == "per_gallon" and row["details"]["region"] == "midwest"


@pytest.mark.parametrize("field,value", [("unit", "per_week"), ("region", "Midwest!"), ("region", 5)])
def test_bad_unit_or_region_is_refused(settings, field, value):
    from fareboard.add_price import EntryError, build_row
    entry = {"option": "shared", "item": "gas_price", "vendor": "Example Energy Office", "price": 3.25,
             "source_url": "https://energy.example.com/weekly", field: value}
    with pytest.raises(EntryError, match=field):
        build_row(entry, settings, "run-1")


def test_a_figure_can_be_saved_as_withdrawn(settings):
    row = add_price.build_row({**GOOD, "withdrawn": True}, settings, "hand-2")
    storage.check_row(row)
    assert row["details"]["withdrawn"] is True
    assert "withdrawn" not in add_price.build_row(GOOD, settings, "hand-1")["details"]
    with pytest.raises(add_price.EntryError):
        add_price.build_row({**GOOD, "withdrawn": "yes"}, settings, "hand-3")


@pytest.mark.parametrize("link", ["https://maps.example.com/@38.1,-77.2", "https://www.example.com/a/../b",
                                  "https://ex\u0430mple.com/", "https://[::ffff:1.2.3.4]/x"])
def test_a_link_the_page_would_refuse_is_refused_at_entry(settings, link):
    with pytest.raises(add_price.EntryError, match="source_url"):
        add_price.build_row({**GOOD, "source_url": link}, settings, "hand-9")


def test_a_gas_price_keeps_its_tenth_of_a_cent_and_nothing_else_may(settings):
    """Gas is published to a tenth of a cent a gallon. Every other price is whole cents."""
    from fareboard.add_price import EntryError, build_row
    gas = {"option": "shared", "item": "gas_price", "vendor": "Example Energy Office", "price": 3.257,
           "source_url": "https://energy.example.com/weekly", "unit": "per_gallon", "region": "midwest"}
    assert build_row(gas, settings, "run-1")["price"] == 3.257
    with pytest.raises(EntryError):
        build_row({**gas, "price": 3.2571}, settings, "run-1")
    with pytest.raises(EntryError):
        build_row({**gas, "unit": "per_day", "item": "port_parking", "price": 20.005}, settings, "run-1")
