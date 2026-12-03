from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from fareboard.config import ConfigError, load_settings, parse_settings

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "trip.example.yaml"


@pytest.fixture
def raw():
    return yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))


def test_example_file_loads():
    settings = load_settings(EXAMPLE)
    assert settings.trip.travelers == 4
    assert "auto_train" not in settings.enabled_options()
    assert "fly" in settings.enabled_options()


def test_missing_file_explains_what_to_do(tmp_path):
    with pytest.raises(ConfigError, match="trip.example.yaml"):
        load_settings(tmp_path / "trip.yaml")


def test_return_must_be_after_arrival(raw):
    raw["trip"]["return_starts"] = raw["trip"]["must_arrive_by"]
    with pytest.raises(ConfigError, match="after"):
        parse_settings(raw)


@pytest.mark.parametrize("bad", [0, -2, 2.5, "four", True])
def test_travelers_must_be_a_positive_whole_number(raw, bad):
    raw["trip"]["travelers"] = bad
    with pytest.raises(ConfigError, match="travelers"):
        parse_settings(raw)


def test_unknown_option_is_rejected(raw):
    raw["options"]["teleport"] = {"enabled": True}
    with pytest.raises(ConfigError, match="teleport"):
        parse_settings(raw)


def test_at_least_one_option_enabled(raw):
    for opt in raw["options"].values():
        opt["enabled"] = False
    with pytest.raises(ConfigError, match="At least one"):
        parse_settings(raw)


def test_bad_date_is_rejected(raw):
    raw["trip"]["must_arrive_by"] = "next spring"
    with pytest.raises(ConfigError, match="must_arrive_by"):
        parse_settings(raw)


def test_own_vehicle_needs_a_rate(raw):
    broken = deepcopy(raw)
    broken["assumptions"]["own_vehicle_rate_per_mile"] = 0
    with pytest.raises(ConfigError, match="own_vehicle_rate_per_mile"):
        parse_settings(broken)


def test_settings_file_cannot_run_code(tmp_path):
    hostile = tmp_path / "trip.yaml"
    hostile.write_text("trip: !!python/object/apply:os.system ['echo hacked']\n")
    with pytest.raises(yaml.YAMLError):
        load_settings(hostile)


# ---- Added after the phase 1 security review ----

@pytest.mark.parametrize(
    "change",
    [
        lambda r: r.update(assumptions=["a list"]),
        lambda r: r.update(alerts="text"),
        lambda r: r.update(shared_van=[1]),
        lambda r: r.update(trip=["a list"]),
        lambda r: r["options"].update({("a", "b"): {"enabled": True}}),
        lambda r: r["options"].update({7: {"enabled": True}}),
    ],
)
def test_wrongly_shaped_sections_give_a_clear_error_not_a_crash(raw, change):
    change(raw)
    with pytest.raises(ConfigError):
        parse_settings(raw)


# ---- Rental sizes ----

def test_example_lists_rental_sizes():
    settings = load_settings(EXAMPLE)
    assert settings.options["rental_van_round_trip"]["vehicle_sizes"] == [
        "15_passenger", "12_passenger", "minivan",
    ]
    assert "15_passenger" not in settings.options["rental_van_one_way"]["vehicle_sizes"]


@pytest.mark.parametrize(
    "bad",
    [None, [], "minivan", ["minivan", "minivan"], ["bus"], [12]],
)
def test_enabled_rental_needs_valid_sizes(raw, bad):
    raw["options"]["rental_van_one_way"]["vehicle_sizes"] = bad
    with pytest.raises(ConfigError, match="vehicle_sizes"):
        parse_settings(raw)


def test_old_seats_setting_is_explained(raw):
    raw["options"]["rental_van_round_trip"]["seats"] = 12
    with pytest.raises(ConfigError, match="replaced by 'vehicle_sizes'"):
        parse_settings(raw)


def test_disabled_rental_may_skip_sizes(raw):
    raw["options"]["rental_van_one_way"] = {"enabled": False}
    parse_settings(raw)


@pytest.mark.parametrize("extra", [None, "4", 0, -3, True, 2.5])
def test_a_shared_van_needs_the_second_groups_size(extra):
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    raw["shared_van"] = {"enabled": True} if extra is None else {"enabled": True, "extra_travelers": extra}
    with pytest.raises(ConfigError, match="extra_travelers"):
        parse_settings(raw)


@pytest.mark.parametrize("slug, ok", [("trip-costs", True), ("abc", True), ("a--b", False), ("abc-", False),
                                       ("-abc", False), ("ab", False), ("Trip", False), ("a" * 61, False)])
def test_the_page_address_ending_must_be_one_wordpress_will_not_rewrite(slug, ok):
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    raw["page"] = {"slug": slug}
    if ok:
        assert parse_settings(raw).page["slug"] == slug
    else:
        with pytest.raises(ConfigError):
            parse_settings(raw)


@pytest.mark.parametrize("value", ["true", 1, "yes"])
def test_shared_van_enabled_must_be_true_or_false(value):
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    raw["shared_van"] = {"enabled": value, "extra_travelers": 4}
    with pytest.raises(ConfigError, match="enabled"):
        parse_settings(raw)
