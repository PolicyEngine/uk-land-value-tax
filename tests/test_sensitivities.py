"""Tests for the valuation-basis and capitalisation sensitivities.

Every household here is synthetic: drawn by Hypothesis or written by hand
with round numbers. Nothing reads survey data or produces a real figure.
"""

from __future__ import annotations

import json
import math
import runpy
import shutil
from itertools import permutations

import numpy as np
import pandas as pd
import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from uk_land_value_tax import sensitivities
from uk_land_value_tax.analysis import REGION_ORDER
from uk_land_value_tax.sensitivities import (
    ILLUSTRATIVE_CAPITALISATION_PATH,
    MAX_CONTRACTION,
    PARAMS_DIR,
    REGION_CODES,
    SYNTHETIC_RENTAL_YIELDS_PATH,
    CapitalisationDomainError,
    SensitivityInputError,
    capital_basis_swap,
    capitalisation_contraction,
    capitalisation_scenarios,
    capitalisation_swap,
    compare_net_changes,
    compare_valuation_bases,
    load_capitalisation_params,
    load_rental_yields,
    rental_basis_swap,
    solve_capitalised_rate,
    validate_household_arrays,
    weighted_rank,
    weighted_rank_correlation,
)

PROPERTY = settings(deadline=None, max_examples=80)
WEIGHT_SCALES = (1e-60, 0.07, 0.29, 1.0, 1e60)

REVENUE_RTOL = 1e-9
POUNDS_ATOL = 1e-6


# ---------------------------------------------------------------------------
# Synthetic households
# ---------------------------------------------------------------------------


@st.composite
def synthetic_households(draw, min_size=1, max_size=25, max_static_rate=None):
    """Synthetic household arrays in the shared contract's shape.

    Land values are zero or between £100,000 and £2m; council tax and
    annualised stamp duty are below £4,000 and £3,000. With
    ``max_static_rate`` set, both are rescaled by one factor so the
    scenario B static rate equals a drawn value no higher than it, which
    keeps the capitalisation solver's bound (q <= 0.9) for any discount rate
    of 5 per cent or more when the cap is 4 per cent.
    """
    n = draw(st.integers(min_size, max_size))
    weight = draw(
        st.lists(
            st.one_of(st.just(0.0), st.floats(0.01, 1000.0, allow_nan=False)),
            min_size=n,
            max_size=n,
        )
    )
    land = draw(
        st.lists(
            st.one_of(st.just(0.0), st.floats(1e5, 2e6, allow_nan=False)),
            min_size=n,
            max_size=n,
        )
    )
    weight[0] = max(weight[0], 0.1)
    land[0] = max(land[0], 1e5)
    council_tax = draw(
        st.lists(st.floats(0.0, 4000.0, allow_nan=False), min_size=n, max_size=n)
    )
    sdlt = draw(
        st.lists(st.floats(0.0, 3000.0, allow_nan=False), min_size=n, max_size=n)
    )
    corporate = draw(
        st.lists(st.floats(0.0, 500.0, allow_nan=False), min_size=n, max_size=n)
    )
    region = draw(st.lists(st.sampled_from(REGION_ORDER), min_size=n, max_size=n))
    weight, land = np.array(weight), np.array(land)
    council_tax, sdlt, corporate = map(np.array, (council_tax, sdlt, corporate))
    if max_static_rate is not None:
        target = draw(st.floats(0.0, max_static_rate, allow_nan=False))
        replaced = float(np.dot(weight, council_tax + sdlt + corporate))
        if replaced > 1.0:
            factor = target * float(np.dot(weight, land)) / replaced
            council_tax, sdlt = council_tax * factor, sdlt * factor
            corporate = corporate * factor
    company_share = draw(
        st.lists(st.sampled_from([0.0, 0.2, 1.0]), min_size=n, max_size=n)
    )
    return {
        "weight": weight,
        "land_value": land,
        "direct_land_value": land * (1.0 - np.array(company_share)),
        "council_tax": council_tax,
        "sdlt_annualised": sdlt,
        "residential_corporate_sdlt": corporate,
        "region": np.array(region),
        "constituency": np.array([f"SYNTH{i:03d}" for i in range(n)]),
        "source_household_id": np.array([f"synthetic-{i}" for i in range(n)]),
    }


synthetic_yields = st.fixed_dictionaries(
    {region: st.floats(0.005, 0.2, allow_nan=False) for region in REGION_ORDER}
)
capitalisable_households = synthetic_households(max_static_rate=0.04)
scenarios = st.sampled_from(["A", "B"])
discount_rates = st.floats(0.05, 1.0, allow_nan=False)
thetas = st.floats(0.0, 1.0, allow_nan=False)


def scaled(households, factor):
    out = dict(households)
    out["weight"] = households["weight"] * factor
    return out


def weighted_total(weights, values):
    return float(np.dot(weights, values))


def assert_revenue_neutral(data, result, expected, scale):
    # Compare totals in the original units so the absolute tolerance scales too.
    target = pytest.approx(expected, rel=REVENUE_RTOL, abs=POUNDS_ATOL)
    assert result.revenue / scale == target
    assert weighted_total(data["weight"], result.tax) / scale == target


def two_region_synthetic_households():
    """Four synthetic households, two per region, with round numbers."""
    return {
        "weight": np.array([1.0, 1.0, 1.0, 1.0]),
        "land_value": np.array([100_000.0, 300_000.0, 100_000.0, 300_000.0]),
        "direct_land_value": np.array([100_000.0, 300_000.0, 100_000.0, 300_000.0]),
        "council_tax": np.array([1_500.0, 1_500.0, 1_500.0, 1_500.0]),
        "sdlt_annualised": np.array([0.0, 0.0, 0.0, 0.0]),
        "tenure": np.array(["owner_outright", "owner_mortgage"] * 2),
        "residential_corporate_sdlt": np.array([0.0, 0.0, 0.0, 0.0]),
        "region": np.array(["NORTH_EAST", "NORTH_EAST", "LONDON", "LONDON"]),
    }


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_validator_ignores_fields_it_does_not_need():
    data = two_region_synthetic_households()
    data["head_age"] = np.array([40, 50, 60, 70])
    checked = validate_household_arrays(data, ("weight", "land_value", "region"))
    assert set(checked) == {"weight", "land_value", "region"}
    assert checked["weight"].dtype == np.float64


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda d: d.pop("council_tax"), "lack fields"),
        (lambda d: d.update(weight=np.array([1.0, 1.0])), "entries"),
        (lambda d: d.update(land_value=np.array([1.0, -1.0, 1.0, 1.0])), "non-negative"),
        (lambda d: d.update(council_tax=np.array([1.0, np.nan, 1.0, 1.0])), "finite"),
        (lambda d: d.update(weight=np.zeros(4)), "all be zero"),
        (lambda d: d.update(region=np.array([1, 2, 3, 4])), "strings"),
        (lambda d: d.update(weight=np.array(["a", "b", "c", "d"])), "numeric"),
        (lambda d: d.update(weight=np.ones((2, 2))), "one-dimensional"),
    ],
)
def test_validator_refuses_bad_arrays(change, message):
    data = two_region_synthetic_households()
    change(data)
    with pytest.raises(SensitivityInputError, match=message):
        validate_household_arrays(
            data, ("weight", "land_value", "council_tax", "region")
        )


def test_validator_refuses_empty_arrays():
    empty = {field: np.array([]) for field in ("weight", "land_value", "council_tax")}
    with pytest.raises(SensitivityInputError, match="at least one household"):
        validate_household_arrays(empty, tuple(empty))


def test_swaps_refuse_unknown_scenario_and_zero_land():
    data = two_region_synthetic_households()
    with pytest.raises(SensitivityInputError, match="unknown scenario"):
        capital_basis_swap(data, "C")
    data["land_value"] = np.zeros(4)
    with pytest.raises(SensitivityInputError, match="tax base must be positive"):
        capital_basis_swap(data)


# ---------------------------------------------------------------------------
# Valuation basis
# ---------------------------------------------------------------------------


@PROPERTY
@given(synthetic_households(), synthetic_yields, scenarios)
def test_both_bases_are_revenue_neutral(households, yields, scenario):
    replaced = households["council_tax"] + (
        households["sdlt_annualised"] + households["residential_corporate_sdlt"]
        if scenario == "B"
        else 0.0
    )
    expected = weighted_total(households["weight"], replaced)
    for scale in WEIGHT_SCALES:
        data = scaled(households, scale)
        capital = capital_basis_swap(data, scenario)
        rental = rental_basis_swap(data, yields, scenario, company_yield=0.04)
        for result in (capital, rental):
            assert_revenue_neutral(data, result, expected, scale)
            assert result.rate >= 0
            np.testing.assert_allclose(
                result.net_change,
                result.replaced - result.tax,
                rtol=0,
                atol=POUNDS_ATOL,
            )


