"""Unit tests for the transition designs, on synthetic households only."""

from __future__ import annotations

import dataclasses
import json

import numpy as np
import pytest
from synthetic_transition_households import (
    synthetic_small_households,
    synthetic_threshold_households,
)

from uk_land_value_tax.swap import SwapResult, get_scenario, revenue_neutral_swap
from uk_land_value_tax.transition import (
    DEFAULT_PARAMS_DIR,
    AgeOrIncomeTest,
    AlternativeRatesParams,
    DeferralEligibility,
    DeferralParams,
    PhaseInParams,
    deferral_eligibility,
    deferral_support,
    load_deferral,
    params_from_dict,
    pension_age_test,
    regions_not_covered,
    run_alternative_rates,
    run_deferral,
    run_phase_in,
    validate_households,
)


@pytest.fixture
def households():
    return synthetic_small_households()


# --- The static swap --------------------------------------------------------


def test_revenue_neutral_rate_replaces_council_tax(households):
    swap = run_deferral(households, DeferralParams()).swap
    assert isinstance(swap, SwapResult)
    assert swap.scenario == get_scenario("council_tax_swap")
    assert swap.rate == pytest.approx(0.01)
    assert swap.revenue_replaced == pytest.approx(10000.0)
    assert swap.land_base == pytest.approx(1_000_000.0)
    np.testing.assert_allclose(swap.land_value_tax, [1000, 1500, 3000, 0, 1000])
    np.testing.assert_allclose(swap.net_change, [0, 0, -1000, 400, 200], atol=1e-9)


def test_swap_includes_both_household_and_corporate_residential_sdlt(households):
    params = PhaseInParams(scenario="council_tax_sdlt_swap")
    swap = run_phase_in(households, params).swap
    assert swap.scenario == get_scenario("council_tax_sdlt_swap")
    assert swap.rate == pytest.approx(0.0109)
    assert swap.revenue_replaced == pytest.approx(10900.0)
    np.testing.assert_allclose(swap.net_change, [-90, 165, -1270, 400, 210], atol=1e-9)


def test_explicit_rate_is_used_as_given(households):
    swap = run_deferral(households, DeferralParams(rate=0.02)).swap
    assert swap.rate == 0.02
    np.testing.assert_allclose(swap.land_value_tax, [2000, 3000, 6000, 0, 2000])


# --- Validation -------------------------------------------------------------


@pytest.mark.parametrize("field", ["land_value", "supplied_home_land"])
def test_validator_reports_missing_fields(households, field):
    del households[field]
    with pytest.raises(ValueError, match=f"missing fields: {field}"):
        validate_households(households)


@pytest.mark.parametrize("field", ["sdlt_annualised", "residential_corporate_sdlt"])
def test_validator_needs_stamp_duty_only_when_replacing_it(households, field):
    del households[field]
    validate_households(households, "council_tax_swap")
    with pytest.raises(ValueError, match=field):
        validate_households(households, "council_tax_sdlt_swap")


@pytest.mark.parametrize(
    "field, value, message",
    [
        ("weight", [1.0, 2.0, 1.0, 1.0], "unequal lengths"),
        ("weight", [1.0, -2.0, 1.0, 1.0, 3.0], "negative"),
        ("land_value", [1.0, np.nan, 1.0, 1.0, 1.0], "non-finite"),
        ("direct_land_value", [np.inf, 0, 0, 0, 0], "non-finite"),
        ("direct_land_value", [-1, 0, 0, 0, 0], "negative"),
        ("direct_land_value", [100000.000001, 0, 0, 0, 0], "direct_land_value"),
        ("supplied_home_land", [100000.1, 0, 0, 0, 0], "must not exceed direct_land_value"),
        ("supplied_home_land", [-1, 0, 0, 0, 0], "negative"),
        ("council_tax", [1.0, -2.0, 1.0, 1.0, 0.0], "weighted total of 'council_tax' is negative"),
        ("tenure", ["owner_outright"] * 4 + ["houseboat"], "unknown tenure"),
        ("is_pension_age", [0, 1, 2, 0, 0], "boolean"),
        ("baseline_net_income", ["a", "b", "c", "d", "e"], "numeric"),
        ("main_home_sdlt_in_income", [-1.0, 0, 0, 0, 0], "negative"),
        ("weight", [0.0] * 5, "sum to zero"),
    ],
)
def test_validator_rejects_bad_arrays(households, field, value, message):
    households[field] = np.array(value)
    with pytest.raises(ValueError, match=message):
        validate_households(households)


