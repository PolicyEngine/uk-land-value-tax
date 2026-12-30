"""The land dataset exporter, on an invented source in the real structure."""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import math
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from uk_land_value_tax import land_dataset as ld


def invented_source() -> dict:
    """Five made-up authorities. Every number is invented."""
    return {
        "basis_year": 2001,
        "built_on": "2001-02-03",
        "columns": list(ld.SOURCE_COLUMNS),
        "kind": "uk_la_land_shares",
        "method": "invented-method",
        "mhclg_land_per_new_home": [1.0, None, 3.0, 4.0, None],
        "mhclg_pattern": {
            "central": {"land": [410.0, None, 0.0, 1530.0, None]},
            "other": {"land": [1.0, None, 2.0, 3.0, None]},
        },
        "rows": [
            ["E99000001", "Northtown", "E12999991", 10.0, 2.5, ["a", "b:c"]],
            ["E99000002", "Kingston, East", "E12999991", 20.0, 0.0, []],
            ["E99000003", "Emptyham", "E12999992", 0.0, 0.0, ["a"]],
            ["E99000004", "Southtown", "E12999992", 40.0, 4.0, ["a"]],
            ["W99000001", "Trefôr", "W92999999", 7.0, 1.0, ["a"]],
        ],
        "schema_version": 1,
        "stock_date": "2001-01-01",
        "tpa_land_share": [0.1, None, 0.3, 0.4, None],
        "variants": {
            "central": {
                "kappa": 0.8,
                "land": [449.0, 1251.0, 0.0, 1549.0, 333.25],
                "value": [1049.0, 2000.0, 0.0, 3151.0, 700.5],
            },
            "own_value": {
                "kappa": 0.7,
                "land": [500.0, 1500.0, 0.0, 1600.0, 350.0],
                "value": [2000.0, 3000.0, 0.0, 6400.0, 1400.0],
            },
            "shared_value": {
                "kappa": 1.25,
                "land": [100.0, 200.0, 0.0, 300.0, 70.05],
            },
        },
    }


def encode(source: dict) -> bytes:
    return json.dumps(source).encode("utf-8")


def build(source: dict, **options) -> dict[str, bytes]:
    return ld.build_files(encode(source), allow_unpinned=True, **options)


def rows_of(content: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(content.decode("utf-8"))))


def main_rows(source: dict, **options) -> dict[str, dict[str, str]]:
    rows = rows_of(build(source, **options)[ld.MAIN_FILE])
    return {row["local_authority_code"]: row for row in rows}


def alternative_rows(source: dict, **options) -> dict[tuple[str, str], dict[str, str]]:
    rows = rows_of(build(source, **options)[ld.ALTERNATIVES_FILE])
    return {(row["setting"], row["local_authority_code"]): row for row in rows}


def metadata_of(source: dict, **options) -> dict:
    return json.loads(build(source, **options)[ld.METADATA_FILE])


# What the files hold


def test_main_file_has_the_agreed_columns_and_source_numbers():
    rows = main_rows(invented_source())
    assert list(rows) == [row[0] for row in invented_source()["rows"]]
    assert rows["E99000001"] == {
        "local_authority_code": "E99000001",
        "local_authority_name": "Northtown",
        "region_code": "E12999991",
        "nation": "E",
        "dwellings": "10.0",
        "social_rented_dwellings": "2.5",
        "home_value_gbp": "1049.0",
        "land_value_gbp": "449.0",
        "building_value_gbp": "600.0",
        "land_share": repr(449.0 / 1049.0),
        "land_per_dwelling_gbp": "44.9",
        "source_flags": "a;b:c",
    }
    assert rows["E99000002"]["local_authority_name"] == "Kingston, East"
    assert rows["E99000002"]["source_flags"] == ""


def test_welsh_authority():
    row = main_rows(invented_source(), include_comparison=True)["W99000001"]
    assert row["nation"] == "W"
    assert row["local_authority_name"] == "Trefôr"
    assert row[ld.COMPARISON_COLUMN] == ""


def test_zero_value_row_has_zero_share_and_no_land_per_dwelling():
    row = main_rows(invented_source())["E99000003"]
    assert float(row["land_share"]) == 0
    assert row["land_per_dwelling_gbp"] == ""


