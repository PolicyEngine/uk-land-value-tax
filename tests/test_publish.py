"""The published table, on made-up households only."""

import json
from collections import defaultdict
from dataclasses import replace
from itertools import product
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("policyengine.disclosure")

from policyengine.disclosure import DisclosureSettings, validate_public  # noqa: E402
from synthetic_engine import SyntheticEngine  # noqa: E402
from test_constituency_pipeline import (  # noqa: E402
    PINS,
    write_synthetic_release,
)

from uk_land_value_tax import cli, constituency_pipeline, release  # noqa: E402
from uk_land_value_tax.publish import (  # noqa: E402
    _Checks,
    _DeferralChecks,
    build_table,
    build_transitions,
    income_or_wealth_groups,
    national_totals,
    seat_group_support,
    table_levels,
    write_table,
)
from uk_land_value_tax.release import ReleaseManifest, sha256_of  # noqa: E402
from uk_land_value_tax.simulate import SimulationResult, weighted_tenths  # noqa: E402
from uk_land_value_tax.swap import SCENARIOS, revenue_neutral_swap  # noqa: E402
from uk_land_value_tax.transition import (  # noqa: E402
    DeferralFile,
    load_deferral,
    params_from_dict,
)

MANIFEST = ReleaseManifest(
    release="synthetic",
    files=(),
    policyengine_version="9.9.9",
    policyengine_uk_version="9.9.9",
    land_dataset_commit="0" * 40,
    illustrative=True,
)
PARAMS = Path(__file__).resolve().parents[1] / "params" / "transition"
SEATS = {
    "E14000001": "E12000007", "E14000002": "E12000007", "E14000003": "E12000007",
    "E14000004": "E12000008", "E14000005": "E12000008", "W07000001": "W92000004",
}
FAMILY = {"average_change": "average_change", "relative_change": "average_change",
          "share_gaining": "share_gaining", "share_losing": "share_losing"}


def made_up_results(sizes=(6, 84, 90, 90, 90, 40), seed=43, **overrides):
    """One thin constituency beside larger ones, in three regions."""
    seat = np.repeat(list(SEATS), sizes)
    count = len(seat)
    rng = np.random.default_rng(seed)
    weight = rng.uniform(50, 150, count)
    income, wealth = rng.permutation(count), rng.permutation(count)
    common = {
        "weight": weight,
        "constituency": seat,
        "region": np.array([SEATS[code] for code in seat]),
        "source_household_id": np.array([f"made-up-{i}" for i in range(count)]),
        "baseline_net_income": 20_000.0 + income * 50,
        "income_tenth": weighted_tenths(income, weight),
        "wealth_tenth": weighted_tenths(wealth, weight),
        "tenure": rng.choice(["owner_outright", "owner_mortgage", "social_rent"], count),
        "head_age": rng.integers(20, 90, count),
        "council_tax": rng.uniform(800, 3_000, count),
        # Land is dearer in some constituencies and for wealthier households.
        "land_value": rng.uniform(0.7, 1.3, count) * np.repeat(rng.uniform(5e4, 5e5, 6), sizes)
        * (0.5 + wealth / count),
        "sdlt_annualised": rng.choice([0.0, 500.0], count, p=[0.8, 0.2]),
        "residential_corporate_sdlt": np.full(count, 5.0),
        **overrides,
    }
    common.setdefault("is_pension_age", common["head_age"] >= 66)
    common.setdefault("main_home_sdlt_in_income", np.zeros(count))
    common.setdefault("direct_land_value", common["land_value"])
    common.setdefault("supplied_home_land", common["direct_land_value"])
    results = []
    for scenario in SCENARIOS.values():
        swap = revenue_neutral_swap(common, scenario)
        swap = swap.with_modelled_revenue(common["weight"], swap.land_value_tax)
        arrays = {
            **common,
            "land_value_tax": swap.land_value_tax,
            "reform_net_income": common["baseline_net_income"] + swap.net_change,
        }
        method = "drawn" if scenario.key == "B" else None
        results.append(SimulationResult(
            arrays, swap, {}, "land_value", "exclude", sdlt_method=method
        ))
    return results


def with_annualised_baseline(results):
    """The same changes, with the second swap starting from its own income.

    One household in 25 is a drawn buyer, whose £10,000 charge comes out.
    """
    first, second = results
    count = len(first.arrays["weight"])
    drawn = np.where(np.random.default_rng(1).random(count) < 0.04, 10_000.0, 0.0)
    shift = drawn - second.arrays["sdlt_annualised"]
    arrays = {
        **second.arrays,
        "baseline_net_income": second.arrays["baseline_net_income"] + shift,
        "reform_net_income": second.arrays["reform_net_income"] + shift,
    }
    first = replace(first, arrays={**first.arrays, "main_home_sdlt_in_income": drawn})
    return [first, replace(second, arrays=arrays, sdlt_method="annualised")]


def reordered(results, order):
    return [
        replace(result, arrays={name: values[order] for name, values in result.arrays.items()})
        for result in results
    ]


def rounding(row):
    """Half a step. Published figures are rounded in steps set by their uncertainty."""
    digits = [np.format_float_positional(each) for each in (row.value, row.lo, row.hi)]
    places = max(len(each.partition(".")[2]) for each in digits)
    if places:
        return 0.5 * 10.0**-places + 1e-9
    ends = [each.strip("-.") for each in digits if float(each)]
    zeros = min((len(each) - len(each.rstrip("0")) for each in ends), default=0)
    return 0.5 * 10.0**zeros + 1e-9


@pytest.fixture(scope="module")
def published():
    results = made_up_results()
    return results, build_table(results, year=2026)[0]


def test_the_table_holds_only_the_planned_cuts(published):
    _, frame = published
    assert set(frame["level"]) == {
        "constituency", "region", "national",
        "region_by_income", "region_by_wealth",
        "national_by_income", "national_by_income_group",
        "national_by_wealth", "national_by_wealth_group",
        "national_by_tenure", "national_by_age",
    }
    assert set(frame["reform"]) == {scenario.id for scenario in SCENARIOS.values()}
    assert set(frame["outcome"]) == {
        "average_change", "relative_change", "share_gaining", "share_losing", "share_no_change",
    }


def test_shown_figures_match_a_direct_calculation(published):
    results, frame = published
    labels, _ = table_levels(results[0].arrays)
    for result in results:
        arrays = result.arrays
        change = arrays["reform_net_income"] - arrays["baseline_net_income"]
        change = np.where(np.abs(change) > 1, change, 0)
        shown = frame.loc[frame["tier"] != "withheld"]
        rows = shown.loc[shown["reform"] == result.swap.scenario.id]
        for row in rows.itertuples():
            here = labels[row.level] == row.area_code
            weight = arrays["weight"][here]
            expected = {
                "average_change": weight @ change[here] / weight.sum(),
                "relative_change": weight @ change[here]
                / (weight @ arrays["baseline_net_income"][here]),
                "share_gaining": weight @ (change[here] > 0) / weight.sum(),
                "share_losing": weight @ (change[here] < 0) / weight.sum(),
                "share_no_change": weight @ (change[here] == 0) / weight.sum(),
            }[row.outcome]
            assert abs(row.value - expected) <= rounding(row)


@pytest.mark.parametrize("seed", range(8))
def test_no_withheld_figure_can_be_solved_for(seed):
    """Independent of the layer: treat every published cell as a known sum.

    A reader who knew every area's weighted count would hold one linear
    equation per published cell. No cell that breaks the rules itself may
    lie in their span. Others are withheld only to protect those.
    """
    sizes = np.random.default_rng(seed).choice([4, 8, 12, 60, 200, 300], 6)
    results = made_up_results(sizes, seed=seed)
    frame, estimates = build_table(results, year=2026)
    labels, _ = table_levels(results[0].arrays)
    # Households in the same cell at every level are interchangeable.
    atoms = pd.DataFrame(labels).astype(str).drop_duplicates().reset_index(drop=True)

    def vector(level, code):
        return (atoms[level] == code).to_numpy(dtype=float)

    checked = 0
    for (reform, outcome), rows in frame.groupby(["reform", "outcome"]):
        if outcome not in ("average_change", "share_gaining", "share_losing"):
            continue
        family = "change" if outcome == "average_change" else outcome
        shown = rows.loc[rows["tier"] != "withheld"]
        known = [vector(row.level, row.area_code) for row in shown.itertuples()]
        if family == "change":
            known.append(np.ones(len(atoms)))  # Revenue neutral: Great Britain's sum is zero.
        known = np.array(known).reshape(-1, len(atoms))
        rank = np.linalg.matrix_rank(known) if len(known) else 0
        for level, codes in labels.items():
            tiers = estimates[level, reform].family_tiers(family)
            for code in set(codes):
                if tiers[code] != "withheld" or (family == "change" and level == "national"):
                    continue
                checked += 1
                stacked = np.vstack([known, vector(level, code)])
                assert np.linalg.matrix_rank(stacked) == rank + 1, (level, code, outcome)
    assert checked

    # Subtracting the swaps takes both averages, so a difference that breaks the
    # rules may be solvable from one swap's figures but not from both.
    first, second = (result.swap.scenario.id for result in results)
    averages = frame.loc[(frame["outcome"] == "average_change") & (frame["tier"] != "withheld")]
    known = {
        reform: np.array([
            np.ones(len(atoms)),
            *(vector(row.level, row.area_code)
              for row in averages.loc[averages["reform"] == reform].itertuples()),
        ])
        for reform in (first, second)
    }
    failing = 0
    for level, codes in labels.items():
        tiers = estimates[level, f"{second}.less.{first}"].family_tiers("change")
        for code in set(codes):
            if tiers[code] == "withheld" and level != "national":
                failing += 1
                assert not all(
                    np.linalg.matrix_rank(np.vstack([rows, vector(level, code)]))
                    == np.linalg.matrix_rank(rows)
                    for rows in known.values()
                ), (level, code)
    assert failing