def test_a_household_may_have_negative_council_tax_net_of_its_reduction(households):
    households["council_tax"][3] = -400.0
    result = run_deferral(households, DeferralParams())
    full = revenue_neutral_swap(households, get_scenario("A"))
    # It loses the reduction it was paid, and owes no land value tax.
    assert result.net_change_first_year[3] == full.net_change[3] == -400.0
    np.testing.assert_allclose(
        result.net_change_first_year - result.amount_deferred, full.net_change
    )


def test_validator_rejects_empty_arrays(households):
    for name, value in list(households.items()):
        if isinstance(value, np.ndarray):
            households[name] = value[:0]
    with pytest.raises(ValueError, match="empty"):
        validate_households(households)


def test_direct_land_within_roundoff_of_total_land_is_accepted(households):
    households["direct_land_value"][0] += 5e-8
    households["direct_land_value"][1] = -1e-13
    households["supplied_home_land"][1] = 0
    result = run_deferral(households, DeferralParams())
    assert result.tax_due_now[0] == 0
    assert result.amount_deferred[0] == result.tax_due_before_deferral[0]
    assert result.amount_deferred[1] == 0


def test_validator_accepts_lists_and_zero_one_flags(households):
    households = {
        name: value.tolist() if isinstance(value, np.ndarray) else value
        for name, value in households.items()
    }
    households["is_pension_age"] = [1, 0, 1, 0, 0]
    arrays = validate_households(households)
    assert arrays["is_pension_age"].dtype == bool
    assert arrays["weight"].dtype == float


def test_zero_land_base_has_no_revenue_neutral_rate(households):
    households["land_value"] = np.zeros(5)
    households["direct_land_value"] = np.zeros(5)
    households["supplied_home_land"] = np.zeros(5)
    with pytest.raises(ValueError, match="land base must be positive"):
        run_deferral(households, DeferralParams())
    explicit = run_deferral(households, DeferralParams(rate=0.02))
    assert not explicit.eligible.any()
    assert not explicit.tax_due_now.any()


def test_unknown_scenario_is_refused():
    with pytest.raises(ValueError, match="unknown scenario"):
        DeferralParams(scenario="business_rates")


def test_zero_weight_households_keep_results_but_do_not_contribute_to_totals():
    households = synthetic_threshold_households([1, 1, 0])
    result = run_deferral(households, DeferralParams())
    assert result.eligible.all()
    assert (result.amount_deferred > 0).all()
    assert result.totals["weighted_eligible_households"] == 2
    assert result.totals["weighted_deferring_households"] == 2


def test_deferral_totals_use_the_weight_of_each_clone():
    households = synthetic_threshold_households([1, 1, 1, 0])
    ids = households["source_household_id"]
    ids[2] = ids[1]
    households["baseline_net_income"][:] = [15000, 100000, 26000, 15000]
    params = DeferralParams(
        deferred_amount_mode="above_share_of_income",
        deferred_amount_share_of_income=0.05,
    )
    result = run_deferral(households, params)
    assert result.totals["weighted_eligible_households"] == 3
    assert result.totals["weighted_deferring_households"] == 1


# --- Deferral ---------------------------------------------------------------


def test_deferral_with_illustrative_defaults(households):
    params = DeferralParams(
        eligibility=DeferralEligibility(
            owner_occupier=True,
            age_or_income=AgeOrIncomeTest(
                pension_age=True, income_below=20000, join="or"
            ),
            tax_above_share_of_income=0.05,
        ),
        deferred_amount_mode="above_share_of_income",
        annual_interest_rate=0.04,
        year_one_accrual_fraction=0.5,
    )
    result = run_deferral(households, params)
    assert result.eligible.tolist() == [True, False, True, False, False]
    np.testing.assert_allclose(result.tax_due_now, [750, 1500, 1500, 0, 1000])
    np.testing.assert_allclose(result.amount_deferred, [250, 0, 1500, 0, 0], atol=1e-9)
    np.testing.assert_allclose(result.interest_year_one, [5, 0, 30, 0, 0], atol=1e-9)
    np.testing.assert_allclose(
        result.net_change_first_year, [250, 0, 500, 400, 200], atol=1e-9
    )
    totals = result.totals
    assert totals["weighted_eligible_households"] == pytest.approx(2.0)
    assert totals["weighted_deferring_households"] == pytest.approx(2.0)
    assert totals["total_deferred"] == pytest.approx(1750.0)
    assert totals["first_year_revenue_effect"] == pytest.approx(-1750.0)
    assert totals["land_value_tax_before_deferral"] == pytest.approx(10000.0)
    assert totals["land_value_tax_collected_year_one"] == pytest.approx(8250.0)
    assert totals["interest_accrued_year_one"] == pytest.approx(35.0)
    assert totals["deferred_balance_end_of_year_one"] == pytest.approx(1785.0)