def test_zero_value_row_keeps_zero_share_when_land_is_within_tolerance():
    source = invented_source()
    source["variants"]["central"]["land"][2] = 1.0
    row = main_rows(source)["E99000003"]
    assert float(row["land_share"]) == 0
    assert float(row["building_value_gbp"]) == -1


def test_variant_with_and_without_its_own_value():
    rows = alternative_rows(invented_source())
    own = rows["own_value", "E99000001"]
    assert float(own["home_value_gbp"]) == 2000
    assert float(own["land_share"]) == 0.25
    shared = rows["shared_value", "E99000001"]
    assert float(shared["home_value_gbp"]) == 1049
    assert float(shared["land_share"]) == 100 / 1049


def test_all_settings_by_default_and_a_pick_in_source_order():
    source = invented_source()
    assert len(alternative_rows(source)) == 15
    assert {name for name, _ in alternative_rows(source)} == set(source["variants"])
    picked = build(source, settings=["shared_value", "central"])
    names = [row["setting"] for row in rows_of(picked[ld.ALTERNATIVES_FILE])]
    assert names == ["central"] * 5 + ["shared_value"] * 5
    assert picked == build(source, settings=["central", "shared_value"])


def test_open_options_add_nothing_unless_given():
    source = invented_source()
    plain = main_rows(source)["E99000001"]
    assert list(plain) == list(ld.MAIN_COLUMNS)
    metadata = metadata_of(source)
    assert metadata["lower_level_setting"] is None
    assert metadata["lower_level_factor"] is None
    assert metadata["round_gbp"] is None
    assert metadata["round_share"] is None
    assert metadata["round_per_dwelling_gbp"] is None
    assert metadata["includes_mhclg_comparison"] is False


def test_lower_level_and_comparison_columns():
    rows = main_rows(
        invented_source(), lower_level="shared_value", include_comparison=True
    )
    assert float(rows["E99000004"][ld.LOWER_LEVEL_COLUMN]) == 300
    assert float(rows["E99000004"][ld.COMPARISON_COLUMN]) == 1530
    assert float(rows["E99000003"][ld.COMPARISON_COLUMN]) == 0
    assert rows["E99000002"][ld.COMPARISON_COLUMN] == ""


def test_lower_level_factor_scales_central_land():
    source = invented_source()
    plain = main_rows(source)
    rows = main_rows(source, lower_level_factor=0.9)
    for code, land in zip(rows, source["variants"]["central"]["land"], strict=True):
        assert float(rows[code].pop(ld.LOWER_LEVEL_COLUMN)) == land * 0.9
    assert rows == plain
    metadata = metadata_of(source, lower_level_factor=0.9)
    assert metadata["lower_level_factor"] == 0.9
    assert metadata["lower_level_setting"] is None
    described = metadata["columns"][ld.MAIN_FILE][ld.LOWER_LEVEL_COLUMN]
    assert "central land value times 0.9" in described


def test_lower_level_factor_applies_before_rounding():
    # 449 x 0.8 = 359.2 gives 400. Rounding 449 first would give 320, then 300.
    row = main_rows(invented_source(), lower_level_factor=0.8, round_gbp=100)[
        "E99000001"
    ]
    assert row[ld.LOWER_LEVEL_COLUMN] == "400"


def test_rounded_shares_and_land_per_dwelling():
    options = {"round_share": 3, "round_per_dwelling_gbp": 10}
    source = invented_source()
    rows = main_rows(source, **options)
    assert rows["E99000001"]["land_share"] == "0.428"
    # 449 / 10 = 44.9 unrounded.
    assert rows["E99000001"]["land_per_dwelling_gbp"] == "40"
    assert rows["E99000003"]["land_share"] == "0.0"
    assert rows["E99000003"]["land_per_dwelling_gbp"] == ""
    alternatives = alternative_rows(source, round_share=3)
    assert alternatives["shared_value", "E99000001"]["land_share"] == "0.095"

    metadata = metadata_of(source, **options)
    assert metadata["round_share"] == 3
    assert metadata["round_per_dwelling_gbp"] == 10
    assert metadata["rounding"] == (
        "Land and home values are as in the source. The shares themselves are rounded "
        "to 3 decimal places. Land per dwelling is rounded to the nearest £10, with "
        "ties to the even multiple."
    )
    both = metadata_of(source, round_gbp=100, round_share=1)["rounding"]
    assert both.endswith(
        "Shares use the unrounded values. The shares themselves are rounded to 1 "
        "decimal place."
    )
    main = metadata["columns"][ld.MAIN_FILE]
    assert "Rounded to 3" in main["land_share"]
    assert "Rounded to 3" in metadata["columns"][ld.ALTERNATIVES_FILE]["land_share"]
    assert "nearest £10." in main["land_per_dwelling_gbp"]


