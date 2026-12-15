"""Tests for the constituency tables, on illustrative synthetic households."""

import json
import math
import time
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
    _shares,
    build_internal_table,
    build_tables_and_cells,
    disclosure_cells,
    validate_table_arrays,
)

SETTINGS = settings(max_examples=100, deadline=None)
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schemas" / "constituency_results.v1.json"
CONSTITUENCY_PREFIX = {"E": "E14", "W": "W07", "S": "S14", "N": "N05"}
NATION_BY_LETTER = {"E": "E92000001", "W": "W92000004", "S": "S92000003", "N": "N92000002"}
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
            ("nation", NATION_BY_LETTER[arrays["constituency"][i][0]]),
            ("uk", UK_CODE),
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
    uk = next(row for row in rows if row["table"] == "uk")
    constituencies = [row for row in rows if row["table"] == "constituency"]
    regions = [row for row in rows if row["table"] == "region"]
    region_of = dict(zip(arrays["constituency"], arrays["region"]))

    def weighted(row, field):
        return 0.0 if row[field] is None else row[field] * row["households"]

    parents = [(uk, constituencies)]
    for row in rows:
        if row["table"] == "region":
            children = [c for c in constituencies if region_of[c["code"]] == row["code"]]
            parents.append((row, children))
        elif row["table"] == "nation":
            letter = row["code"][0]
            parents.append((row, [c for c in constituencies if c["code"][0] == letter]))
            # A nation is also the sum of its regions.
            parents.append((row, [r for r in regions if r["code"][0] == letter]))
    assert {row["code"] for row in rows if row["table"] == "nation"} == {
        NATION_BY_LETTER[code[0]] for code in arrays["constituency"]
    }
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
    cells_by_key = {(cell["table"], cell["key"]): cell for cell in cells}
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
            nation = NATION_BY_LETTER[cell["key"][0]]
            assert cell["parents"] == [["region", region_of[cell["key"]]], ["nation", nation]]
        elif cell["table"] == "region":
            assert cell["parents"] == [["nation", NATION_BY_LETTER[cell["key"][0]]]]
        elif cell["table"] == "nation":
            assert cell["parents"] == [["uk", UK_CODE]]
        else:
            assert cell["parents"] == []
        # Every parent is itself a cell and holds every member of its child.
        for table, parent_key in cell["parents"]:
            assert cell["members"] <= cells_by_key[(table, parent_key)]["members"]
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

    uk = rows[("uk", UK_CODE)]
    assert uk["name"] == "United Kingdom"
    assert uk["households"] == 10.0
    assert uk["distinct_survey_households"] == 2  # "a" counted once across clones
    assert uk["mean_net_change_gbp"] == pytest.approx((3 * 500 - 1.5 + 4 * 500) / 10)

    england = rows[("nation", "E92000001")]
    assert england["name"] == "England"
    assert england["households"] == 6.0
    assert england["distinct_survey_households"] == 2
    wales = rows[("nation", "W92000004")]
    assert wales["households"] == 4.0 and wales["distinct_survey_households"] == 1
    # The listed Scottish constituency has no households, so Scotland's region
    # and nation rows are empty but present.
    assert rows[("nation", "S92000003")]["households"] == 0.0
    assert [key for key in rows if key[0] == "nation"] == [
        ("nation", "E92000001"),
        ("nation", "W92000004"),
        ("nation", "S92000003"),
    ]
    assert [key for key in rows if key[0] == "region"] == [
        ("region", "E12000007"),
        ("region", "E12000008"),
        ("region", "W92000004"),
        ("region", "S92000003"),
    ]