@PROPERTY
@given(synthetic_households(), st.floats(0.001, 1.0, allow_nan=False), scenarios)
def test_uniform_yields_give_the_capital_basis_net_changes(households, yield_, scenario):
    uniform = {region: yield_ for region in REGION_ORDER}
    for scale in WEIGHT_SCALES:
        data = scaled(households, scale)
        capital = capital_basis_swap(data, scenario)
        rental = rental_basis_swap(data, uniform, scenario, company_yield=yield_)
        np.testing.assert_array_equal(rental.tax, capital.tax)
        np.testing.assert_array_equal(rental.net_change, capital.net_change)
        assert rental.rate * yield_ == pytest.approx(capital.rate, rel=1e-9)


@PROPERTY
@given(
    synthetic_households(),
    synthetic_yields,
    scenarios,
    st.floats(1e-3, 1e3, allow_nan=False),
)
def test_valuation_bases_are_invariant_to_scaling_weights(
    households, yields, scenario, factor
):
    base = compare_valuation_bases(households, yields, scenario, company_yield=0.04)
    for scale in (*WEIGHT_SCALES, factor):
        other = compare_valuation_bases(
            scaled(households, scale), yields, scenario, company_yield=0.04
        )
        for a, b in ((base.capital, other.capital), (base.rental, other.rental)):
            assert b.rate == pytest.approx(a.rate, rel=1e-9)
            np.testing.assert_allclose(
                b.net_change, a.net_change, rtol=1e-9, atol=POUNDS_ATOL
            )
        assert_same_summaries(base.comparison, other.comparison)


def test_rental_basis_moves_tax_toward_high_yield_regions():
    data = two_region_synthetic_households()
    yields = {"NORTH_EAST": 0.02, "LONDON": 0.06}
    capital = capital_basis_swap(data)
    rental = rental_basis_swap(data, yields)

    # Revenue 6,000 on land 800,000: 0.75 per cent of capital value.
    assert capital.rate == pytest.approx(0.0075)
    np.testing.assert_allclose(capital.tax, [750.0, 2_250.0, 750.0, 2_250.0])
    # Rental base 2,000 + 6,000 + 6,000 + 18,000 = 32,000: 18.75 per cent of rent.
    assert rental.rate == pytest.approx(0.1875)
    np.testing.assert_allclose(rental.tax, [375.0, 1_125.0, 1_125.0, 3_375.0])
    np.testing.assert_allclose(rental.net_change, [1_125.0, 375.0, 375.0, -1_875.0])

    comparison = compare_valuation_bases(data, yields).comparison
    np.testing.assert_allclose(comparison.shift, [375.0, 1_125.0, -375.0, -1_125.0])
    # Household 2 goes from losing 750 to gaining 375; nobody else changes sign.
    assert comparison.share_loss_to_gain == pytest.approx(0.25)
    assert comparison.share_gain_to_loss == 0.0
    assert comparison.share_sign_flipped == pytest.approx(0.25)
    assert comparison.mean_absolute_shift == pytest.approx(750.0)


def test_company_land_has_the_national_yield_wherever_its_owner_lives():
    data = two_region_synthetic_households()
    # The second household holds 200,000 of its 300,000 through companies.
    data["direct_land_value"] = np.array([100_000.0, 100_000.0, 100_000.0, 300_000.0])
    yields = {"NORTH_EAST": 0.02, "LONDON": 0.06}
    with pytest.raises(SensitivityInputError, match="company_yield"):
        rental_basis_swap(data, yields)
    rental = rental_basis_swap(data, yields, company_yield=0.04)
    # Base 2,000 + (2,000 + 8,000) + 6,000 + 18,000 = 36,000 for revenue 6,000.
    np.testing.assert_allclose(rental.base, [2_000.0, 10_000.0, 6_000.0, 18_000.0])
    assert rental.rate == pytest.approx(1 / 6)

    data["region"] = np.array(["NORTH_EAST", "LONDON", "LONDON", "LONDON"])
    moved = rental_basis_swap(data, yields, company_yield=0.04)
    assert moved.base[1] == pytest.approx(6_000.0 + 8_000.0)

    # A common regional yield is not a common yield if company land differs.
    even = rental_basis_swap(data, dict.fromkeys(yields, 0.02), company_yield=0.04)
    np.testing.assert_allclose(even.base, [2_000.0, 10_000.0, 2_000.0, 6_000.0])
    assert weighted_total(data["weight"], even.tax) == pytest.approx(6_000.0)


def test_direct_land_is_required_and_cannot_exceed_all_land():
    data = two_region_synthetic_households()
    yields = {"NORTH_EAST": 0.02, "LONDON": 0.06}
    # Rounding in 32-bit floats does not count as company land.
    data["direct_land_value"] = data["land_value"] * (1 + np.array([1, -1, 1, -1]) * 6e-8)
    rental_basis_swap(data, yields)
    data["direct_land_value"] = data["land_value"] * 1.01
    with pytest.raises(SensitivityInputError, match="must not exceed"):
        rental_basis_swap(data, yields)
    del data["direct_land_value"]
    with pytest.raises(SensitivityInputError, match="direct_land_value"):
        rental_basis_swap(data, yields)


def test_rental_basis_refuses_missing_or_bad_yields():
    data = two_region_synthetic_households()
    with pytest.raises(SensitivityInputError, match="no yield for regions: \\['LONDON'\\]"):
        rental_basis_swap(data, {"NORTH_EAST": 0.03})
    for bad in (0.0, -0.01, 1.5, math.nan, True):
        with pytest.raises(SensitivityInputError, match="yield"):
            rental_basis_swap(data, {"NORTH_EAST": 0.03, "LONDON": bad})


def test_scenario_b_adds_stamp_duty_to_the_revenue_replaced():
    data = two_region_synthetic_households()
    data["sdlt_annualised"] = np.array([0.0, 400.0, 0.0, 400.0])
    a = capital_basis_swap(data, "A")
    b = capital_basis_swap(data, "B")
    assert b.revenue == pytest.approx(a.revenue + 800.0)
    assert b.rate == pytest.approx(6_800.0 / 800_000.0)
    np.testing.assert_allclose(b.replaced, a.replaced + data["sdlt_annualised"])


def test_scenario_b_counts_company_stamp_duty_or_refuses_to_run_without_it():
    data = two_region_synthetic_households()
    data["sdlt_annualised"] = np.array([0.0, 400.0, 0.0, 400.0])
    data["residential_corporate_sdlt"] = np.array([0.0, 100.0, 0.0, 300.0])
    full = capital_basis_swap(data, "B")
    # Council tax 6,000, stamp duty 800, company stamp duty 400.
    assert full.rate == pytest.approx(7_200.0 / 800_000.0)
    assert full.replaced_taxes[-1] == "residential_corporate_sdlt"
    np.testing.assert_allclose(full.replaced, [1_500.0, 2_000.0, 1_500.0, 2_200.0])

    del data["residential_corporate_sdlt"]
    capital_basis_swap(data, "A")
    for run in (
        lambda **kw: capital_basis_swap(data, "B", **kw),
        lambda **kw: compare_valuation_bases(
            data, {"NORTH_EAST": 0.03, "LONDON": 0.03}, "B", **kw
        ).rental,
        lambda **kw: capitalisation_scenarios(data, [0.5], 0.05, "B", **kw)[0].result,
    ):
        for not_true in ({}, {"allow_missing_corporate_sdlt": "yes"}):
            with pytest.raises(SensitivityInputError, match="allow_missing_corporate_sdlt"):
                run(**not_true)
        partial = run(allow_missing_corporate_sdlt=True)
        assert partial.replaced_taxes == ("council_tax", "sdlt_annualised")
        assert partial.revenue == pytest.approx(6_800.0)


def test_negative_council_tax_is_allowed_unless_the_total_is_negative():
    data = two_region_synthetic_households()
    data["council_tax"] = np.array([-500.0, 2_500.0, 1_000.0, 3_000.0])
    swap = capital_basis_swap(data)
    assert swap.rate == pytest.approx(0.0075)
    np.testing.assert_allclose(swap.net_change, [-1_250.0, 250.0, 250.0, 750.0])

    data["council_tax"] = np.array([-5_000.0, 1_000.0, 1_000.0, 1_000.0])
    with pytest.raises(SensitivityInputError, match="must not be negative"):
        capital_basis_swap(data)


def test_region_names_and_ons_codes_match_each_other():
    assert tuple(REGION_CODES) == REGION_ORDER
    named = two_region_synthetic_households()
    coded = dict(named, region=np.array([REGION_CODES[name] for name in named["region"]]))
    values = {"NORTH_EAST": 0.02, "LONDON": 0.06}
    by_code = {REGION_CODES[name]: value for name, value in values.items()}
    rental = rental_basis_swap(named, values)
    capitalised = capitalisation_swap(named, values, 0.05)
    for data in (named, coded):
        for parameters in (values, by_code):
            np.testing.assert_array_equal(
                rental_basis_swap(data, parameters).tax, rental.tax
            )
            np.testing.assert_array_equal(
                capitalisation_swap(data, parameters, 0.05).tax, capitalised.tax
            )
    with pytest.raises(SensitivityInputError, match="two yield values for region LONDON"):
        rental_basis_swap(coded, {**values, "E12000007": 0.05})