# sha256 of the CSVs from the exporter as first merged (d2fdd39).
FIRST_CSVS = [
    (
        {},
        "6c462f2cd2f416a6388ef3d963ad73f5aa679dc56940970f3996b6bbaf74f5a1",
        "9bac5d6d3e5143d642da718cd1e6ed038f96ecbe244e4431ec3cae09413677a9",
    ),
    (
        {"lower_level": "own_value", "include_comparison": True, "round_gbp": 100},
        "4f231024cccc291871bbd02546f846202052658b5d3513ddd870bca90d8644b0",
        "480b3b47c28b0bf26539dd4802d15f7d060eb613e1bc374e67e8f835f936ea6f",
    ),
]


@pytest.mark.parametrize("options, main, alternatives", FIRST_CSVS)
def test_csvs_are_unchanged_without_the_newer_options(options, main, alternatives):
    files = build(invented_source(), **options)
    assert hashlib.sha256(files[ld.MAIN_FILE]).hexdigest() == main
    assert hashlib.sha256(files[ld.ALTERNATIVES_FILE]).hexdigest() == alternatives


def test_rounding_keeps_the_row_sum_and_the_unrounded_share():
    rows = main_rows(
        invented_source(),
        round_gbp=100,
        lower_level="shared_value",
        include_comparison=True,
    )
    row = rows["E99000001"]
    assert row["home_value_gbp"] == "1000"
    assert row["land_value_gbp"] == "400"
    assert row["building_value_gbp"] == "600"
    assert float(row["land_share"]) == 449 / 1049
    assert float(row["land_per_dwelling_gbp"]) == 40
    # Rounding 1,602 on its own would give 1,600, which would break the sum.
    row = rows["E99000004"]
    assert (row["home_value_gbp"], row["land_value_gbp"]) == ("3200", "1500")
    assert row["building_value_gbp"] == "1700"
    assert rows["W99000001"][ld.LOWER_LEVEL_COLUMN] == "100"
    assert rows["E99000001"][ld.COMPARISON_COLUMN] == "400"
    assert rows["E99000002"][ld.COMPARISON_COLUMN] == ""


def test_rounding_can_make_building_value_minus_one_multiple():
    source = invented_source()
    source["variants"]["central"]["value"][0] = 1499.5
    source["variants"]["central"]["land"][0] = 1500.5
    row = main_rows(source, round_gbp=1000)["E99000001"]
    assert (row["home_value_gbp"], row["land_value_gbp"]) == ("1000", "2000")
    assert row["building_value_gbp"] == "-1000"
    assert "minus one multiple" in metadata_of(source, round_gbp=1000)["rounding"]


def test_rounding_to_one_pound_can_make_building_value_minus_two():
    source = invented_source()
    # Land is £1 above value, and both are ties: 100.5 goes to 100, 101.5 to 102.
    source["variants"]["central"]["value"][0] = 100.5
    source["variants"]["central"]["land"][0] = 101.5
    row = main_rows(source, round_gbp=1)["E99000001"]
    assert (row["home_value_gbp"], row["land_value_gbp"]) == ("100", "102")
    assert row["building_value_gbp"] == "-2"
    metadata = metadata_of(source, round_gbp=1)
    assert "minus two if the multiple is £1" in metadata["rounding"]
    description = metadata["columns"][ld.MAIN_FILE]["building_value_gbp"]
    assert "up to £2 if the values are rounded to the nearest £1" in description


