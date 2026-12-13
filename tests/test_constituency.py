"""Tests for the constituency tables, on illustrative synthetic households."""

import json
import math
from collections import defaultdict
from pathlib import Path

import jsonschema
import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from uk_land_value_tax.constituency import (
    CHANGE_THRESHOLD_GBP,
    NUMERIC_FIELDS,
    REGION_NAMES,
    UK_CODE,
    build_internal_table,
    build_tables_and_cells,
    disclosure_cells,
    validate_table_arrays,
)

SETTINGS = settings(max_examples=100, deadline=None)
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schemas" / "constituency_results.v1.json"
CONSTITUENCY_PREFIX = {"E": "E14", "W": "W07", "S": "S14", "N": "N05"}
MEAN_SOURCES = {
    "mean_lvt_gbp": "land_value_tax",
    "mean_council_tax_gbp": "council_tax",
    "mean_land_value_gbp": "land_value",
}


def finite(low, high):
    return st.floats(
        low, high, allow_nan=False, allow_infinity=False, allow_subnormal=False
    )


@st.composite
def synthetic_population(draw):
    """Illustrative synthetic survey households cloned into constituencies."""
    regions = draw(
        st.lists(st.sampled_from(sorted(REGION_NAMES)), min_size=1, max_size=4, unique=True)
    )
    constituencies = []
    for index in range(draw(st.integers(1, 6))):
        region = draw(st.sampled_from(regions))
        code = f"{CONSTITUENCY_PREFIX[region[0]]}{index:06d}"
        constituencies.append((code, region))

    columns = defaultdict(list)
    for source in range(draw(st.integers(1, 12))):
        baseline = draw(finite(-5_000, 200_000))
        # Changes cluster near the ±£1 threshold as well as far from it.
        change = draw(st.one_of(finite(-3, 3), finite(-20_000, 20_000)))
        council_tax = draw(finite(0, 5_000))
        land_value_tax = draw(finite(0, 10_000))
        land_value = draw(finite(0, 2e6))
        for _ in range(draw(st.integers(1, 4))):
            code, region = draw(st.sampled_from(constituencies))
            columns["weight"].append(draw(st.one_of(st.just(0.0), finite(0, 500))))
            columns["constituency"].append(code)
            columns["region"].append(region)
            columns["source_household_id"].append(f"synthetic-{source}")
            columns["baseline_net_income"].append(baseline)
            columns["reform_net_income"].append(baseline + change)
            columns["council_tax"].append(council_tax)
            columns["land_value_tax"].append(land_value_tax)
            columns["land_value"].append(land_value)
    return {
        name: np.array(values, dtype=object if isinstance(values[0], str) else float)
        for name, values in columns.items()
    }


def brute_force(arrays):
    """Loop over households one at a time and accumulate each table."""
    groups = defaultdict(lambda: defaultdict(float))
    members = defaultdict(set)
    for i in range(len(arrays["weight"])):
        w = float(arrays["weight"][i])
        change = float(arrays["reform_net_income"][i]) - float(arrays["baseline_net_income"][i])
        keys = [
            ("constituency", arrays["constituency"][i]),
            ("region", arrays["region"][i]),
            ("nation", UK_CODE),
        ]
        for key in keys:
            group = groups[key]
            group["households"] += w
            group["net_change"] += w * change
            group["better"] += w * (change > CHANGE_THRESHOLD_GBP)
            group["worse"] += w * (change < -CHANGE_THRESHOLD_GBP)
            for field, source in MEAN_SOURCES.items():
                group[field] += w * float(arrays[source][i])
            if w > 0:
                members[key].add(arrays["source_household_id"][i])
    return groups, members


def by_key(rows):
    return {(row["table"], row["code"]): row for row in rows}


def close(a, b, scale):
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9 * (abs(scale) + 1))


@SETTINGS
@given(arrays=synthetic_population())
def test_weighted_means_match_a_brute_force_loop(arrays):
    rows = by_key(build_internal_table(arrays))
    groups, members = brute_force(arrays)

    assert set(rows) == set(groups)
    for key, expected in groups.items():
        row = rows[key]
        total = expected["households"]
        assert close(row["households"], total, total)
        assert row["distinct_survey_households"] == len(members[key])
        if total == 0:
            assert all(row[field] is None for field in NUMERIC_FIELDS[1:])
            continue
        assert close(row["mean_net_change_gbp"] * total, expected["net_change"], 2e5 * total)
        assert close(row["share_better_off"] * total, expected["better"], total)
        assert close(row["share_worse_off"] * total, expected["worse"], total)
        for field in MEAN_SOURCES:
            assert close(row[field] * total, expected[field], 2e6 * total)


