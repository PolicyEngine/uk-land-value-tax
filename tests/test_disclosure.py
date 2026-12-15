from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from jsonschema import Draft202012Validator

from synthetic_disclosure import (
    naive_partner_pairs,
    synthetic_cell_systems,
    synthetic_systems_with_seeds,
    synthetic_uk_cells,
    violations,
)
from uk_land_value_tax.disclosure import (
    INTERNAL_ROW_FIELDS,
    NUMERIC_ROW_FIELDS,
    PUBLISHED_ROW_FIELDS,
    REASONS,
    RULE_VERSION,
    _Cells,
    _partner_losers,
    apply_to_rows,
    run_disclosure,
)

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schemas" / "constituency_results.v1.json").read_text())

PROPERTY_SETTINGS = settings(
    max_examples=300,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)

# The reader and monotonicity checks need more examples because some
# combinations of tables are rare in small random systems.
ORACLE_SETTINGS = settings(PROPERTY_SETTINGS, max_examples=1000)

floors = st.integers(1, 4)
partner_gaps = st.integers(1, 4)


def cell(table, key, members, parents=()):
    return {"table": table, "key": key, "members": frozenset(members), "parents": [list(p) for p in parents]}


def keys_of(result):
    return set(result.withheld)


# The rules on small hand-built systems.


def test_floor_withholds_cells_below_the_floor():
    cells = [
        cell("uk", "UK", set("abcdefgh")),
        cell("income_decile", "D1", set("ab"), [("uk", "UK")]),
        cell("income_decile", "D2", set("cde"), [("uk", "UK")]),
        cell("income_decile", "D3", set("fgh"), [("uk", "UK")]),
    ]
    result = run_disclosure(cells)
    # UK minus D2 and D3 would give D1 back, so the smaller sibling, D2, goes too.
    assert result.withheld == {
        ("income_decile", "D1"): "floor",
        ("income_decile", "D2"): "differencing",
    }
    assert not result.is_withheld("uk", "UK")


def test_differencing_withholds_the_smallest_sibling_first():
    region = {f"h{i}" for i in range(20)}
    cells = [
        cell("region", "R", region),
        cell("constituency", "E14000001", {"h0", "h1"}, [("region", "R")]),
        cell("constituency", "E14000002", {f"h{i}" for i in range(2, 6)}, [("region", "R")]),
        cell("constituency", "E14000003", {f"h{i}" for i in range(6, 12)}, [("region", "R")]),
        cell("constituency", "E14000004", {f"h{i}" for i in range(12, 20)}, [("region", "R")]),
    ]
    result = run_disclosure(cells)
    assert result.withheld == {
        ("constituency", "E14000001"): "floor",
        ("constituency", "E14000002"): "differencing",
    }


def test_ties_break_by_key():
    cells = [
        cell("region", "R", {f"h{i}" for i in range(11)}),
        cell("constituency", "E14000003", {"h0"}, [("region", "R")]),
        cell("constituency", "E14000002", {"h1", "h2", "h3", "h4", "h5"}, [("region", "R")]),
        cell("constituency", "E14000001", {"h6", "h7", "h8", "h9", "h10"}, [("region", "R")]),
    ]
    result = run_disclosure(cells)
    assert ("constituency", "E14000001") in result.withheld
    assert ("constituency", "E14000002") not in result.withheld


def test_partner_withholds_the_smaller_of_two_near_identical_cells():
    seat = {f"h{i}" for i in range(10)}
    cells = [
        cell("constituency", "E14000001", seat),
        cell("local_authority", "E06000001", seat - {"h9"}),
        cell("local_authority", "E06000002", {f"h{i}" for i in range(10, 20)}),
    ]
    result = run_disclosure(cells)
    assert result.withheld == {("local_authority", "E06000001"): "partner"}


