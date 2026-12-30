"""Hypothesis properties of the transition designs, on synthetic households."""

from __future__ import annotations

import dataclasses
import math

import numpy as np
from hypothesis import example, given, settings
from hypothesis import strategies as st
from synthetic_transition_households import (
    synthetic_households,
    synthetic_threshold_households,
    with_weights,
)

from uk_land_value_tax.swap import get_scenario, replaced_revenue, revenue_neutral_swap
from uk_land_value_tax.transition import (
    DEFAULT_PARAMS_DIR,
    AgeOrIncomeTest,
    AlternativeRatesParams,
    DeferralEligibility,
    DeferralParams,
    PhaseInParams,
    income_before_purchase,
    load_deferral,
    pension_age_test,
    run_alternative_rates,
    run_deferral,
    run_phase_in,
)

PROPERTY_SETTINGS = settings(max_examples=150, deadline=None)
_FLOATS = {"allow_nan": False, "allow_infinity": False, "allow_subnormal": False}
SCENARIOS = st.sampled_from(("council_tax_swap", "council_tax_sdlt_swap"))
# Factors of zero or at least 0.001 keep every scaled rate out of float underflow.
FACTORS = st.one_of(st.just(0.0), st.floats(1e-3, 3.0, **_FLOATS))


def _optional(strategy):
    return st.one_of(st.none(), strategy)


@st.composite
def deferral_params(draw) -> DeferralParams:
    share = draw(_optional(st.floats(0.0, 0.5, **_FLOATS)))
    mode = draw(st.sampled_from(("all", "above_share_of_income")))
    amount_share = draw(_optional(st.floats(0.0, 0.5, **_FLOATS)))
    if mode == "above_share_of_income" and share is None and amount_share is None:
        amount_share = draw(st.floats(0.0, 0.5, **_FLOATS))
    return DeferralParams(
        scenario=draw(SCENARIOS),
        eligibility=DeferralEligibility(
            owner_occupier=draw(st.booleans()),
            age_or_income=AgeOrIncomeTest(
                pension_age=draw(st.booleans()),
                income_below=draw(_optional(st.floats(-10000.0, 200000.0, **_FLOATS))),
                join=draw(st.sampled_from(("or", "and"))),
            ),
            tax_above_share_of_income=share,
            land_value_floor=draw(_optional(st.floats(0.0, 2e6, **_FLOATS))),
        ),
        deferred_amount_mode=mode,
        deferred_amount_share_of_income=amount_share,
        annual_interest_rate=draw(st.floats(0.0, 0.2, **_FLOATS)),
        year_one_accrual_fraction=draw(st.floats(0.0, 1.0, **_FLOATS)),
    )


@st.composite
def phase_in_params(draw) -> PhaseInParams:
    years = draw(st.integers(1, 10))
    if draw(st.booleans()):
        schedule = "linear"
    else:
        early = draw(
            st.lists(
                st.floats(0.0, 1.0, **_FLOATS), min_size=years - 1, max_size=years - 1
            )
        )
        schedule = (*sorted(early), 1.0)
    return PhaseInParams(scenario=draw(SCENARIOS), years=years, schedule=schedule)


@st.composite
def factor_lists_with_one(draw) -> tuple[float, ...]:
    others = draw(st.lists(FACTORS, max_size=5))
    position = draw(st.integers(0, len(others)))
    return (*others[:position], 1.0, *others[position:])


def _with_eligibility(params: DeferralParams, **changes) -> DeferralParams:
    return dataclasses.replace(
        params, eligibility=dataclasses.replace(params.eligibility, **changes)
    )


def _subset(smaller: np.ndarray, larger: np.ndarray) -> bool:
    return bool(np.all(~smaller | larger))


# --- Deferral ---------------------------------------------------------------


@PROPERTY_SETTINGS
@given(households=synthetic_households(), params=deferral_params())
def test_deferral_never_raises_a_first_year_payment(households, params):
    result = run_deferral(households, params)
    full = revenue_neutral_swap(households, get_scenario(params.scenario))
    assert np.all(result.tax_due_now <= full.land_value_tax)
    assert np.all(result.tax_due_now >= 0)
    assert np.all(result.amount_deferred >= 0)
    assert np.all(result.amount_deferred <= full.land_value_tax)
    assert np.all(result.amount_deferred <= full.rate * households["supplied_home_land"])
    assert np.all(result.amount_deferred[~result.eligible] == 0)
    assert np.all(result.net_change_first_year >= full.net_change)
    assert np.all(result.interest_year_one >= 0)