def basis(rows, width):
    """Orthogonal rows that span the same space."""
    if not len(rows):
        return np.zeros((0, width))
    _, sizes, spanning = np.linalg.svd(np.array(rows, dtype=float), full_matrices=False)
    return spanning[sizes > 1e-9]


def can_make(spanning, targets):
    """Which targets are weighted sums of the rows that ``spanning`` came from."""
    return (np.abs(targets - targets @ spanning.T @ spanning) < 1e-8).all(axis=1)


def sums_a_reader_can_make(labels, shown):
    """Every set of withheld areas whose sum the published figures give away.

    ``shown`` has the published (level, code) cells for each figure used. This
    solves for each sum, instead of repeating how the command looks for them.
    Yields each level and set of areas.
    """
    kinds = pd.DataFrame(labels).drop_duplicates()
    for level in labels:
        areas = np.unique(labels[level])
        if len(areas) == 1:
            continue
        subsets = np.array(list(product([0.0, 1.0], repeat=len(areas))))[1:]
        above = {}
        for parent in labels:
            for code, inside in kinds.groupby(parent)[level]:
                outside = kinds.loc[kinds[parent] != code, level]
                if parent != level and not inside.isin(outside).any():
                    above[parent, code] = np.isin(areas, inside).astype(float)
        for cells in shown:
            # Totals can be solved for too, from any level.
            everything = basis([kinds[at] == code for at, code in cells], len(kinds))
            totals = np.array([kinds[at] == code for at, code in above], dtype=float)
            known = [row for row, ok in zip(above.values(), can_make(everything, totals)) if ok]
            known += [row for area, row in zip(areas, np.eye(len(areas))) if (level, area) in cells]
            subsets = subsets[can_make(basis(known, len(areas)), subsets)]
        out = np.array([any((level, area) not in cells for cells in shown) for area in areas])
        for row in subsets[(subsets[:, ~out] == 0).all(axis=1)]:
            yield level, tuple(areas[row > 0])


@pytest.mark.parametrize("seed", range(8))
def test_no_sum_a_reader_can_make_rests_on_a_few_households(seed):
    rng = np.random.default_rng([seed, 3])
    sizes = rng.choice([12, 40, 60, 120, 200], 6)
    count = sizes.sum()
    # In half the datasets, some households see no change at all.
    idle = rng.random(count) < (0.05 if seed % 2 else 0)
    results = made_up_results(
        sizes, seed=seed,
        council_tax=np.where(idle, 0, rng.uniform(800, 3_000, count)),
        land_value=np.where(
            idle, 0, rng.uniform(0.7, 1.3, count) * np.repeat(rng.uniform(5e4, 5e5, 6), sizes)
        ),
        sdlt_annualised=np.where(~idle & (rng.random(count) < 0.05), 5_000.0, 0.0),
        residential_corporate_sdlt=np.zeros(count),
    )
    frame, _ = build_table(results, year=2026)
    arrays = results[0].arrays
    labels = {level: np.asarray(codes) for level, codes in table_levels(arrays)[0].items()}
    published = frame.loc[frame["tier"] != "withheld"]
    shown = defaultdict(set)
    for row in published.itertuples():
        shown[row.reform, row.outcome].add((row.level, row.area_code))
    ids = [result.swap.scenario.id for result in results]
    rates = [result.swap.rate for result in results]
    one, two = (
        result.arrays["reform_net_income"] - arrays["baseline_net_income"] for result in results
    )
    averages = [(reform, "average_change") for reform in ids]
    for key in averages:
        shown[key].add(("national", "K03000001"))  # It is zero.
    figures = [
        (averages, two - one),
        # The published rates cancel the land value tax.
        (averages, (rates[1] * one - rates[0] * two) / (rates[1] - rates[0])),
    ]
    for reform, change in zip(ids, (one, two)):
        gains, loses = (reform, "share_gaining"), (reform, "share_losing")
        figures += [
            ([(reform, "average_change")], change),
            ([gains, loses], np.abs(change) <= 1),
            ([gains], change > 1), ([gains], change <= 1),
            ([loses], change < -1), ([loses], change >= -1),
        ]
    checked = 0
    for keys, amounts in figures:
        if amounts.dtype != bool:
            amounts = np.where(np.abs(amounts) > 1, amounts, 0)
        parts = np.abs(arrays["weight"] * amounts)
        for level, codes in sums_a_reader_can_make(labels, [shown[key] for key in keys]):
            some = parts[np.isin(labels[level], codes) & (parts > 0)]
            checked += 1
            assert len(some) == 0 or (
                len(some) >= 10 and some.max() <= some.sum() / 2
            ), (keys, level, codes)
    assert checked


@pytest.mark.parametrize("figures", [1, 2])
@pytest.mark.parametrize("axis", ["income", "wealth"])
def test_the_search_for_sums_misses_none_and_adds_none(figures, axis):
    """Hide areas at random, and compare with every sum a reader can make."""
    arrays = made_up_results()[0].arrays
    every, nestings = table_levels(arrays)
    rng = np.random.default_rng([figures, len(axis)])
    tenths, groups = f"national_by_{axis}", f"national_by_{axis}_group"
    keys = [("swap", "share_gaining"), ("swap", "share_losing")][:figures]
    seen = 0
    for number in range(150):
        # Three breakdowns, each with the totals it adds up to.
        names = (
            ["constituency", "region", "national"], [tenths, groups, "national"],
            [f"region_by_{axis}", "region", tenths, groups, "national"],
        )[number % 3]
        labels = {name: every[name] for name in names}
        checks = object.__new__(_Checks)
        checks.labels, checks.children, checks.hidden = labels, {}, set()
        for child, parent in nestings:
            if {child, parent} <= set(labels):
                checks.children[child, parent] = {
                    above: sorted(set(labels[child][labels[parent] == above]))
                    for above in sorted(set(labels[parent]))
                }
        cells = [(level, code) for level in labels for code in sorted(set(labels[level]))]
        shown = []
        for key in keys:
            chance = rng.choice([0.2, 0.5, 0.8])
            hidden = {cell for cell in cells if rng.random() < chance}
            shown.append(set(cells) - hidden)
            checks.hidden |= {(*cell, key[0], 2026, key[1]) for cell in hidden}

        def known(level, code, key):
            return checks.known(level, code, key[0], 2026, key[1])

        level = names[0]
        expected = []
        sums = [set(part) for at, part in sums_a_reader_can_make(labels, shown) if at == level]
        for part in sorted(sums, key=len):
            # A sum that holds a smaller one is that one plus the rest.
            if not any(part >= other for other in expected):
                expected.append(part)
        # Whole totals are checked at their own level.
        for (child, parent), totals in checks.children.items():
            if child == level:
                whole = [set(codes) for codes in totals.values()]
                expected = [
                    part for part in expected
                    if part != set().union(*(codes for codes in whole if codes <= part))
                ]
        found = {
            frozenset(part): used
            for at, part, used in [
                *checks.sums_in_totals(known, keys), *checks.sums_across_groups(known, keys)
            ] if at == level
        }
        assert set(found) == set(map(frozenset, expected)), (names, checks.hidden)
        seen += len(found)
        # Each has a published area that can go, to protect it.
        for part, used in found.items():
            assert any((level, code) in shown[-1] for code in used), (part, checks.hidden)
    assert seen > 50