def test_deferral_with_no_tests_lets_everyone_with_tax_defer_it_all(households):
    result = run_deferral(households, DeferralParams())
    assert result.eligible.tolist() == [True, True, True, False, True]
    np.testing.assert_array_equal(result.tax_due_now, [0, 0, 0, 0, 0])
    assert result.totals["weighted_eligible_households"] == pytest.approx(7.0)
    assert result.totals["first_year_revenue_effect"] == pytest.approx(-10000.0)
    assert result.totals["interest_accrued_year_one"] == 0.0


@pytest.mark.parametrize(
    "mode, expected",
    [
        ("all", [0, 1000, 500, 0, 1000]),
        ("above_share_of_income", [0, 400, 200, 0, 1000]),
    ],
)
def test_only_the_tax_on_the_main_home_can_be_deferred(households, mode, expected):
    # Row 0 has company land only, and rows 1 and 2 have other land beside the home.
    households["direct_land_value"] = np.array([0, 150000, 200000, 0, 100000])
    households["supplied_home_land"] = np.array([0, 100000, 50000, 0, 100000])
    params = DeferralParams(
        deferred_amount_mode=mode, deferred_amount_share_of_income=0.01
    )
    result = run_deferral(households, params)
    assert result.eligible.tolist() == [False, True, True, False, True]
    np.testing.assert_array_equal(result.amount_deferred, expected)
    np.testing.assert_array_equal(
        result.tax_due_now, np.array([1000, 1500, 3000, 0, 1000]) - expected
    )


def test_other_land_does_not_count_towards_the_floor(households):
    households["supplied_home_land"][2] = 149999
    params = DeferralParams(eligibility=DeferralEligibility(land_value_floor=150000))
    result = run_deferral(households, params)
    assert result.eligible.tolist() == [False, True, False, False, False]


@pytest.mark.parametrize(
    "eligibility, expected",
    [
        (DeferralEligibility(owner_occupier=True), [True, True, True, False, False]),
        (
            DeferralEligibility(age_or_income=AgeOrIncomeTest(pension_age=True)),
            [True, False, True, False, False],
        ),
        (
            DeferralEligibility(age_or_income=AgeOrIncomeTest(income_below=20000)),
            [True, False, False, False, True],
        ),
        (
            DeferralEligibility(
                age_or_income=AgeOrIncomeTest(
                    pension_age=True, income_below=20000, join="and"
                )
            ),
            [True, False, False, False, False],
        ),
        (
            DeferralEligibility(tax_above_share_of_income=0.05),
            [True, False, True, False, True],
        ),
        (
            DeferralEligibility(land_value_floor=150000),
            [False, True, True, False, False],
        ),
        (
            DeferralEligibility(owner_occupier=True, land_value_floor=150000),
            [False, True, True, False, False],
        ),
    ],
)
def test_each_eligibility_test(households, eligibility, expected):
    result = run_deferral(households, DeferralParams(eligibility=eligibility))
    assert result.eligible.tolist() == expected


def test_deferring_only_the_part_above_a_share_of_income(households):
    params = DeferralParams(
        deferred_amount_mode="above_share_of_income",
        deferred_amount_share_of_income=0.1,
    )
    result = run_deferral(households, params)
    np.testing.assert_allclose(result.tax_due_now, [1000, 1500, 3000, 0, 0])
    np.testing.assert_allclose(result.amount_deferred, [0, 0, 0, 0, 1000], atol=1e-9)
    assert result.totals["weighted_eligible_households"] == pytest.approx(7.0)
    assert result.totals["weighted_deferring_households"] == pytest.approx(3.0)
    assert result.totals["first_year_revenue_effect"] == pytest.approx(-3000.0)


def test_deferral_with_stamp_duty_replaced(households):
    params = DeferralParams(
        scenario="council_tax_sdlt_swap",
        eligibility=DeferralEligibility(land_value_floor=300000),
    )
    result = run_deferral(households, params)
    assert result.swap.rate == pytest.approx(0.0109)
    assert result.eligible.tolist() == [False, False, True, False, False]
    assert result.totals["first_year_revenue_effect"] == pytest.approx(-3270.0)
    np.testing.assert_allclose(
        result.net_change_first_year, [-90, 165, 2000, 400, 210], atol=1e-9
    )


def _synthetic_boundary_households(income, land):
    return {
        "illustrative": True,
        "tenure": np.array(["owner_outright"] * 4),
        "is_pension_age": np.zeros(4, dtype=bool),
        "baseline_net_income": np.array(income, dtype=float),
        "main_home_sdlt_in_income": np.zeros(4),
        "land_value": np.array(land, dtype=float),
        "supplied_home_land": np.array(land, dtype=float),
    }


