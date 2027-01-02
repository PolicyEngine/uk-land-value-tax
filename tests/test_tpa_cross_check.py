"""The comparison with Tax Policy Associates' model, on invented files."""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import json

import numpy as np
import pandas as pd
import pytest
from hypothesis import given
from hypothesis import strategies as st

from uk_land_value_tax import land_dataset as ld
from uk_land_value_tax import tpa_cross_check as cc


def invented_microcosm() -> dict:
    """Four made-up English authorities and a Welsh one. Every number is invented."""
    return {
        "basis_year": 2001,
        "built_on": "2001-02-03",
        "columns": list(ld.SOURCE_COLUMNS),
        "kind": "uk_la_land_shares",
        "method": "invented-method",
        "rows": [
            ["E99000001", "Northtown", "E12999991", 10.0, 2.0, []],
            ["E99000002", "Kingston, East", "E12999991", 20.0, 0.0, []],
            ["E08000016", "Oldcode", "E12999992", 40.0, 4.0, []],
            ["E99000004", "Southtown", "E12999992", 30.0, 3.0, []],
            ["W99000001", "Trefôr", "W92999999", 7.0, 1.0, []],
        ],
        "schema_version": 1,
        "stock_date": "2001-01-01",
        "variants": {
            "central": {
                "kappa": 0.8,
                "land": [600.0, 1000.0, 1200.0, 2700.0, 300.0],
                "value": [1000.0, 2000.0, 3000.0, 4000.0, 700.0],
            },
            "dearer": {"kappa": 1.2, "land": [400.0, 500.0, 300.0, 2100.0, 100.0]},
        },
    }


def cell(count: int, value: float, land: float) -> dict:
    """A band whose ten groups average to ``value`` and ``land``, half of them at 0."""
    return {
        "count": count,
        "value_deciles": [value] * 10,
        "land_deciles": [0.0] * 5 + [2 * land] * 5,
    }


def invented_tpa() -> dict:
    return {
        "meta": {
            "kappa": 0.6,
            "value_scale": 0.9,
            "national": {"dwellings": 100, "value_total": 8000, "land_total": 3200},
        },
        "las": {
            "E99000004": {
                "name": "Southtown",
                "region": "E12999992",
                "bands": {"A": cell(10, 100, 40), "B": cell(20, 130, 80)},
            },
            "E99000001": {
                "name": "Northtown UA",
                "region": "E12999991",
                "bands": {"A": cell(10, 90, 50), "B": cell(0, 0, 0)},
            },
            "E99000002": {
                "name": "Kingston East",
                "region": "E12999991",
                "bands": {"A": cell(20, 75, 15)},
            },
            "E08000038": {
                "name": "Oldcode",
                "region": "E12999992",
                "bands": {"A": cell(40, 50, 10)},
            },
        },
    }


def invented_prices(drop: tuple[str, ...] = ()) -> bytes:
    lines = ["Date,Area_Code,Average_Price"]
    changes = {cc.ENGLAND: 1.5, "E99000001": 1.0, "E08000038": 2.0, "E99000004": 1.25}
    for code, change in changes.items():
        if code not in drop:
            lines += [f"2001-{month:02d}-01,{code},100" for month in range(1, 13)]
            lines += [f"2026-04-01,{code},{100 * change}", f"2026-05-01,{code},999"]
    return "\n".join(lines).encode()


def encode(data: dict) -> bytes:
    return json.dumps(data).encode()


def compare(microcosm: dict | None = None, tpa: dict | None = None) -> pd.DataFrame:
    source = ld.read_source(encode(microcosm or invented_microcosm()))
    return cc.compare(
        source,
        cc.read_tpa(encode(tpa or invented_tpa())),
        cc.read_price_change(invented_prices(), 2001, "2026-04-01"),
    )


def summary() -> dict:
    return cc.summarise(ld.read_source(encode(invented_microcosm())), compare())


# Reading


def test_tpa_bands_are_summed_with_homes_as_weights():
    row = cc.read_tpa(encode(invented_tpa())).loc["E99000004"]
    assert row["tpa_dwellings"] == 30
    assert row["tpa_home_value_gbp"] == 10 * 100 + 20 * 130
    assert row["tpa_land_value_gbp"] == 10 * 40 + 20 * 80
    assert row["tpa_homes_in_zero_land_groups"] == 0.5


def test_price_change_uses_the_year_mean_and_the_old_codes():
    change = cc.read_price_change(invented_prices(), 2001, "2026-04-01")
    assert change == {cc.ENGLAND: 1.5, "E99000001": 1, "E08000016": 2, "E99000004": 1.25}


def test_price_change_needs_all_twelve_months():
    prices = invented_prices().replace(b"2001-06-01,E99000001,100\n", b"")
    assert "E99000001" not in cc.read_price_change(prices, 2001, "2026-04-01")


# Comparing