def test_regions_and_groups_together_cannot_give_a_small_sum():
    """Every row and column clears the floor, but two withheld cells don't.

    Region 1 and region 2, less the lower group, plus published cells, leaves
    region 1's middle group and region 2's upper group: 8 households.
    """
    withheld = {"1|lower": 6, "1|middle": 4, "2|lower": 6, "2|upper": 4,
                "3|middle": 8, "3|upper": 8}
    counts = {
        f"{region}|{group}": withheld.get(f"{region}|{group}", 50)
        for region in "1234" for group in ("lower", "middle", "upper")
    }
    codes = np.repeat(list(counts), list(counts.values()))
    level, great_britain = "region_by_income", "K03000001"
    checks = object.__new__(_Checks)
    checks.settings = DisclosureSettings()
    checks.labels = {level: codes}
    checks.by_run = {(level, "swap", 2026): None}
    checks.children = {
        (level, "region"): {
            region: [code for code in counts if code[0] == region] for region in "1234"
        },
        ("national_by_income", "national_by_income_group"): {
            f"{great_britain}|{group}": [] for group in ("lower", "middle", "upper")
        },
    }
    checks.tiers = {}
    checks.hidden = {(level, code, "swap", 2026, "share_losing") for code in withheld}
    checks.smallest = lambda level, codes, *run: tuple(sorted(codes))
    key = ("swap", "share_losing")
    weights = np.ones(len(codes))

    def found():
        return list(checks.for_sums(weights, np.arange(len(codes)), [(key, key, weights)]))

    # The published cells used in that sum: one of them has to go.
    assert ("1|upper", "2|middle", "3|lower", "4|lower") in found()
    # With 10 households in the sum, nothing is wrong.
    codes[np.flatnonzero(codes == "1|upper")[:2]] = "1|middle"
    checks.tiers.clear()
    assert ("1|upper", "2|middle", "3|lower", "4|lower") not in found()


class SmallSum:
    """The pattern above in 2,400 households, for 8 of the ``chosen`` ones.

    Every published figure rests on enough of them, but two regions less the
    lower group, plus published cells, leaves two cells with 4 each.
    """

    regions = ["E12000007", "E12000008", "E12000009", "W92000004"]
    few = {"0|lower": 6, "0|middle": 4, "1|lower": 6, "1|upper": 4, "2|middle": 8, "2|upper": 8}
    sizes = (2_400, 0, 0, 0, 0, 0)

    def __init__(self, others=45):
        self.region = np.repeat(np.arange(4), 600)
        self.arrays = {
            "constituency": np.array(
                ["E14000001", "E14000002", "E14000003", "W07000001"]
            )[self.region],
            "region": np.array(self.regions)[self.region],
            "tenure": np.full(2_400, "owner_outright"),
        }
        tenths = made_up_results(self.sizes, **self.arrays)[0].arrays["income_tenth"]
        self.arrays["wealth_tenth"] = tenths
        groups = income_or_wealth_groups(tenths)
        self.chosen = np.zeros(2_400, dtype=bool)
        for region in range(4):
            for group in ("lower", "middle", "upper"):
                here = np.flatnonzero((self.region == region) & (groups == group))
                self.chosen[here[:self.few.get(f"{region}|{group}", others)]] = True

    def results(self, **arrays):
        return made_up_results(self.sizes, **{**self.arrays, **arrays})

    def is_readable(self, frame, reform, outcome):
        shown = frame.loc[
            (frame["reform"] == reform) & (frame["outcome"] == outcome)
            & (frame["tier"] != "withheld"), ["level", "area_code"],
        ]
        assert ("region", self.regions[3]) in set(shown.itertuples(index=False, name=None))
        one, two, three, four = self.regions
        return {
            ("region", one), ("region", two), ("national_by_income_group", "K03000001|lower"),
            ("region_by_income", f"{one}|upper"), ("region_by_income", f"{two}|middle"),
            ("region_by_income", f"{three}|lower"), ("region_by_income", f"{four}|lower"),
        } <= set(shown.itertuples(index=False, name=None))


@pytest.mark.parametrize("few_lose", [True, False])
def test_regions_and_groups_together_cannot_give_a_small_share(few_lose):
    """Few who lose, or few who don't: half of those gain, and half see no change."""
    case = SmallSum()
    rng = np.random.default_rng(1)
    lose = case.chosen if few_lose else ~case.chosen
    idle = ~lose & (np.arange(2_400) % 2 == 0) & (not few_lose)
    results = case.results(
        land_value=np.where(idle, 0, np.where(lose, 4e5, 4e4) * rng.uniform(0.9, 1.1, 2_400)),
        # When few gain, they need to gain enough for everyone else to lose.
        council_tax=np.where(
            idle, 0, np.where(lose | few_lose, 1, 40) * rng.uniform(1_400, 1_600, 2_400)
        ),
    )[:1]
    change = results[0].arrays["reform_net_income"] - results[0].arrays["baseline_net_income"]
    assert np.array_equal(change < -1, lose)
    frame, _ = build_table(results, year=2026)
    assert not case.is_readable(frame, "council_tax_swap", "share_losing")


def test_groups_and_age_bands_start_where_the_readme_says():
    groups = ["lower"] * 3 + ["middle"] * 4 + ["upper"] * 3
    assert list(income_or_wealth_groups(np.arange(1, 11))) == groups
    ages = {34: "under_35", 35: "35_to_49", 49: "35_to_49", 50: "50_to_64", 64: "50_to_64",
            65: "65_to_74", 74: "65_to_74", 75: "75_and_over"}
    arrays = {name: values[:8] for name, values in made_up_results()[0].arrays.items()}
    labels, _ = table_levels({**arrays, "head_age": np.array(list(ages))})
    assert list(labels["national_by_age"]) == [f"K03000001|{band}" for band in ages.values()]


@pytest.mark.parametrize("annualised", [False, True])
def test_one_buyer_cannot_be_found_by_subtracting_the_swaps(annualised):
    """One buyer in a large constituency: only the second swap's average goes."""
    sizes = (300, 300, 300, 300, 300, 600)
    land = np.repeat([400_000.0, 100_000.0], [900, 1200])
    land *= np.random.default_rng(0).uniform(0.9, 1.1, len(land))
    # Elsewhere, and in the second case everywhere, each household has a little.
    one = np.repeat([0.0, 400.0], [300, 1800])
    one[0] = 300_000.0
    tiers = {}
    for name, amounts in (("one", one), ("spread", 0.002 * land)):
        results = made_up_results(sizes, land_value=land, sdlt_annualised=amounts)
        if annualised:
            results = with_annualised_baseline(results)
        frame, _ = build_table(results, year=2026)
        rows = frame.loc[
            (frame["outcome"] == "average_change") & (frame["area_code"] == "E14000001")
        ]
        tiers[name] = dict(zip(rows["reform"], rows["tier"]))
        assert set(frame["reform"]) == {scenario.id for scenario in SCENARIOS.values()}
    assert tiers["one"] == {
        "council_tax_swap": "reported", "council_tax_sdlt_swap": "withheld",
    }
    assert set(tiers["spread"].values()) == {"reported"}


def test_a_region_where_everyone_loses_does_not_give_its_thin_seat():
    # Both Welsh seats lose throughout, and one has six households.
    results = made_up_results(sizes=(90, 90, 90, 90, 90, 40))
    seat = results[0].arrays["constituency"].copy()
    wales = results[0].arrays["region"] == "W92000004"
    seat[np.flatnonzero(wales)[:6]] = "W07000002"
    results = made_up_results(
        sizes=(90, 90, 90, 90, 90, 40), constituency=seat,
        land_value=np.where(wales, 3e6, 1e5), sdlt_annualised=np.zeros(len(seat)),
    )
    swap = results[0].swap.scenario.id
    change = results[0].arrays["reform_net_income"] - results[0].arrays["baseline_net_income"]
    assert (change[wales] < -1).all()
    frame = build_table(results, year=2026)[0]
    shares = frame.loc[
        (frame["reform"] == swap) & frame["outcome"].isin(["share_gaining", "share_losing"])
    ].set_index(["area_code", "outcome"])
    for outcome in ("share_gaining", "share_losing"):
        for code in ("W07000002", "W92000004"):
            assert shares.loc[(code, outcome), "tier"] == "withheld"
    # A place where everyone is alike is fine when no thin area sits inside it.
    wales = np.repeat([False, True], [450, 200])
    everyone = made_up_results(
        sizes=(90, 90, 90, 90, 90, 200), land_value=np.where(wales, 3e6, 1e5)
    )
    frame = build_table(everyone, year=2026)[0]
    losing = frame.loc[
        (frame["reform"] == swap) & (frame["area_code"] == "W92000004")
        & (frame["outcome"] == "share_losing")
    ]
    assert losing["value"].tolist() == [1.0]


def test_a_thin_seat_where_nothing_changes_is_withheld():
    results = made_up_results()
    idle = results[0].arrays["constituency"] == "E14000001"
    results = made_up_results(
        land_value=np.where(idle, 0.0, results[0].arrays["land_value"]),
        council_tax=np.where(idle, 0.0, results[0].arrays["council_tax"]),
        sdlt_annualised=np.zeros(len(idle)),
        residential_corporate_sdlt=np.zeros(len(idle)),
    )
    frame = build_table(results, year=2026)[0]
    assert (frame.loc[frame["area_code"] == "E14000001", "tier"] == "withheld").all()


