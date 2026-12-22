import math

import hypothesis.extra.numpy as hnp
import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from uk_land_value_tax.swap import (
    SCENARIOS,
    get_scenario,
    household_change,
    reform_parameters,
    replaced_revenue,
    revenue_neutral_rate,
    revenue_neutral_swap,
)

SETTINGS = settings(max_examples=200, deadline=None)


def finite(low, high):
    return st.floats(
        low, high, allow_nan=False, allow_infinity=False, allow_subnormal=False
    )


@st.composite
def synthetic_households(draw, max_size=40):
    """Illustrative synthetic household arrays with a positive land base."""
    n = draw(st.integers(1, max_size))
    weight = draw(hnp.arrays(np.float64, n, elements=finite(0, 5_000)))
    land = draw(hnp.arrays(np.float64, n, elements=finite(0, 5e6)))
    council_tax = draw(hnp.arrays(np.float64, n, elements=finite(0, 1e4)))
    sdlt = draw(hnp.arrays(np.float64, n, elements=finite(0, 5e4)))
    # Guarantee a positive weighted land base so a finite rate exists.
    weight[0] = max(weight[0], 1.0)
    land[0] = max(land[0], 1.0)
    return {
        "weight": weight,
        "land_value": land,
        "council_tax": council_tax,
        "sdlt_annualised": sdlt,
    }


scenarios = st.sampled_from(sorted(SCENARIOS.values(), key=lambda s: s.key))


@SETTINGS
@given(arrays=synthetic_households(), scenario=scenarios)
def test_swap_is_revenue_neutral(arrays, scenario):
    result = revenue_neutral_swap(arrays, scenario)
    weights = arrays["weight"]
    replaced = replaced_revenue(arrays, scenario)
    revenue = float(np.dot(weights, replaced))
    raised = float(np.dot(weights, result.land_value_tax))
    tolerance = 1e-9 * (2 * revenue + 1)

    assert math.isclose(raised, revenue, rel_tol=1e-9, abs_tol=1e-6)
    assert abs(float(np.dot(weights, result.net_change))) <= tolerance


@SETTINGS
@given(
    arrays=synthetic_households(),
    scenario=scenarios,
    factor=finite(1e-3, 1e3),
)
def test_rate_scales_inversely_with_the_land_base(arrays, scenario, factor):
    replaced = replaced_revenue(arrays, scenario)
    rate = revenue_neutral_rate(replaced, arrays["land_value"], arrays["weight"])
    scaled = revenue_neutral_rate(
        replaced, arrays["land_value"] * factor, arrays["weight"]
    )
    assert math.isclose(scaled, rate / factor, rel_tol=1e-9, abs_tol=1e-300)


@SETTINGS
@given(
    arrays=synthetic_households(),
    scenario=scenarios,
    factor=finite(1e-3, 1e3),
)
def test_rate_is_invariant_to_scaling_all_weights(arrays, scenario, factor):
    replaced = replaced_revenue(arrays, scenario)
    rate = revenue_neutral_rate(replaced, arrays["land_value"], arrays["weight"])
    scaled = revenue_neutral_rate(
        replaced, arrays["land_value"], arrays["weight"] * factor
    )
    assert math.isclose(scaled, rate, rel_tol=1e-9, abs_tol=1e-300)


@SETTINGS
@given(arrays=synthetic_households(), scenario=scenarios)
def test_rate_is_finite_and_non_negative(arrays, scenario):
    result = revenue_neutral_swap(arrays, scenario)
    assert np.isfinite(result.rate)
    assert result.rate >= 0


@SETTINGS
@given(arrays=synthetic_households())
def test_replacing_stamp_duty_too_never_lowers_the_rate(arrays):
    rate_a = revenue_neutral_swap(arrays, SCENARIOS["A"]).rate
    rate_b = revenue_neutral_swap(arrays, SCENARIOS["B"]).rate
    assert rate_b >= rate_a * (1 - 1e-12)


def test_closed_form_matches_a_hand_computed_example():
    arrays = {
        "weight": np.array([1.0, 3.0]),
        "land_value": np.array([100_000.0, 200_000.0]),
        "council_tax": np.array([1_000.0, 2_000.0]),
        "sdlt_annualised": np.array([0.0, 700.0]),
    }
    # A: revenue 1*1000 + 3*2000 = 7000; land 1*1e5 + 3*2e5 = 7e5; rate 1%.
    a = revenue_neutral_swap(arrays, SCENARIOS["A"])
    assert a.rate == pytest.approx(0.01)
    np.testing.assert_allclose(a.land_value_tax, [1_000.0, 2_000.0])
    np.testing.assert_allclose(a.net_change, [0.0, 0.0], atol=1e-9)
    # B: revenue 7000 + 3*700 = 9100; rate 1.3%.
    b = revenue_neutral_swap(arrays, SCENARIOS["B"])
    assert b.rate == pytest.approx(0.013)
    np.testing.assert_allclose(b.net_change, [1_000 - 1_300, 2_700 - 2_600])
    with pytest.raises(ValueError, match="has not been checked"):
        b.scenario_block(2026)
    checked = b.with_modelled_revenue(arrays["weight"], [1300.0, 2600.0])
    assert checked.scenario_block(2026) == {
        "id": "council_tax_sdlt_swap",
        "label": "Land value tax replaces council tax and residential stamp duty land tax",
        "lvt_rate": pytest.approx(0.013),
        "revenue_neutral": True,
        "revenue_relative_gap": 0.0,
        "revenue_relative_tolerance": 1e-6,
        "replaces": ["council_tax", "stamp_duty_land_tax"],
        "year": 2026,
    }