def test_authorities_are_matched_by_code_and_wales_is_left_out():
    table = compare()
    assert list(table.index) == ["E99000001", "E99000002", "E08000016", "E99000004"]
    row = table.loc["E08000016"]
    assert (row["land_per_dwelling_gbp"], row["tpa_land_per_dwelling_gbp"]) == (30, 10)
    assert (row["land_share"], row["tpa_land_share"]) == (0.4, 0.2)
    assert row["land_per_dwelling_ratio"] == 3
    # England: 5,500 over 100 homes against 3,200 over 100 homes.
    assert row["relative_land_ratio"] == pytest.approx(3 / (55 / 32))


def test_land_ratio_is_the_value_ratio_times_the_share_ratio():
    table = compare()
    england = summary()["england"]
    for row in (table, england):
        product = row["home_value_per_dwelling_ratio"] * row["land_share_ratio"]
        assert list(pd.Series(row["land_per_dwelling_ratio"])) == pytest.approx(
            list(pd.Series(product))
        )


def test_zero_tpa_land_gives_no_ratio_and_stays_out_of_the_rankings():
    tpa = invented_tpa()
    tpa["las"]["E08000038"]["bands"]["A"] = cell(40, 50, 0)
    tpa["meta"]["national"]["land_total"] -= 400
    table = compare(tpa=tpa)
    assert pd.isna(table.at["E08000016", "land_per_dwelling_ratio"])
    source = ld.read_source(encode(invented_microcosm()))
    text = cc.tables(table, cc.summarise(source, table))
    assert "| Oldcode | " not in text.split("## Highest")[1].split("## Largest")[0]
    assert "nan" not in text


def test_summary():
    result = summary()
    assert result["authorities_compared"] == 4
    assert result["sources"]["tpa"]["value_scale"] == 0.9
    assert result["sources"]["tpa"]["kappa"] == 0.6
    assert result["largest_difference_in_homes_percent"] == 0
    assert result["welsh_authorities_left_out"] == 1
    assert result["england"]["land_value_gbp"] == 5500
    assert result["england"]["tpa_land_value_gbp"] == 3200
    assert result["tpa_homes_in_zero_land_groups"] == 0.5
    assert result["authorities_where_microcosm_land_per_dwelling_is_lower"] == 0
    assert result["settings"]["dearer"]["land_value_gbp"] == 3300
    assert result["settings"]["dearer"]["land_per_dwelling_ratio"] == pytest.approx(
        33 / 32
    )
    shares = [600 / 5500 - 500 / 3200, 1000 / 5500 - 300 / 3200]
    shares += [1200 / 5500 - 400 / 3200, 2700 / 5500 - 2000 / 3200]
    assert result["england_land_in_a_different_authority_percent"] == pytest.approx(
        50 * sum(map(abs, shares))
    )


def test_the_level_test_brings_england_to_tpas_land_share():
    # Home values are 10,000 and buildings 4,500. TPA's land share is 40%, so
    # buildings must be 6,000, and no authority runs out of land.
    result = summary()["at_tpa_land_share"]
    assert result["building_value_factor"] == pytest.approx(4 / 3)
    # Land over TPA's, per home: 0.93, 2.22, 1.5 and 1.13. Home values rank 2.5, 2.5, 1, 4.
    assert result["rank_correlation_of_ratio_with_home_value"] == pytest.approx(
        -1.5 / np.sqrt(5 * 4.5)
    )
    ratios = np.log([[1.2, 10 / 3, 3, 1.35], [14 / 15, 20 / 9, 1.5, 17 / 15]])
    before, after = ratios
    assert result["fall_in_log_ratio_standard_deviation"] == pytest.approx(
        1 - after.std() / before.std()
    )
    low, high = np.quantile(ratios, [0.1, 0.9], axis=1)
    assert result["fall_in_log_ratio_p10_to_p90"] == pytest.approx(
        1 - (high - low)[1] / (high - low)[0]
    )


def test_partial_rank_correlation():
    left, right, given = map(pd.Series, ([1, 2, 3, 4], [2, 1, 4, 3], [1, 3, 2, 4]))
    # Rank correlations are 0.6, 0.8 and 0, so nothing is explained by the third.
    assert cc._partial_rank_correlation(left, right, given) == pytest.approx(1.0)


def test_moving_prices_leaves_building_values_alone():
    later = summary()["prices_moved_to_tpa_date"]
    # Value becomes 1,000, 3,000 (England's change), 6,000 and 5,000.
    assert later["land_value_gbp"] == 15000 - (10000 - 5500)
    assert later["value_weighted_price_change"] == pytest.approx(1.5)
    assert later["authorities_given_englands_change"] == ["E99000002"]


def test_rank_correlation_gives_ties_their_mean_rank():
    left, right = pd.Series([1.0, 2, 2, 4]), pd.Series([10.0, 20, 30, 40])
    # Ranks 1, 2.5, 2.5, 4 against 1, 2, 3, 4.
    assert cc.rank_correlation(left, right) == pytest.approx(4.5 / (4.5 * 5) ** 0.5)
    assert cc.rank_correlation(left, -right) == pytest.approx(-4.5 / (4.5 * 5) ** 0.5)


