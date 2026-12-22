"""The published table, on made-up households only."""

import json
from dataclasses import replace
from types import SimpleNamespace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("policyengine.disclosure")

from policyengine.disclosure import DisclosureSettings, validate_public  # noqa: E402
from policyengine.disclosure.support import cell_tier, family_supports  # noqa: E402
from synthetic_engine import SyntheticEngine  # noqa: E402
from test_constituency_pipeline import (  # noqa: E402
    PINS,
    write_synthetic_release,
)

from uk_land_value_tax import cli, constituency_pipeline, release  # noqa: E402
from uk_land_value_tax.publish import (  # noqa: E402
    _Checks,
    build_table,
    build_transitions,
    income_or_wealth_groups,
    seat_group_support,
    table_levels,
    write_table,
)
from uk_land_value_tax.release import ReleaseManifest, sha256_of  # noqa: E402
from uk_land_value_tax.simulate import SimulationResult, weighted_tenths  # noqa: E402
from uk_land_value_tax.swap import SCENARIOS, revenue_neutral_swap  # noqa: E402
from uk_land_value_tax.transition import load_deferral  # noqa: E402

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
    # A second generator, so these leave the static figures as they were.
    other = np.random.default_rng([seed, 1])
    common.setdefault(
        "household_income", common["baseline_net_income"] * other.uniform(1.0, 1.4, count)
    )
    common.setdefault("is_pension_age", common["head_age"] >= 66)
    common["direct_land_value"] = common["land_value"]
    common["supplied_home_land"] = 0.5 * common["land_value"]
    results = []
    for scenario in SCENARIOS.values():
        swap = revenue_neutral_swap(common, scenario)
        swap = swap.with_modelled_revenue(common["weight"], swap.land_value_tax)
        arrays = {
            **common,
            "land_value_tax": swap.land_value_tax,
            "reform_net_income": common["baseline_net_income"] + swap.net_change,
        }
        results.append(SimulationResult(arrays, swap, {}, "land_value", "exclude"))
    return results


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


def breaks_the_rules(weight, amounts):
    """Whether this sum, one survey household per row, fails as a single figure."""
    supports = family_supports(weight, amounts, np.arange(len(weight)), "change")
    tier, _ = cell_tier(supports, DisclosureSettings(), one_area_per_record=True, noise=False)
    return tier == "withheld"


@pytest.mark.parametrize("seed", range(8))
def test_no_sum_of_withheld_areas_breaks_the_rules(seed):
    """What a reader gets by taking the published areas from their total."""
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
    weight = arrays["weight"]
    labels, nestings = table_levels(arrays)
    withheld = set(
        frame.loc[frame["tier"] == "withheld", ["level", "area_code", "reform", "outcome"]]
        .itertuples(index=False, name=None)
    )
    first, second = (result.swap.scenario.id for result in results)
    rates = [result.swap.rate for result in results]
    one, two = (
        result.arrays["reform_net_income"] - arrays["baseline_net_income"] for result in results
    )
    sums = [
        # The published rates cancel the land value tax.
        ((first, "average_change"), (second, "average_change"), two - one),
        ((first, "average_change"), (second, "average_change"),
         (rates[1] * one - rates[0] * two) / (rates[1] - rates[0])),
    ]
    for reform, change in ((first, one), (second, two)):
        sums += [
            ((reform, "average_change"), (reform, "average_change"), change),
            ((reform, "share_gaining"), (reform, "share_losing"), np.abs(change) <= 1),
        ]
    checked = 0
    for a, b, amounts in sums:
        amounts = np.where(np.abs(amounts) > 1, amounts, 0) if amounts.dtype != bool else amounts
        amounts = amounts.astype(float)
        average = a[1] == "average_change"
        for level, codes in labels.items():
            for code in set(codes):
                here = codes == code
                hidden = {(level, code, *a), (level, code, *b)} & withheld
                if not hidden and not (average and level == "national"):
                    assert not breaks_the_rules(weight[here], amounts[here]), (level, code, a, b)
        for level, parent in nestings:
            for above in set(labels[parent]):
                known = average and parent == "national"  # It is zero.
                if not known and {(parent, above, *a), (parent, above, *b)} & withheld:
                    continue
                codes = set(labels[level][labels[parent] == above])
                missing = [{c for c in codes if (level, c, *key) in withheld} for key in (a, b)]
                parts = [missing[0] | missing[1]] if missing[0] & missing[1] else missing
                for part in parts:
                    if part and part != codes:
                        checked += 1
                        here = np.isin(labels[level], sorted(part))
                        assert not breaks_the_rules(weight[here], amounts[here]), (level, part)
    assert checked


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
    assert ("1|upper", "2|middle", "3|lower", "4|lower") not in found()