# ---------------------------------------------------------------------------
# Comparison helper
# ---------------------------------------------------------------------------

integer_changes = st.integers(-30, 30).map(float)


@st.composite
def paired_changes(draw, integer_weights=False):
    n = draw(st.integers(1, 20))
    a = draw(st.lists(integer_changes, min_size=n, max_size=n))
    b = draw(st.lists(integer_changes, min_size=n, max_size=n))
    if integer_weights:
        w = draw(st.lists(st.integers(1, 5), min_size=n, max_size=n))
    else:
        w = draw(st.lists(st.floats(0.01, 100.0, allow_nan=False), min_size=n, max_size=n))
    return np.array(a), np.array(b), np.array(w, dtype=float)


def same_or_both_nan(x, y, tol=1e-9):
    if math.isnan(x) or math.isnan(y):
        return math.isnan(x) and math.isnan(y)
    return abs(x - y) <= tol


def assert_same_summaries(base, other, atol=POUNDS_ATOL):
    assert same_or_both_nan(other.rank_correlation, base.rank_correlation)
    assert other.share_sign_flipped == pytest.approx(base.share_sign_flipped, abs=1e-12)
    assert other.share_gain_to_loss == pytest.approx(base.share_gain_to_loss, abs=1e-12)
    assert other.share_loss_to_gain == pytest.approx(base.share_loss_to_gain, abs=1e-12)
    assert other.mean_absolute_shift == pytest.approx(
        base.mean_absolute_shift, rel=1e-12, abs=atol
    )


@PROPERTY
@given(paired_changes(integer_weights=True))
def test_weighted_rank_correlation_matches_spearman_on_repeated_rows(pair):
    a, b, w = pair
    repeats = w.astype(int)
    expanded_a = pd.Series(np.repeat(a, repeats)).rank(method="average")
    expanded_b = pd.Series(np.repeat(b, repeats)).rank(method="average")
    if expanded_a.nunique() < 2 or expanded_b.nunique() < 2:
        brute = math.nan
    else:
        brute = float(np.corrcoef(expanded_a, expanded_b)[0, 1])
    ranks = expanded_a.groupby(np.repeat(np.arange(a.size), repeats)).first().to_numpy()
    for scale in WEIGHT_SCALES:
        assert same_or_both_nan(weighted_rank_correlation(a, b, w * scale), brute)
        np.testing.assert_allclose(weighted_rank(a, w * scale) / scale, ranks - 0.5)


@PROPERTY
@given(paired_changes(), st.floats(0.0, 10.0, allow_nan=False))
def test_comparison_summaries_are_consistent(pair, zero_band):
    a, b, w = pair
    for scale in WEIGHT_SCALES:
        weights = w * scale
        forward = compare_net_changes(a, b, weights, zero_band)
        backward = compare_net_changes(b, a, weights, zero_band)
        assert 0.0 <= forward.share_sign_flipped <= 1.0 + 1e-12
        assert forward.share_sign_flipped == pytest.approx(
            forward.share_gain_to_loss + forward.share_loss_to_gain
        )
        assert forward.share_gain_to_loss == pytest.approx(backward.share_loss_to_gain)
        assert forward.share_gaining_a == backward.share_gaining_b
        assert forward.share_gaining_a == pytest.approx(
            np.sum(w[a > zero_band + 1e-9]) / w.sum(), abs=1e-12
        )
        assert forward.share_sign_flipped == pytest.approx(backward.share_sign_flipped)
        assert same_or_both_nan(forward.rank_correlation, backward.rank_correlation)
        np.testing.assert_array_equal(forward.shift, b - a)
        assert forward.mean_absolute_shift == pytest.approx(
            backward.mean_absolute_shift
        )

        same = compare_net_changes(a, a, weights, zero_band)
        assert same.share_sign_flipped == 0.0
        assert same.mean_absolute_shift == 0.0
        expected = 1.0 if len(set(a)) > 1 else math.nan
        assert same_or_both_nan(same.rank_correlation, expected)


@PROPERTY
@given(paired_changes(), st.floats(1e-3, 1e3, allow_nan=False))
def test_comparison_is_invariant_to_scaling_weights(pair, factor):
    a, b, w = pair
    base = compare_net_changes(a, b, w)
    for scale in (*WEIGHT_SCALES, factor):
        other = compare_net_changes(a, b, w * scale)
        assert_same_summaries(base, other, atol=1e-12)


@PROPERTY
@given(paired_changes())
def test_rank_correlation_ignores_increasing_transforms(pair):
    a, b, w = pair
    for scale in WEIGHT_SCALES:
        weights = w * scale
        assert same_or_both_nan(
            weighted_rank_correlation(3.0 * a + 7.0, b, weights),
            weighted_rank_correlation(a, b, weights),
        )


def synthetic_review_households(council_tax, weight):
    n = len(council_tax)
    return {
        "weight": np.full(n, weight),
        "land_value": np.arange(1, n + 1) * 100_000.0,
        "direct_land_value": np.arange(1, n + 1) * 100_000.0,
        "council_tax": np.array(council_tax, dtype=float),
        "region": np.array(list("ABC")[:n]),
    }


@pytest.mark.parametrize("weight", WEIGHT_SCALES)
def test_uniform_parameters_preserve_ties_and_static_payments(weight):
    data = synthetic_review_households([1100, 2100, 2800], weight)
    static = capital_basis_swap(data)
    for run in capitalisation_scenarios(data, [1.0, dict.fromkeys("ABC", 1.0)], 0.05):
        np.testing.assert_array_equal(run.result.tax, static.tax)
        np.testing.assert_array_equal(run.result.net_change, static.net_change)
        assert run.comparison_to_static.rank_correlation == pytest.approx(1.0)
        assert run.comparison_to_static.mean_absolute_shift == 0.0

    data = synthetic_review_households([1850, 3600, 5050], weight)
    bases = compare_valuation_bases(data, dict.fromkeys("ABC", 0.04))
    np.testing.assert_array_equal(bases.rental.tax, bases.capital.tax)
    np.testing.assert_array_equal(bases.rental.net_change, bases.capital.net_change)
    assert bases.comparison.rank_correlation == pytest.approx(1.0)

    data = synthetic_review_households([1750, 3500], weight)
    (run,) = capitalisation_scenarios(data, [1.0], 0.05, zero_band=0.0)
    assert run.comparison_to_static.share_sign_flipped == 0.0


@pytest.mark.parametrize("weight", (*WEIGHT_SCALES, 0.33, 0.37, 0.9, 1.7, 3.1, 4.9))
def test_regional_yields_preserve_static_ties_and_band_edges(weight):
    data = synthetic_review_households([1100, 2100, 2800], weight)
    bases = compare_valuation_bases(data, {"A": 0.02, "B": 0.05, "C": 0.07})
    # Static changes tie for first, rental changes strictly decrease.
    assert bases.comparison.rank_correlation == pytest.approx(math.sqrt(3) / 2)

    data = synthetic_review_households([999, 2001, 3000], weight)
    bases = compare_valuation_bases(data, {"A": 0.02, "B": 0.07, "C": 0.05})
    assert bases.comparison.share_sign_flipped == 0.0

    data = synthetic_review_households([1699, 1701], weight)
    data["land_value"][:] = data["direct_land_value"][:] = 100_000
    bases = compare_valuation_bases(data, {"A": 0.03, "B": 0.07})
    assert bases.comparison.share_gain_to_loss == 0.0
    assert bases.comparison.share_loss_to_gain == 0.0


@pytest.mark.parametrize("weight", WEIGHT_SCALES)
def test_large_payments_preserve_small_ties_and_band_edges(weight):
    yields = {"A": 0.03, "B": 0.07}
    data = synthetic_review_households([27_199, 27_201], weight)
    data["land_value"][:] = data["direct_land_value"][:] = 1_600_000
    bases = compare_valuation_bases(data, yields)
    assert bases.comparison.share_sign_flipped == 0.0

    # Both static changes are exactly zero, so there is no order to correlate.
    data = synthetic_review_households([28_000, 56_000], weight)
    data["land_value"] *= 16
    data["direct_land_value"] *= 16
    assert math.isnan(compare_valuation_bases(data, yields).comparison.rank_correlation)

    # An actual difference outside the payment margin still counts.
    data["council_tax"] += [1.000001, -1.000001]
    bases = compare_valuation_bases(data, {"A": 0.07, "B": 0.03})
    assert bases.comparison.share_sign_flipped == pytest.approx(1.0)


@pytest.mark.parametrize("weight", WEIGHT_SCALES)
def test_regional_theta_respects_unchanged_band(weight):
    # At rate 0.01 the payments are 1000, 1600 and 2400. Changes of -1 and
    # +1 are unchanged, even though both households cross zero.
    data = synthetic_review_households([999, 1601, 2400], weight)
    theta = {"A": 0.0, "B": 1.0, "C": 1.0}
    (run,) = capitalisation_scenarios(data, [theta], 0.04)
    assert run.comparison_to_static.share_sign_flipped == 0.0