@PROPERTY_SETTINGS
@given(
    households=synthetic_households(),
    scenario=SCENARIOS,
    amount_share=_optional(st.floats(0.0, 0.5, **_FLOATS)),
    floor=st.floats(0.0, 2e6, **_FLOATS),
)
def test_with_only_a_main_home_deferral_matches_uncapped_payments_exactly(
    households, scenario, amount_share, floor
):
    households["direct_land_value"] = households["land_value"].copy()
    households["supplied_home_land"] = households["land_value"].copy()
    params = DeferralParams(
        scenario=scenario,
        eligibility=DeferralEligibility(land_value_floor=floor),
        deferred_amount_mode="all" if amount_share is None else "above_share_of_income",
        deferred_amount_share_of_income=amount_share,
        annual_interest_rate=0.04,
        year_one_accrual_fraction=0.5,
    )
    result = run_deferral(households, params)
    full = revenue_neutral_swap(households, get_scenario(scenario))
    tax = full.land_value_tax
    land = households["land_value"]
    at_floor = (land > floor) | np.isclose(land, floor, rtol=1e-12, atol=1e-12)
    eligible = at_floor & (tax > 1e-12)
    kept = (amount_share or 0.0) * np.maximum(income_before_purchase(households), 0)
    excess = (tax > kept) & ~np.isclose(tax, kept, rtol=1e-12, atol=1e-12)
    due = np.where(eligible & excess, kept, tax)
    deferred = tax - due
    np.testing.assert_array_equal(result.eligible, eligible)
    np.testing.assert_array_equal(result.tax_due_now, due)
    np.testing.assert_array_equal(result.amount_deferred, deferred)
    np.testing.assert_array_equal(result.interest_year_one, deferred * 0.04 * 0.5)
    np.testing.assert_array_equal(
        result.net_change_first_year, replaced_revenue(households, full.scenario) - due
    )


@PROPERTY_SETTINGS
@given(households=synthetic_households(), params=deferral_params())
def test_first_year_revenue_effect_is_minus_the_sum_of_deferrals(households, params):
    result = run_deferral(households, params)
    brute_force = math.fsum(
        w * d for w, d in zip(households["weight"], result.amount_deferred, strict=True)
    )
    effect = result.totals["first_year_revenue_effect"]
    assert effect == -result.totals["total_deferred"]
    assert effect <= 0
    assert math.isclose(effect, -brute_force, rel_tol=1e-9, abs_tol=1e-6)
    collected_minus_due = (
        result.totals["land_value_tax_collected_year_one"]
        - result.totals["land_value_tax_before_deferral"]
    )
    assert math.isclose(effect, collected_minus_due, rel_tol=1e-9, abs_tol=1e-6)
    weighted_eligible = math.fsum(
        w for w, e in zip(households["weight"], result.eligible, strict=True) if e
    )
    assert math.isclose(
        result.totals["weighted_eligible_households"],
        weighted_eligible,
        rel_tol=1e-9,
        abs_tol=1e-9,
    )


@PROPERTY_SETTINGS
@given(
    households=synthetic_households(),
    params=deferral_params(),
    thresholds=st.lists(
        st.floats(-10000.0, 200000.0, **_FLOATS), min_size=2, max_size=2
    ),
)
def test_eligibility_never_falls_as_the_income_threshold_rises(
    households, params, thresholds
):
    low, high = sorted(thresholds)
    test = params.eligibility.age_or_income

    def eligible_at(threshold):
        changed = dataclasses.replace(test, income_below=threshold)
        return run_deferral(
            households, _with_eligibility(params, age_or_income=changed)
        ).eligible

    assert _subset(eligible_at(low), eligible_at(high))


@PROPERTY_SETTINGS
@given(
    households=synthetic_households(),
    params=deferral_params(),
    shares=st.lists(st.floats(0.0, 0.5, **_FLOATS), min_size=2, max_size=2),
)
def test_eligibility_never_rises_as_the_tax_share_threshold_rises(
    households, params, shares
):
    low, high = sorted(shares)
    eligible_low = run_deferral(
        households, _with_eligibility(params, tax_above_share_of_income=low)
    ).eligible
    eligible_high = run_deferral(
        households, _with_eligibility(params, tax_above_share_of_income=high)
    ).eligible
    assert _subset(eligible_high, eligible_low)