@pytest.mark.parametrize("name", ["constituency", "tenure"])
def test_households_with_no_weight_do_not_stop_the_table(name):
    results = made_up_results()
    column = results[0].arrays[name]
    weight = np.where(column == column[0], 0.0, results[0].arrays["weight"])
    ranks = {
        f"{axis}_tenth": results[0].arrays[f"{axis}_tenth"] for axis in ("income", "wealth")
    }
    results = made_up_results(weight=weight, **ranks)
    frame = build_table(results, year=2026)[0]
    assert not frame["area_code"].str.contains(column[0], regex=False).any()


def deferral_design(eligibility=(), amount=None, **others):
    """The deferral file with some tests changed, to choose who defers.

    ``load_deferral`` refuses most of these, but the checks must hold for any.
    """
    data = {**json.loads((PARAMS / "deferral.json").read_text()), **others}
    data["eligibility"].update(eligibility)
    data["deferred_amount"] = amount or data["deferred_amount"]
    return DeferralFile(params_from_dict(data), data, "0" * 64)


DEFERRAL_VARIANTS = {
    "as supplied": {},
    "few qualify": {"eligibility": {"tax_above_share_of_income": 0.15}},
    "pension age, all the tax": {
        "eligibility": {
            "age_or_income": {"pension_age": True}, "tax_above_share_of_income": None,
        },
        "amount": {"mode": "all"},
    },
    "dear land only, renters too": {
        "eligibility": {
            "owner_occupier": False, "age_or_income": None, "land_value_floor": 4e5,
        },
        "amount": {"mode": "all"},
    },
    "everyone, all the tax": {
        "eligibility": {
            "owner_occupier": False, "age_or_income": None, "tax_above_share_of_income": None,
        },
        "amount": {"mode": "all"},
    },
}


@pytest.mark.parametrize("variant", DEFERRAL_VARIANTS)
def test_nothing_withheld_can_be_solved_for_from_both_files(variant):
    design = deferral_design(**DEFERRAL_VARIANTS[variant])
    counts = np.array([solve_from_both_files(seed, design) for seed in range(4)])
    # One dataset may have nothing to check, but not all four.
    assert (counts.sum(axis=0) > 0).all()


def solve_from_both_files(seed, design):
    """As above, with two unknowns for each group: the static sum and the difference.

    A static figure adds up the first. A deferral figure adds up both, so a
    static, deferral or difference figure that breaks the rules itself must
    lie outside the span of everything published in both files. The reader
    also knows that the difference is zero in any region or national group where
    nobody defers. Returns how many figures were checked and how many shown.
    """
    sizes = np.random.default_rng([seed, 2]).choice([4, 12, 60, 200, 400, 800], 6)
    results = made_up_results(sizes, seed=seed)
    if seed % 2:
        # No main home in the last region has a land value, so it isn't shown.
        land = results[0].arrays["land_value"]
        covered = results[0].arrays["region"] != "W92000004"
        results = made_up_results(sizes, seed=seed, supplied_home_land=land * covered)
    static, static_estimates = build_table(results, year=2026)
    frame, estimates = build_transitions(results, design, static, year=2026)
    assert seed % 2 == 0 or not frame["area_code"].str.startswith("W92000004").any()
    results = results[:1]  # Deferral covers the council tax swap only.
    labels, _ = table_levels(results[0].arrays)
    codes = pd.DataFrame(labels).astype(str)
    atoms = codes.drop_duplicates().reset_index(drop=True)
    none = np.zeros(len(atoms))
    checked = 0
    for result in results:
        scenario = result.swap.scenario.id
        run = design.run(result.arrays)
        before = result.arrays["reform_net_income"] - result.arrays["baseline_net_income"]
        after = before + run.amount_deferred
        for outcome, family, difference, differs in (
            ("average_change", "change", "amount", run.amount_deferred > 1),
            ("share_losing", "share_losing", "no_longer_losing", (before < -1) & (after >= -1)),
        ):
            def shown(rows, reform, outcome=outcome):
                rows = rows.loc[(rows["reform"] == reform) & (rows["outcome"] == outcome)]
                rows = rows.loc[rows["tier"] != "withheld", ["level", "area_code"]]
                return [(atoms[level] == code).to_numpy(float) for level, code in rows.to_numpy()]

            # Count the households behind each difference directly, so that the
            # figures checked below don't rest on the code's own arrays.
            sources = pd.Series(result.arrays["source_household_id"])[differs]
            for level in codes.columns.drop("constituency"):
                tiers = estimates[level, f"{scenario}.deferral.{difference}"].family_tiers(family)
                for code, count in sources.groupby(codes.loc[differs, level]).nunique().items():
                    assert count >= 10 or tiers[code] == "withheld"

            known = [np.concatenate([row, none]) for row in shown(static, scenario)]
            if family == "change":
                known.append(np.concatenate([none + 1, none]))
            known += [np.concatenate([row, row]) for row in shown(frame, f"{scenario}.deferral")]
            zero = np.logical_or.reduce([
                ~atoms[level].isin(codes.loc[differs, level]).to_numpy()
                for level in codes if level != "constituency"
            ])
            known += [np.concatenate([none, row]) for row in np.eye(len(atoms))[zero]]
            basis = np.zeros((0, 2 * len(atoms)))
            if known:
                _, size, basis = np.linalg.svd(np.array(known), full_matrices=False)
                basis = basis[size > 1e-9 * size[0]]
            for level in codes:
                for reform, first, second in (
                    (scenario, 1, 0),
                    (f"{scenario}.deferral", 1, 1),
                    (f"{scenario}.deferral.{difference}", 0, 1),
                ):
                    source = estimates if (level, reform) in estimates else static_estimates
                    if (level, reform) not in source:
                        continue  # Deferral has no constituencies.
                    for code, tier in source[level, reform].family_tiers(family).items():
                        row = (atoms[level] == code).to_numpy(float)
                        differ = second * row * ~zero
                        if tier != "withheld" or not (first or differ.any()):
                            continue  # Nobody defers here, so there is nothing to protect.
                        if not differ.any() and (level, family) == ("national", "change"):
                            continue  # The static average, which is zero by design.
                        target = np.concatenate([first * row, second * row])
                        left = target - basis.T @ (basis @ target)
                        assert np.abs(left).max() > 1e-6, (level, code, reform, outcome)
                        checked += differ.any()
    return checked, (frame["tier"] != "withheld").sum()


@pytest.fixture(scope="module")
def deferred(published):
    results, static = published
    design = load_deferral(PARAMS)
    return results, design, *build_transitions(results, design, static, year=2026)


def test_deferral_covers_regions_and_national_groups_only(deferred, published):
    _, _, frame, _ = deferred
    static = published[1]
    assert set(frame["level"]) == set(static["level"]) - {"constituency"}
    assert set(frame["reform"]) == {"council_tax_swap.deferral"}
    assert set(frame["outcome"]) == {"average_change", "relative_change", "share_losing"}


def test_shown_deferral_figures_match_a_direct_calculation(deferred):
    results, design, frame, _ = deferred
    labels, _ = table_levels(results[0].arrays)
    shown = frame.loc[frame["tier"] != "withheld"]
    assert "national" in set(shown["level"])
    for result in results[:1]:
        arrays, scenario = result.arrays, result.swap.scenario.id
        amount = design.run(arrays).amount_deferred
        change = arrays["reform_net_income"] - arrays["baseline_net_income"] + amount
        for row in shown.loc[shown["reform"] == f"{scenario}.deferral"].itertuples():
            here = labels[row.level] == row.area_code
            weight = arrays["weight"][here]
            expected = {
                "average_change": weight @ change[here] / weight.sum(),
                "relative_change": weight @ change[here]
                / (weight @ arrays["baseline_net_income"][here]),
                "share_losing": weight @ (change[here] < -1) / weight.sum(),
            }[row.outcome]
            assert abs(row.value - expected) <= rounding(row)


def test_deferral_shows_nothing_that_the_static_table_withholds(deferred, published):
    _, _, frame, estimates = deferred
    static = published[1]
    key = ["level", "area_code", "scenario", "outcome"]
    shown = frame.loc[frame["tier"] != "withheld"]
    shown = shown.assign(scenario=shown["reform"].str.removesuffix(".deferral"))
    hidden = static.loc[static["tier"] == "withheld"].rename(columns={"reform": "scenario"})
    both = shown.merge(hidden, on=key)
    # Great Britain's static average is withheld, but known to be zero.
    assert set(both["level"]) <= {"national"} and "share_losing" not in set(both["outcome"])
    for row in shown.itertuples():
        figure, family = (
            ("no_longer_losing", "share_losing") if row.outcome == "share_losing"
            else ("amount", "change")
        )
        tiers = estimates[row.level, f"{row.reform}.{figure}"].family_tiers(family)
        assert tiers[row.area_code] != "withheld"