# Every household owes 1,000. The numbers are exact binary fractions, so each
# comparison sits exactly on, just under or just over its boundary.
@pytest.mark.parametrize(
    "eligibility, income, land, expected",
    [
        # Income must be strictly below the threshold: income equal to it fails.
        (
            DeferralEligibility(age_or_income=AgeOrIncomeTest(income_below=4000)),
            [4000, 3999.5, 4000.5, -1],
            [100000] * 4,
            [False, True, False, True],
        ),
        (
            DeferralEligibility(age_or_income=AgeOrIncomeTest(income_below=0)),
            [0, -0.5, 0.5, -1000],
            [100000] * 4,
            [False, True, False, True],
        ),
        # Tax must be strictly above the share of income: tax equal to it fails.
        (
            DeferralEligibility(tax_above_share_of_income=0.25),
            [4000, 3999.5, 4000.5, 0],
            [100000] * 4,
            [False, True, False, True],
        ),
        # Land value at or above the floor passes: land equal to it passes.
        (
            DeferralEligibility(land_value_floor=100000),
            [0] * 4,
            [100000, 99999.5, 100000.5, 0],
            [True, False, True, False],
        ),
    ],
)
def test_eligibility_boundaries(eligibility, income, land, expected):
    households = _synthetic_boundary_households(income, land)
    eligible = deferral_eligibility(households, eligibility, np.full(4, 1000.0))
    assert eligible.tolist() == expected


def test_roundoff_counts_as_a_tie_at_strict_and_inclusive_thresholds():
    households = _synthetic_boundary_households(
        income=[0.3, 0.29, 0.29, 0.29], land=[0.3, 0.3, 0.29, 0.3]
    )
    eligibility = DeferralEligibility(
        age_or_income=AgeOrIncomeTest(income_below=0.1 + 0.2),
        land_value_floor=0.1 + 0.2,
    )
    home_tax = np.array([1.0, 1.0, 1.0, 1e-13])
    eligible = deferral_eligibility(households, eligibility, home_tax)
    assert eligible.tolist() == [False, True, False, False]


def test_explicit_decimal_rate_at_the_income_share():
    households = synthetic_threshold_households([1], council_tax=1700, income=34000)
    params = DeferralParams(
        rate=0.017, eligibility=DeferralEligibility(tax_above_share_of_income=0.05)
    )
    result = run_deferral(households, params)
    assert not result.eligible[0]
    assert result.amount_deferred[0] == 0


@pytest.mark.parametrize(
    "council_tax, excess", [(1299.99, 0), (1300, 0), (1300.01, 0.01)]
)
def test_separate_amount_share_only_defers_a_real_excess(council_tax, excess):
    households = synthetic_threshold_households([1.1], council_tax=council_tax)
    params = DeferralParams(
        deferred_amount_mode="above_share_of_income",
        deferred_amount_share_of_income=0.05,
    )
    result = run_deferral(households, params)
    assert result.eligible[0]
    assert result.totals["weighted_deferring_households"] == (1.1 if excess else 0)
    if excess == 0:
        assert result.amount_deferred[0] == 0
        assert result.tax_due_now[0] == result.tax_due_before_deferral[0]
    else:
        assert result.amount_deferred[0] == pytest.approx(excess)


def test_income_equal_to_the_threshold_fails_end_to_end(households):
    # Row 0 has income 15,000; row 2 is given an income of exactly zero.
    households["baseline_net_income"] = np.array([15000.0, 60000.0, 0.0, 10000.0, -500.0])

    def eligible(threshold):
        test = AgeOrIncomeTest(income_below=threshold)
        params = DeferralParams(eligibility=DeferralEligibility(age_or_income=test))
        return run_deferral(households, params).eligible.tolist()

    assert eligible(15000) == [False, False, True, False, True]
    assert eligible(15000.5) == [True, False, True, False, True]
    assert eligible(0) == [False, False, False, False, True]


def test_tax_equal_to_the_share_of_income_fails_end_to_end(households):
    # Row 2 owes 3,000 at the 1% rate; at an income of 12,000 that is a quarter.
    households["baseline_net_income"] = np.array(
        [15000.0, 60000.0, 12000.0, 10000.0, -500.0]
    )
    swap = revenue_neutral_swap(households, get_scenario("council_tax_swap"))
    assert swap.land_value_tax[2] == 0.25 * 12000.0
    params = DeferralParams(
        eligibility=DeferralEligibility(tax_above_share_of_income=0.25)
    )
    eligible = run_deferral(households, params).eligible.tolist()
    assert eligible == [False, False, False, False, True]