@PROPERTY_SETTINGS
@given(
    households=synthetic_households(),
    params=deferral_params(),
    floors=st.lists(st.floats(0.0, 3e6, **_FLOATS), min_size=2, max_size=2),
)
def test_eligibility_never_rises_as_the_land_value_floor_rises(
    households, params, floors
):
    low, high = sorted(floors)
    eligible_low = run_deferral(
        households, _with_eligibility(params, land_value_floor=low)
    ).eligible
    eligible_high = run_deferral(
        households, _with_eligibility(params, land_value_floor=high)
    ).eligible
    assert _subset(eligible_high, eligible_low)


@PROPERTY_SETTINGS
@given(
    households=synthetic_households(),
    params=deferral_params(),
    share=st.floats(0.0, 0.5, **_FLOATS),
)
def test_switching_a_test_on_never_adds_a_household(households, params, share):
    eligibility = params.eligibility
    # Turning pension age on uses join "and": under "or", a second part of the
    # age-or-income test widens it (see the next property).
    switched_on = {
        "owner_occupier": dataclasses.replace(eligibility, owner_occupier=True),
        "pension_age": dataclasses.replace(
            eligibility,
            age_or_income=dataclasses.replace(
                eligibility.age_or_income, pension_age=True, join="and"
            ),
        ),
        "tax_share": dataclasses.replace(
            eligibility,
            tax_above_share_of_income=eligibility.tax_above_share_of_income
            if eligibility.tax_above_share_of_income is not None
            else share,
        ),
    }
    before = run_deferral(households, params).eligible
    for changed in switched_on.values():
        after = run_deferral(
            households, dataclasses.replace(params, eligibility=changed)
        ).eligible
        assert _subset(after, before)


@PROPERTY_SETTINGS
@given(
    households=synthetic_households(),
    params=deferral_params(),
    threshold=st.floats(-10000.0, 200000.0, **_FLOATS),
)
def test_a_second_age_or_income_part_widens_under_or_and_narrows_under_and(
    households, params, threshold
):
    def eligible(pension_age, join):
        test = AgeOrIncomeTest(
            pension_age=pension_age, income_below=threshold, join=join
        )
        return run_deferral(
            households, _with_eligibility(params, age_or_income=test)
        ).eligible

    income_only = eligible(False, "or")
    np.testing.assert_array_equal(income_only, eligible(False, "and"))
    assert _subset(income_only, eligible(True, "or"))
    assert _subset(eligible(True, "and"), income_only)


@PROPERTY_SETTINGS
@given(households=synthetic_households(), data=st.data())
def test_a_household_on_a_threshold_falls_on_the_documented_side(households, data):
    i = data.draw(st.integers(0, len(households["weight"]) - 1))
    swap = revenue_neutral_swap(households, get_scenario("council_tax_swap"))
    tax = swap.rate * households["supplied_home_land"]
    income = income_before_purchase(households)

    def eligible(eligibility, arrays=households):
        return run_deferral(arrays, DeferralParams(eligibility=eligibility)).eligible

    # Income equal to the threshold fails: the income test is strict.
    test = AgeOrIncomeTest(income_below=float(income[i]))
    at_income = eligible(DeferralEligibility(age_or_income=test))
    assert not at_income[i]
    assert np.all(income[at_income] < income[i])

    # Land value equal to the floor passes: the floor is inclusive.
    floor = float(households["supplied_home_land"][i])
    at_floor = eligible(DeferralEligibility(land_value_floor=floor))
    assert at_floor[i] == (swap.rate * floor > 1e-12)

    # Tax equal to the share of income fails: the share test is strict. An
    # income of four times the tax makes a quarter of it equal the tax exactly.
    changed = dict(households)
    changed["baseline_net_income"] = income.copy()
    changed["main_home_sdlt_in_income"] = np.zeros(len(income))
    changed["baseline_net_income"][i] = 4.0 * tax[i]
    at_share = eligible(DeferralEligibility(tax_above_share_of_income=0.25), changed)
    assert not at_share[i]