@pytest.mark.parametrize(
    ("round_gbp", "lowest"), [(1, -2), (2, -2), (3, -3), (10, -10), (1000, -1000)]
)
def test_rounded_building_value_goes_no_lower_than_the_metadata_says(round_gbp, lowest):
    # Land as far above value as the source may have it, in steps of 25p.
    value = [quarters / 4 for quarters in range(16 * round_gbp)]
    source = invented_source()
    source["rows"] = [
        [f"E99{i:06d}", f"Place {i}", "E12999991", 1.0, 0.0, []]
        for i in range(len(value))
    ]
    land = [pounds + ld.LAND_TOLERANCE_GBP for pounds in value]
    source["variants"] = {"central": {"kappa": 0.8, "land": land, "value": value}}
    for name in ("mhclg_pattern", "mhclg_land_per_new_home", "tpa_land_share"):
        del source[name]
    rows = main_rows(source, round_gbp=round_gbp).values()
    assert min(int(row["building_value_gbp"]) for row in rows) == lowest


def test_rounding_applies_to_the_alternatives():
    row = alternative_rows(invented_source(), round_gbp=100)[
        "shared_value", "E99000001"
    ]
    assert (row["land_value_gbp"], row["home_value_gbp"]) == ("100", "1000")
    assert float(row["land_share"]) == 100 / 1049


def test_metadata():
    source = invented_source()
    metadata = metadata_of(source, lower_level="own_value", round_gbp=1000)
    assert metadata["status"] == "draft"
    assert metadata["source"] == {
        "repository": None,
        "commit": None,
        "path": None,
        "sha256": hashlib.sha256(encode(source)).hexdigest(),
        "pinned": False,
        "built_on": "2001-02-03",
        "basis_year": 2001,
        "stock_date": "2001-01-01",
        "method": "invented-method",
    }
    assert metadata["settings"] == {
        "central": {"kappa": 0.8},
        "own_value": {"kappa": 0.7},
        "shared_value": {"kappa": 1.25},
    }
    assert metadata["rows_by_nation"] == {"E": 4, "W": 1}
    assert "Scotland" in metadata["coverage"]
    assert "Northern Ireland" in metadata["coverage"]
    assert "£1,000" in metadata["rounding"]


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"lower_level": "own_value", "include_comparison": True, "round_gbp": 10},
        {"lower_level_factor": 0.9, "round_share": 3, "round_per_dwelling_gbp": 10},
    ],
)
def test_metadata_describes_every_column(options):
    files = build(invented_source(), **options)
    described = json.loads(files[ld.METADATA_FILE])["columns"]
    for name in (ld.MAIN_FILE, ld.ALTERNATIVES_FILE):
        header = files[name].decode("utf-8").splitlines()[0].split(",")
        assert header == list(described[name])


def test_metadata_lists_flags_on_every_row_only_if_they_are():
    source = invented_source()
    assert metadata_of(source)["flags_on_every_row"] == []
    source["rows"][1][5] = ["c", "a"]
    assert metadata_of(source)["flags_on_every_row"] == ["a"]


def test_metadata_lists_settings_that_repeat_central_only_if_they_do():
    source = invented_source()
    central = source["variants"]["central"]
    source["variants"]["repeat"] = {"kappa": 0.8, "land": central["land"]}
    source["variants"]["other_value"] = {**central, "value": [9e3] * 5}
    assert metadata_of(source)["settings_same_as_central"] == ["repeat"]
    source["variants"]["repeat"]["land"] = [*central["land"][:4], 333.0]
    assert metadata_of(source)["settings_same_as_central"] == []


def test_metadata_gives_current_codes_for_the_flagged_authorities():
    source = invented_source()
    assert metadata_of(source)["superseded_codes"] == {}
    source["rows"][0][0] = "E08000016"
    source["rows"][0][5] = ["code_alias"]
    source["rows"][1][5] = ["code_alias"]
    assert metadata_of(source)["superseded_codes"] == {
        "E08000016": "E08000038",
        "E99000002": None,
    }
    assert next(iter(main_rows(source))) == "E08000016"


def test_attribution_is_the_text_in_the_methods_note():
    note = (Path(__file__).parents[1] / "docs/land-dataset-methods.md").read_text(
        encoding="utf-8"
    )
    quoted = [line[1:].strip() for line in note.splitlines() if line.startswith(">")]
    assert "\n".join(quoted) == ld.ATTRIBUTION