@SETTINGS
@given(arrays=synthetic_population())
def test_shares_are_proportions_that_sum_to_at_most_one(arrays):
    for row in build_internal_table(arrays):
        if row["share_better_off"] is None:
            continue
        assert 0.0 <= row["share_better_off"] <= 1.0
        assert 0.0 <= row["share_worse_off"] <= 1.0
        assert row["share_better_off"] + row["share_worse_off"] <= 1.0


@SETTINGS
@given(arrays=synthetic_population())
def test_parent_totals_equal_the_sum_of_their_constituencies(arrays):
    rows = build_internal_table(arrays)
    nation = next(row for row in rows if row["table"] == "nation")
    constituencies = [row for row in rows if row["table"] == "constituency"]
    region_of = dict(zip(arrays["constituency"], arrays["region"]))

    def weighted(row, field):
        return 0.0 if row[field] is None else row[field] * row["households"]

    parents = [(nation, constituencies)]
    for row in rows:
        if row["table"] == "region":
            children = [c for c in constituencies if region_of[c["code"]] == row["code"]]
            parents.append((row, children))
    for parent, children in parents:
        total = sum(child["households"] for child in children)
        assert close(parent["households"], total, total)
        for field in NUMERIC_FIELDS[1:]:
            expected = sum(weighted(child, field) for child in children)
            assert close(weighted(parent, field), expected, 2e6 * (total + 1))


@SETTINGS
@given(arrays=synthetic_population(), data=st.data())
def test_relabelling_clones_of_one_survey_household_keeps_distinct_counts(arrays, data):
    rows = by_key(build_internal_table(arrays))
    counts = {key: row["distinct_survey_households"] for key, row in rows.items()}

    # Give every clone of one survey household a new, unused id.
    source = data.draw(st.sampled_from(sorted(set(arrays["source_household_id"]))))
    relabelled = dict(arrays)
    relabelled["source_household_id"] = np.where(
        arrays["source_household_id"] == source, "synthetic-relabelled", arrays["source_household_id"]
    ).astype(object)
    after = by_key(build_internal_table(relabelled))
    assert {key: row["distinct_survey_households"] for key, row in after.items()} == counts

    # Split one clone into two clones of the same survey household in the same
    # constituency, halving its weight: counts and means stay the same.
    index = data.draw(st.integers(0, len(arrays["weight"]) - 1))
    split = {name: np.append(values, values[index]) for name, values in arrays.items()}
    split["weight"][index] /= 2
    split["weight"][-1] = split["weight"][index]
    after_split = by_key(build_internal_table(split))
    assert {key: row["distinct_survey_households"] for key, row in after_split.items()} == counts
    for key, row in after_split.items():
        if row["mean_net_change_gbp"] is not None and rows[key]["mean_net_change_gbp"] is not None:
            assert close(
                row["mean_net_change_gbp"], rows[key]["mean_net_change_gbp"], 2e5
            )

    # Shuffling the household order changes nothing.
    order = np.array(data.draw(st.permutations(range(len(arrays["weight"])))), dtype=int)
    shuffled = {name: values[order] for name, values in arrays.items()}
    assert {
        key: row["distinct_survey_households"]
        for key, row in by_key(build_internal_table(shuffled)).items()
    } == counts


@SETTINGS
@given(arrays=synthetic_population())
def test_cells_match_the_table_and_name_their_parents(arrays):
    rows, cells = build_tables_and_cells(arrays)
    _, members = brute_force(arrays)
    rows_by_key = by_key(rows)
    region_of = dict(zip(arrays["constituency"], arrays["region"]))

    assert [(cell["table"], cell["key"]) for cell in cells] == [
        (row["table"], row["code"]) for row in rows
    ]
    for cell in cells:
        key = (cell["table"], cell["key"])
        assert isinstance(cell["members"], frozenset)
        assert cell["members"] == frozenset(members[key])
        assert len(cell["members"]) == rows_by_key[key]["distinct_survey_households"]
        if cell["table"] == "constituency":
            assert cell["parents"] == [["region", region_of[cell["key"]]], ["nation", UK_CODE]]
            assert cell["members"] <= next(
                c["members"] for c in cells if (c["table"], c["key"]) == ("region", region_of[cell["key"]])
            )
        elif cell["table"] == "region":
            assert cell["parents"] == [["nation", UK_CODE]]
        else:
            assert cell["parents"] == []
    assert disclosure_cells(arrays) == cells


@SETTINGS
@given(arrays=synthetic_population())
def test_constituency_rows_carry_every_published_field_and_validate(arrays):
    schema = json.loads(SCHEMA_PATH.read_text())
    row_schema = schema["properties"]["rows"]["items"]
    for row in build_internal_table(arrays):
        assert set(row) == {
            "table", "code", "name", *NUMERIC_FIELDS, "withheld", "withheld_reason",
            "distinct_survey_households",
        }
        assert row["withheld"] is False and row["withheld_reason"] is None
        if row["table"] == "constituency":
            published = {
                key: value
                for key, value in row.items()
                if key not in {"table", "distinct_survey_households"}
            }
            jsonschema.validate(published, row_schema)