@pytest.mark.parametrize("band", [0.0, 1.0, 100.0])
def test_only_changes_outside_the_rounding_margin_count_as_flips(band):
    margin = 1e-12 + 1e-12 * band
    inside, outside = band + margin * 0.9, band + margin * 1.1
    a = [inside, -inside, outside, -outside]
    b = [-200, 200, -200, 200]
    for scale in WEIGHT_SCALES:
        for before, after in ((a, b), (b, a)):
            comparison = compare_net_changes(
                before, after, np.full(4, scale), np.float16(band)
            )
            assert comparison.share_gain_to_loss == pytest.approx(0.25)
            assert comparison.share_loss_to_gain == pytest.approx(0.25)
            assert comparison.share_sign_flipped == pytest.approx(0.5)


def test_rounding_near_the_contraction_limit_stays_inside_the_band():
    # At rate 0.18 land falls to 1/6.5 and 1/7.6 of its value, so exact
    # arithmetic gives changes of +1 and -1, the edges of the unchanged band.
    # The solver's modulus is 0.868 here, which magnifies rounding in the
    # weighted totals beyond a count of the operations on each payment.
    data = synthetic_review_households([180_001, 719_999], 327.67)
    data["land_value"] = np.array([6_500_000.0, 30_400_000.0])
    data["direct_land_value"] = data["land_value"]
    data["region"] = np.array(["B", "A"])
    swap = capitalisation_swap(data, {"A": 0.99, "B": 0.825}, 0.027)
    assert swap.rate == pytest.approx(0.18)
    np.testing.assert_allclose(swap.net_change, [1.0, -1.0], rtol=1e-6)
    comparison = compare_net_changes(
        swap.net_change, [-100.0, 100.0], data["weight"], replaced=swap.replaced
    )
    assert comparison.share_sign_flipped == 0.0


def test_midrank_groups_are_order_independent_and_do_not_chain():
    values = np.array([0.0, 1e-12, 1.5e-12])
    weights = np.array([1.0, 3.0, 2.0])
    # The middle value ties with both neighbours. The last is too far
    # from the smallest to join its group.
    expected = np.array([2.0, 2.0, 5.0])
    for permutation in permutations(range(3)):
        order = list(permutation)
        for scale in WEIGHT_SCALES:
            ranks = weighted_rank(values[order], weights[order] * scale)
            np.testing.assert_allclose(ranks / scale, expected[order])
    # A zero-weight row cannot separate the two observed values.
    assert math.isnan(weighted_rank_correlation(values, [1, 2, 3], [0, 1, 1]))


@pytest.mark.parametrize("weight", WEIGHT_SCALES)
def test_rank_correlation_at_common_weight_scales(weight):
    assert weighted_rank_correlation([1, 2], [1, 2], [weight, weight]) == pytest.approx(1)


@pytest.mark.parametrize("weight", WEIGHT_SCALES)
def test_contraction_limit_is_inclusive_at_any_weight_scale(weight):
    data = synthetic_review_households([900], weight)
    assert capitalisation_swap(data, 1.0, 0.01).rate == pytest.approx(0.09)
    data["council_tax"][:] = 900 + 1.8e-9
    capitalisation_swap(data, 1.0, 0.01)
    data["council_tax"][:] = 900 + 2e-9
    with pytest.raises(CapitalisationDomainError, match="exceeds"):
        capitalisation_swap(data, 1.0, 0.01)


def test_rank_correlation_is_undefined_for_constant_net_changes():
    # One household with an awkward weight: rounding in the weighted mean
    # must not turn a constant into a perfect correlation.
    assert math.isnan(weighted_rank_correlation([0.0], [0.0], [12.1041609]))
    assert math.isnan(weighted_rank_correlation([5.0, 5.0], [1.0, 2.0], [0.3, 0.7]))
    # A zero-weight household does not count towards variation.
    assert math.isnan(weighted_rank_correlation([1.0, 2.0], [1.0, 2.0], [1.0, 0.0]))


def test_mean_absolute_shift_uses_the_weights():
    comparison = compare_net_changes([0.0, 0.0], [100.0, -500.0], [3.0, 1.0])
    assert comparison.mean_absolute_shift == pytest.approx(200.0)  # not 300


def test_share_gaining_counts_gains_above_the_band():
    before, after = [150.0, 100.0, -50.0, -200.0], [90.0, 101.0, 300.0, -491.0]
    comparison = compare_net_changes(before, after, [1.0, 2.0, 1.0, 1.0], 100.0)
    assert comparison.share_gaining_a == pytest.approx(0.2)
    assert comparison.share_gaining_b == pytest.approx(0.6)


def test_comparison_refuses_bad_inputs():
    with pytest.raises(SensitivityInputError):
        compare_net_changes([1.0, 2.0], [1.0], [1.0, 1.0])
    with pytest.raises(SensitivityInputError):
        compare_net_changes([1.0], [1.0], [0.0])
    with pytest.raises(SensitivityInputError):
        compare_net_changes([1.0], [1.0], [1.0], zero_band=-1.0)
    with pytest.raises(SensitivityInputError):
        compare_net_changes([math.inf], [1.0], [1.0])


# ---------------------------------------------------------------------------
# Capitalisation: the solver
# ---------------------------------------------------------------------------


def revenue_share(tau, thetas, shares, r):
    """Revenue at ``tau`` as a share of land value before the tax."""
    return sum(s * tau * r / (r + t * tau) for t, s in zip(thetas, shares, strict=True))


def bisected_rate(tau0, thetas, shares, r):
    """Independent oracle: bisect the revenue, which rises with the rate."""
    low, high = 0.0, 1.0
    while revenue_share(high, thetas, shares, r) < tau0:
        high *= 2.0
    for _ in range(200):
        middle = (low + high) / 2.0
        if revenue_share(middle, thetas, shares, r) < tau0:
            low = middle
        else:
            high = middle
    return high


@st.composite
def solver_domain(draw):
    r = draw(st.floats(1e-3, 1.0, allow_nan=False))
    n = draw(st.integers(1, 5))
    theta = draw(st.lists(thetas, min_size=n, max_size=n))
    shares = np.array(draw(st.lists(st.floats(0.01, 1.0), min_size=n, max_size=n)))
    shares = shares / shares.sum()
    share_of_bound = draw(st.floats(0.0, 0.999, allow_nan=False))
    theta_bar = float(np.dot(shares, theta))
    limit = MAX_CONTRACTION * r / theta_bar if theta_bar > 0 else 10.0
    return min(10.0, share_of_bound * limit), theta, shares, r


@PROPERTY
@given(solver_domain())
def test_solver_finds_the_unique_root_within_its_bounds(domain):
    tau0, theta, shares, r = domain
    q = capitalisation_contraction(tau0, float(np.dot(shares, theta)), r)
    assume(q <= MAX_CONTRACTION)
    tau, iterations = solve_capitalised_rate(tau0, theta, r, land_shares=shares)
    assert tau == pytest.approx(
        bisected_rate(tau0, theta, shares, r), rel=1e-9, abs=1e-15
    )
    lowest = tau0 / (1.0 - capitalisation_contraction(tau0, min(theta), r))
    assert tau0 <= lowest <= tau * (1.0 + 1e-11)
    assert tau <= tau0 / (1.0 - q) * (1.0 + 1e-11)
    assert 0 <= iterations <= 2000


@PROPERTY
@given(solver_domain(), st.floats(0.0, 1.0, allow_nan=False))
def test_solved_rate_rises_with_any_theta(domain, factor):
    tau0, theta, shares, r = domain
    lower = [theta[0] * factor, *theta[1:]]
    tau_lo, _ = solve_capitalised_rate(tau0, lower, r, land_shares=shares)
    tau_hi, _ = solve_capitalised_rate(tau0, theta, r, land_shares=shares)
    assert tau_hi >= tau_lo * (1.0 - 1e-11)


def test_the_rate_depends_on_the_spread_of_theta_and_not_just_its_mean():
    even, _ = solve_capitalised_rate(0.01, 0.5, 0.05)
    assert even == pytest.approx(0.01 / 0.9)
    mixed, _ = solve_capitalised_rate(0.01, [0.0, 1.0], 0.05, land_shares=[1, 1])
    # tau / 2 + 0.05 tau / (2 (0.05 + tau)) = 0.01.
    assert mixed == pytest.approx((-0.08 + math.sqrt(0.0104)) / 2)
    assert mixed < even


def test_solver_returns_the_static_rate_exactly_at_theta_zero():
    assert solve_capitalised_rate(0.0123, 0.0, 0.05) == (0.0123, 0)
    assert solve_capitalised_rate(0.0, 1.0, 0.05) == (0.0, 0)


def test_rounded_land_shares_never_put_the_rate_below_the_static_one():
    rng = np.random.default_rng(0)
    for _ in range(2000):
        rate, _ = solve_capitalised_rate(
            1e-200, [0.0, 0.3, 0.7], 1.0, land_shares=rng.random(3)
        )
        assert rate >= 1e-200