def test_partner_gap_of_one_turns_the_rule_off():
    seat = {f"h{i}" for i in range(10)}
    cells = [cell("constituency", "E14000001", seat), cell("local_authority", "E06000001", seat - {"h9"})]
    assert run_disclosure(cells, floor=1, partner_gap=1).withheld == {}
    # At the default floor the seat minus the authority still exposes h9.
    assert run_disclosure(cells, partner_gap=1).withheld == {
        ("local_authority", "E06000001"): "differencing"
    }


def test_withheld_cell_takes_its_identical_twin_with_it():
    seat = {f"h{i}" for i in range(10)}
    cells = [
        cell("constituency", "S14000027", seat),
        cell("local_authority", "S12000013", seat),
        cell("local_authority", "S12000014", {f"h{i}" for i in range(10, 25)}),
    ]
    assert run_disclosure(cells).withheld == {}
    result = run_disclosure(cells, already_withheld={("constituency", "S14000027"): "partner"})
    assert result.withheld == {
        ("constituency", "S14000027"): "partner",
        ("local_authority", "S12000013"): "differencing",
    }


def test_members_in_no_child_count_in_the_remainder():
    nation = {f"h{i}" for i in range(30)}
    cells = [
        cell("nation", "N", nation),
        cell("region", "R1", {f"h{i}" for i in range(0, 10)}, [("nation", "N")]),
        cell("region", "R2", {f"h{i}" for i in range(10, 28)}, [("nation", "N")]),
    ]
    # Two households sit in no region, so N minus R1 minus R2 shows them.
    result = run_disclosure(cells)
    assert result.withheld == {("region", "R1"): "differencing"}


def test_withheld_parent_does_not_come_back_as_the_sum_of_its_children():
    cells = [
        cell("region", "R", {f"h{i}" for i in range(12)}),
        cell("constituency", "E14000001", {f"h{i}" for i in range(0, 5)}, [("region", "R")]),
        cell("constituency", "E14000002", {f"h{i}" for i in range(5, 12)}, [("region", "R")]),
    ]
    result = run_disclosure(cells, already_withheld={("region", "R"): "partner"})
    # The first seat stops R coming back as the sum of both seats. The second
    # follows because the rules protect a withheld seat whatever R's state.
    assert result.withheld == {
        ("region", "R"): "partner",
        ("constituency", "E14000001"): "differencing",
        ("constituency", "E14000002"): "differencing",
    }
    assert violations(cells, result.withheld, 3, 3, True) == []


def test_withheld_cell_is_not_a_published_parent_minus_another_tables_cells():
    island = {f"h{i}" for i in range(0, 8)}
    cells = [
        cell("region", "R", {f"h{i}" for i in range(30)}),
        cell("constituency", "E14000001", {f"h{i}" for i in range(0, 4)}, [("region", "R")]),
        cell("constituency", "E14000002", {f"h{i}" for i in range(4, 8)}, [("region", "R")]),
        cell("constituency", "E14000003", {f"h{i}" for i in range(8, 30)}, [("region", "R")]),
        cell("island", "I", island),
    ]
    result = run_disclosure(cells, already_withheld={("island", "I"): "partner"})
    # The two island seats add up to I, so one goes; its sibling follows; and
    # R minus the third seat would still give I back, so the third goes too.
    assert set(result.withheld) == {
        ("island", "I"),
        ("constituency", "E14000001"),
        ("constituency", "E14000002"),
        ("constituency", "E14000003"),
    }
    assert violations(cells, result.withheld, 3, 3, True) == []


def test_authority_minus_two_whole_seats_cannot_recover_a_floor_seat():
    region = [("region", "R")]
    cells = [
        cell("region", "R", "abcdefghijklmnopqrstuv"),
        cell("local_authority", "L1", "abcdefghijklm", region),
        cell("local_authority", "L2", "nopqrstuv", region),
        cell("constituency", "E14000001", "ab", region),
        cell("constituency", "E14000002", "cdefg", region),
        cell("constituency", "E14000003", "hijklm", region),
        cell("constituency", "E14000004", "nop", region),
        cell("constituency", "E14000005", "qrstuv", region),
    ]
    # The smallest companion in the region is in L2. That alone leaves
    # L1 minus its two published seats equal to the floor seat.
    unsafe = {("constituency", "E14000001"): "floor", ("constituency", "E14000004"): "differencing"}
    assert (
        "subtraction from a holding cell",
        ("constituency", "E14000001"),
        ("local_authority", "L1"),
        "constituency",
    ) in violations(cells, unsafe, 3, 3, True)

    result = run_disclosure(cells)
    assert result.withheld[("constituency", "E14000001")] == "floor"
    assert result.withheld[("constituency", "E14000002")] == "differencing"
    assert not result.is_withheld("constituency", "E14000003")
    assert not result.is_withheld("local_authority", "L1")
    assert violations(cells, result.withheld, 3, 3, True) == []