def test_groups_and_age_bands_start_where_the_readme_says():
    groups = ["lower"] * 3 + ["middle"] * 4 + ["upper"] * 3
    assert list(income_or_wealth_groups(np.arange(1, 11))) == groups
    ages = {34: "under_35", 35: "35_to_49", 49: "35_to_49", 50: "50_to_64", 64: "50_to_64",
            65: "65_to_74", 74: "65_to_74", 75: "75_and_over"}
    arrays = {name: values[:8] for name, values in made_up_results()[0].arrays.items()}
    labels, _ = table_levels({**arrays, "head_age": np.array(list(ages))})
    assert list(labels["national_by_age"]) == [f"K03000001|{band}" for band in ages.values()]


def test_one_buyer_cannot_be_found_by_subtracting_the_swaps():
    """One buyer in a large constituency: only the second swap's average goes."""
    sizes = (300, 300, 300, 300, 300, 600)
    land = np.repeat([400_000.0, 100_000.0], [900, 1200])
    land *= np.random.default_rng(0).uniform(0.9, 1.1, len(land))
    # Elsewhere, and in the second case everywhere, each household has a little.
    one = np.repeat([0.0, 400.0], [300, 1800])
    one[0] = 300_000.0
    tiers = {}
    for name, amounts in (("one", one), ("spread", 0.002 * land)):
        frame, _ = build_table(
            made_up_results(sizes, land_value=land, sdlt_annualised=amounts), year=2026
        )
        rows = frame.loc[
            (frame["outcome"] == "average_change") & (frame["area_code"] == "E14000001")
        ]
        tiers[name] = dict(zip(rows["reform"], rows["tier"]))
        assert set(frame["reform"]) == {scenario.id for scenario in SCENARIOS.values()}
    assert tiers["one"] == {
        "council_tax_swap": "reported", "council_tax_sdlt_swap": "withheld",
    }
    assert set(tiers["spread"].values()) == {"reported"}


def deferral_design(tmp_path, eligibility=(), amount=None, **others):
    """The illustrative deferral file with some tests changed."""
    data = json.loads((PARAMS / "deferral.json").read_text())
    data["eligibility"].update(eligibility)
    data["deferred_amount"] = amount or data["deferred_amount"]
    (tmp_path / "deferral.json").write_text(json.dumps({**data, **others}))
    return load_deferral(tmp_path)