def test_mhclg_flags_are_only_there_with_the_comparison():
    source = invented_source()
    source["rows"][0][5] = ["a", "mhclg_capped:central", "scilly_imputed", "code_alias"]
    source["rows"][1][5] = ["mhclg_missing:other"]
    rows = main_rows(source)
    assert rows["E99000001"]["source_flags"] == "a;code_alias"
    assert rows["E99000002"]["source_flags"] == ""
    described = metadata_of(source)["columns"][ld.MAIN_FILE]["source_flags"]
    assert "MHCLG's patterns are left out" in described

    rows = main_rows(source, include_comparison=True)
    assert rows["E99000001"]["source_flags"] == (
        "a;mhclg_capped:central;scilly_imputed;code_alias"
    )
    assert rows["E99000002"]["source_flags"] == "mhclg_missing:other"
    metadata = metadata_of(source, include_comparison=True)
    assert "left out" not in metadata["columns"][ld.MAIN_FILE]["source_flags"]

    for row in source["rows"]:
        row[5] = ["a", "mhclg_capped:central"]
    assert metadata_of(source)["flags_on_every_row"] == ["a"]
    both = metadata_of(source, include_comparison=True)["flags_on_every_row"]
    assert both == ["a", "mhclg_capped:central"]


def test_licence_notice_is_the_whole_of_the_models():
    # sha256 of the model's LICENSE at fef94f9.
    assert hashlib.sha256(ld.TPA_LICENCE.encode("utf-8")).hexdigest() == (
        "4ad0c70a2318b5ce74236310b721e67a8d245826000ee80e958576b9b484abf6"
    )


# The pin


def test_pinned_source_records_where_it_came_from(monkeypatch):
    payload = encode(invented_source())
    monkeypatch.setattr(ld, "SOURCE_SHA256", hashlib.sha256(payload).hexdigest())
    for allow_unpinned in (False, True):
        files = ld.build_files(payload, allow_unpinned=allow_unpinned)
        recorded = json.loads(files[ld.METADATA_FILE])["source"]
        assert recorded["pinned"] is True
        assert recorded["repository"] == "PolicyEngine/microcosm"
        assert recorded["commit"] == ld.SOURCE_COMMIT
        assert recorded["path"] == ld.SOURCE_PATH
        metadata = json.loads(files[ld.METADATA_FILE])
        assert metadata["status"] == "draft"
        assert metadata["attribution"] == ld.ATTRIBUTION
        assert "awaiting legal confirmation" in metadata["attribution_status"]
        assert metadata["tax_policy_associates_licence"] == ld.TPA_LICENCE


def test_unpinned_source_gets_no_attribution():
    metadata = metadata_of(invented_source())
    assert metadata["attribution"] is None
    assert metadata["tax_policy_associates_licence"] is None
    assert "isn't it" in metadata["attribution_status"]


def test_refuses_an_unpinned_source():
    with pytest.raises(ld.LandDatasetError, match="sha256"):
        ld.build_files(encode(invented_source()))


# Refusals


def _set(*path, value):
    def change(source):
        target = source
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value

    return change


def _drop(*path):
    def change(source):
        target = source
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]

    return change