def test_a_region_without_home_land_values_is_left_out(deferred, published):
    """Nobody there can defer, so its rows would only repeat the static table."""
    results, design, full, _ = deferred
    home = np.where(results[0].arrays["region"] == "W92000004", 0, results[0].arrays["land_value"])
    results = [replace(r, arrays={**r.arrays, "supplied_home_land": home}) for r in results]
    frame, _ = build_transitions(results, design, published[1], year=2026)
    areas = frame["area_code"].str.partition("|")[0]
    assert set(areas) == {"K03000001", "E12000007", "E12000008"}
    assert set(full["area_code"].str.partition("|")[0]) - set(areas) == {"W92000004"}
    results = [
        replace(r, arrays={**r.arrays, "supplied_home_land": np.zeros(len(home))}) for r in results
    ]
    with pytest.raises(ValueError, match="nobody can defer"):
        build_transitions(results, design, published[1], year=2026)


@pytest.mark.parametrize("added_back", [0, 0.1, 1])
def test_the_second_swap_cannot_isolate_a_buyer_where_most_defer(added_back):
    """Tax on the home is what is deferred plus a tenth of income, so it cancels."""
    count = 2_400
    rng = np.random.default_rng(2)
    buys = np.arange(count) % 20 == 0
    options = {
        "land_value": rng.uniform(5e5, 6e5, count),
        "tenure": np.full(count, "owner_outright"),
        "baseline_net_income": rng.uniform(5_000, 6_000, count),
        "sdlt_annualised": np.where(buys, 500.0, 0.0),
        "residential_corporate_sdlt": np.zeros(count),
    }
    tiers = {}
    for name, extra in (("spread", 0.0), ("one", 40_000.0)):
        amounts = options["sdlt_annualised"].copy()
        amounts[0] += extra
        results = made_up_results((400,) * 6, **{
            **options, "sdlt_annualised": amounts,
            "main_home_sdlt_in_income": amounts * added_back,
        })
        # Adding £40,500 back stops the one buyer from deferring. A tenth of it doesn't.
        defers = load_deferral(PARAMS).run(results[0].arrays).amount_deferred > 0
        assert defers[1:].all() and defers[0] == (added_back < 1 or not extra)
        static, _ = build_table(results, year=2026)
        # Suppose the static table shows everything.
        static = static.assign(tier="reported")
        frame, _ = build_transitions(results, load_deferral(PARAMS), static, year=2026)
        rows = frame.loc[(frame["level"] == "region") & (frame["outcome"] == "average_change")]
        tiers[name] = dict(zip(rows["area_code"], rows["tier"]))
        hidden = static["tier"].mask(static["reform"] == "council_tax_sdlt_swap", "withheld")
        frame, _ = build_transitions(
            results, load_deferral(PARAMS), static.assign(tier=hidden), year=2026
        )
        rows = frame.loc[(frame["level"] == "region") & (frame["outcome"] == "average_change")]
        # Without the second swap's average there is nothing to subtract.
        assert set(rows["tier"]) == {"reported"}
    assert set(tiers["spread"].values()) == {"reported"}
    assert tiers["one"]["E12000007"] == "withheld"


def test_deferral_must_use_the_static_swaps_rate(published):
    results, static = published
    other = replace(results[0].swap, rate=results[0].swap.rate * 2)
    design = SimpleNamespace(
        params=SimpleNamespace(scenario=other.scenario.id),
        run=lambda arrays: SimpleNamespace(swap=other, amount_deferred=0),
    )
    with pytest.raises(ValueError, match="static swap's rate"):
        build_transitions(results, design, static, year=2026)


def test_deferral_is_refused_on_a_swap_with_its_own_income(published):
    results, static = published
    design = deferral_design()
    changed = [
        replace(each, sdlt_method="annualised") if each.swap.scenario.id == design.params.scenario else each
        for each in results
    ]
    with pytest.raises(ValueError, match="own income"):
        build_transitions(changed, design, static, year=2026)


@pytest.mark.parametrize("few", ["deferring", "still losing", "no longer losing"])
def test_regions_and_groups_together_cannot_give_a_small_deferral(few):
    """The same pattern, in what deferral publishes or what it changes."""
    case = SmallSum(others=40)
    rng = np.random.default_rng(1)
    # Half of the others lose, or everyone's land is much the same.
    lose = case.chosen | (rng.random(2_400) < 0.5)
    land = np.where(lose, 4e5, 4e4) * rng.uniform(0.9, 1.1, 2_400)
    defers = case.chosen
    if few == "deferring":
        land = np.array([3e5, 3e5, 1.2e5, 1.6e5])[case.region] * rng.uniform(0.9, 1.1, 2_400)
    elif few == "still losing":
        defers = ~case.chosen
    results = case.results(
        land_value=land, council_tax=rng.uniform(1_400, 1_600, 2_400), is_pension_age=defers
    )[:1]
    design = deferral_design(**DEFERRAL_VARIANTS["pension age, all the tax"])
    static, _ = build_table(results, year=2026)
    # Nothing withheld there, so only the checks on deferral can stop it.
    frame, _ = build_transitions(results, design, static.assign(tier="reported"), year=2026)
    outcome = "average_change" if few == "deferring" else "share_losing"
    assert not case.is_readable(frame, "council_tax_swap.deferral", outcome)


def test_great_britain_and_tenths_cannot_give_a_small_deferral():
    """Two income groups withheld in the static table, but some of their tenths shown.

    Great Britain less the upper group and tenths 2, 4 and 5 leaves tenths 1,
    3, 6 and 7, with 9 households who defer.
    """
    sizes = (4_000, 0, 0, 0, 0, 0)
    seats = np.repeat(["E14000001", "E14000002", "E14000003", "W07000001"], 1_000)
    others = {
        "constituency": seats,
        "region": np.repeat(["E12000007", "E12000008", "E12000009", "W92000004"], 1_000),
        "tenure": np.full(4_000, "owner_outright"),
    }
    tenths = made_up_results(sizes, **others)[0].arrays["income_tenth"]
    defers = np.zeros(4_000, dtype=bool)
    for tenth in range(1, 11):
        defers[np.flatnonzero(tenths == tenth)[:{1: 2, 3: 2, 6: 2, 7: 3}.get(tenth, 56)]] = True
    results = made_up_results(sizes, wealth_tenth=tenths, is_pension_age=defers, **others)[:1]
    design = deferral_design(**DEFERRAL_VARIANTS["pension age, all the tax"])
    static, _ = build_table(results, year=2026)
    groups = {"K03000001|lower", "K03000001|middle"}
    hidden = static["level"].str.fullmatch("national_by_(income|wealth)_group") & (
        static["area_code"].isin(groups)
    )
    static = static.assign(tier=np.where(hidden, "withheld", "reported"))
    frame, _ = build_transitions(results, design, static, year=2026)
    shown = set(
        frame.loc[
            (frame["outcome"] == "average_change") & (frame["tier"] != "withheld"),
            ["level", "area_code"],
        ].itertuples(index=False, name=None)
    )
    needed = {("national", "K03000001"), ("national_by_income_group", "K03000001|upper")}
    needed |= {("national_by_income", f"K03000001|{tenth}") for tenth in (2, 4, 5)}
    assert not needed <= shown


def test_great_britains_deferral_share_needs_its_static_one():
    """Only its static average is known without being published."""
    # Every household gains or loses here. A few with no change would hide the share.
    results = made_up_results(sizes=(100, 100, 100, 100, 100, 100), seed=1)[:1]
    design = deferral_design(**DEFERRAL_VARIANTS["pension age, all the tax"])
    static, _ = build_table(results, year=2026)
    static = static.assign(tier="reported")

    def tier(static):
        frame, _ = build_transitions(results, design, static, year=2026)
        rows = frame.loc[(frame["level"] == "national") & (frame["outcome"] == "share_losing")]
        return rows["tier"].item()

    assert tier(static) != "withheld"
    great_britain = static["level"] == "national"
    assert tier(static.assign(tier=static["tier"].mask(great_britain, "withheld"))) == "withheld"


def test_where_nobody_defers_a_reader_knows_the_static_figure():
    checks = object.__new__(_DeferralChecks)
    checks.labels = {"region": np.array(["some", "none", "none, static withheld"])}
    checks.difference = "swap.deferral.amount"
    checks.differs = np.array([True, False, False])
    checks.reforms = {"swap.deferral", "swap.deferral.amount"}
    checks.unseen = {("region", "none, static withheld")}

    def known(code, reform):
        return checks.known("region", code, reform, 2026, "change")

    checks.hidden = set()
    assert known("some", "swap.deferral")
    checks.hidden = {
        ("region", code, reform, 2026, "change") for code in checks.labels["region"]
        for reform in ("swap.deferral", "swap.deferral.amount")
    }
    assert [known(code, "swap.deferral") for code in checks.labels["region"]] == [
        False, True, False
    ]
    # The difference is zero either way.
    assert [known(code, "swap.deferral.amount") for code in checks.labels["region"]] == [
        False, True, True
    ]