DEFERRAL_VARIANTS = {
    "as supplied": {},
    "few qualify": {"eligibility": {"tax_above_share_of_income": 0.12}},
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
def test_nothing_withheld_can_be_solved_for_from_both_files(tmp_path, variant):
    design = deferral_design(tmp_path, **DEFERRAL_VARIANTS[variant])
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
    static, static_estimates = build_table(results, year=2026)
    frame, estimates = build_transitions(results, design, static, year=2026)
    labels, _ = table_levels(results[0].arrays)
    codes = pd.DataFrame(labels).astype(str)
    atoms = codes.drop_duplicates().reset_index(drop=True)
    none = np.zeros(len(atoms))
    checked = 0
    for result in results:
        scenario = result.swap.scenario.id
        run = design.run(result.arrays, scenario)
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
def deferred(published, tmp_path_factory):
    results, static = published
    design = deferral_design(tmp_path_factory.mktemp("params"))
    return results, design, *build_transitions(results, design, static, year=2026)


def test_deferral_covers_regions_and_national_groups_only(deferred, published):
    _, _, frame, _ = deferred
    static = published[1]
    assert set(frame["level"]) == set(static["level"]) - {"constituency"}
    assert set(frame["reform"]) == {f"{s.id}.deferral" for s in SCENARIOS.values()}
    assert set(frame["outcome"]) == {"average_change", "relative_change", "share_losing"}


def test_shown_deferral_figures_match_a_direct_calculation(deferred):
    results, design, frame, _ = deferred
    labels, _ = table_levels(results[0].arrays)
    shown = frame.loc[frame["tier"] != "withheld"]
    assert "national" in set(shown["level"])
    for result in results:
        arrays, scenario = result.arrays, result.swap.scenario.id
        amount = design.run(arrays, scenario).amount_deferred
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


def test_both_swaps_withhold_the_same_deferral_figures(deferred):
    _, _, frame, _ = deferred
    tiers = frame.assign(hidden=frame["tier"] == "withheld").pivot(
        index=["level", "area_code", "outcome"], columns="reform", values="hidden"
    )
    assert tiers.iloc[:, 0].equals(tiers.iloc[:, 1])
    assert 0 < tiers.iloc[:, 0].sum() < len(tiers)


def test_deferral_must_use_the_static_swaps_rate(published):
    results, static = published
    other = replace(results[0].swap, rate=results[0].swap.rate * 2)
    design = SimpleNamespace(
        scenarios=(other.scenario.id,),
        run=lambda arrays, scenario: SimpleNamespace(swap=other, amount_deferred=0),
    )
    with pytest.raises(ValueError, match="static swap's rate"):
        build_transitions(results, design, static, year=2026)


def test_regions_and_groups_together_cannot_give_a_small_deferral(tmp_path):
    """The pattern above, as households who defer, in both files."""
    regions = ["E12000007", "E12000008", "E12000009", "W92000004"]
    few = {"0|lower": 6, "0|middle": 4, "1|lower": 6, "1|upper": 4, "2|middle": 8, "2|upper": 8}
    size, rng = 600, np.random.default_rng(10)
    region = np.repeat(np.arange(4), size)
    others = {
        "constituency": np.array(["E14000001", "E14000002", "E14000003", "W07000001"])[region],
        "region": np.array(regions)[region],
        "tenure": np.full(4 * size, "owner_outright"),
        "council_tax": rng.uniform(800, 3_000, 4 * size),
        "land_value": np.array([3e5, 3e5, 1.2e5, 1.6e5])[region] * rng.uniform(0.9, 1.1, 4 * size),
    }
    sizes = (4 * size, 0, 0, 0, 0, 0)
    tenths = made_up_results(sizes, **others)[0].arrays["income_tenth"]
    groups = income_or_wealth_groups(tenths)
    defers = np.zeros(4 * size, dtype=bool)
    for i in range(4):
        for group in ("lower", "middle", "upper"):
            here = np.flatnonzero((region == i) & (groups == group))
            defers[here[:few.get(f"{i}|{group}", 40)]] = True
    results = made_up_results(sizes, wealth_tenth=tenths, is_pension_age=defers, **others)[:1]
    design = deferral_design(
        tmp_path, **DEFERRAL_VARIANTS["pension age, all the tax"], scenario="council_tax_swap"
    )
    static, _ = build_table(results, year=2026)
    # Nothing withheld there, so only the checks on deferral can stop it.
    frame, _ = build_transitions(results, design, static.assign(tier="reported"), year=2026)
    shown = set(
        frame.loc[
            (frame["outcome"] == "average_change") & (frame["tier"] != "withheld"),
            ["level", "area_code"],
        ].itertuples(index=False, name=None)
    )
    assert ("region", regions[3]) in shown
    needed = {("region", regions[0]), ("region", regions[1])}
    needed.add(("national_by_income_group", "K03000001|lower"))
    needed |= {
        ("region_by_income", f"{regions[i]}|{group}")
        for i, group in ((0, "upper"), (1, "middle"), (2, "lower"), (3, "lower"))
    }
    assert not needed <= shown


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
    assert {each["reform"] for each in transitions} == set(
        pd.read_csv(paths["transitions"])["reform"]
    )
    assert all(each["params"]["illustrative"] for each in transitions)
    assert transitions[0]["params_sha256"] == sha256_of(PARAMS / "deferral.json")


def test_a_deferral_file_that_names_a_swap_covers_only_that_one(tmp_path):
    results = made_up_results()
    static, _ = build_table(results, year=2026)
    design = deferral_design(tmp_path, scenario="council_tax_swap")
    frame, _ = build_transitions(results, design, static, year=2026)
    assert set(frame["reform"]) == {"council_tax_swap.deferral"}


def test_real_results_need_confirmation(tmp_path):
    with pytest.raises(ValueError, match="--confirm-public"):
        write_table(
            made_up_results(), replace(MANIFEST, illustrative=False), year=2026, output_dir=tmp_path
        )
    assert not list(tmp_path.iterdir())


def test_the_command_withholds_everything_from_three_survey_households(tmp_path, monkeypatch):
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
    ]
    assert cli.main([*command, "--transition-params", str(tmp_path / "missing")]) == 2
    assert not (tmp_path / "out").exists()
    assert cli.main(command) == 0
    assert not (tmp_path / "out" / "transitions.csv").exists()
    assert cli.main([*command, "--transition-params", str(PARAMS)]) == 0
    deferral = pd.read_csv(tmp_path / "out" / "transitions.csv")
    assert set(deferral["tier"]) == {"withheld"}
    # Results written later without the option wouldn't match that file.
    assert cli.main(command) == 2
    frame = pd.read_csv(tmp_path / "out" / "results.csv")
    assert set(frame.loc[frame["level"] == "national", "tier"]) == {"withheld"}
    [support] = (tmp_path / ".internal").iterdir()
    assert json.loads(support.read_text())["internal"] is True