def test_solver_refuses_a_bad_list_of_shares():
    with pytest.raises(CapitalisationDomainError):
        solve_capitalised_rate(0.01, [0.5, 1.1], 0.05, land_shares=[1.0, 1.0])
    with pytest.raises(SensitivityInputError):
        solve_capitalised_rate(0.01, [0.5], 0.05, land_shares=[1.0, 1.0])
    with pytest.raises(SensitivityInputError):
        solve_capitalised_rate(0.01, [0.5, 0.5], 0.05, land_shares=[1.0, -1.0])
    with pytest.raises(SensitivityInputError, match="list of thetas"):
        solve_capitalised_rate(0.01, 0.5, 0.05, land_shares=[1.0])


def test_solver_converges_at_household_precision():
    rng = np.random.default_rng(0)
    for _ in range(500):
        r, theta, shares = rng.uniform(1e-3, 1), rng.uniform(size=6), rng.random(6)
        shares /= shares.sum()
        tau0 = MAX_CONTRACTION * r / np.dot(theta, shares) * rng.uniform(0.9, 0.999)
        rate, _ = solve_capitalised_rate(
            tau0, theta, r, land_shares=shares, tol=math.ulp(1.0)
        )
        assert revenue_share(rate, theta, shares, r) == pytest.approx(tau0, rel=1e-14)


def test_full_capitalisation_matches_the_textbook_price_fall():
    # theta = 1: the price falls by the present value of the tax on the new price.
    tau0, r = 0.01, 0.05
    tau, _ = solve_capitalised_rate(tau0, 1.0, r)
    assert tau == pytest.approx(tau0 * r / (r - tau0))  # 0.0125
    land_before = 400_000.0
    land_after = land_before * r / (r + tau)
    assert land_before - land_after == pytest.approx(tau * land_after / r)
    assert tau * land_after == pytest.approx(tau0 * land_before)


@pytest.mark.parametrize(
    "tau0, theta_bar, r",
    [
        (0.01, -0.1, 0.05),
        (0.01, 1.1, 0.05),
        (0.01, math.nan, 0.05),
        (0.01, 0.5, 0.0),
        (0.01, 0.5, -0.05),
        (0.01, 0.5, 5.0),
        (0.01, 0.5, math.inf),
        (-0.01, 0.5, 0.05),
        (math.nan, 0.5, 0.05),
        (0.05, 1.0, 0.05),
        (0.046, 1.0, 0.05),
        (True, 0.5, 0.05),
    ],
)
def test_solver_refuses_outside_its_domain(tau0, theta_bar, r):
    with pytest.raises(CapitalisationDomainError):
        solve_capitalised_rate(tau0, theta_bar, r)


def test_solver_accepts_the_contraction_bound_itself():
    tau, _ = solve_capitalised_rate(0.045, 1.0, 0.05)
    assert tau == pytest.approx(0.045 * 0.05 / 0.005)


# ---------------------------------------------------------------------------
# Capitalisation: households
# ---------------------------------------------------------------------------


@PROPERTY
@given(synthetic_households(), discount_rates, scenarios)
def test_theta_zero_reproduces_the_static_swap_exactly(households, r, scenario):
    for scale in WEIGHT_SCALES:
        data = scaled(households, scale)
        static = capital_basis_swap(data, scenario)
        result = capitalisation_swap(data, 0.0, r, scenario)
        assert result.rate == static.rate
        assert result.static_rate == static.rate
        np.testing.assert_array_equal(result.land_after, households["land_value"])
        np.testing.assert_array_equal(result.land_wealth_change, 0.0)
        np.testing.assert_array_equal(result.tax, static.tax)
        np.testing.assert_array_equal(result.net_change, static.net_change)


@PROPERTY
@given(capitalisable_households, thetas, thetas, discount_rates, scenarios)
def test_household_rate_rises_with_theta(households, t1, t2, r, scenario):
    lo, hi = sorted((t1, t2))
    for scale in WEIGHT_SCALES:
        data = scaled(households, scale)
        rate_lo = capitalisation_swap(data, lo, r, scenario).rate
        rate_hi = capitalisation_swap(data, hi, r, scenario).rate
        assert rate_hi >= rate_lo * (1.0 - 1e-12)


region_thetas = st.fixed_dictionaries({region: thetas for region in REGION_ORDER})


@PROPERTY
@given(
    capitalisable_households,
    st.one_of(thetas, region_thetas),
    discount_rates,
    scenarios,
)
def test_capitalisation_is_revenue_neutral_and_never_raises_land(
    households, theta, r, scenario
):
    for scale in WEIGHT_SCALES:
        data = scaled(households, scale)
        result = capitalisation_swap(data, theta, r, scenario, company_theta=0.5)
        expected = weighted_total(households["weight"], result.replaced)
        assert_revenue_neutral(data, result, expected, scale)
        assert np.all(result.land_after >= 0.0)
        assert np.all(result.land_after <= result.land_before)
        assert np.all(result.land_wealth_change <= 0.0)
        assert result.rate >= result.static_rate
        direct = data["direct_land_value"]
        expected_after = direct * r / (r + result.theta * result.rate) + (
            result.land_before - direct
        ) * r / (r + 0.5 * result.rate)
        np.testing.assert_allclose(result.land_after, expected_after, rtol=1e-10)


@PROPERTY
@given(capitalisable_households, thetas, discount_rates, scenarios)
def test_uniform_theta_leaves_annual_payments_unchanged(households, theta, r, scenario):
    for scale in WEIGHT_SCALES:
        data = scaled(households, scale)
        static = capital_basis_swap(data, scenario)
        result = capitalisation_swap(data, theta, r, scenario)
        np.testing.assert_array_equal(result.tax, static.tax)
        np.testing.assert_array_equal(result.net_change, static.net_change)
        np.testing.assert_allclose(
            result.land_wealth_change,
            -theta * static.rate / r * households["land_value"],
            rtol=1e-9,
            atol=POUNDS_ATOL,
        )


@PROPERTY
@given(
    capitalisable_households,
    st.one_of(thetas, region_thetas),
    discount_rates,
    scenarios,
    st.floats(1e-3, 1e3, allow_nan=False),
)
def test_capitalisation_is_invariant_to_scaling_weights(
    households, theta, r, scenario, factor
):
    baseline = capitalisation_scenarios(
        households, [theta], r, scenario, company_theta=0.5
    )[0]
    base = baseline.result
    for scale in (*WEIGHT_SCALES, factor):
        data = scaled(households, scale)
        run = capitalisation_scenarios(
            data, [theta], r, scenario, company_theta=0.5
        )[0]
        other = run.result
        assert other.rate == pytest.approx(base.rate, rel=1e-9)
        assert other.theta_bar == pytest.approx(base.theta_bar, rel=1e-9, abs=1e-12)
        np.testing.assert_allclose(
            other.net_change, base.net_change, rtol=1e-9, atol=POUNDS_ATOL
        )
        np.testing.assert_allclose(
            other.land_wealth_change,
            base.land_wealth_change,
            rtol=1e-9,
            atol=POUNDS_ATOL,
        )
        assert_same_summaries(baseline.comparison_to_static, run.comparison_to_static)


@PROPERTY
@given(capitalisable_households, region_thetas, discount_rates, st.sampled_from(REGION_ORDER))
def test_raising_one_regions_theta_never_lowers_the_rate(households, theta, r, region):
    raised = dict(theta)
    raised[region] = 1.0
    for scale in WEIGHT_SCALES:
        data = scaled(households, scale)
        assert (
            capitalisation_swap(data, raised, r, company_theta=0.5).rate
            >= capitalisation_swap(data, theta, r, company_theta=0.5).rate
            * (1.0 - 1e-12)
        )


def test_regional_theta_moves_the_annual_distribution():
    data = two_region_synthetic_households()
    r = 0.05
    static = capital_basis_swap(data)
    result = capitalisation_swap(data, {"NORTH_EAST": 0.0, "LONDON": 1.0}, r)
    w = data["weight"]
    assert result.theta_bar == pytest.approx(0.5)
    assert weighted_total(w, result.tax) == pytest.approx(6_000.0)
    # London land falls, so London owners pay less each year and northern owners more.
    assert np.all(result.tax[:2] > static.tax[:2])
    assert np.all(result.tax[2:] < static.tax[2:])
    np.testing.assert_array_equal(result.land_wealth_change[:2], [0.0, 0.0])
    assert np.all(result.land_wealth_change[2:] < 0)


def test_capitalisation_refuses_bad_parameters():
    data = two_region_synthetic_households()
    with pytest.raises(CapitalisationDomainError):
        capitalisation_swap(data, 1.5, 0.05)
    with pytest.raises(CapitalisationDomainError):
        capitalisation_swap(data, 0.5, 0.0)
    with pytest.raises(SensitivityInputError, match="no theta for regions"):
        capitalisation_swap(data, {"LONDON": 0.5}, 0.05)
    # Static rate 0.75 per cent; theta 1 and r 0.8 per cent gives q above 0.9.
    with pytest.raises(CapitalisationDomainError, match="exceeds"):
        capitalisation_swap(data, 1.0, 0.008)
    regionless = {k: v for k, v in data.items() if k != "region"}
    with pytest.raises(SensitivityInputError, match="lack fields"):
        capitalisation_swap(regionless, {"LONDON": 0.5}, 0.05)