REFUSALS = {
    "schema version": (_set("schema_version", value=2), "schema_version"),
    "kind": (_set("kind", value="something_else"), "kind"),
    "columns": (_set("columns", 3, value="homes"), "columns"),
    "no rows": (_set("rows", value=[]), "no rows"),
    "short row": (_drop("rows", 1, 5), "Row 1 has 5 entries"),
    "repeated code": (_set("rows", 1, 0, value="E99000001"), "appears twice"),
    "other nation": (_set("rows", 1, 0, value="S99000001"), "neither England"),
    "flags": (_set("rows", 1, 5, value=["a;b"]), "flags for E99000002"),
    "short land": (_drop("variants", "shared_value", "land", 0), "has 4 entries"),
    "short central value": (_drop("variants", "central", "value", 0), "has 4 entries"),
    "short own value": (_drop("variants", "own_value", "value", 0), "has 4 entries"),
    "short pattern": (_drop("mhclg_pattern", "other", "land", 0), "has 4 entries"),
    "short unused list": (_drop("tpa_land_share", 0), "has 4 entries"),
    "no central": (_drop("variants", "central"), "central setting is missing"),
    "no central value": (_drop("variants", "central", "value"), "no value list"),
    "no central land": (_drop("variants", "central", "land"), "no land list"),
    "gap in central value": (
        _set("variants", "central", "value", 0, value=None),
        "not a number",
    ),
    "gap in land": (_set("variants", "own_value", "land", 0, value=None), "not a number"),
    "null own value": (_set("variants", "own_value", "value", value=None), "not a list"),
    "text number": (_set("rows", 0, 3, value="10"), "not a number"),
    "negative land": (_set("variants", "own_value", "land", 0, value=-1.0), "negative"),
    "negative dwellings": (_set("rows", 0, 3, value=-1.0), "negative"),
    "negative social homes": (_set("rows", 0, 4, value=-1.0), "negative"),
    "negative comparison": (
        _set("mhclg_pattern", "central", "land", 0, value=-1.0),
        "negative",
    ),
    "NaN land": (_set("variants", "central", "land", 0, value=math.nan), "finite"),
    "infinite value": (_set("variants", "central", "value", 0, value=math.inf), "finite"),
    "huge integer": (_set("variants", "central", "value", 0, value=10**400), "finite"),
    "NaN comparison": (
        _set("mhclg_pattern", "central", "land", 0, value=math.nan),
        "finite",
    ),
    "infinite kappa": (_set("variants", "central", "kappa", value=math.inf), "finite"),
    "no kappa": (_drop("variants", "central", "kappa"), "kappa"),
    "land above value + 1": (
        _set("variants", "shared_value", "land", 0, value=1050.01),
        "above value \\+ 1 for E99000001",
    ),
    "land per dwelling overflows": (
        _set("rows", 0, 3, value=5e-324),
        "Land per dwelling is not a finite",
    ),
    "no build date": (_drop("built_on"), "built_on"),
    "no basis year": (_drop("basis_year"), "basis_year"),
}


@pytest.mark.parametrize("change, message", REFUSALS.values(), ids=REFUSALS.keys())
def test_refuses_a_bad_source_and_writes_nothing(change, message, tmp_path, capsys):
    source = invented_source()
    change(source)
    with pytest.raises(ld.LandDatasetError, match=message):
        build(source)

    path = tmp_path / "source.json"
    path.write_bytes(encode(source))
    out = tmp_path / "out"
    arguments = ["--input", str(path), "--output-dir", str(out), "--allow-unpinned"]
    assert ld.main(arguments) == 1
    assert "error:" in capsys.readouterr().err
    assert not out.exists()


def test_accepts_land_at_value_plus_one():
    source = invented_source()
    source["variants"]["shared_value"]["land"][0] = 1050.0
    build(source)


@pytest.mark.parametrize("payload", [b"not json", b"\xff", b"[]"])
def test_refuses_a_file_that_is_not_a_json_object(payload):
    with pytest.raises(ld.LandDatasetError, match="source"):
        ld.build_files(payload, allow_unpinned=True)


@pytest.mark.parametrize(
    "options, message",
    [
        ({"settings": ["central", "nope"]}, "Unknown setting 'nope'"),
        ({"settings": []}, "No settings"),
        ({"lower_level": "nope"}, "Unknown setting 'nope'"),
        ({"round_gbp": 0}, "whole number of pounds"),
        ({"round_gbp": -100}, "whole number of pounds"),
        ({"round_per_dwelling_gbp": 0}, "whole number of pounds"),
        ({"round_share": 0}, "decimal places"),
        ({"lower_level_factor": 0.0}, "above 0 and below 1"),
        ({"lower_level_factor": 1.0}, "above 0 and below 1"),
        ({"lower_level_factor": -0.9}, "above 0 and below 1"),
        ({"lower_level_factor": math.nan}, "above 0 and below 1"),
        ({"lower_level": "central", "lower_level_factor": 0.9}, "not both"),
    ],
)
def test_refuses_bad_options(options, message):
    with pytest.raises(ld.LandDatasetError, match=message):
        build(invented_source(), **options)