def test_modelled_revenue_requires_exact_zero_for_a_zero_target():
    arrays = {"weight": [1.0], "council_tax": [0.0], "land_value": [10.0]}
    result = revenue_neutral_swap(arrays, SCENARIOS["A"])
    assert result.with_modelled_revenue([1.0], [0.0]).revenue_relative_gap == 0
    with pytest.raises(ValueError, match="does not match"):
        result.with_modelled_revenue([1.0], [1e-12])


def test_separate_corporate_sdlt_only_enters_scenario_b():
    arrays = {
        "weight": [2.0], "land_value": [10.0], "council_tax": [1.0],
        "sdlt_annualised": [0.0], "residential_corporate_sdlt": [3.0],
    }
    assert revenue_neutral_swap(arrays, SCENARIOS["A"]).revenue_replaced == 2.0
    assert revenue_neutral_swap(arrays, SCENARIOS["B"]).revenue_replaced == 8.0


def test_modelled_revenue_allows_float32_rounding_and_rejects_larger_gaps():
    arrays = {"weight": [3.0], "council_tax": [0.1], "land_value": [10.0]}
    result = revenue_neutral_swap(arrays, SCENARIOS["A"])
    rounded = np.array([0.1], dtype=np.float32)
    checked = result.with_modelled_revenue(arrays["weight"], rounded)
    expected = abs(3 * float(rounded[0]) - result.revenue_replaced) / result.revenue_replaced
    assert 0 < checked.revenue_relative_gap == pytest.approx(expected)
    for receipts in [0.0999998, 0.1000002, np.nan, np.inf]:
        with pytest.raises(ValueError):
            result.with_modelled_revenue(arrays["weight"], [receipts])


def test_household_change_is_replaced_tax_minus_rate_times_land():
    np.testing.assert_allclose(
        household_change([500.0, 0.0], [10_000.0, 50_000.0], 0.02),
        [300.0, -1_000.0],
    )


@pytest.mark.parametrize(
    "replaced, land, weights, message",
    [
        ([1.0], [0.0], [1.0], "land base must be positive"),
        ([1.0], [1.0], [0.0], "land base must be positive"),
        ([1.0], [1.0], [-1.0], "weights must be non-negative"),
        ([1.0], [-1.0], [1.0], "land values must be non-negative"),
        ([-5.0], [1.0], [1.0], "replaced revenue must be non-negative"),
        ([1.0, 2.0], [1.0], [1.0], "equal lengths"),
        ([float("nan")], [1.0], [1.0], "finite"),
        ([1e10], [1e-300], [1.0], "no finite rate"),
        ([1e300], [1.0], [1e300], "must be finite"),
        ([1e308, 1e308], [1.0, 1.0], [1.0, 1.0], "must be finite"),
    ],
)
def test_revenue_neutral_rate_refuses_degenerate_inputs(replaced, land, weights, message):
    with pytest.raises(ValueError, match=message):
        revenue_neutral_rate(replaced, land, weights)


def test_reform_parameters_switch_off_each_replaced_tax():
    assert reform_parameters(SCENARIOS["A"], 0.01) == {
        "gov.contrib.abolish_council_tax": True,
        "gov.contrib.ubi_center.land_value_tax.rate": 0.01,
    }
    reform = reform_parameters(SCENARIOS["B"], 0.02)
    assert "gov.hmrc.stamp_duty.abolish" not in reform
    assert reform["gov.contrib.abolish_council_tax"]
    assert reform["gov.contrib.ubi_center.land_value_tax.rate"] == 0.02
    assert reform["gov.hmrc.stamp_duty.statistics.residential.corporate.revenue"] == 0
    assert reform_parameters(SCENARIOS["A"], 0.01, land_variable="household_land_value") == {
        "gov.contrib.abolish_council_tax": True,
        "gov.contrib.ubi_center.land_value_tax.household_rate": 0.01,
    }
    with pytest.raises(ValueError):
        reform_parameters(SCENARIOS["A"], -0.01)
    with pytest.raises(ValueError, match="no land value tax rate parameter"):
        reform_parameters(SCENARIOS["A"], 0.01, land_variable="corporate_land_value")


def test_get_scenario_accepts_key_or_id():
    assert get_scenario("A") is SCENARIOS["A"]
    assert get_scenario("council_tax_sdlt_swap") is SCENARIOS["B"]
    with pytest.raises(KeyError):
        get_scenario("C")