def test_regional_theta_applies_to_direct_land_only():
    data = two_region_synthetic_households()
    # The last household lives in London and holds 200,000 through companies.
    data["direct_land_value"] = np.array([100_000.0, 300_000.0, 100_000.0, 100_000.0])
    theta = {"NORTH_EAST": 0.0, "LONDON": 1.0}
    with pytest.raises(SensitivityInputError, match="company_theta"):
        capitalisation_swap(data, theta, 0.05)
    result = capitalisation_swap(data, theta, 0.05, company_theta=0.0)
    assert result.theta_bar == pytest.approx(200_000 / 800_000)
    # Its company land keeps its value, so it loses what its neighbour loses.
    change = result.land_wealth_change
    np.testing.assert_array_equal(change[:2], 0.0)
    assert change[2] < 0 and change[3] == pytest.approx(change[2])
    assert weighted_total(data["weight"], result.tax) == pytest.approx(6_000.0)


# ---------------------------------------------------------------------------
# Capitalising the relief from the abolished taxes
# ---------------------------------------------------------------------------


def two_owner_occupiers():
    return {
        "weight": np.array([1.0, 1.0]),
        "land_value": np.array([100_000.0, 300_000.0]),
        "council_tax": np.array([2_000.0, 2_000.0]),
        "tenure": np.array(["owner_outright", "owner_mortgage"]),
    }


def test_two_owner_occupiers_by_hand():
    data = two_owner_occupiers()
    # Tax only. The price falls by the tax on the new price over 5 per cent.
    alone = capitalisation_swap(data, 1.0, 0.05)
    assert alone.rate == pytest.approx(0.0125)
    np.testing.assert_allclose(alone.land_wealth_change, [-20_000.0, -60_000.0])
    assert alone.price_effects == "land value tax only"

    # Relief of 2,000 a year is worth 40,000, so land rises to 140,000 and
    # 340,000. At 1 per cent it then falls by a sixth, to 400,000 in total.
    both = capitalisation_swap(data, 1.0, 0.05, relief_share=1.0)
    assert both.rate == pytest.approx(0.01)
    np.testing.assert_allclose(both.relief_uplift, [40_000.0, 40_000.0])
    np.testing.assert_allclose(both.land_wealth_change, [100_000 / 6, -100_000 / 6])
    assert both.price_effects == "land value tax and relief from the abolished taxes"
    assert weighted_total(data["weight"], both.tax) == pytest.approx(4_000.0)
    assert both.unallocated_relief == both.unallocated_tax == 0.0

    relief = capitalisation_swap(data, 0.0, 0.05, relief_share=1.0)
    assert relief.price_effects == "relief from the abolished taxes only"
    assert relief.rate == pytest.approx(4_000 / 480_000)
    assert capitalisation_swap(data, 0.0, 0.05).price_effects == "none"
    assert capital_basis_swap(data).price_effects == "none"


@pytest.mark.parametrize("r", [0.05, 0.035, 0.015])
def test_one_owner_whose_tax_does_not_change_keeps_their_land_value(r):
    data = {
        "weight": np.array([1.0]),
        "land_value": np.array([100_000.0]),
        "council_tax": np.array([1_000.0]),
        "tenure": np.array(["owner_outright"]),
    }
    result = capitalisation_swap(data, 0.5, r, relief_share=0.5)
    assert result.tax[0] == pytest.approx(1_000.0)
    assert result.land_wealth_change[0] == pytest.approx(0.0, abs=POUNDS_ATOL)


equal_share_rates = st.one_of(
    st.sampled_from([0.015, 0.035, 0.05, 0.1]), st.floats(0.01, 1.0)
)


@PROPERTY
@given(synthetic_households(), st.floats(0.0, 0.0085), thetas, equal_share_rates)
def test_equal_shares_and_an_unchanged_tax_leave_land_unchanged(
    households, tax_rate, share, r
):
    # Council tax in proportion to land: the swap changes nobody's tax.
    data = dict(
        households,
        council_tax=tax_rate * households["land_value"],
        tenure=np.full(households["weight"].size, "owner_outright"),
    )
    result = capitalisation_swap(data, share, r, relief_share=share)
    np.testing.assert_allclose(result.net_change, 0.0, atol=POUNDS_ATOL)
    np.testing.assert_allclose(result.land_wealth_change, 0.0, atol=POUNDS_ATOL)


@PROPERTY
@given(capitalisable_households, thetas, thetas, discount_rates)
def test_land_changes_by_the_shares_of_present_values(
    households, theta, relief_share, r
):
    data = dict(households, tenure=np.full(households["weight"].size, "owner_outright"))
    result = capitalisation_swap(data, theta, r, relief_share=relief_share)
    np.testing.assert_allclose(
        result.land_wealth_change,
        (relief_share * data["council_tax"] - theta * result.tax) / r,
        rtol=1e-9,
        atol=POUNDS_ATOL,
    )


def test_an_unchanged_owner_loses_the_present_value_of_stamp_duty_relief():
    # At a rate of 1 per cent and r of 4 per cent, land falls to 8/9 of its
    # lifted value. The first owner's 172,500 rises by 12,500 of council tax
    # relief, so ends at 1,480,000 / 9 and pays that at 1 per cent. Set the
    # stamp duty so this equals what they stop paying.
    duty = 14_800 / 9 - 1_000
    data = {
        "weight": np.array([1.0, 1.0]),
        "land_value": np.array([172_500.0, 0.0]),
        "council_tax": np.array([1_000.0, 1_500.0]),
        "sdlt_annualised": np.array([duty, 0.0]),
        "residential_corporate_sdlt": np.zeros(2),
        "tenure": np.array(["owner_outright", "owner_mortgage"]),
    }
    # With equal shares total land is unchanged, so revenue is 1 per cent of it.
    data["land_value"][1] = 100 * (2_500.0 + duty) - 172_500.0
    result = capitalisation_swap(data, 0.5, 0.04, "B", relief_share=0.5)
    assert result.rate == pytest.approx(0.01)
    assert result.net_change[0] == pytest.approx(0.0, abs=POUNDS_ATOL)
    assert result.land_wealth_change[0] == pytest.approx(-0.5 * duty / 0.04)
    np.testing.assert_allclose(
        result.land_wealth_change,
        0.5 * (data["council_tax"] - result.tax) / 0.04,
    )
    assert result.land_change.total == pytest.approx(0.0, abs=POUNDS_ATOL)


def test_price_falls_across_discount_rates_match_the_readme():
    data = two_owner_occupiers()
    runs = capitalisation_scenarios(data, [1.0], [0.05, 0.035, 0.015])
    falls = [
        -run.result.land_wealth_change[0] / data["land_value"][0] for run in runs
    ]
    np.testing.assert_allclose(falls, [0.2, 0.01 / 0.035, 0.01 / 0.015])


def test_relief_on_a_rented_home_is_reported_and_not_given_to_the_tenant():
    data = two_owner_occupiers()
    data["tenure"] = np.array(["private_rent", "owner_outright"])
    # Total land is as if both owned, so the rate is 1 per cent again.
    result = capitalisation_swap(data, 1.0, 0.05, relief_share=1.0)
    assert result.rate == pytest.approx(0.01)
    np.testing.assert_allclose(result.relief_uplift, [0.0, 40_000.0])
    np.testing.assert_allclose(result.land_wealth_change, [-100_000 / 6, -100_000 / 6])
    assert result.unallocated_relief == pytest.approx(2_000.0)
    assert result.unallocated_tax == pytest.approx(1_000 / 3)
    assert result.tax.sum() + result.unallocated_tax == pytest.approx(4_000.0)
    assert result.price_effects == (
        "land value tax and part of the relief from the abolished taxes"
    )
    # Households lose on average, but only because the landlord's gain is left out.
    change = result.land_change
    assert change.households == pytest.approx(-100_000 / 3)
    assert change.other_homes == change.unallocated == pytest.approx(100_000 / 3)
    assert change.total == pytest.approx(0.0, abs=POUNDS_ATOL)