def test_a_listed_constituency_with_no_households_gets_an_empty_cell():
    cells = disclosure_cells(
        small_population(),
        constituency_names={
            "E14000001": "Synthetic North",
            "E14000002": "Synthetic South",
            "W07000001": "Synthetic West",
            "S14000001": "Synthetic Empty",
            "E14000009": "Synthetic Empty English",
        },
    )
    by_cell = {(cell["table"], cell["key"]): cell for cell in cells}
    # Outside England the code fixes the region as well as the nation.
    assert by_cell[("constituency", "S14000001")] == {
        "table": "constituency",
        "key": "S14000001",
        "members": frozenset(),
        "parents": [["region", "S92000003"], ["nation", "S92000003"]],
    }
    # An English constituency's region needs data, so only its nation is known.
    assert by_cell[("constituency", "E14000009")]["parents"] == [["nation", "E92000001"]]
    for cell in cells:
        for table, key in cell["parents"]:
            assert (table, key) in by_cell
    assert by_cell[("nation", "S92000003")]["parents"] == [["uk", UK_CODE]]
    assert by_cell[("uk", UK_CODE)]["parents"] == []


def test_a_malformed_listed_constituency_is_refused():
    with pytest.raises(ValueError, match="malformed constituency codes in the names lookup"):
        build_internal_table(
            small_population(),
            constituency_names={
                "E14000001": "Synthetic North",
                "E14000002": "Synthetic South",
                "W07000001": "Synthetic West",
                "X99": "Not a code",
            },
        )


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
        (lambda a: a["source_household_id"].__setitem__(0, ""), "source_household_id"),
    ],
)
def test_validation_refuses_malformed_arrays(mutate, message):
    arrays = small_population()
    mutate(arrays)
    with pytest.raises(ValueError, match=message):
        validate_table_arrays(arrays)


@pytest.mark.parametrize("missing", [None, np.nan, " ", b"\t"])
def test_direct_aggregation_refuses_missing_survey_ids(missing):
    arrays = small_population()
    arrays["source_household_id"][0] = missing
    with pytest.raises(ValueError, match="source_household_id"):
        build_tables_and_cells(arrays)


def test_direct_aggregation_reports_region_conflicts_without_codes():
    arrays = small_population()
    arrays["region"][4] = "E12000001"
    with pytest.raises(ValueError) as error:
        build_tables_and_cells(arrays)
    assert str(error.value) == "constituency nation differs from region in 1 row"


def test_padding_and_numeric_storage_cannot_inflate_disclosure_counts():
    arrays = small_population()
    arrays["source_household_id"] = ["7", " 7", b"7 ", 7, 7.0]
    rows, cells = build_tables_and_cells(arrays)
    assert all(row["distinct_survey_households"] == 1 for row in rows)
    assert all(cell["members"] == {"7"} for cell in cells)


@pytest.mark.parametrize("column", ["household_id", "clone_index"])
@pytest.mark.parametrize("invalid", [1.5, np.inf, np.nan, -1, True])
def test_direct_aggregation_checks_optional_lineage_columns(column, invalid):
    arrays = small_population()
    arrays[column] = [0, 1, 2, 3, invalid]
    with pytest.raises(ValueError, match=column):
        build_tables_and_cells(arrays)


# Illustrative synthetic weights (hex floats, exact) for 35 households in one
# constituency: one household is worse off and the rest better off. The three
# weighted sums leave better/total + worse/total one ulp above 1, which once
# sent an ulp-by-ulp repair loop through tens of millions of steps.
_SLOW_SHARE_WEIGHTS = [
    "0x1.d7ac71ced9febp-2", "0x1.279d849d6c7aap+7", "0x1.3d46ee9b56652p-6",
    "0x1.5c7b741249c90p-10", "0x1.01240bbb1083dp+3", "0x1.c48998f84564fp+12",
    "0x1.50d569b16d863p+8", "0x1.a73d995b86494p-1", "0x1.6483fa86a79a7p+11",
    "0x1.6f1285ffa1db1p+4", "0x1.e342f327821c7p+19", "0x1.2d64ea6f26ebcp+13",
    "0x1.d3333eb78abb5p+14", "0x1.bbe2771ffa1fbp-3", "0x1.80a8692750dd6p-6",
    "0x1.fd7a46661fb2ap-5", "0x1.f13d073d89b82p+2", "0x1.45692f263d426p+5",
    "0x1.ce3f396fcb6e8p-5", "0x1.46da76229756fp+13", "0x1.ff4b2e4567e2bp+15",
    "0x1.65882c8a20473p-1", "0x1.2aff6537522c4p+5", "0x1.bf18be38ab174p+7",
    "0x1.8c9073c58e376p+11", "0x1.5c13090ebe635p-6", "0x1.59412f52c1c2ap-2",
    "0x1.d74380ec48624p+11", "0x1.03df6fc37984fp+7", "0x1.eb373369e121bp+16",
    "0x1.577592645b4d9p+3", "0x1.2435d8d446882p+2", "0x1.25a7402235746p-1",
    "0x1.ef1f7cfb9ac2cp-4", "0x1.67a3a24cfd160p+9",
]
_SLOW_SHARE_WORSE_OFF_INDEX = 14