def test_a_second_part_widens_the_age_or_income_test_under_or(households):
    def eligible(**kwargs):
        test = AgeOrIncomeTest(income_below=20000, **kwargs)
        params = DeferralParams(eligibility=DeferralEligibility(age_or_income=test))
        return run_deferral(households, params).eligible.tolist()

    assert eligible() == [True, False, False, False, True]
    # Row 2 is pension age with an income of 30,000: "or" adds it.
    assert eligible(pension_age=True, join="or") == [True, False, True, False, True]
    # Row 4 is not pension age: "and" drops it.
    assert eligible(pension_age=True, join="and") == [True, False, False, False, False]


# --- The published design and its internal comparison ------------------------


@pytest.fixture
def tax_share():
    return load_deferral(DEFAULT_PARAMS_DIR).params


def test_the_tax_share_test_on_the_main_home(households, tax_share):
    # At 1%, homes owe 1,000, 1,500, 3,000, 0 and 1,000. Only owner-occupiers may defer.
    households["land_value"][0] += 50_000  # Company land: more tax, but none to defer.
    households["council_tax"][0] += 500
    households["baseline_net_income"] = np.array([9_999.0, 15_000.0, 20_000.0, 0.0, 0.0])
    result = run_deferral(households, tax_share)
    assert result.swap.rate == pytest.approx(0.01)
    # Row 1 owes exactly 10% of its income, so it isn't above the share.
    assert result.eligible.tolist() == [True, False, True, False, False]
    np.testing.assert_allclose(result.amount_deferred, [0.1, 0, 1_000, 0, 0], atol=1e-9)
    np.testing.assert_allclose(result.tax_due_now, [1_499.9, 1_500, 2_000, 0, 1_000])


def test_this_years_buyers_are_tested_before_their_one_off_stamp_duty(households, tax_share):
    # At 1%, the first three homes owe 1,000, 1,500 and 3,000. Each owner has
    # £12,000 left after stamp duty of £0, £3,000 and £10,000.
    households["baseline_net_income"] = np.full(5, 12_000.0)
    households["main_home_sdlt_in_income"] = np.array([0, 3_000.0, 10_000.0, 0, 0])
    result = run_deferral(households, tax_share)
    # Row 1 owes exactly 10% of the £15,000 it had before, and row 2 can defer
    # what is above 10% of £22,000.
    assert result.eligible.tolist() == [False, False, True, False, False]
    np.testing.assert_allclose(result.amount_deferred, [0, 0, 800, 0, 0], atol=1e-9)
    # A purchase never changes what the household defers.
    households["baseline_net_income"] += households["main_home_sdlt_in_income"]
    households["main_home_sdlt_in_income"] = np.zeros(5)
    np.testing.assert_allclose(
        run_deferral(households, tax_share).amount_deferred, result.amount_deferred
    )


def test_an_income_limit_also_ignores_the_one_off_stamp_duty(households):
    households["baseline_net_income"] = np.full(5, 12_000.0)
    households["main_home_sdlt_in_income"] = np.array([0, 3_000.0, 10_000.0, 0, 0])
    limit = DeferralParams(eligibility=DeferralEligibility(
        owner_occupier=True,
        age_or_income=AgeOrIncomeTest(pension_age=False, income_below=15_000.0)
    ))
    assert run_deferral(households, limit).eligible.tolist() == [True, False, False, False, False]


@pytest.mark.parametrize("income", [0.0, -0.01, -5_000.0])
def test_without_net_income_all_the_tax_on_the_home_can_be_deferred(
    households, tax_share, income
):
    households["baseline_net_income"][2] = income
    households["supplied_home_land"][2] = 200_000
    result = run_deferral(households, tax_share)
    assert result.eligible[2]
    assert result.amount_deferred[2] == pytest.approx(2_000)
    assert result.tax_due_now[2] == pytest.approx(1_000)


def test_home_land_above_direct_land_by_the_engines_rounding_is_accepted(households, tax_share):
    """The engine stores the home in 64 bits and the total that includes it in 32."""
    households["supplied_home_land"][2] = 299_999.99
    for name in ("land_value", "direct_land_value"):
        households[name] = households[name].copy()
        households[name][2] = np.float32(299_999.97)
    assert households["supplied_home_land"][2] > households["direct_land_value"][2]
    households["baseline_net_income"][2] = 0
    result = run_deferral(households, tax_share)
    assert result.amount_deferred[2] == result.tax_due_before_deferral[2]
    assert result.tax_due_now[2] == 0


def test_the_pension_age_file_is_the_comparison_the_code_makes(tax_share):
    path = DEFAULT_PARAMS_DIR / "d13_pension_age" / "deferral.json"
    assert params_from_dict(json.loads(path.read_text())) == pension_age_test(tax_share)