@pytest.mark.parametrize("thin", [True, False])
def test_a_region_where_nobody_defers_does_not_give_its_thin_seat(thin):
    """Its zero, shown or left over from Great Britain's total, holds for each seat."""
    sizes = (300, 300, 300, 300, 300, 300)
    regions = np.repeat(["E12000007", "E12000008", "W92000004"], [600, 600, 600])
    seat = np.repeat(["E14000001", "E14000004", "W07000001"], [600, 600, 600])
    if thin:
        seat[-6:] = "W07000002"
    results = made_up_results(
        sizes, constituency=seat, region=regions, tenure=np.full(1_800, "owner_outright"),
        is_pension_age=(regions != "W92000004") & (np.arange(1_800) % 2 == 0),
        # Dearer land in the first region, so that no average is close to zero.
        land_value=np.random.default_rng(0).uniform(0.8, 1.2, 1_800)
        * np.repeat([3e5, 1e5, 1.2e5], 600),
    )
    static, _ = build_table(results, year=2026)
    design = deferral_design(**DEFERRAL_VARIANTS["pension age, all the tax"])
    frame, _ = build_transitions(results, design, static.assign(tier="reported"), year=2026)
    for outcome in ("average_change", "share_losing"):
        rows = frame.loc[(frame["level"] == "region") & (frame["outcome"] == outcome)]
        shown = set(rows.loc[rows["tier"] != "withheld", "area_code"])
        # With one region alone withheld, the total would still give it away.
        assert ("W92000004" in shown) is not thin
        assert len(shown) == (1 if thin else 3)


def test_a_tenure_that_cannot_defer_is_still_shown():
    """Everyone knows its zero, even with a thin seat of social renters inside it."""
    seat = np.repeat(list(SEATS), 300)
    seat[:6] = "E14000009"
    tenure = np.where(np.arange(1_800) % 3 == 0, "social_rent", "owner_outright")
    tenure[:6] = "social_rent"
    results = made_up_results(
        (300,) * 6, constituency=seat, tenure=tenure,
        land_value=np.random.default_rng(0).uniform(1e5, 3e5, 1_800),
    )
    static, _ = build_table(results, year=2026)
    design = deferral_design(**DEFERRAL_VARIANTS["pension age, all the tax"])
    frame, _ = build_transitions(results, design, static.assign(tier="reported"), year=2026)
    rows = frame.loc[frame["area_code"] == "K03000001|social_rent"]
    assert len(rows) == 3 and (rows["tier"] != "withheld").all()


@pytest.mark.parametrize("name", ["region", "tenure"])
def test_households_with_no_weight_do_not_stop_deferral(name, published):
    arrays = published[0][0].arrays
    weight = np.where(arrays[name] == arrays[name][-1], 0.0, arrays["weight"])
    ranks = {f"{axis}_tenth": arrays[f"{axis}_tenth"] for axis in ("income", "wealth")}
    results = made_up_results(weight=weight, **ranks)
    static, _ = build_table(results, year=2026)
    frame, _ = build_transitions(results, load_deferral(PARAMS), static, year=2026)
    assert not frame["area_code"].str.contains(arrays[name][-1], regex=False).any()


def test_the_order_of_households_makes_no_difference_to_deferral(deferred, published):
    results, design, frame, _ = deferred
    order = np.random.default_rng(1).permutation(len(results[0].arrays["weight"]))
    again, _ = build_transitions(reordered(results, order), design, published[1], year=2026)
    pd.testing.assert_frame_equal(again, frame)


def test_clones_of_one_survey_household_count_once():
    results = made_up_results()
    frame, _ = build_table(results, year=2026)
    thin = frame.loc[frame["area_code"] == "E14000001"]
    assert set(thin["tier"]) == {"withheld"}
    # Four copies of each household give 24 records from 6 survey households.
    copies = np.repeat(np.arange(len(results[0].arrays["weight"])), 4)
    frame, _ = build_table(reordered(results, copies), year=2026)
    assert set(frame.loc[frame["area_code"] == "E14000001", "tier"]) == {"withheld"}


def test_the_order_of_households_makes_no_difference(published):
    results, frame = published
    order = np.random.default_rng(1).permutation(len(results[0].arrays["weight"]))
    pd.testing.assert_frame_equal(build_table(reordered(results, order), year=2026)[0], frame)


def test_one_thin_region_group_does_not_take_the_whole_table():
    results = made_up_results((60, 60, 60, 60, 60, 24))
    frame, estimates = build_table(results, year=2026)
    gaining = frame.loc[
        (frame["level"] == "region_by_income") & (frame["outcome"] == "share_gaining")
    ]
    hidden = gaining["tier"] == "withheld"
    assert hidden.any() and not hidden.all()


def test_averages_near_zero_elsewhere_leave_the_map_complete():
    """Great Britain's zero, or an income tenth near zero, must not hide a constituency."""
    sizes = (300, 300, 300, 300, 300, 600)
    # Land is dear in the first region, so averages are clearly above or below zero.
    land = np.repeat([400_000.0, 100_000.0], [900, 1200])
    results = made_up_results(
        sizes, land_value=land * np.random.default_rng(0).uniform(0.9, 1.1, len(land))
    )
    frame, _ = build_table(results[:1], year=2026)
    change = frame.loc[frame["outcome"] == "average_change"].set_index("level")["tier"]
    assert set(change.loc[["constituency", "region"]]) == {"reported"}
    assert "withheld" in set(change.loc["national_by_income"])
    assert change.loc["national"] == "withheld"


def test_averages_that_cancel_everywhere_are_all_withheld():
    results = made_up_results((40,) * 6)
    change = np.tile([-500.0, 500.0], 120)
    results = [
        replace(result, arrays={
            **result.arrays,
            "weight": np.full(240, 100.0),
            "reform_net_income": result.arrays["baseline_net_income"] + change,
        })
        for result in results
    ]
    frame, _ = build_table(results, year=2026)
    regions = frame.loc[frame["level"] == "region"].set_index("outcome")["tier"]
    assert set(regions["average_change"]) == {"withheld"}
    assert "withheld" not in set(regions["share_losing"])


@pytest.mark.xfail(
    strict=True,
    reason="Known limit, for the data owner to accept: a reader who knows every survey "
    "household's weight and constituency can narrow down a withheld share from its region's.",
)
def test_known_weights_do_not_reveal_a_withheld_share():
    # Max's example on issue 20: 12 households of weight 2 beside 8 of weight 0.1,
    # half of each losing. The region's share fits only 6 losers in the first seat.
    losing = np.tile([True, False], 10)
    weight = np.repeat([2.0, 0.1], [12, 8])
    base = made_up_results((12, 8, 0, 0, 0, 0), weight=weight)
    results = [
        replace(result, arrays={
            **result.arrays,
            "reform_net_income": result.arrays["baseline_net_income"]
            + np.where(losing, -100.0, 100.0),
        })
        for result in base
    ]
    frame, _ = build_table(results, year=2026)
    share = frame.loc[(frame["outcome"] == "share_losing")]
    assert set(share.loc[share["level"] == "constituency", "tier"]) == {"withheld"}
    assert set(share.loc[share["level"] == "region", "tier"]) == {"withheld"}


def test_scenarios_must_share_a_baseline():
    a, b = made_up_results()
    b = replace(b, arrays={**b.arrays, "weight": b.arrays["weight"] * 2})
    with pytest.raises(ValueError, match="differ in 'weight'"):
        build_table([a, b], year=2026)
    with pytest.raises(ValueError, match="differ in 'home_land_factor'"):
        build_table([a, replace(made_up_results()[1], home_land_factor=0.933)], year=2026)


def test_only_annualised_stamp_duty_may_change_the_income_before_the_reform():
    a, b = with_annualised_baseline(made_up_results())
    build_table([a, b], year=2026)
    for method in ("drawn", None):
        with pytest.raises(ValueError, match="differ in 'baseline_net_income'"):
            build_table([a, replace(b, sdlt_method=method)], year=2026)
    with pytest.raises(ValueError, match="differ in 'weight'"):
        arrays = {**b.arrays, "weight": b.arrays["weight"] * 2}
        build_table([a, replace(b, arrays=arrays)], year=2026)
    # Alone, its relative change would divide by its own income.
    with pytest.raises(ValueError, match="beside another swap"):
        build_table([b], year=2026)


@pytest.mark.parametrize("order", [1, -1])
def test_annualised_stamp_duty_publishes_each_swaps_own_change(published, order):
    """The same changes give the same table, whatever income the second starts from.

    It fails if a change is taken from the other swap's income, or if a relative
    change divides by the swap's own.
    """
    results = published[0][::order]
    annualised = with_annualised_baseline(published[0])[::order]
    frame, estimates = build_table(annualised, year=2026)
    expected, exact = build_table(results, year=2026)
    pd.testing.assert_frame_equal(frame, expected)
    # Before rounding too, including both combinations of the swaps.
    assert estimates.keys() == exact.keys()
    for key, estimate in estimates.items():
        pd.testing.assert_frame_equal(estimate._table, exact[key]._table, rtol=1e-9, atol=1e-6)
    assert seat_group_support(annualised) == seat_group_support(results)