@pytest.mark.parametrize(
    "total, parts",
    [("combined_authority", "constituency"), ("constituency", "local_authority")],
)
def test_undeclared_total_cannot_reveal_a_cell_withheld_by_differencing(total, parts):
    region = [("region", "R")]
    cells = [
        cell("region", "R", "abcdefghijklmnop"),
        cell(total, "T", "abcdefg", region),
        cell(parts, "A", "abc", region),
        cell(parts, "B", "defg", region),
        cell(parts, "C", "hi", region),
        cell(parts, "D", "jklmnop", region),
    ]
    result = run_disclosure(cells)
    # A protects C in the region. Now T minus B would give A back.
    assert result.withheld == {
        (parts, "C"): "floor",
        (parts, "A"): "differencing",
        (parts, "B"): "differencing",
    }
    assert violations(cells, result.withheld, 3, 3, True) == []


def test_clones_in_another_region_cannot_replace_a_declared_sibling():
    cells = [
        cell("region", "R", "abcdefghi"),
        cell("region", "S", "defjklmno"),
        cell("constituency", "A", "abc", [("region", "R")]),
        cell("constituency", "B", "defghi", [("region", "R")]),
        cell("constituency", "C", "def", [("region", "S")]),
        cell("constituency", "D", "jklmno", [("region", "S")]),
    ]
    # All of C's households also occur in R. Withholding C still leaves R
    # minus B equal to A, because only A and B contribute records to R.
    seed = {("constituency", "A"): "partner"}
    unsafe = {**seed, ("constituency", "C"): "differencing", ("constituency", "D"): "differencing"}
    assert ("one sibling", ("region", "R"), "constituency", ("constituency", "A")) in violations(
        cells, unsafe, 3, 3, False
    )
    result = run_disclosure(cells, already_withheld=seed)
    assert result.withheld[("constituency", "B")] == "differencing"
    assert violations(cells, result.withheld, 3, 3, False) == []


def test_cell_with_no_members_is_withheld_by_the_floor_and_protects_nothing():
    cells = [
        cell("region", "R", {f"h{i}" for i in range(10)}),
        cell("constituency", "E14000001", set(), [("region", "R")]),
        cell("constituency", "E14000002", {f"h{i}" for i in range(10)}, [("region", "R")]),
    ]
    assert run_disclosure(cells).withheld == {("constituency", "E14000001"): "floor"}


def test_withheld_cell_is_not_the_sum_of_published_cells_of_another_table():
    cells = [
        cell("region", "R", {f"h{i}" for i in range(21)}),
        cell("constituency", "E14000001", {f"h{i}" for i in range(0, 5)}, [("region", "R")]),
        cell("constituency", "E14000002", {f"h{i}" for i in range(5, 10)}, [("region", "R")]),
        cell("constituency", "E14000003", {f"h{i}" for i in range(10, 18)}, [("region", "R")]),
        cell("combined_authority", "CA1", {f"h{i}" for i in range(0, 10)}),
    ]
    # Three households sit in no seat, so R minus the seats is safe; but the
    # first two seats add up to CA1.
    result = run_disclosure(cells, already_withheld={("combined_authority", "CA1"): "partner"})
    assert ("constituency", "E14000001") in result.withheld
    assert violations(cells, result.withheld, 3, 3, True) == []