def test_refuses_a_comparison_the_source_does_not_have():
    source = invented_source()
    del source["mhclg_pattern"]["central"]
    build(source)
    with pytest.raises(ld.LandDatasetError, match="no central MHCLG pattern"):
        build(source, include_comparison=True)


# The command


@pytest.mark.parametrize(
    ("arguments", "options"),
    [
        (["--lower-level", "shared_value"], {"lower_level": "shared_value"}),
        (["--lower-level-factor", "0.9"], {"lower_level_factor": 0.9}),
    ],
)
def test_command_passes_every_option_on_and_reruns_are_identical(
    arguments, options, tmp_path
):
    path = tmp_path / "source.json"
    path.write_bytes(encode(invented_source()))
    outputs = []
    for name in ("first", "second"):
        out = tmp_path / name
        assert (
            ld.main(
                [
                    "--input", str(path), "--output-dir", str(out), "--allow-unpinned",
                    "--settings", "own_value", "central",
                    *arguments,
                    "--round-gbp", "10",
                    "--round-share", "2",
                    "--round-per-dwelling-gbp", "5",
                    "--include-comparison",
                ]
            )
            == 0
        )  # fmt: skip
        outputs.append({file.name: file.read_bytes() for file in out.iterdir()})
    assert outputs[0] == outputs[1]
    assert outputs[0] == build(
        invented_source(),
        settings=["own_value", "central"],
        round_gbp=10,
        round_share=2,
        round_per_dwelling_gbp=5,
        include_comparison=True,
        **options,
    )


def test_command_refuses_two_lower_levels(tmp_path, capsys):
    out = tmp_path / "out"
    with pytest.raises(SystemExit):
        ld.main(
            [
                "--download", "--output-dir", str(out),
                "--lower-level", "central", "--lower-level-factor", "0.9",
            ]
        )  # fmt: skip
    assert "not allowed with" in capsys.readouterr().err
    assert not out.exists()


def test_failed_write_leaves_the_earlier_files_alone(tmp_path, monkeypatch):
    before = build(invented_source())
    ld.write_files(before, tmp_path)
    write_bytes = ld.Path.write_bytes

    def fail_on_metadata(path, content):
        if ld.METADATA_FILE in path.name:
            raise OSError("disk full")
        return write_bytes(path, content)

    monkeypatch.setattr(ld.Path, "write_bytes", fail_on_metadata)
    with pytest.raises(OSError, match="disk full"):
        ld.write_files(build(invented_source(), round_gbp=100), tmp_path)
    assert {file.name: file.read_bytes() for file in tmp_path.iterdir()} == before


def test_command_refuses_an_unpinned_file(tmp_path, capsys):
    path = tmp_path / "source.json"
    path.write_bytes(encode(invented_source()))
    out = tmp_path / "out"
    assert ld.main(["--input", str(path), "--output-dir", str(out)]) == 1
    assert "sha256" in capsys.readouterr().err
    assert not out.exists()


def test_download_reads_the_pinned_address_and_checks_it(tmp_path, monkeypatch):
    payload = encode(invented_source())
    asked = []

    def urlopen(url, timeout):
        asked.append(url)
        return io.BytesIO(payload)

    monkeypatch.setattr(ld.urllib.request, "urlopen", urlopen)
    out = tmp_path / "out"
    arguments = ["--download", "--output-dir", str(out)]
    assert ld.main(arguments) == 1
    assert not out.exists()
    monkeypatch.setattr(ld, "SOURCE_SHA256", hashlib.sha256(payload).hexdigest())
    assert ld.main(arguments) == 0
    assert set(asked) == {ld.SOURCE_URL}
    assert ld.SOURCE_COMMIT in ld.SOURCE_URL


# Properties

POUNDS = st.floats(min_value=0, max_value=1e12)
HOMES = st.just(0.0) | st.floats(min_value=1, max_value=1e6)
FRACTION = st.floats(min_value=0, max_value=1)


