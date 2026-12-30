"""Residential and non-residential SDLT on illustrative synthetic households."""

import numpy as np
import pytest

from uk_land_value_tax.sdlt import (
    check_sdlt_reform,
    drawn_residential_sdlt,
    main_home_sdlt,
    residential_corporate_sdlt,
    residential_sdlt_parameters,
)


class SyntheticDutyRun:
    """Mixed property, lease only and non-liable households, all shareholders."""

    def __init__(self, reformed=False):
        self.revenues = (0 if reformed else 60, 40)
        self.values = {
            "sdlt_liable": [True, True, False],
            "sdlt_on_residential_property_transactions": [0, 0, 0] if reformed else [11, 0, 9],
            "sdlt_on_residential_property_rent": [0, 0, 0] if reformed else [3, 4, 6],
            "sdlt_on_non_residential_property_transactions": [7, 0, 8],
            "sdlt_on_non_residential_property_rent": [2, 0, 3],
            "stamp_duty_land_tax": [9, 0, 0] if reformed else [23, 4, 0],
            "expected_sdlt": [9, 0, 0] if reformed else [23, 4, 0],
            "shareholding": [0.25, 0.25, 0.5],
            "corporate_sdlt": [10, 10, 20] if reformed else [25, 25, 50],
        }

    def calculate(self, variable):
        return np.array(self.values[variable])

    def corporate_sdlt_revenues(self):
        return self.revenues


def test_reform_zeroes_every_residential_bracket_and_only_residential_revenue():
    # test_real_engine checks these against the installed policyengine-uk. A bracket added later would stop a
    # run in check_sdlt_reform if any household still paid tax in it.
    root = "gov.hmrc.stamp_duty"
    expected = {f"{root}.statistics.residential.corporate.revenue": 0}
    for schedule, brackets in [
        ("purchase.main.first.rate", (0, 1)),
        ("purchase.main.subsequent", (0, 1, 2, 3, 4, 5)),
        ("purchase.additional.rate", (0, 1, 2, 3, 4)),
        ("rent", (0, 1)),
    ]:
        for index in brackets:
            expected[f"{root}.residential.{schedule}[{index}].rate"] = 0
    assert residential_sdlt_parameters() == expected


def test_household_liability_mask_does_not_apply_to_shareholders():
    baseline = SyntheticDutyRun()
    reformed = SyntheticDutyRun(reformed=True)
    np.testing.assert_array_equal(drawn_residential_sdlt(baseline), [14, 4, 0])
    np.testing.assert_array_equal(residential_corporate_sdlt(baseline), [15, 15, 30])
    check_sdlt_reform(baseline, reformed, "drawn")


@pytest.mark.parametrize(
    "variable",
    [
        "sdlt_on_residential_property_transactions",
        "sdlt_on_residential_property_rent",
        "sdlt_on_non_residential_property_transactions",
        "sdlt_on_non_residential_property_rent",
        "sdlt_liable",
        "shareholding",
        "expected_sdlt",
        "corporate_sdlt",
    ],
)
def test_any_changed_non_residential_or_remaining_residential_charge_fails(variable):
    reformed = SyntheticDutyRun(reformed=True)
    reformed.values[variable][2] += 1
    with pytest.raises(ValueError, match=variable):
        check_sdlt_reform(SyntheticDutyRun(), reformed, "drawn")


def main_home_run(**changes):
    """A buyer, a buyer with a second home, a first-time buyer and an owner who stays."""
    values = {
        "sdlt_liable": [1, 1, 1, 1],
        "sdlt_on_residential_property_transactions": [100, 170, 40, 0],
        "main_residential_property_purchased": [9, 9, 9, 0],
        "main_residence_value": [9, 9, 9, 9],
        "main_residential_property_purchased_is_first_home": [0, 0, 1, 1],
        "additional_residential_property_purchased": [0, 5, 0, 0],
        "main_residence_sdlt_if_first_purchase": [40, 40, 40, 40],
        "main_residence_sdlt_if_other_purchase": [100, 100, 100, 100],
        "main_residence_purchase_probability": [0.5, 0.5, 0.5, 1],
        "main_residence_first_purchase_share": [0, 0, 1, 0.5],
        "annualised_main_residence_sdlt": [50, 50, 20, 70],
        **changes,
    }
    run = SyntheticDutyRun()
    run.values = values
    run.household_column = values.get
    return run


def split(run):
    everyone = np.ones(4, dtype=bool)
    return main_home_sdlt(run, everyone, everyone, np.ones(4))


def test_the_drawn_main_home_charge_leaves_out_second_homes():
    result = split(main_home_run())
    np.testing.assert_array_equal(result.drawn, [100, 100, 40, 0])
    np.testing.assert_array_equal(result.annualised, [50, 50, 20, 70])
    assert result.totals == {"annualised": 190, "drawn": 240}


@pytest.mark.parametrize("purchases", [[101, 170, 40, 0], [100, 99, 40, 0], [100, 170, 40, 1]])
def test_a_purchase_charge_that_does_not_split_stops_the_run(purchases):
    run = main_home_run(sdlt_on_residential_property_transactions=purchases)
    with pytest.raises(ValueError, match="doesn't split"):
        split(run)


def test_a_price_other_than_the_value_stops_the_run_beside_a_second_home():
    # The second buyer also bought a second home, so the charge alone looks fine.
    with pytest.raises(ValueError, match="must be its value"):
        split(main_home_run(main_residential_property_purchased=[9, 8, 9, 0]))
    # A price where stamp duty doesn't apply makes no difference.
    split(main_home_run(
        main_residential_property_purchased=[9, 9, 9, 7], sdlt_liable=[1, 1, 1, 0]
    ))


def test_the_reform_must_zero_the_annualised_charge():
    baseline, reformed = SyntheticDutyRun(), SyntheticDutyRun(reformed=True)
    reformed.values["annualised_main_residence_sdlt"] = [0, 0, 1]
    check_sdlt_reform(baseline, reformed, "drawn")
    with pytest.raises(ValueError, match="annualised_main_residence_sdlt"):
        check_sdlt_reform(baseline, reformed, "annualised")


@pytest.mark.parametrize("revenues", [(60, 40), (0, 0)])
def test_incorrect_corporate_reform_fails_even_if_the_household_total_looks_right(revenues):
    reformed = SyntheticDutyRun(reformed=True)
    reformed.revenues = revenues
    with pytest.raises(ValueError, match="residential corporate SDLT"):
        check_sdlt_reform(SyntheticDutyRun(), reformed, "drawn")


def test_unexplained_household_and_corporate_charges_cannot_enter_the_rate():
    baseline = SyntheticDutyRun()
    baseline.values["sdlt_on_non_residential_property_rent"][0] += 1
    with pytest.raises(ValueError, match="expected_sdlt"):
        drawn_residential_sdlt(baseline)
    baseline.values["corporate_sdlt"][0] += 1
    with pytest.raises(ValueError, match="corporate_sdlt"):
        residential_corporate_sdlt(baseline)


def test_the_reform_check_needs_a_method():
    with pytest.raises(TypeError, match="method"):
        check_sdlt_reform(SyntheticDutyRun(), SyntheticDutyRun())