def test_identical_cell_is_withheld_even_when_its_table_overlaps():
    seat = {f"h{i}" for i in range(10)}
    cells = [
        cell("constituency", "S14000027", seat),
        cell("travel_area", "T1", seat),
        cell("travel_area", "T2", {f"h{i}" for i in range(5, 15)}),
    ]
    result = run_disclosure(cells, already_withheld={("constituency", "S14000027"): "partner"})
    assert ("travel_area", "T1") in result.withheld


def test_seat_checked_against_its_nation_is_protected_within_its_region():
    def seats(region, spec):
        out, start = [], spec[0]
        for key, size in spec[1]:
            out.append(
                cell(
                    "constituency",
                    key,
                    {f"{region}{i}" for i in range(start, start + size)},
                    [("region", region), ("nation", "N")],
                )
            )
            start += size
        return out

    a = seats("A", (0, [("E14000001", 2), ("E14000002", 10), ("E14000003", 12)]))
    b = seats("B", (0, [("E14000004", 5), ("E14000005", 20)]))
    region_a = frozenset().union(*(c["members"] for c in a))
    region_b = frozenset().union(*(c["members"] for c in b))
    cells = [
        cell("nation", "N", region_a | region_b),
        cell("region", "A", region_a, [("nation", "N")]),
        cell("region", "B", region_b, [("nation", "N")]),
        *a,
        *b,
    ]
    result = run_disclosure(cells)
    # Smallest first across the nation would take E14000004 from region B and
    # then a second seat there; nearest first keeps it to region A.
    assert result.withheld == {
        ("constituency", "E14000001"): "floor",
        ("constituency", "E14000002"): "differencing",
    }


def test_households_with_no_region_are_protected_within_their_nation():
    english = {f"e{i}" for i in range(22)}
    welsh = {f"w{i}" for i in range(8)}
    cells = [
        cell("uk", "UK", english | welsh),
        cell("nation", "EN", english, [("uk", "UK")]),
        cell("nation", "WA", welsh, [("uk", "UK")]),
        cell("region", "E1", {f"e{i}" for i in range(0, 9)}, [("nation", "EN")]),
        cell("region", "E2", {f"e{i}" for i in range(9, 20)}, [("nation", "EN")]),
        cell("region", "W", welsh, [("nation", "WA")]),
    ]
    # e20 and e21 sit in no region. UK minus the regions shows them; the
    # nearest region, E1, goes rather than the smaller Welsh one.
    assert run_disclosure(cells).withheld == {("region", "E1"): "differencing"}


@pytest.mark.parametrize(
    "cells, message",
    [
        ([cell("region", "R", {"a"}, [("nation", "N")])], "not a cell"),
        ([cell("region", "R", {"a"}), cell("region", "R2", {"a"}, [("region", "R")])], "own table"),
        (
            [
                cell("geo", "N", {"a"}),
                cell("other", "R", {"a"}, [("geo", "N")]),
                cell("geo", "C", {"a"}, [("other", "R")]),
            ],
            "own table",
        ),
        ([cell("region", "R", {"a"}), cell("constituency", "C", {"b"}, [("region", "R")])], "outside"),
        ([cell("region", "R", {"a"}), cell("region", "R", {"a"})], "more than once"),
        (
            [cell("a", "1", {"x"}, [("b", "1")]), cell("b", "1", {"x"}, [("a", "1")])],
            "cycle",
        ),
        ([{"table": "region", "key": "R", "members": "abc", "parents": []}], "not a string"),
        ([{"table": "region", "key": "R", "parents": []}], "members"),
    ],
)
def test_invalid_cells_raise(cells, message):
    with pytest.raises((ValueError, TypeError), match=message):
        run_disclosure(cells)


@pytest.mark.parametrize("kwargs", [{"floor": 0}, {"partner_gap": 0}, {"floor": 2.5}, {"floor": True}])
def test_invalid_parameters_raise(kwargs):
    with pytest.raises(ValueError):
        run_disclosure([cell("uk", "UK", {"a"})], **kwargs)