@PROPERTY_SETTINGS
@given(
    households=synthetic_households(),
    raises=st.lists(st.floats(0.0, 50000.0, **_FLOATS), min_size=25, max_size=25),
)
def test_the_published_design_keeps_to_the_tax_on_the_home(households, raises):
    params = load_deferral(DEFAULT_PARAMS_DIR).params
    result = run_deferral(households, params)
    deferred = result.amount_deferred
    home_tax = result.swap.rate * households["supplied_home_land"]
    income = np.maximum(income_before_purchase(households), 0)
    owner = np.isin(households["tenure"], ["owner_outright", "owner_mortgage"])
    expected = np.where(owner, np.maximum(home_tax - 0.1 * income, 0), 0)
    np.testing.assert_allclose(deferred, expected, rtol=1e-9, atol=1e-9)
    assert np.all(deferred <= home_tax)
    np.testing.assert_array_equal(result.eligible, deferred > 0)
    # A higher income never raises the amount, and the rate doesn't depend on it.
    richer = dict(households)
    richer["baseline_net_income"] = households["baseline_net_income"] + raises[: len(income)]
    assert np.all(run_deferral(richer, params).amount_deferred <= deferred)
    # The pension age test has the same amount rule, so it never defers more.
    pension = run_deferral(households, pension_age_test(params)).amount_deferred
    np.testing.assert_array_equal(pension, np.where(households["is_pension_age"], deferred, 0))


# --- Phase-in ---------------------------------------------------------------


@PROPERTY_SETTINGS
@given(households=synthetic_households(), params=phase_in_params())
def test_phase_in_runs_from_baseline_to_the_full_swap_monotonically(households, params):
    result = run_phase_in(households, params)
    full = revenue_neutral_swap(households, get_scenario(params.scenario))
    # Year 0 is the baseline: no change, and everyone pays the tax replaced.
    assert np.all(result.net_change[0] == 0)
    np.testing.assert_array_equal(
        result.payment[0], replaced_revenue(households, full.scenario)
    )
    # A linear schedule moves the same share every year.
    if isinstance(params.schedule, str):
        np.testing.assert_allclose(np.diff(result.shares), 1 / params.years)
    # Year N is the full swap.
    np.testing.assert_array_equal(result.net_change[-1], full.net_change)
    np.testing.assert_allclose(
        result.payment[-1], full.land_value_tax, rtol=1e-12, atol=1e-6
    )
    # Each household's path moves one way only, towards its full-swap change.
    steps = np.diff(result.net_change, axis=0)
    gainers = full.net_change >= 0
    assert np.all(steps[:, gainers] >= 0)
    assert np.all(steps[:, ~gainers] <= 0)
    # At the revenue-neutral rate every year raises the revenue replaced.
    np.testing.assert_allclose(
        result.revenue, full.revenue_replaced, rtol=1e-9, atol=1e-6
    )


# --- Alternative rates ------------------------------------------------------


@PROPERTY_SETTINGS
@given(
    households=synthetic_households(),
    factors=factor_lists_with_one(),
    scenario=SCENARIOS,
)
def test_factor_one_is_the_revenue_neutral_swap(households, factors, scenario):
    result = run_alternative_rates(
        households, AlternativeRatesParams(scenario=scenario, factors=factors)
    )
    full = revenue_neutral_swap(households, get_scenario(scenario))
    one = factors.index(1.0)
    assert result.rates[one] == full.rate
    np.testing.assert_array_equal(result.land_value_tax[one], full.land_value_tax)
    np.testing.assert_array_equal(result.net_change[one], full.net_change)
    assert math.isclose(
        result.revenue[one], full.revenue_replaced, rel_tol=1e-9, abs_tol=1e-6
    )
    assert math.isclose(result.revenue_relative_to_replaced[one], 1.0, rel_tol=1e-9)
    if scenario == "council_tax_swap":
        np.testing.assert_allclose(
            result.revenue_relative_to_council_tax, result.factors, rtol=1e-9
        )


@PROPERTY_SETTINGS
@given(
    households=synthetic_households(), factors=st.lists(FACTORS, min_size=2, max_size=6)
)
def test_net_change_never_rises_with_the_factor(households, factors):
    ordered = tuple(sorted(factors))
    result = run_alternative_rates(households, AlternativeRatesParams(factors=ordered))
    assert np.all(np.diff(result.net_change, axis=0) <= 0)
    assert np.all(np.diff(result.revenue) >= 0)


# --- Scaling all weights ----------------------------------------------------