@given(st.floats(min_value=0.01, max_value=100))
def test_scaling_all_of_tpa_changes_the_level_and_nothing_else(scale):
    tpa = invented_tpa()
    for area in tpa["las"].values():
        for band in area["bands"].values():
            for key in ("value_deciles", "land_deciles"):
                band[key] = [scale * x for x in band[key]]
    for key in ("value_total", "land_total"):
        tpa["meta"]["national"][key] *= scale
    before, after = compare(), compare(tpa=tpa)
    pd.testing.assert_series_equal(
        before["relative_land_ratio"], after["relative_land_ratio"]
    )
    pd.testing.assert_series_equal(
        before["land_per_dwelling_ratio"] / scale, after["land_per_dwelling_ratio"]
    )


# Refusals


def _tpa(change) -> dict:
    tpa = copy.deepcopy(invented_tpa())
    change(tpa["las"], tpa["meta"]["national"])
    return tpa


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda las, _: las.pop("E99000001"), "add up to a different dwellings"),
        (lambda _, total: total.update(land_total=3201), "different land_total"),
        (lambda las, _: las.update(E08000016=las["E08000038"]), "appears twice"),
        (
            lambda las, _: las.update(E99000009=las.pop("E99000001")),
            "only one .* E99000001, E99000009",
        ),
        (lambda las, _: las["E99000001"].update(name="Elsewhere"), "is Northtown in one"),
        (lambda las, _: las["E99000001"].update(region="E12999992"), "different region"),
        (
            lambda las, _: las["E99000001"]["bands"]["A"]["land_deciles"].pop(),
            "has 9 entries",
        ),
        (lambda las, _: las["E99000001"]["bands"]["A"].update(count=-1), "negative"),
        (lambda las, _: las["E99000001"]["bands"]["A"].update(count=0), "no homes"),
        (lambda las, _: las.clear(), "no authorities"),
    ],
)
def test_refuses_a_bad_tpa_file(change, message):
    with pytest.raises(ld.LandDatasetError, match=message):
        compare(tpa=_tpa(change))


def test_refuses_a_microcosm_authority_with_no_homes():
    microcosm = invented_microcosm()
    microcosm["rows"][0][3] = 0.0
    with pytest.raises(ld.LandDatasetError, match="no homes"):
        compare(microcosm=microcosm)


@pytest.mark.parametrize(
    "prices, message",
    [
        (b"Date,Price\n2026-04-01,1\n", "can't be read"),
        (invented_prices(drop=(cc.ENGLAND,)), "no change for England"),
    ],
)
def test_refuses_a_bad_price_file(prices, message):
    with pytest.raises(ld.LandDatasetError, match=message):
        cc.read_price_change(prices, 2001, "2026-04-01")


# The command


def _pin_all(monkeypatch, payloads: dict[str, bytes]) -> None:
    digest = {name: hashlib.sha256(data).hexdigest() for name, data in payloads.items()}
    monkeypatch.setattr(ld, "SOURCE_SHA256", digest["microcosm"])
    monkeypatch.setattr(cc, "TPA_PIN", cc.Pin("TPA's file", "", digest["tpa"]))
    monkeypatch.setattr(cc, "PRICES_PIN", cc.Pin("The prices", "", digest["prices"]))


@pytest.fixture
def files(tmp_path):
    payloads = {
        "microcosm": encode(invented_microcosm()),
        "tpa": encode(invented_tpa()),
        "prices": invented_prices(),
    }
    arguments = ["--output-dir", str(tmp_path / "out")]
    for name, data in payloads.items():
        (tmp_path / name).write_bytes(data)
        arguments += [f"--{name}", str(tmp_path / name)]
    return payloads, arguments, tmp_path / "out"


def test_command_writes_the_three_files(files, monkeypatch):
    payloads, arguments, out = files
    _pin_all(monkeypatch, payloads)
    assert cc.main(arguments) == 0
    assert {path.name for path in out.iterdir()} == {
        cc.COMPARISON_FILE,
        cc.SUMMARY_FILE,
        cc.TABLES_FILE,
    }
    rows = csv.DictReader(io.StringIO((out / cc.COMPARISON_FILE).read_text("utf-8")))
    assert [row["local_authority_code"] for row in rows][2] == "E08000016"
    assert "| Northtown | " in (out / cc.TABLES_FILE).read_text("utf-8")


@pytest.mark.parametrize("wrong", ["microcosm", "tpa", "prices"])
def test_command_refuses_a_file_that_is_not_the_pinned_one(
    files, monkeypatch, capsys, wrong
):
    payloads, arguments, out = files
    _pin_all(monkeypatch, payloads | {wrong: b"something else"})
    assert cc.main(arguments) == 1
    assert "sha256" in capsys.readouterr().err
    assert not out.exists()