def test_unknown_seed_raises():
    with pytest.raises(ValueError, match="not a cell"):
        run_disclosure([cell("uk", "UK", {"a"})], already_withheld={("uk", "X"): "floor"})
    with pytest.raises(ValueError, match="unknown reason"):
        run_disclosure([cell("uk", "UK", {"a"})], already_withheld={("uk", "UK"): "manual"})


# Properties on random synthetic systems.


@ORACLE_SETTINGS
@given(synthetic_systems_with_seeds(), floors, partner_gaps)
def test_no_reader_reaches_a_withheld_cell_one_record_per_household(system, floor, gap):
    cells, seeds = system
    result = run_disclosure(cells, floor=floor, partner_gap=gap, already_withheld=seeds)
    assert set(seeds) <= set(result.withheld)
    assert violations(cells, result.withheld, floor, gap, one_record_per_household=True) == []


@ORACLE_SETTINGS
@given(synthetic_systems_with_seeds(clones=True), floors, partner_gaps)
def test_no_reader_reaches_a_withheld_cell_with_clones(system, floor, gap):
    cells, seeds = system
    result = run_disclosure(cells, floor=floor, partner_gap=gap, already_withheld=seeds)
    assert violations(cells, result.withheld, floor, gap, one_record_per_household=False) == []


@PROPERTY_SETTINGS
@given(synthetic_cell_systems(clones=True), floors, partner_gaps)
def test_partner_index_finds_every_pair(cells, floor, gap):
    indexed = _Cells(cells)
    order = {(c["table"], c["key"]): (len(c["members"]), c["table"], c["key"]) for c in cells}
    expected = {min(pair, key=order.__getitem__) for pair in naive_partner_pairs(cells, floor, gap)}
    found = {indexed.keys[i] for i in _partner_losers(indexed, floor, gap)}
    assert found == expected


@PROPERTY_SETTINGS
@given(synthetic_systems_with_seeds(clones=True), floors, partner_gaps)
def test_pass_is_idempotent(system, floor, gap):
    cells, seeds = system
    first = run_disclosure(cells, floor=floor, partner_gap=gap, already_withheld=seeds)
    again = run_disclosure(cells, floor=floor, partner_gap=gap, already_withheld=first.withheld)
    assert again.withheld == first.withheld
    assert again.receipt["withheld"] == first.receipt["withheld"]


@PROPERTY_SETTINGS
@given(synthetic_systems_with_seeds(clones=True), floors, partner_gaps, st.randoms(use_true_random=False))
def test_pass_is_deterministic_whatever_the_input_order(system, floor, gap, rng):
    cells, seeds = system
    first = run_disclosure(cells, floor=floor, partner_gap=gap, already_withheld=seeds)
    shuffled = []
    for c in cells:
        members = sorted(c["members"])
        rng.shuffle(members)
        parents = list(c["parents"])
        rng.shuffle(parents)
        shuffled.append({**c, "members": members, "parents": parents})
    rng.shuffle(shuffled)
    second = run_disclosure(shuffled, floor=floor, partner_gap=gap, already_withheld=seeds)
    assert second.withheld == first.withheld
    assert list(second.withheld) == list(first.withheld)
    assert second.receipt == first.receipt


@ORACLE_SETTINGS
@given(synthetic_systems_with_seeds(), floors, partner_gaps, st.data())
def test_adding_a_cell_never_releases_a_withheld_cell(system, floor, gap, data):
    cells, seeds = system
    named_as_parent = {tuple(p) for c in cells for p in c["parents"]}
    leaves = [c for c in cells if (c["table"], c["key"]) not in named_as_parent]
    added = data.draw(st.sampled_from(leaves))
    added_key = (added["table"], added["key"])
    without = [c for c in cells if c is not added]
    seeds_without = {k: r for k, r in seeds.items() if k != added_key}
    before = run_disclosure(without, floor=floor, partner_gap=gap, already_withheld=seeds_without)
    after = run_disclosure(cells, floor=floor, partner_gap=gap, already_withheld=seeds)
    assert keys_of(before) <= keys_of(after)