def test_internal_support_counts_each_test_and_both(tax_share):
    households = {
        "weight": np.array([1.0, 2.0, 4.0, 8.0, 16.0, 0.0, 32.0, 64.0]),
        "region": np.array(["R1"] * 6 + ["R2"] * 2),
        # Rows 0 and 1 are clones of one survey household.
        "source_household_id": np.array(["a", "a", "b", "c", "d", "e", "f", "g"]),
        "tenure": np.array(["owner_outright"] * 7 + ["social_rent"]),
        "is_pension_age": np.array([True, True, True, False, False, True, True, True]),
        "council_tax": np.full(8, 1_000.0),
        "land_value": np.full(8, 100_000.0),
        "direct_land_value": np.full(8, 100_000.0),
        # Nobody in R2 has a value for a main home they own.
        "supplied_home_land": np.array([1e5, 1e5, 1e5, 1e5, 0, 1e5, 0, 1e5]),
        # Tax is 1,000. Row 2 is pension age but below the 10% share.
        "baseline_net_income": np.array([6e3, 6e3, 5e4, -10.0, 0.0, 0.0, 0.0, 0.0]),
        "main_home_sdlt_in_income": np.zeros(8),
    }
    assert regions_not_covered(households) == ["R2"]
    great_britain, one, two = deferral_support(households, tax_share)
    assert [each["area_code"] for each in (great_britain, one, two)] == ["K03000001", "R1", "R2"]

    def count(survey, weighted):
        return {"survey_households": survey, "weighted_households": weighted}

    none = count(0, 0.0)
    assert one["tests"] == great_britain["tests"] == {
        "tax_share": {
            "eligible": count(2, 11.0), "deferring": count(2, 11.0),
            "eligible_with_zero_or_negative_income": count(1, 8.0),
            "total_deferred": pytest.approx(3 * 400 + 8 * 1_000),
        },
        "pension_age": {
            "eligible": count(2, 7.0), "deferring": count(1, 3.0),
            "eligible_with_zero_or_negative_income": none,
            "total_deferred": pytest.approx(3 * 400),
        },
        "either_test": {
            "eligible": count(3, 15.0), "deferring": count(2, 11.0),
            "eligible_with_zero_or_negative_income": count(1, 8.0),
            "total_deferred": pytest.approx(3 * 400 + 8 * 1_000),
        },
        "both_tests": {
            "eligible": count(1, 3.0), "deferring": count(1, 3.0),
            "eligible_with_zero_or_negative_income": none,
            "total_deferred": pytest.approx(3 * 400),
        },
    }
    assert one["owner_occupiers_without_home_land"] == count(1, 16.0)
    assert two["owner_occupiers_without_home_land"] == count(1, 32.0)
    assert all(
        test["eligible"] == none and test["total_deferred"] == 0 for test in two["tests"].values()
    )


# --- Phase-in ---------------------------------------------------------------


def test_linear_phase_in(households):
    result = run_phase_in(households, PhaseInParams(years=4))
    np.testing.assert_allclose(result.shares, [0, 0.25, 0.5, 0.75, 1])
    np.testing.assert_allclose(result.net_change[:, 2], [0, -250, -500, -750, -1000])
    np.testing.assert_allclose(result.net_change[:, 3], [0, 100, 200, 300, 400])
    np.testing.assert_allclose(result.payment[0], households["council_tax"])
    np.testing.assert_allclose(result.payment[-1], [1000, 1500, 3000, 0, 1000])
    np.testing.assert_allclose(result.revenue, [10000] * 5)
    np.testing.assert_allclose(result.revenue_change, [0] * 5, atol=1e-6)
    assert result.years.tolist() == [0, 1, 2, 3, 4]


def test_phase_in_on_a_given_schedule_with_an_explicit_rate(households):
    params = PhaseInParams(rate=0.02, years=2, schedule=(0.5, 1.0))
    result = run_phase_in(households, params)
    np.testing.assert_allclose(result.shares, [0, 0.5, 1])
    np.testing.assert_allclose(result.revenue, [10000, 15000, 20000])
    np.testing.assert_allclose(result.revenue_change, [0, 5000, 10000])


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"years": 0}, "at least 1"),
        ({"years": True}, "at least 1"),
        ({"schedule": "quadratic"}, "linear"),
        ({"years": 3, "schedule": (0.5, 0.4, 1.0)}, "never fall"),
        ({"years": 2, "schedule": (0.5, 0.9)}, "must be 1"),
        ({"years": 2, "schedule": (-0.1, 1.0)}, "between 0 and 1"),
        ({"years": 3, "schedule": (0.5, 1.0)}, "one share for each year"),
    ],
)
def test_phase_in_refuses_bad_schedules(kwargs, message):
    with pytest.raises(ValueError, match=message):
        PhaseInParams(**kwargs)