def test_only_relief_on_social_housing_can_stay_outside_the_base():
    data = two_owner_occupiers()
    data["tenure"] = np.array(["social_rent", "owner_outright"])
    with pytest.raises(SensitivityInputError, match="social_housing_in_base"):
        capitalisation_swap(data, 1.0, 0.05, relief_share=1.0)
    taxed = capitalisation_swap(
        data, 1.0, 0.05, relief_share=1.0, social_housing_in_base=True
    )
    assert taxed.rate == pytest.approx(0.01)
    assert taxed.land_change.social_housing == pytest.approx(100_000 / 3)
    assert taxed.unallocated_tax == pytest.approx(1_000 / 3)

    # Untaxed: 4,000 from land of 440,000. The rate is t r / (r - t) with
    # t = 1 / 110, and households pay all of it.
    untaxed = capitalisation_swap(
        data, 1.0, 0.05, relief_share=1.0, social_housing_in_base=False
    )
    start = 4_000 / 440_000
    assert untaxed.rate == pytest.approx(start * 0.05 / (0.05 - start))
    assert untaxed.land_change.social_housing == pytest.approx(40_000.0)
    assert untaxed.unallocated_tax == 0.0
    assert untaxed.tax.sum() == pytest.approx(4_000.0)
    assert untaxed.land_change.total == pytest.approx(0.0, abs=POUNDS_ATOL)

    # The switch leaves relief on every other kind of home alone.
    for tenure in ("private_rent", "other"):
        data["tenure"] = np.array([tenure, "owner_outright"])
        runs = [
            capitalisation_swap(
                data, 1.0, 0.05, relief_share=1.0, social_housing_in_base=choice
            )
            for choice in (None, True, False)
        ]
        assert [run.rate for run in runs] == [runs[0].rate] * 3
        assert [run.social_housing_in_base for run in runs] == [None, True, False]

    # A social tenant who stands for nobody needs no choice, but it must be valid.
    data["tenure"] = np.array(["social_rent", "owner_outright"])
    data["weight"] = np.array([0.0, 1.0])
    capitalisation_swap(data, 1.0, 0.05, relief_share=1.0)
    for bad in ("yes", 1, np.bool_(True)):
        with pytest.raises(SensitivityInputError, match="True, False or None"):
            capitalisation_swap(data, 1.0, 0.05, social_housing_in_base=bad)


def test_stamp_duty_relief_is_unallocated_even_for_owner_occupiers():
    data = two_owner_occupiers()
    data["sdlt_annualised"] = np.array([500.0, 0.0])
    data["residential_corporate_sdlt"] = np.array([0.0, 300.0])
    result = capitalisation_swap(data, 0.0, 0.05, "B", relief_share=0.5)
    np.testing.assert_allclose(result.relief_uplift, [20_000.0, 20_000.0])
    assert result.unallocated_relief == pytest.approx(400.0)
    assert result.land_change.stamp_duty == pytest.approx(8_000.0)
    assert result.land_change.unallocated == pytest.approx(8_000.0)
    # The rise is taxed: 4,800 from land of 400,000 + 40,000 + 8,000.
    assert result.rate == pytest.approx(4_800 / 448_000)


def test_the_label_says_when_relief_reached_no_household():
    data = two_owner_occupiers()
    data["council_tax"] = np.zeros(2)
    data["sdlt_annualised"] = np.array([500.0, 0.0])
    data["residential_corporate_sdlt"] = np.zeros(2)

    def label(theta, share):
        run = capitalisation_swap(data, theta, 0.05, "B", relief_share=share)
        return run.price_effects

    missed = "; relief reached no household but lowers the rate"
    assert label(1.0, 1.0) == "land value tax only" + missed
    assert label(0.0, 1.0) == "none" + missed
    assert label(1.0, 0.0) == "land value tax only"
    # A household that stands for nobody doesn't count.
    data["council_tax"] = np.array([0.0, 1_000.0])
    data["weight"] = np.array([1.0, 0.0])
    assert label(1.0, 1.0) == "land value tax only" + missed

    # Untaxed social housing leaves the rate alone.
    data = dict(two_owner_occupiers(), tenure=np.full(2, "social_rent"))
    untaxed = capitalisation_swap(
        data, 1.0, 0.05, relief_share=1.0, social_housing_in_base=False
    )
    assert untaxed.rate == capitalisation_swap(data, 1.0, 0.05).rate
    assert untaxed.price_effects == "land value tax only; relief reached no household"


def test_the_label_leaves_out_a_tax_that_lowers_no_households_land():
    data = two_owner_occupiers()
    data["council_tax"] = np.array([500.0, -500.0])
    assert capitalisation_swap(data, 1.0, 0.05).price_effects == "none"
    run = capitalisation_swap(data, 1.0, 0.05, relief_share=1.0)
    assert run.price_effects == "relief from the abolished taxes only"

    # Only the unallocated land has a theta above zero.
    data["council_tax"] = np.array([1_000.0, 1_000.0])
    data["land_value"] = data["direct_land_value"] = np.array([100_000.0, 0.0])
    data["tenure"] = np.array(["owner_outright", "private_rent"])
    data["region"] = np.array(["LONDON", "WALES"])
    run = capitalisation_swap(
        data, {"LONDON": 0.0, "WALES": 1.0}, 0.05, company_theta=0.0, relief_share=1.0
    )
    assert run.theta_bar > 0
    assert run.price_effects == "part of the relief from the abolished taxes only"


def test_owners_without_land_are_counted_and_taxed_on_the_relief():
    data = two_owner_occupiers()
    data["weight"] = np.array([3.0, 1.0])
    data["land_value"] = np.array([0.0, 300_000.0])
    result = capitalisation_swap(data, 0.5, 0.05, relief_share=1.0)
    assert result.owners_without_land == 3.0
    assert result.land_after[0] > 0 and result.tax[0] > 0
    assert capitalisation_swap(data, 0.5, 0.05).owners_without_land == 0.0
    data["land_value"] = np.zeros(2)
    with pytest.raises(SensitivityInputError, match="before the relief"):
        capitalisation_swap(data, 0.5, 0.05, relief_share=1.0)


def test_grids_may_be_numpy_arrays():
    data = two_owner_occupiers()
    grids = [0.5, 1.0], [0.04, 0.05], [0.0, 1.0]
    thetas_, rates, shares = grids
    listed = capitalisation_scenarios(data, thetas_, rates, relief_share=shares)
    arrays = capitalisation_scenarios(
        data, np.array(thetas_), np.array(rates), relief_share=np.array(shares)
    )
    assert len(arrays) == 8
    assert [a.result.rate for a in arrays] == [b.result.rate for b in listed]


def test_negative_council_tax_is_not_a_price_fall():
    data = two_owner_occupiers()
    data["council_tax"] = np.array([-300.0, 2_000.0])
    result = capitalisation_swap(data, 0.0, 0.05, relief_share=1.0)
    np.testing.assert_allclose(result.relief_uplift, [0.0, 40_000.0])
    assert result.negative_council_tax_left_out == pytest.approx(300.0)
    assert result.revenue == pytest.approx(1_700.0)
    data["weight"] = np.array([3.0, 1.0])
    for share in (0.0, 1.0):
        weighted = capitalisation_swap(data, 0.0, 0.05, relief_share=share)
        assert weighted.negative_council_tax_left_out == pytest.approx(900.0)
    data["weight"] = np.array([1.0, 1.0])
    # So equal shares raise total land value by the credit's present value.
    equal = capitalisation_swap(data, 1.0, 0.05, relief_share=1.0)
    assert equal.land_change.total == pytest.approx(300 / 0.05)


def test_relief_needs_known_tenures_and_a_valid_share():
    data = two_owner_occupiers()
    for bad in (-0.1, 1.1, math.nan, True):
        with pytest.raises(CapitalisationDomainError, match="relief share"):
            capitalisation_swap(data, 0.5, 0.05, relief_share=bad)
    data["tenure"] = np.array(["owner_outright", "OWNED_OUTRIGHT"])
    with pytest.raises(SensitivityInputError, match="unknown tenure"):
        capitalisation_swap(data, 0.5, 0.05, relief_share=0.5)
    del data["tenure"]
    capitalisation_swap(data, 0.5, 0.05)
    with pytest.raises(SensitivityInputError, match="tenure"):
        capitalisation_swap(data, 0.5, 0.05, relief_share=0.5)


@PROPERTY
@given(
    capitalisable_households,
    st.one_of(thetas, region_thetas),
    thetas,
    discount_rates,
    scenarios,
    st.booleans(),
    st.data(),
)
def test_tax_with_relief_raises_the_revenue(
    households, theta, share, r, scenario, in_base, draw
):
    n = households["weight"].size
    tenure = draw.draw(
        st.lists(st.sampled_from(sensitivities.TENURES), min_size=n, max_size=n)
    )
    data = dict(households, tenure=np.array(tenure))
    result = capitalisation_swap(
        data,
        theta,
        r,
        scenario,
        company_theta=0.5,
        relief_share=share,
        social_housing_in_base=in_base,
    )
    raised = weighted_total(data["weight"], result.tax) + result.unallocated_tax
    assert raised == pytest.approx(result.revenue, rel=REVENUE_RTOL, abs=POUNDS_ATOL)
    # Land changes by the capitalised relief less the capitalised tax. With equal
    # shares they cancel, apart from credits that count as no relief.
    equal = capitalisation_swap(
        data, share, r, scenario, relief_share=share, social_housing_in_base=in_base
    )
    scale = weighted_total(data["weight"], data["land_value"])
    assert equal.land_change.total == pytest.approx(0.0, abs=1e-9 * scale)
    # With one theta, relief only adds to the base, so it can't raise the rate.
    alone = capitalisation_swap(data, 0.5, r, scenario)
    relieved = capitalisation_swap(
        data, 0.5, r, scenario, relief_share=share, social_housing_in_base=in_base
    )
    assert relieved.static_rate == alone.static_rate
    assert relieved.rate <= alone.rate * (1 + 1e-12)
    lifted = result.land_before + result.relief_uplift
    assert np.all(result.land_after <= lifted + POUNDS_ATOL)


