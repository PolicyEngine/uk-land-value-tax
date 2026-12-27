"""MHCLG's land pattern on made-up households and authorities."""

import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from uk_land_value_tax.land_pattern import (
    check_pattern_options,
    load_land_pattern,
    mhclg_home_land,
)

# MHCLG's pattern has half as much land again in A as Microcosm does, and half as much in B.
LAND_FILE = {
    "kind": "uk_la_land_shares",
    "schema_version": 1,
    "columns": ["local_authority", "name"],
    "rows": [["E1", "Made up A"], ["E2", "Made up B"], ["W1", "Made up C"]],
    "variants": {"central": {"land": [100.0, 100.0, 50.0]}},
    "mhclg_pattern": {"central": {"land": [150.0, 50.0, None]}},
}
HOUSEHOLDS = pd.DataFrame(
    [
        # weight, region, authority, supplied, land, home value
        (1.0, "LONDON", "E1", True, 100_000.0, 400_000.0),
        (2.0, "NORTH_WEST", "E2", True, 100_000.0, 400_000.0),
        # A tenant, and an owner whose land the engine estimates.
        (5.0, "LONDON", "E1", True, 0.0, 0.0),
        (5.0, "LONDON", "E1", False, 70_000.0, 200_000.0),
        (3.0, "WALES", "W1", True, 90_000.0, 100_000.0),
        (3.0, "SCOTLAND", "S1", False, 0.0, 300_000.0),
    ],
    columns=[
        "household_weight", "region", "la_code_oa", "main_residence_land_value_supplied",
        "main_residence_land_value", "main_residence_value",
    ],
)


def write_land_file(path, **changes):
    path.write_text(json.dumps({**LAND_FILE, **changes}))
    return path


@pytest.fixture
def pattern(tmp_path):
    return load_land_pattern(write_land_file(tmp_path / "land.json"))


def test_the_file_gives_a_ratio_for_each_english_authority(tmp_path, pattern):
    assert pattern.ratios == {"E1": 1.5, "E2": 0.5}
    assert pattern.file_sha256 == hashlib.sha256((tmp_path / "land.json").read_bytes()).hexdigest()


def test_land_moves_between_english_authorities_and_keeps_its_total(pattern):
    # £300,000 in all. The ratios give £150,000 + 2 x £50,000, so scale by 1.2.
    land, effect = mhclg_home_land(HOUSEHOLDS, pattern)
    np.testing.assert_allclose(land, [180_000, 60_000, 0, 70_000, 90_000, 0])
    assert effect == pytest.approx({"land_over_limit_share": 0, "scale": 1.2})


def test_land_over_a_homes_limit_goes_to_the_other_homes(pattern):
    # The first home can hold 0.9 x £150,000, so £45,000 of its £180,000 moves.
    # That leaves £165,000 for two homes with £50,000 each before scaling.
    values = HOUSEHOLDS.assign(main_residence_value=[150_000.0, *[400_000.0] * 5])
    land, effect = mhclg_home_land(values, pattern)
    np.testing.assert_allclose(land[:2], [135_000, 82_500])
    assert effect == pytest.approx({"land_over_limit_share": 0.15, "scale": 1.65})


def test_homes_that_the_second_scaling_takes_over_their_limit_are_held_too(pattern):
    # As above, but B's homes differ: one can hold only £72,000 and the other takes the rest.
    homes = pd.concat([HOUSEHOLDS.iloc[:2], HOUSEHOLDS.iloc[1:2]]).assign(
        household_weight=1.0, main_residence_value=[150_000.0, 80_000.0, 400_000.0]
    )
    land, _ = mhclg_home_land(homes, pattern)
    np.testing.assert_allclose(land, [135_000, 72_000, 93_000])


def test_homes_already_at_the_limit_stay_there(pattern):
    land, _ = mhclg_home_land(HOUSEHOLDS.iloc[:2].assign(main_residence_value=1e6 / 9), pattern)
    np.testing.assert_allclose(land, 100_000)


@pytest.mark.parametrize("change, message", [
    ({"la_code_oa": ["E3", "E2", "E3", "E1", "W1", "S1"]}, "authority of 2 households"),
    ({"la_code_oa": ["", "E2", "E1", "E1", "W1", "S1"]}, "'la_code_oa' column has blank"),
    ({"main_residence_land_value_supplied": False}, "supplies no land"),
    ({"main_residence_value": np.nan}, "without a usable value"),
    ({"main_residence_value": 100_000.0}, "doesn't fit"),
])
def test_households_that_cannot_be_moved_are_refused(pattern, change, message):
    with pytest.raises(ValueError, match=message):
        mhclg_home_land(HOUSEHOLDS.assign(**change), pattern)


@pytest.mark.parametrize("column", HOUSEHOLDS.columns)
def test_a_missing_column_is_named(pattern, column):
    with pytest.raises(ValueError, match=f"needs {column}, which the dataset lacks"):
        mhclg_home_land(HOUSEHOLDS.drop(columns=column), pattern)


@pytest.mark.parametrize("change, message", [
    ({"kind": "another"}, "isn't Microcosm's"),
    ({"schema_version": 2}, "isn't Microcosm's"),
    ({"mhclg_pattern": {}}, "isn't Microcosm's"),
    ({"rows": LAND_FILE["rows"][:2]}, "isn't Microcosm's"),
    ({"mhclg_pattern": {"central": {"land": ["150", "50", None]}}}, "isn't Microcosm's"),
    ({"rows": [["E1", "A"], ["E1", "B"], ["W1", "C"]]}, "one row for each"),
    ({"mhclg_pattern": {"central": {"land": [150.0, None, None]}}}, "for 1 authorities"),
    ({"variants": {"central": {"land": [0.0, 100.0, 50.0]}}}, "for 1 authorities"),
])
def test_an_unusable_land_file_is_refused(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        load_land_pattern(write_land_file(tmp_path / "land.json", **change))


def test_a_land_file_that_cannot_be_read_is_refused(tmp_path):
    with pytest.raises(ValueError, match="FileNotFoundError"):
        load_land_pattern(tmp_path / "none.json")


@pytest.mark.parametrize("options, message", [
    (("mhclg", None, 1.0, None), "needs --land-file"),
    (("central", "land.json", 1.0, None), "only for --land-pattern mhclg"),
    (("mhclg", "land.json", 0.933, None), "can't go with --home-land-factor"),
    (("mhclg", "land.json", 1.0, "params"), "can't go with --transition-params"),
    (("other", None, 1.0, None), "unknown land pattern"),
])
def test_options_that_make_no_sense_together_are_refused(options, message):
    with pytest.raises(ValueError, match=message):
        check_pattern_options(*options)