@PROPERTY_SETTINGS
@given(synthetic_cell_systems(clones=True), floors, partner_gaps)
def test_receipt_counts_add_up_and_name_no_household(cells, floor, gap):
    result = run_disclosure(cells, floor=floor, partner_gap=gap)
    receipt = result.receipt
    assert receipt["rule_version"] == RULE_VERSION
    assert receipt["parameters"] == {"floor": floor, "partner_gap": gap}
    assert set(receipt["withheld"]) == set(REASONS)
    assert sum(sum(t.values()) for t in receipt["withheld"].values()) == receipt["withheld_total"]
    assert receipt["withheld_total"] == len(result.withheld)
    assert sum(receipt["cells_checked"].values()) == len(cells)
    text = json.dumps(receipt)
    for c in cells:
        for member in c["members"]:
            assert f'"{member}"' not in text
    assert set(result.withheld.values()) <= set(REASONS)


# Published rows.


def synthetic_rows(cells, rng):
    """Illustrative internal rows for the seat cells, with made-up values."""
    rows = []
    for c in cells:
        if c["table"] != "constituency":
            continue
        rows.append(
            {
                "table": "constituency",
                "code": c["key"],
                "name": f"Illustrative seat {c['key']}",
                "households": rng.uniform(1_000, 100_000),
                "mean_net_change_gbp": rng.uniform(-500, 500),
                "share_better_off": rng.random(),
                "share_worse_off": rng.random(),
                "mean_lvt_gbp": rng.uniform(0, 3_000),
                "mean_council_tax_gbp": rng.uniform(0, 3_000),
                "mean_land_value_gbp": rng.uniform(0, 500_000),
                "distinct_survey_households": len(c["members"]),
            }
        )
    return rows


def published_document(rows, result):
    return {
        "schema_version": "1",
        "illustrative": True,
        "provenance": {
            "microcosm_release": "illustrative",
            "engine": {"policyengine": "illustrative", "policyengine_uk": "illustrative"},
            "land_dataset_commit": "illustrative",
            "built_at": "2026-12-13T00:00:00Z",
            "disclosure": result.receipt,
        },
        "scenario": {
            "id": "illustrative",
            "label": "Illustrative scenario",
            "lvt_rate": 0.01,
            "revenue_neutral": True,
            "replaces": ["council_tax"],
            "year": 2026,
        },
        "geography": "westminster_2024",
        "rows": rows,
    }


def check_published_rows(cells, result, published):
    Draft202012Validator(SCHEMA).validate(published_document(published, result))
    member_ids = {m for c in cells for m in c["members"]}
    for row in published:
        assert set(row) == set(PUBLISHED_ROW_FIELDS)
        reason = result.withheld.get(("constituency", row["code"]))
        assert row["withheld"] is (reason is not None)
        assert row["withheld_reason"] == reason
        if reason:
            assert all(row[f] is None for f in NUMERIC_ROW_FIELDS)
        assert not member_ids & {v for v in row.values() if isinstance(v, str)}


def test_row_fields_match_the_schema():
    properties = SCHEMA["properties"]["rows"]["items"]["properties"]
    assert set(PUBLISHED_ROW_FIELDS) == set(properties)
    numeric = {f for f, spec in properties.items() if "number" in spec.get("type", [])}
    assert set(NUMERIC_ROW_FIELDS) == numeric
    assert not set(INTERNAL_ROW_FIELDS) & set(properties)


@PROPERTY_SETTINGS
@given(synthetic_cell_systems(clones=True), floors, partner_gaps, st.randoms(use_true_random=False))
def test_published_rows_validate_and_carry_no_ids_or_counts(cells, floor, gap, rng):
    result = run_disclosure(cells, floor=floor, partner_gap=gap)
    rows = synthetic_rows(cells, rng)
    published = apply_to_rows(rows, result)
    assert [r["code"] for r in published] == [r["code"] for r in rows]
    check_published_rows(cells, result, published)