@PROPERTY_SETTINGS
@given(
    households=synthetic_households(),
    params=deferral_params(),
    scale=st.floats(1e-3, 1e3, **_FLOATS),
)
@example(
    households=synthetic_threshold_households([1126.4], income=25999.8),
    params=DeferralParams(
        deferred_amount_mode="above_share_of_income",
        deferred_amount_share_of_income=0.05,
    ),
    scale=1000.0,
)
def test_deferral_is_invariant_to_scaling_weights(households, params, scale):
    base = run_deferral(households, params)
    scaled = run_deferral(
        with_weights(households, households["weight"] * scale), params
    )
    # Rounding can change the rate slightly. Both membership decisions must
    # still match exactly, including for rows with zero weight or shared IDs.
    assert math.isclose(scaled.swap.rate, base.swap.rate, rel_tol=1e-12)
    np.testing.assert_array_equal(scaled.eligible, base.eligible)
    np.testing.assert_array_equal(scaled.amount_deferred > 0, base.amount_deferred > 0)
    for field in ("tax_due_now", "amount_deferred", "net_change_first_year"):
        np.testing.assert_allclose(
            getattr(scaled, field), getattr(base, field), rtol=1e-12, atol=1e-9
        )
    # Subtracting nearly equal amounts can leave a very small excess.
    # Allow for rounding in the rate and sums at the scale of the full tax.
    tax_roundoff = 16 * math.ulp(scaled.totals["land_value_tax_before_deferral"])
    for key, value in base.totals.items():
        expected = value if key == "rate" else value * scale
        tolerance = 1e-9
        if key in {
            "total_deferred",
            "first_year_revenue_effect",
            "interest_accrued_year_one",
            "deferred_balance_end_of_year_one",
        }:
            tolerance = max(tolerance, tax_roundoff)
        assert math.isclose(
            scaled.totals[key], expected, rel_tol=1e-12, abs_tol=tolerance
        )


@PROPERTY_SETTINGS
@given(council_tax=st.integers(100, 4000), hundredths=st.integers(1, 1000))
def test_decimal_share_tie_survives_weight_scaling(council_tax, hundredths):
    # A single household's neutral tax equals its council tax at every weight.
    # Setting income to twenty times that tax puts it exactly at the 5% share.
    households = synthetic_threshold_households(
        [hundredths / 100], council_tax=council_tax, income=20 * council_tax
    )
    eligibility = DeferralEligibility(tax_above_share_of_income=0.05)
    tied = run_deferral(households, DeferralParams(eligibility=eligibility))
    assert not tied.eligible[0]
    assert tied.amount_deferred[0] == 0

    # With only the amount threshold active, the household is eligible but
    # has no excess to defer.
    params = DeferralParams(
        deferred_amount_mode="above_share_of_income",
        deferred_amount_share_of_income=0.05,
    )
    excess = run_deferral(households, params)
    assert excess.eligible[0]
    assert excess.amount_deferred[0] == 0
    assert excess.totals["weighted_deferring_households"] == 0


@PROPERTY_SETTINGS
@given(
    households=synthetic_households(),
    phase_in=phase_in_params(),
    factors=factor_lists_with_one(),
    scale=st.floats(1e-3, 1e3, **_FLOATS),
)
def test_phase_in_and_alternative_rates_are_invariant_to_scaling_weights(
    households, phase_in, factors, scale
):
    scaled_households = with_weights(households, households["weight"] * scale)

    base = run_phase_in(households, phase_in)
    scaled = run_phase_in(scaled_households, phase_in)
    assert math.isclose(scaled.swap.rate, base.swap.rate, rel_tol=1e-12)
    np.testing.assert_allclose(scaled.net_change, base.net_change, rtol=1e-9, atol=1e-6)
    np.testing.assert_allclose(
        scaled.revenue, base.revenue * scale, rtol=1e-9, atol=1e-6
    )

    params = AlternativeRatesParams(scenario=phase_in.scenario, factors=factors)
    base_rates = run_alternative_rates(households, params)
    scaled_rates = run_alternative_rates(scaled_households, params)
    np.testing.assert_allclose(scaled_rates.rates, base_rates.rates, rtol=1e-12)
    np.testing.assert_allclose(
        scaled_rates.net_change, base_rates.net_change, rtol=1e-9, atol=1e-6
    )
    np.testing.assert_allclose(
        scaled_rates.revenue_relative_to_council_tax,
        base_rates.revenue_relative_to_council_tax,
        rtol=1e-9,
    )