# --- Alternative rates ------------------------------------------------------


def test_alternative_rates(households):
    result = run_alternative_rates(
        households, AlternativeRatesParams(factors=(0.5, 1.0, 2.0))
    )
    np.testing.assert_allclose(result.rates, [0.005, 0.01, 0.02])
    np.testing.assert_allclose(result.revenue, [5000, 10000, 20000])
    np.testing.assert_allclose(result.revenue_change, [-5000, 0, 10000], atol=1e-6)
    np.testing.assert_allclose(result.revenue_relative_to_council_tax, [0.5, 1, 2])
    # Row 2 is the factor of 2: rate 2%, so land value tax doubles.
    np.testing.assert_allclose(result.net_change[2], [-1000, -1500, -4000, 400, -800])
    np.testing.assert_allclose(result.net_change[:, 2], [500, -1000, -4000])


def test_alternative_rates_with_stamp_duty_replaced(households):
    params = AlternativeRatesParams(scenario="council_tax_sdlt_swap", factors=[1.0])
    result = run_alternative_rates(households, params)
    assert result.revenue[0] == pytest.approx(10900.0)
    assert result.revenue_relative_to_council_tax[0] == pytest.approx(1.09)
    assert result.revenue_relative_to_replaced[0] == pytest.approx(1.0)


@pytest.mark.parametrize("scenario", ["council_tax_swap", "council_tax_sdlt_swap"])
def test_zero_council_tax_gives_undefined_revenue_ratios(scenario):
    households = synthetic_threshold_households([1, 2, 0], council_tax=0)
    params = AlternativeRatesParams(scenario=scenario, factors=(0, 1, 2))
    result = run_alternative_rates(households, params)
    assert np.all(np.isnan(result.revenue_relative_to_council_tax))
    if scenario == "council_tax_sdlt_swap":
        np.testing.assert_allclose(result.revenue_relative_to_replaced, params.factors)
    else:
        assert np.all(np.isnan(result.revenue_relative_to_replaced))
        np.testing.assert_array_equal(result.net_change, 0)


def test_alternative_rates_accept_a_numpy_array_of_factors():
    assert AlternativeRatesParams(factors=np.array([1, 2])).factors == (1.0, 2.0)


@pytest.mark.parametrize("factors", [(), (-0.5,), "1.0", (float("nan"),)])
def test_alternative_rates_refuse_bad_factors(factors):
    with pytest.raises(ValueError):
        AlternativeRatesParams(factors=factors)


# --- Parameter dicts --------------------------------------------------------


def test_deferral_amount_share_defaults_to_the_eligibility_share():
    params = params_from_dict(
        {
            "design": "deferral",
            "eligibility": {"tax_above_share_of_income": 0.07},
            "deferred_amount": {"mode": "above_share_of_income"},
        }
    )
    assert params.deferred_amount_share_of_income is None
    assert params.amount_share_of_income == 0.07


@pytest.mark.parametrize(
    "data, message",
    [
        ({"design": "rebate"}, "design must be one of"),
        ({}, "design must be one of"),
        ({"design": "deferral", "rate": -0.01}, "zero or more"),
        (
            {"design": "deferral", "colour": "teal"},
            "unknown deferral parameters: colour",
        ),
        (
            {"design": "deferral", "eligibility": {"owner_occupied": True}},
            "unknown eligibility parameters",
        ),
        (
            {
                "design": "deferral",
                "eligibility": {"age_or_income": {"income_below": True}},
            },
            "number, or null",
        ),
        (
            {"design": "deferral", "eligibility": {"owner_occupier": 1}},
            "true or false",
        ),
        (
            {
                "design": "deferral",
                "deferred_amount": {"mode": "above_share_of_income"},
            },
            "needs deferred_amount.share_of_income",
        ),
        (
            {"design": "deferral", "interest": {"year_one_accrual_fraction": 1.5}},
            "between 0 and 1",
        ),
        (
            {"design": "deferral", "deferred_amount": {"mode": "half"}},
            "mode must be one of",
        ),
        (
            {"design": "phase_in", "schedule": [0.5, 1.0], "years": 3},
            "one share for each year",
        ),
        ({"design": "phase_in", "schedule": "linear", "years": 2.5}, "at least 1"),
        ({"design": "alternative_rates", "factors": 1.5}, "list of numbers"),
        (
            {"design": "alternative_rates", "rate": 0.01},
            "unknown alternative_rates parameters",
        ),
        ({"design": "phase_in", "illustrative": "yes"}, "true or false"),
    ],
)
def test_params_from_dict_refuses_bad_parameters(data, message):
    with pytest.raises(ValueError, match=message):
        params_from_dict(data)