@st.composite
def sources(draw):
    """A valid source of any size, where a setting may lack its own values."""
    size = draw(st.integers(min_value=1, max_value=8))

    def column(strategy):
        return draw(st.lists(strategy, min_size=size, max_size=size))

    def land_under(values):
        return [
            value * fraction
            for value, fraction in zip(values, column(FRACTION), strict=True)
        ]

    source = invented_source()
    source["rows"] = [
        [f"{nation}99{i:06d}", f"Place {i}", f"E1299{i:04d}", homes, homes / 4, [f"f{i}"]]
        for i, (nation, homes) in enumerate(
            zip(column(st.sampled_from("EW")), column(HOMES), strict=True)
        )
    ]
    central_value, own_value = column(POUNDS), column(POUNDS)
    source["variants"] = {
        "central": {
            "kappa": 0.8, "land": land_under(central_value), "value": central_value,
        },
        "own_value": {
            "kappa": 0.7, "land": land_under(own_value), "value": own_value,
        },
        "shared_value": {"kappa": 1.25, "land": land_under(central_value)},
    }  # fmt: skip
    source["mhclg_pattern"] = {"central": {"land": column(st.none() | POUNDS)}}
    source["mhclg_land_per_new_home"] = [None] * size
    source["tpa_land_share"] = [None] * size
    return source


def reordered(source: dict, order: list[int]) -> dict:
    """The same source with its rows, and every list beside them, reordered."""
    moved = copy.deepcopy(source)
    moved["rows"] = [source["rows"][i] for i in order]
    for group in ("variants", "mhclg_pattern"):
        for name, entry in source[group].items():
            for key in {"land", "value"} & set(entry):
                moved[group][name][key] = [entry[key][i] for i in order]
    return moved


@given(data=st.data(), source=sources(), round_gbp=st.none() | st.integers(1, 10**6))
def test_reordering_the_source_never_mixes_authorities_up(data, source, round_gbp):
    order = data.draw(st.permutations(range(len(source["rows"]))))
    options = {
        "round_gbp": round_gbp,
        "round_share": 3,
        "round_per_dwelling_gbp": 100,
        "lower_level_factor": 0.9,
        "include_comparison": True,
    }
    moved = reordered(source, order)
    assert main_rows(moved, **options) == main_rows(source, **options)
    assert alternative_rows(moved, **options) == alternative_rows(source, **options)


@given(source=sources())
def test_totals_and_every_number_survive_the_export(source):
    rows = main_rows(source, include_comparison=True)
    central = source["variants"]["central"]
    land = [float(row["land_value_gbp"]) for row in rows.values()]
    value = [float(row["home_value_gbp"]) for row in rows.values()]
    assert math.fsum(land) == math.fsum(central["land"])
    assert math.fsum(value) == math.fsum(central["value"])
    assert land == central["land"]
    assert value == central["value"]
    for i, row in enumerate(rows.values()):
        assert float(row["dwellings"]) == source["rows"][i][3]
        assert row["source_flags"] == f"f{i}"
        comparison = source["mhclg_pattern"]["central"]["land"][i]
        shown = row[ld.COMPARISON_COLUMN]
        assert (None if shown == "" else float(shown)) == comparison
    alternatives = alternative_rows(source)
    for name, entry in source["variants"].items():
        values = entry.get("value", central["value"])
        for i, code in enumerate(rows):
            row = alternatives[name, code]
            assert float(row["land_value_gbp"]) == entry["land"][i]
            assert float(row["home_value_gbp"]) == values[i]


@given(
    source=sources(),
    round_gbp=st.none() | st.integers(1, 10**6),
    factor=st.floats(0, 1, exclude_min=True, exclude_max=True),
)
def test_lower_level_from_a_factor_is_never_above_central(source, round_gbp, factor):
    rows = main_rows(source, round_gbp=round_gbp, lower_level_factor=factor)
    for row in rows.values():
        assert 0 <= float(row[ld.LOWER_LEVEL_COLUMN]) <= float(row["land_value_gbp"])


@given(source=sources(), round_gbp=st.none() | st.integers(1, 10**6))
def test_land_and_building_add_up_to_value(source, round_gbp):
    for row in main_rows(source, round_gbp=round_gbp).values():
        land, building, value = (
            row[f"{name}_value_gbp"] for name in ("land", "building", "home")
        )
        if round_gbp is None:
            assert float(land) + float(building) == pytest.approx(float(value))
        else:
            assert int(land) + int(building) == int(value)
            assert int(land) % round_gbp == int(value) % round_gbp == 0