def test_apply_to_rows_refuses_unknown_fields_and_unchecked_rows():
    cells = [cell("constituency", "E14000001", {f"h{i}" for i in range(5)})]
    result = run_disclosure(cells)
    base = {"table": "constituency", "code": "E14000001", "name": "Illustrative seat"}
    assert apply_to_rows([base], result)[0]["withheld"] is False
    with pytest.raises(ValueError, match="outside the published schema"):
        apply_to_rows([{**base, "members": ["h0"]}], result)
    with pytest.raises(ValueError, match="not checked"):
        apply_to_rows([{**base, "code": "E14000002"}], result)
    with pytest.raises(ValueError, match="'table'"):
        apply_to_rows([{"code": "E14000001", "name": "x"}], result)


def test_apply_to_rows_keeps_checked_regions_out_of_the_constituency_file():
    code = "E12000007"
    cells = [cell("region", code, "abcd"), cell("constituency", code, "abcd")]
    result = run_disclosure(cells)
    region = {"table": "region", "code": code, "name": "Illustrative region", "households": 4}
    with pytest.raises(ValueError, match="does not belong"):
        apply_to_rows([region], result)
    with pytest.raises(ValueError, match="invalid constituency code"):
        apply_to_rows([{**region, "table": "constituency"}], result)
    assert apply_to_rows([region], result, table="region")[0]["households"] == 4


def test_apply_to_rows_requires_prior_withholding_in_the_joint_pass():
    cells = [
        cell("region", "R", "abcdefg"),
        cell("constituency", "E14000001", "abc", [("region", "R")]),
        cell("constituency", "E14000002", "defg", [("region", "R")]),
    ]
    rows = synthetic_rows(cells, random.Random(1))
    rows[0].update(withheld=True, withheld_reason="partner")
    with pytest.raises(ValueError, match="already_withheld"):
        apply_to_rows(rows, run_disclosure(cells))

    result = run_disclosure(cells, already_withheld={("constituency", "E14000001"): "partner"})
    published = apply_to_rows(rows, result)
    assert [row["withheld_reason"] for row in published] == ["partner", "differencing"]
    check_published_rows(cells, result, published)


# The full-size synthetic case.


@pytest.mark.parametrize("seed", [20261213, 2])
def test_full_size_synthetic_case_runs_in_seconds_and_holds_every_rule(seed):
    cells = synthetic_uk_cells(seed)
    counts = {}
    for c in cells:
        counts[c["table"]] = counts.get(c["table"], 0) + 1
    assert counts["constituency"] == 650
    assert counts["local_authority"] == 360
    assert counts["region"] == 12

    started = time.perf_counter()
    result = run_disclosure(cells)
    elapsed = time.perf_counter() - started
    assert elapsed < 20, f"the pass took {elapsed:.1f} s"

    withheld = result.receipt["withheld"]
    assert sum(withheld["floor"].values()) >= 6
    assert sum(withheld["partner"].values()) >= 1
    assert sum(withheld["differencing"].values()) >= 1
    assert violations(cells, result.withheld, 3, 3, one_record_per_household=True) == []

    published = apply_to_rows(synthetic_rows(cells, random.Random(1)), result)
    check_published_rows(cells, result, published)


def test_decision_does_not_depend_on_the_hash_seed():
    script = (
        "import json, sys\n"
        f"sys.path[:0] = [{str(ROOT / 'src')!r}, {str(ROOT / 'tests')!r}]\n"
        "from synthetic_disclosure import synthetic_uk_cells\n"
        "from uk_land_value_tax.disclosure import run_disclosure\n"
        "r = run_disclosure(synthetic_uk_cells(7))\n"
        "print(json.dumps([sorted(map(list, r.withheld.items())), r.receipt]))\n"
    )
    outputs = set()
    for seed in ("0", "1", "12345"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        done = subprocess.run(
            [sys.executable, "-c", script], env=env, capture_output=True, text=True, check=True
        )
        outputs.add(done.stdout)
    assert len(outputs) == 1