def test_great_britains_average_is_zero_in_both_swaps():
    results = with_annualised_baseline(made_up_results())
    _, estimates = build_table(results, year=2026)
    for result in results:
        arrays = result.arrays
        change = arrays["reform_net_income"] - arrays["baseline_net_income"]
        assert abs(arrays["weight"] @ change) < 1e-9 * result.swap.revenue_replaced
        table = estimates["national", result.swap.scenario.id]._table
        [average] = table.loc[table["outcome"] == "average_change", "value"]
        assert abs(average) < 0.05  # Changes of £1 or less count as none.


def test_annualised_stamp_duty_leaves_the_council_tax_rows_alone(published):
    council_tax = SCENARIOS["A"].id
    # Another amount of stamp duty as well as another income before the reform.
    others = with_annualised_baseline(
        made_up_results(sdlt_annualised=np.full(400, 90.0))
    )
    np.testing.assert_array_equal(
        others[0].arrays["reform_net_income"], published[0][0].arrays["reform_net_income"]
    )
    before, after = (
        frame.loc[frame["reform"] == council_tax].reset_index(drop=True)
        for frame in (published[1], build_table(others, year=2026)[0])
    )
    pd.testing.assert_frame_equal(before, after)


def test_a_named_constituency_without_households_stops_the_table():
    names = dict.fromkeys([*SEATS, "E14000099"], "Made up")
    with pytest.raises(ValueError, match="1 named constituencies have no households"):
        build_table(made_up_results(), year=2026, constituency_names=names)
    # Northern Ireland isn't modelled, so its names are expected to be unused.
    names = dict.fromkeys([*SEATS, "N05000001"], "Made up")
    frame, _ = build_table(made_up_results(), year=2026, constituency_names=names)
    assert set(frame.loc[frame["level"] == "constituency", "area_name"]) == {"Made up"}


def test_seat_group_support_matches_a_plain_count():
    results = made_up_results((6, 84, 90, 90, 90, 5))
    arrays = results[0].arrays
    change = arrays["reform_net_income"] - arrays["baseline_net_income"]
    groups = income_or_wealth_groups(arrays["income_tenth"])
    expected = {10: 0, 3: 0}
    cells = 0
    for seat in SEATS:
        for group in ("lower", "middle", "upper"):
            here = (arrays["constituency"] == seat) & (groups == group)
            if not here.any():
                continue
            cells += 1
            gaining = int((change[here] > 1).sum())
            sides = (gaining, int(here.sum()) - gaining)
            for floor in expected:
                expected[floor] += all(side == 0 or side >= floor for side in sides)
    row = next(
        row for row in seat_group_support(results)
        if row["measure"] == "share_gaining" and row["scenario"] == results[0].swap.scenario.id
    )
    assert row == {
        "scenario": results[0].swap.scenario.id, "measure": "share_gaining",
        "cells": cells, "clear_10": expected[10], "clear_3": expected[3],
    }
    assert 0 < expected[10] < expected[3]


def test_the_written_files_pass_the_layers_own_check(tmp_path):
    results = made_up_results()
    paths = write_table(
        results, MANIFEST, year=2026, output_dir=tmp_path, built_at="2026-01-01T00:00:00Z"
    )
    assert validate_public(paths["results"]) == []
    assert sorted(path.name for path in tmp_path.iterdir()) == ["results.csv", "results.meta.json"]
    meta = json.loads(paths["meta"].read_text())
    assert meta["results_sha256"] == sha256_of(paths["results"])
    assert meta["schema_version"] == "3" and meta["illustrative"] is True
    assert meta["disclosure"]["min_sources"] == 10
    assert meta["disclosure"]["change_tolerance"] == 1
    for scenario, result in zip(meta["scenarios"], results, strict=True):
        assert scenario["lvt_rate"] == pytest.approx(result.swap.rate, rel=1e-9)
        assert scenario["revenue_neutral"] is True
    assert "components" not in json.dumps(meta)
    assert [scenario["sdlt_method"] for scenario in meta["scenarios"]] == [None, "drawn"]
    assert "drawn buyers" in meta["relative_change_income"]
    assert "calculates it" in meta["income_tenths_income"]


def test_the_file_says_when_tenths_rank_before_drawn_stamp_duty(tmp_path):
    paths = write_table(
        with_annualised_baseline(made_up_results()), MANIFEST, year=2026, output_dir=tmp_path,
    )
    meta = json.loads(paths["meta"].read_text())
    assert "before the stamp duty" in meta["income_tenths_income"]


def test_deferral_goes_to_its_own_file_and_leaves_the_static_one_alone(tmp_path):
    options = {"year": 2026, "built_at": "2026-01-01T00:00:00Z"}
    results = made_up_results()
    design = load_deferral(PARAMS)
    plain = write_table(results, MANIFEST, output_dir=tmp_path / "plain", **options)
    paths = write_table(
        results, MANIFEST, output_dir=tmp_path / "both", deferral=design, **options
    )
    assert sorted(path.name for path in (tmp_path / "both").iterdir()) == [
        "results.csv", "results.meta.json", "transitions.csv",
    ]
    assert validate_public(paths["transitions"]) == []
    assert paths["results"].read_bytes() == plain["results"].read_bytes()
    meta, before = (json.loads(each["meta"].read_text()) for each in (paths, plain))
    assert meta.pop("transitions_sha256") == sha256_of(paths["transitions"])
    transitions = meta.pop("transitions")
    assert meta == before
    frame = pd.read_csv(paths["transitions"])
    assert set(frame["reform"]) == {transitions["reform"]}
    assert set(frame["outcome"]) == set(transitions["measures"])
    assert transitions["measures"]["average_change"] == (
        "Average cash saving in year one, in pounds (above zero = pays less than before the swap)"
    )
    assert "still owed" in transitions["notes"][0]
    assert "at once" in transitions["notes"][1]
    assert transitions["regions_not_covered"] == []
    assert transitions["params"]["illustrative"] is True
    assert transitions["params_sha256"] == sha256_of(PARAMS / "deferral.json")


def with_total_parts(results, buys_another=None, left_out_company=None):
    """Annualised results with the parts that the checks on national totals need."""
    first, second = with_annualised_baseline(results)
    if buys_another is None:
        buys_another = np.arange(len(first.arrays["weight"])) % 2 == 0
    company = np.full(20, 5.0) if left_out_company is None else np.array(left_out_company)
    return [first, replace(
        second,
        other_homes_sdlt=second.arrays["sdlt_annualised"] * buys_another,
        left_out={
            "weight": np.full(len(company), 100.0),
            "source_household_id": np.array([f"left-out-{i}" for i in range(len(company))]),
            "residential_corporate_sdlt": company,
        },
    )]


def totals_of(results):
    return national_totals(results, year=2026, settings=DisclosureSettings())


def test_national_totals_match_a_hand_calculation():
    count = 400
    results = made_up_results(
        weight=np.full(count, 70_123.0), council_tax=np.full(count, 1_600.0),
        land_value=np.full(count, 200_000.0), sdlt_annualised=np.full(count, 300.0),
        residential_corporate_sdlt=np.full(count, 100.0),
    )
    totals = totals_of(with_total_parts(results))
    # 400 x 70,123 is 28,049,200 households. Council tax is then £44.87872bn, land
    # £5.60984tn and stamp duty £8.41476bn from households and £2.80492bn from companies.
    assert {name: each for name, each in totals.items() if name.endswith("_gbp")} == {
        "council_tax_gbp": 44_900_000_000,
        "land_base_gbp": 5_610_000_000_000,
        "sdlt_gbp": 11_200_000_000,
        "household_sdlt_gbp": 8_400_000_000,
        "company_sdlt_gbp": 2_800_000_000,
        "rounding_gbp": {
            "council_tax_gbp": 100_000_000, "land_base_gbp": 10_000_000_000,
            "sdlt_gbp": 100_000_000, "household_sdlt_gbp": 100_000_000,
            "company_sdlt_gbp": 100_000_000,
        },
    }
    assert (totals["area_code"], totals["year"]) == ("K03000001", 2026)


def test_national_totals_are_off_by_default_and_change_nothing_else(tmp_path):
    results = with_total_parts(made_up_results())
    options = {"year": 2026, "built_at": "2026-01-01T00:00:00Z"}
    plain = write_table(results, MANIFEST, output_dir=tmp_path / "plain", **options)
    paths = write_table(
        results, MANIFEST, output_dir=tmp_path / "totals", include_national_totals=True, **options
    )
    assert paths["results"].read_bytes() == plain["results"].read_bytes()
    meta, before = (json.loads(each["meta"].read_text()) for each in (paths, plain))
    assert "national_totals" not in before
    assert meta.pop("national_totals") == totals_of(results)
    assert meta == before