@pytest.mark.parametrize("worse_weight_scale", [1.0, 1e-4])
def test_shares_of_a_rounding_heavy_group_are_quick_and_bounded(worse_weight_scale):
    weights = np.array([float.fromhex(value) for value in _SLOW_SHARE_WEIGHTS])
    weights[_SLOW_SHARE_WORSE_OFF_INDEX] *= worse_weight_scale
    n = len(weights)
    change = np.full(n, 5.0)
    change[_SLOW_SHARE_WORSE_OFF_INDEX] = -5.0
    arrays = {
        "weight": weights,
        "constituency": np.array(["E14000001"] * n, dtype=object),
        "region": np.array(["E12000007"] * n, dtype=object),
        "source_household_id": np.array([f"synthetic-{i}" for i in range(n)], dtype=object),
        "baseline_net_income": np.full(n, 20_000.0),
        "reform_net_income": 20_000.0 + change,
        "council_tax": np.full(n, 1_000.0),
        "land_value_tax": np.full(n, 1_000.0),
        "land_value": np.full(n, 100_000.0),
    }
    start = time.perf_counter()
    rows = build_internal_table(arrays)
    assert time.perf_counter() - start < 5.0
    for row in rows:
        assert 0.0 <= row["share_better_off"] <= 1.0
        assert 0.0 <= row["share_worse_off"] <= 1.0
        assert row["share_better_off"] + row["share_worse_off"] <= 1.0
        worse = weights[_SLOW_SHARE_WORSE_OFF_INDEX] / weights.sum()
        assert row["share_worse_off"] == pytest.approx(worse, rel=1e-9, abs=1e-15)


def test_shares_repair_a_one_ulp_overshoot_in_constant_time():
    better, worse = 1.0, 1e-10
    # Find a total a few ulps below better + worse that pushes the shares over 1.
    total = better + worse
    for _ in range(64):
        total = float(np.nextafter(total, 0.0))
        if better / total + worse / total > 1.0:
            break
    else:
        pytest.fail("no overshooting total found")
    start = time.perf_counter()
    share_better, share_worse = _shares(better, worse, total)
    assert time.perf_counter() - start < 0.1
    assert share_better + share_worse == 1.0
    assert share_worse == pytest.approx(worse / total, rel=1e-5)
    assert share_better == better / total


@settings(max_examples=300, deadline=None)
@given(
    better=finite(0, 1e12),
    worse=finite(0, 1e12),
    neither=finite(0, 1e12),
    ulps_low=st.integers(0, 4),
)
def test_shares_stay_proportions_for_any_disjoint_sums(better, worse, neither, ulps_low):
    total = better + worse + neither
    for _ in range(ulps_low):
        total = float(np.nextafter(total, 0.0))
    if not total > 0:
        return
    share_better, share_worse = _shares(better, worse, total)
    assert 0.0 <= share_better <= 1.0
    assert 0.0 <= share_worse <= 1.0
    assert share_better + share_worse <= 1.0
    # The repair moves a share by a few ulps of 1 at most.
    assert abs(share_better - min(better / total, 1.0)) <= 1e-14
    assert abs(share_worse - min(worse / total, 1.0)) <= 1e-14