def test_arrays_shaped_like_the_simulations_run_every_sensitivity():
    # The fields, types and labels simulate.baseline_arrays returns, with a
    # reduction above the bill, 32-bit rounding and company land. Swap this for
    # the real function's mocked output once both are on one branch.
    n = 4
    land = np.array([100_000.1, 300_000.0, 0.0, 800_000.0], dtype=np.float32)
    company = np.array([0.0, 50_000.0, 0.0, 100_000.0], dtype=np.float32)
    data = {
        "weight": np.array([1_000.5, 800.0, 1_200.0, 500.0]),
        "baseline_net_income": np.full(n, 30_000.0),
        "equivalised_net_income": np.full(n, 30_000.0),
        "household_wealth": np.full(n, 200_000.0),
        "household_income": np.full(n, 40_000.0),
        "land_value": (land + company).astype(np.float64),
        "direct_land_value": land.astype(np.float64),
        "council_tax": np.array([1_800.0, 2_200.0, -150.0, 3_000.0]),
        "sdlt_annualised": np.array([0.0, 4_000.0, 0.0, 0.0]),
        "residential_corporate_sdlt": np.array([0.0, 30.0, 0.0, 60.0]),
        "constituency": np.array(["E14001063", "W07000081", "S14000001", "E14001172"]),
        "region": np.array(
            ["E12000001", "W92000004", "S92000003", "E12000007"], dtype=object
        ),
        "source_household_id": np.array(["2023:1", "2023:2", "2023:3", "2023:3"]),
        "head_age": np.array([70, 45, 30, 55]),
        "is_pension_age": np.array([True, False, False, False]),
        "tenure": np.array(
            ["owner_outright", "owner_mortgage", "social_rent", "private_rent"],
            dtype=object,
        ),
    }
    w = data["weight"]
    replaced = (
        data["council_tax"] + data["sdlt_annualised"] + data["residential_corporate_sdlt"]
    )
    bases = compare_valuation_bases(
        data, **load_rental_yields(allow_illustrative=True), scenario="B"
    )
    assert bases.capital.rate == pytest.approx(
        weighted_total(w, replaced) / weighted_total(w, data["land_value"])
    )
    assert weighted_total(w, bases.rental.tax) == pytest.approx(bases.capital.revenue)
    runs = capitalisation_scenarios(
        data,
        [0.5, dict.fromkeys(REGION_ORDER, 0.8)],
        [0.035, 0.05],
        "B",
        company_theta=0.6,
        relief_share=[0.0, 0.5],
        social_housing_in_base=True,
    )
    assert len(runs) == 8
    for run in runs:
        result = run.result
        assert weighted_total(w, result.tax) + result.unallocated_tax == pytest.approx(
            weighted_total(w, replaced)
        )


# ---------------------------------------------------------------------------
# Parameter files
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("loader", [load_rental_yields, load_capitalisation_params])
@pytest.mark.parametrize("opt_in", ["false", "true", 1, np.bool_(True)])
def test_only_boolean_true_opts_in_to_illustrative_parameters(loader, opt_in):
    with pytest.raises(SensitivityInputError, match="illustrative"):
        loader(allow_illustrative=opt_in)


def test_parameters_accept_real_numpy_scalars():
    assert solve_capitalised_rate(0.01, np.int64(0), 0.05)[0] == 0.01
    rate, _ = solve_capitalised_rate(np.float32(0.01), np.float32(0.5), np.int64(1))
    assert rate == pytest.approx(0.01 / 0.995)
    data = two_region_synthetic_households()
    yields = {"NORTH_EAST": np.int64(1), "LONDON": np.float32(0.05)}
    rental_basis_swap(data, yields)
    capitalisation_swap(data, {"NORTH_EAST": np.int32(0), "LONDON": np.float32(1)}, 0.05)


@pytest.mark.parametrize("value", [True, np.bool_(True), 1 + 0j])
def test_parameters_refuse_booleans_and_complex_numbers(value):
    for args in [(value, 0, 1), (0, value, 1), (0, 0, value)]:
        with pytest.raises(CapitalisationDomainError, match="number"):
            solve_capitalised_rate(*args)
    data = two_region_synthetic_households()
    with pytest.raises(SensitivityInputError, match="number"):
        rental_basis_swap(data, {"NORTH_EAST": value, "LONDON": 0.05})
    with pytest.raises(SensitivityInputError, match="zero_band"):
        compare_net_changes([1], [2], [1], value)


@pytest.mark.parametrize(
    "loader, example",
    [
        ("load_rental_yields", "SYNTHETIC_RENTAL_YIELDS_PATH"),
        ("load_capitalisation_params", "ILLUSTRATIVE_CAPITALISATION_PATH"),
    ],
)
def test_installed_loaders_require_explicit_paths(tmp_path, loader, example):
    package = tmp_path / "site-packages" / "uk_land_value_tax"
    package.mkdir(parents=True)
    module = shutil.copy(sensitivities.__file__, package)
    installed = runpy.run_path(module)
    load = installed[loader]
    with pytest.raises(installed["SensitivityInputError"], match="explicit.*path"):
        load(allow_illustrative=True)
    path = getattr(sensitivities, example)
    assert load(path, allow_illustrative=True) == getattr(sensitivities, loader)(
        path, allow_illustrative=True
    )


def test_committed_parameter_files_are_marked_illustrative_and_refused_by_default():
    with pytest.raises(SensitivityInputError, match="illustrative"):
        load_rental_yields()
    with pytest.raises(SensitivityInputError, match="illustrative"):
        load_capitalisation_params()
    raw = json.loads(SYNTHETIC_RENTAL_YIELDS_PATH.read_text())
    assert raw["illustrative"] is True and raw["synthetic"] is True
    assert json.loads(ILLUSTRATIVE_CAPITALISATION_PATH.read_text())["illustrative"] is True
    readme = (PARAMS_DIR / "README.md").read_text()
    assert "not estimates" in readme


def test_synthetic_parameter_files_run_every_sensitivity():
    yields = load_rental_yields(allow_illustrative=True)
    assert set(yields["yields"]) == set(REGION_ORDER)
    params = load_capitalisation_params(allow_illustrative=True)
    data = two_region_synthetic_households()

    bases = compare_valuation_bases(data, **yields)
    assert weighted_total(data["weight"], bases.rental.tax) == pytest.approx(6_000.0)
    assert bases.rental.illustrative is True
    assert bases.capital.illustrative is False
    assert rental_basis_swap(data, yields["yields"]).illustrative is None

    grid = params["theta_grid"]
    runs = capitalisation_scenarios(
        data,
        grid,
        params["discount_rate_grid"],
        relief_share=params["relief_share_grid"],
        illustrative=params["illustrative"],
    )
    assert len(runs) == 3 * 3 * len(grid)
    assert [run.result.theta_bar for run in runs] == pytest.approx(grid * 9)
    assert all(run.result.illustrative is True for run in runs)
    for start in range(0, len(runs), len(grid)):
        rates = [run.result.rate for run in runs[start : start + len(grid)]]
        assert rates == sorted(rates)
    for run in runs:
        if run.result.relief_share > 0:
            continue
        assert run.comparison_to_static.share_sign_flipped == 0.0
        assert run.comparison_to_static.mean_absolute_shift == pytest.approx(0.0, abs=POUNDS_ATOL)


def test_loaders_read_a_non_illustrative_file_and_check_it(tmp_path):
    path = tmp_path / "yields.json"
    payload = {"illustrative": False, "yields": {"LONDON": 0.04}, "company_yield": 0.03}
    path.write_text(json.dumps(payload))
    assert load_rental_yields(path) == payload

    path.write_text(json.dumps({"illustrative": False, "yields": {"LONDON": 0.04}}))
    with pytest.raises(SensitivityInputError, match="yield for company land"):
        load_rental_yields(path)

    path.write_text(json.dumps({"yields": {"LONDON": 0.04}}))
    with pytest.raises(SensitivityInputError, match="whether it is illustrative"):
        load_rental_yields(path)

    path.write_text(json.dumps({"illustrative": False, "yields": {"LONDON": 4.0}}))
    with pytest.raises(SensitivityInputError, match="yield for LONDON"):
        load_rental_yields(path)

    cap = tmp_path / "cap.json"
    cap.write_text(
        json.dumps(
            {
                "illustrative": False,
                "discount_rate_grid": [0.04],
                "theta_grid": [0, 2],
                "relief_share_grid": [0],
            }
        )
    )
    with pytest.raises(CapitalisationDomainError, match="theta"):
        load_capitalisation_params(cap)