def test_one_total_gives_the_drawn_stamp_duty_so_none_is_published(tmp_path):
    results = made_up_results()
    first, second = results
    # Council tax and the two published rates are enough.
    solved = first.swap.revenue_replaced * (second.swap.rate / first.swap.rate - 1)
    drawn = second.arrays["sdlt_annualised"] + second.arrays["residential_corporate_sdlt"]
    assert solved == pytest.approx(second.arrays["weight"] @ drawn, rel=1e-9)
    with pytest.raises(ValueError, match="need annualised stamp duty"):
        write_table(
            results, MANIFEST, year=2026, output_dir=tmp_path, include_national_totals=True
        )
    assert not list(tmp_path.iterdir())


def test_totals_for_great_britain_are_refused_when_northern_ireland_is_in():
    first, second = with_total_parts(made_up_results())
    with pytest.raises(ValueError, match="must be left out"):
        totals_of([first, replace(second, northern_ireland="replace_domestic_rates")])


def few(count, amount):
    """An amount for the first few of 400 households only."""
    return np.where(np.arange(400) < count, amount, 0.0)


LAND = np.full(400, 200_000.0)


@pytest.mark.parametrize(("change", "parts", "message"), [
    ({"council_tax": 1_600 + few(1, 1e8)}, {}, "council_tax_gbp rests"),
    ({"land_value": LAND + few(1, 1e10)}, {}, "land_base_gbp rests"),
    ({"sdlt_annualised": few(1, 1e7)}, {}, ": sdlt_gbp rests"),
    ({"land_value": LAND, "direct_land_value": LAND - few(9, 1e4)}, {}, ": company land rests"),
    ({"land_value": LAND, "supplied_home_land": LAND - few(9, 1e4)}, {}, "other land held directly rests"),
    ({"residential_corporate_sdlt": few(9, 5.0)}, {}, "company_sdlt_gbp rests"),
    ({"residential_corporate_sdlt": 5 + few(1, 1e4)}, {}, "company_sdlt_gbp rests"),
    ({"sdlt_annualised": few(9, 500.0)}, {}, "household_sdlt_gbp rests"),
    ({"sdlt_annualised": np.full(400, 90.0)}, {"buys_another": few(9, 1.0)}, "second homes"),
    ({"sdlt_annualised": 90 + few(1, 1e4)}, {"buys_another": few(40, 1.0)}, "second homes"),
    ({"supplied_home_land": few(9, 1e4)}, {}, "supplied main-home land rests"),
    ({}, {"left_out_company": [5.0] * 9}, "Northern Ireland"),
    ({}, {"left_out_company": [1e4] + [5.0] * 19}, "Northern Ireland"),
])
def test_a_total_that_gives_a_few_households_away_stops_them_all(change, parts, message):
    with pytest.raises(RuntimeError, match=message):
        totals_of(with_total_parts(made_up_results(**change), **parts))


@pytest.mark.parametrize("seed", range(3))
def test_no_figure_for_an_area_can_be_solved_for_from_the_totals(seed):
    """Independent of the publisher, like the test that no withheld figure can be solved for.

    The unknowns are the council tax, stamp duty, land and income of each set of
    households alike at every level. The reader knows every area's weight and
    holds every shown average, which also gives its income. The totals may give
    national amounts, but no amount for any smaller area that wasn't already known.
    """
    sizes = np.random.default_rng(seed).choice([4, 8, 12, 60, 100], 6)
    results = made_up_results(sizes, seed=seed)
    frame, _ = build_table(results, year=2026)
    labels, _ = table_levels(results[0].arrays)
    atoms = pd.DataFrame(labels).astype(str).drop_duplicates().reset_index(drop=True)
    council_tax, stamp_duty, land, income = np.eye(4)
    rates = [result.swap.rate for result in results]
    # Scale land so that all the columns are of similar size.
    scale = rates[0]
    changes = {
        results[0].swap.scenario.id: council_tax - rates[0] / scale * land,
        results[1].swap.scenario.id: council_tax + stamp_duty - rates[1] / scale * land,
    }

    def vector(here, amount):
        return np.outer(here, amount).ravel()

    everyone = np.ones(len(atoms))
    known = [vector(everyone, change) for change in changes.values()]
    shown = frame.loc[(frame["outcome"] == "average_change") & (frame["tier"] != "withheld")]
    for row in shown.itertuples():
        here = (atoms[row.level] == row.area_code).to_numpy(float)
        known += [vector(here, changes[row.reform]), vector(here, income)]
    totals = [vector(everyone, each) for each in (council_tax, stamp_duty, land)]
    targets = [
        vector((atoms[level] == code).to_numpy(float), amount)
        for level, codes in labels.items() if level != "national" for code in sorted(set(codes))
        for amount in (council_tax, stamp_duty, land, income, *changes.values())
    ]
    before, after = (
        can_make(basis(np.array(rows), 4 * len(atoms)), np.array(targets))
        for rows in (known, known + totals)
    )
    assert before.any() and not before.all()
    np.testing.assert_array_equal(before, after)
    # The check can see a total: they do give all three national amounts.
    national = np.array(totals)
    assert not can_make(basis(np.array(known), 4 * len(atoms)), national).any()
    assert can_make(basis(np.array(known + totals[:1]), 4 * len(atoms)), national).all()


def test_real_results_need_confirmation(tmp_path):
    with pytest.raises(ValueError, match="--confirm-public"):
        write_table(
            made_up_results(), replace(MANIFEST, illustrative=False), year=2026, output_dir=tmp_path
        )
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("method", [None, "annualised", "drawn"])
def test_the_command_withholds_everything_from_three_survey_households(
    tmp_path, monkeypatch, capsys, method
):
    (tmp_path / ".gitignore").write_text(".internal/\n")
    manifest_path, data_dir = write_synthetic_release(tmp_path)
    # Keep only the names of constituencies that have households.
    names = data_dir / "synthetic_constituencies.csv"
    names.write_text("".join(
        line for line in names.read_text().splitlines(keepends=True) if "Empty" not in line
    ))
    manifest = json.loads(manifest_path.read_text())
    manifest["files"][1]["sha256"] = sha256_of(names)
    manifest_path.write_text(json.dumps(manifest))
    monkeypatch.setattr(constituency_pipeline, "default_engine", SyntheticEngine)
    monkeypatch.setattr(release, "installed_version", PINS.get)
    command = [
        "publish", "--manifest", str(manifest_path), "--data-dir", str(data_dir),
        "--output-dir", str(tmp_path / "out"), "--internal-dir", str(tmp_path / ".internal"),
        *(["--sdlt-method", method] if method else []),
    ]
    assert cli.main([*command, "--transition-params", str(tmp_path / "missing")]) == 2
    assert not (tmp_path / "out").exists()
    # Three survey households are too few for national totals too.
    assert cli.main([*command, "--national-totals"]) == 2
    assert not (tmp_path / "out").exists()
    message = "need annualised" if method == "drawn" else "too few survey households"
    assert message in capsys.readouterr().err
    assert cli.main(command) == 0
    assert not (tmp_path / "out" / "transitions.csv").exists()
    assert cli.main([*command, "--transition-params", str(PARAMS)]) == 0
    deferral = pd.read_csv(tmp_path / "out" / "transitions.csv")
    assert set(deferral["tier"]) == {"withheld"}
    # Results written later without the option wouldn't match that file.
    assert cli.main(command) == 2
    method = method or "annualised"
    meta = json.loads((tmp_path / "out" / "results.meta.json").read_text())
    assert {each["reform"]: each["sdlt_method"] for each in meta["scenarios"]} == {
        "council_tax_swap": None, "council_tax_sdlt_swap": method,
    }
    assert "total" not in json.dumps(meta)
    frame = pd.read_csv(tmp_path / "out" / "results.csv")
    assert set(frame.loc[frame["level"] == "national", "tier"]) == {"withheld"}
    [support] = (tmp_path / ".internal").iterdir()
    assert support.name.endswith(f"_sdlt-{method}.support.json")
    support = json.loads(support.read_text())
    assert support["internal"] is True
    assert support["sdlt_method"] == method
    totals = support["main_home_sdlt_totals_gbp"]
    assert totals["council_tax_swap"] is None
    assert (totals["council_tax_sdlt_swap"] is None) == (method == "drawn")
    # The counts by deferral test stay there. London's one owner has home land.
    assert [each["area_code"] for each in support["deferral"]] == [
        "K03000001", "E12000007", "W92000004"
    ]
    assert set(support["deferral"][0]["tests"]) == {
        "tax_share", "pension_age", "either_test", "both_tests"
    }
    public = "".join(path.read_text() for path in (tmp_path / "out").iterdir())
    for private in ("total_deferred", "eligible_with", "without_home_land", "pension_age_test"):
        assert private not in public
