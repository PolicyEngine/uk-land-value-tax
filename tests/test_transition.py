"""Unit tests for the transition designs, on synthetic households only."""

from __future__ import annotations

import numpy as np
import pytest
from synthetic_transition_households import synthetic_small_households

from uk_land_value_tax.transition import (
    AgeOrIncomeTest,
    AlternativeRatesParams,
    DeferralEligibility,
    DeferralParams,
    PhaseInParams,
    build_swap,
    distinct_survey_households,
    params_from_dict,
    revenue_neutral_rate,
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
    swap = build_swap(households)
    assert swap.rate == pytest.approx(0.01)
    assert swap.replaced_revenue == pytest.approx(10000.0)
    assert swap.land_base == pytest.approx(1_000_000.0)
    np.testing.assert_allclose(swap.land_value_tax, [1000, 1500, 3000, 0, 1000])
    np.testing.assert_allclose(swap.net_change, [0, 0, -1000, 400, 200], atol=1e-9)


def test_revenue_neutral_rate_with_stamp_duty(households):
    swap = build_swap(households, replaces="council_tax_and_sdlt")
    assert swap.rate == pytest.approx(0.0109)
    assert swap.replaced_revenue == pytest.approx(10900.0)
    assert swap.council_tax_revenue == pytest.approx(10000.0)
    np.testing.assert_allclose(swap.net_change, [-90, 165, -1270, 400, 210], atol=1e-9)
    assert revenue_neutral_rate(households, "council_tax_and_sdlt") == pytest.approx(
        0.0109
    )


def test_explicit_rate_is_used_as_given(households):
    swap = build_swap(households, rate=0.02)
    assert swap.rate == 0.02
    np.testing.assert_allclose(swap.land_value_tax, [2000, 3000, 6000, 0, 2000])


# --- Validation -------------------------------------------------------------


def test_validator_reports_missing_fields(households):
    del households["land_value"]
    with pytest.raises(ValueError, match="missing fields: land_value"):
        validate_households(households)


def test_validator_needs_stamp_duty_only_when_replacing_it(households):
    del households["sdlt_annualised"]
    validate_households(households, "council_tax")
    with pytest.raises(ValueError, match="sdlt_annualised"):
        validate_households(households, "council_tax_and_sdlt")


@pytest.mark.parametrize(
    "field, value, message",
    [
        ("weight", [1.0, 2.0, 1.0, 1.0], "unequal lengths"),
        ("weight", [1.0, -2.0, 1.0, 1.0, 3.0], "negative"),
        ("land_value", [1.0, np.nan, 1.0, 1.0, 1.0], "non-finite"),
        ("council_tax", [1.0, -1.0, 1.0, 1.0, 1.0], "negative"),
        ("tenure", ["owner_outright"] * 4 + ["houseboat"], "unknown tenure"),
        ("is_pension_age", [0, 1, 2, 0, 0], "boolean"),
        ("household_income", ["a", "b", "c", "d", "e"], "numeric"),
        ("weight", [0.0] * 5, "sum to zero"),
    ],
)
def test_validator_rejects_bad_arrays(households, field, value, message):
    households[field] = np.array(value)
    with pytest.raises(ValueError, match=message):
        validate_households(households)


def test_validator_rejects_empty_arrays(households):
    for name, value in list(households.items()):
        if isinstance(value, np.ndarray):
            households[name] = value[:0]
    with pytest.raises(ValueError, match="empty"):
        validate_households(households)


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
    with pytest.raises(ValueError, match="land base is zero"):
        build_swap(households)


def test_unknown_scenario_is_refused(households):
    with pytest.raises(ValueError, match="replaces must be one of"):
        build_swap(households, replaces="business_rates")


def test_distinct_survey_households_counts_clones_once_and_skips_zero_weight():
    ids = np.array(["a", "a", "b", "c", "c"])
    weight = np.array([1.0, 2.0, 0.0, 1.0, 1.0])
    assert distinct_survey_households(ids, np.ones(5, dtype=bool), weight) == 2
    assert (
        distinct_survey_households(ids, np.array([1, 1, 1, 0, 0], dtype=bool), weight)
        == 1
    )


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
    assert result.internal == {
        "distinct_survey_households": 4,
        "distinct_survey_households_eligible": 2,
        "distinct_survey_households_deferring": 2,
    }
    assert "distinct_survey_households" not in str(sorted(totals))


def test_deferral_with_no_tests_lets_everyone_with_tax_defer_it_all(households):
    result = run_deferral(households, DeferralParams())
    assert result.eligible.tolist() == [True, True, True, False, True]
    np.testing.assert_array_equal(result.tax_due_now, [0, 0, 0, 0, 0])
    assert result.totals["weighted_eligible_households"] == pytest.approx(7.0)
    assert result.totals["first_year_revenue_effect"] == pytest.approx(-10000.0)
    assert result.totals["interest_accrued_year_one"] == 0.0
    # Rows 1 and 2 are clones of one survey household.
    assert result.internal["distinct_survey_households_eligible"] == 3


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
    assert result.internal["distinct_survey_households_deferring"] == 1


def test_deferral_with_stamp_duty_replaced(households):
    params = DeferralParams(
        replaces="council_tax_and_sdlt",
        eligibility=DeferralEligibility(land_value_floor=300000),
    )
    result = run_deferral(households, params)
    assert result.swap.rate == pytest.approx(0.0109)
    assert result.eligible.tolist() == [False, False, True, False, False]
    assert result.totals["first_year_revenue_effect"] == pytest.approx(-3270.0)
    np.testing.assert_allclose(
        result.net_change_first_year, [-90, 165, 2000, 400, 210], atol=1e-9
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
    params = AlternativeRatesParams(replaces="council_tax_and_sdlt", factors=[1.0])
    result = run_alternative_rates(households, params)
    assert result.revenue[0] == pytest.approx(10900.0)
    assert result.revenue_relative_to_council_tax[0] == pytest.approx(1.09)
    assert result.revenue_relative_to_replaced[0] == pytest.approx(1.0)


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
    assert params.deferred_amount_share_of_income == 0.07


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
            "finite number",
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