def test_phase_in_schedule_list_sets_the_years():
    params = params_from_dict({"design": "phase_in", "schedule": [0.2, 0.6, 1.0]})
    assert params.years == 3
    np.testing.assert_allclose(params.shares(), [0, 0.2, 0.6, 1.0])


@pytest.mark.parametrize("switch", [None, False])
def test_disabled_switches_and_null_thresholds_turn_every_test_off(switch):
    params = params_from_dict(
        {
            "design": "deferral",
            "eligibility": {
                "owner_occupier": switch,
                "age_or_income": {"pension_age": switch, "income_below": None},
                "tax_above_share_of_income": None,
                "land_value_floor": None,
            },
        }
    )
    assert params.eligibility == DeferralEligibility()
    assert params.eligibility.owner_occupier is False
    assert params.eligibility.age_or_income.pension_age is False
    assert not params.eligibility.age_or_income.enabled


def test_none_disables_the_whole_age_or_income_test_in_python_and_json():
    from_python = DeferralEligibility(age_or_income=None)
    from_json = DeferralEligibility.from_dict({"age_or_income": None})
    assert from_python == from_json == DeferralEligibility()
    assert from_python.age_or_income == AgeOrIncomeTest()
    with pytest.raises(ValueError, match="AgeOrIncomeTest"):
        DeferralEligibility(age_or_income=False)


@pytest.mark.parametrize(
    "eligibility",
    [
        {"land_value_floor": False},
        {"tax_above_share_of_income": False},
        {"age_or_income": {"income_below": False}},
    ],
)
def test_false_does_not_switch_a_threshold_off(eligibility):
    with pytest.raises(ValueError, match="or null to leave it unset"):
        params_from_dict({"design": "deferral", "eligibility": eligibility})


@pytest.mark.parametrize(
    "data, message",
    [
        ({"design": ["deferral"]}, "design must be one of"),
        (
            {"design": "deferral", "scenario": ["council_tax_swap"]},
            "unknown scenario",
        ),
        ({"design": "phase_in", "schedule": 5}, "schedule must be"),
        ({"design": "phase_in", "schedule": None}, "schedule must be"),
        (
            {"design": "deferral", "eligibility": {"age_or_income": {"join": ["or"]}}},
            "join must be one of",
        ),
        ({"design": "deferral", "deferred_amount": {"mode": ["all"]}}, "mode must be"),
        ({"design": "deferral", "rate": ["revenue_neutral"]}, "finite number"),
        ({"design": "deferral", "rate": "flat"}, "finite number"),
        ({"design": "phase_in", "years": "5"}, "at least 1"),
    ],
)
def test_badly_typed_parameters_raise_value_error(data, message):
    with pytest.raises(ValueError, match=message):
        params_from_dict(data)


def test_a_json_integer_too_large_for_a_float_is_refused():
    text = '{"design": "deferral", "eligibility": {"land_value_floor": 1%s}}'
    data = json.loads(text % ("0" * 400))
    with pytest.raises(ValueError, match="finite number"):
        params_from_dict(data)


def test_numpy_scalars_are_accepted_as_parameters():
    test = AgeOrIncomeTest(pension_age=np.bool_(True), income_below=np.int64(20000))
    assert test.pension_age is True
    assert type(test.income_below) is float
    assert test.income_below == 20000.0
    assert DeferralParams(rate=np.float32(0.5)).rate == 0.5
    phase_in = PhaseInParams(years=np.int64(2), schedule=np.array([0.5, 1.0]))
    assert type(phase_in.years) is int
    assert phase_in.schedule == (0.5, 1.0)
    with pytest.raises(ValueError, match="true or false"):
        AgeOrIncomeTest(pension_age=1)


def test_the_amount_share_follows_replaced_eligibility():
    params = DeferralParams(
        eligibility=DeferralEligibility(tax_above_share_of_income=0.05),
        deferred_amount_mode="above_share_of_income",
    )
    changed = dataclasses.replace(
        params,
        eligibility=DeferralEligibility(tax_above_share_of_income=np.float64(0.2)),
    )
    assert changed.amount_share_of_income == 0.2
    with pytest.raises(ValueError, match=r"needs deferred_amount\.share_of_income"):
        dataclasses.replace(params, eligibility=DeferralEligibility())
    explicit = dataclasses.replace(params, deferred_amount_share_of_income=0.1)
    assert explicit.amount_share_of_income == 0.1
    no_test = dataclasses.replace(explicit, eligibility=DeferralEligibility())
    assert no_test.amount_share_of_income == 0.1