def small_population():
    """A fixed illustrative synthetic population."""
    return {
        "weight": np.array([2.0, 1.0, 3.0, 0.0, 4.0]),
        "constituency": np.array(
            ["E14000001", "E14000001", "E14000002", "E14000002", "W07000001"], dtype=object
        ),
        "region": np.array(
            ["E12000007", "E12000007", "E12000008", "E12000008", "W92000004"], dtype=object
        ),
        "source_household_id": np.array(["a", "a", "b", "c", "a"], dtype=object),
        "baseline_net_income": np.array([30_000.0, 30_000.0, 20_000.0, 10_000.0, 30_000.0]),
        "reform_net_income": np.array([30_500.0, 30_500.0, 19_999.5, 9_000.0, 30_500.0]),
        "council_tax": np.array([2_000.0, 2_000.0, 1_500.0, 1_000.0, 2_000.0]),
        "land_value_tax": np.array([1_500.0, 1_500.0, 1_500.5, 2_000.0, 1_500.0]),
        "land_value": np.array([150_000.0, 150_000.0, 150_050.0, 200_000.0, 150_000.0]),
    }


def test_a_fixed_population_gives_hand_computed_rows():
    rows = by_key(
        build_internal_table(
            small_population(),
            constituency_names={
                "E14000001": "Synthetic North",
                "E14000002": "Synthetic South",
                "W07000001": "Synthetic West",
                "S14000001": "Synthetic Empty",
            },
        )
    )
    north = rows[("constituency", "E14000001")]
    assert north["name"] == "Synthetic North"
    assert north["households"] == 3.0
    assert north["mean_net_change_gbp"] == pytest.approx(500.0)
    assert north["share_better_off"] == 1.0
    assert north["share_worse_off"] == 0.0
    assert north["distinct_survey_households"] == 1  # two clones of "a"

    south = rows[("constituency", "E14000002")]
    # Household "c" has zero weight: it changes no figure and is not counted.
    assert south["households"] == 3.0
    assert south["mean_net_change_gbp"] == pytest.approx(-0.5)
    assert south["share_better_off"] == 0.0 and south["share_worse_off"] == 0.0
    assert south["distinct_survey_households"] == 1

    empty = rows[("constituency", "S14000001")]
    assert empty["households"] == 0.0
    assert empty["distinct_survey_households"] == 0
    assert all(empty[field] is None for field in NUMERIC_FIELDS[1:])

    nation = rows[("nation", UK_CODE)]
    assert nation["name"] == "United Kingdom"
    assert nation["households"] == 10.0
    assert nation["distinct_survey_households"] == 2  # "a" counted once across clones
    assert nation["mean_net_change_gbp"] == pytest.approx((3 * 500 - 1.5 + 4 * 500) / 10)
    assert [key for key in rows if key[0] == "region"] == [
        ("region", "E12000007"),
        ("region", "E12000008"),
        ("region", "W92000004"),
    ]


def test_a_listed_constituency_with_no_households_gets_an_empty_cell():
    cells = disclosure_cells(
        small_population(),
        constituency_names={
            "E14000001": "Synthetic North",
            "E14000002": "Synthetic South",
            "W07000001": "Synthetic West",
            "S14000001": "Synthetic Empty",
        },
    )
    empty = next(cell for cell in cells if cell["key"] == "S14000001")
    assert empty == {
        "table": "constituency",
        "key": "S14000001",
        "members": frozenset(),
        "parents": [["nation", UK_CODE]],
    }


def test_an_unlisted_constituency_is_refused():
    with pytest.raises(ValueError, match="missing from the names lookup"):
        build_internal_table(small_population(), constituency_names={"E14000001": "Only"})


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda a: a.pop("land_value"), "missing household arrays: land_value"),
        (lambda a: a.update(weight=a["weight"][:-1]), "equal lengths"),
        (lambda a: a["weight"].__setitem__(0, -1.0), "non-negative"),
        (lambda a: a["land_value"].__setitem__(0, np.nan), "finite"),
        (lambda a: a["constituency"].__setitem__(0, "E1400001"), "malformed constituency"),
        (lambda a: a["region"].__setitem__(4, "WALES"), "unknown region"),
        (lambda a: a["region"].__setitem__(1, "E12000001"), "more than one region"),
        (lambda a: a["region"].__setitem__(4, "E12000001"), "nation differs"),
        (lambda a: a["source_household_id"].__setitem__(0, ""), "source survey household id"),
    ],
)
def test_validation_refuses_malformed_arrays(mutate, message):
    arrays = small_population()
    mutate(arrays)
    with pytest.raises(ValueError, match=message):
        validate_table_arrays(arrays)
