"""Residential and non-residential SDLT on illustrative synthetic households."""

import numpy as np
import pytest

from uk_land_value_tax.sdlt import (
    check_sdlt_reform,
    residential_corporate_sdlt,
    residential_sdlt_parameters,
    sdlt_annualised,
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
    # The brackets policyengine-uk 3.11.1 has. A bracket added later would stop a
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
    np.testing.assert_array_equal(sdlt_annualised(baseline), [14, 4, 0])
    np.testing.assert_array_equal(residential_corporate_sdlt(baseline), [15, 15, 30])
    check_sdlt_reform(baseline, reformed)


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
        check_sdlt_reform(SyntheticDutyRun(), reformed)


@pytest.mark.parametrize("revenues", [(60, 40), (0, 0)])
def test_incorrect_corporate_reform_fails_even_if_the_household_total_looks_right(revenues):
    reformed = SyntheticDutyRun(reformed=True)
    reformed.revenues = revenues
    with pytest.raises(ValueError, match="residential corporate SDLT"):
        check_sdlt_reform(SyntheticDutyRun(), reformed)


def test_unexplained_household_and_corporate_charges_cannot_enter_the_rate():
    baseline = SyntheticDutyRun()
    baseline.values["sdlt_on_non_residential_property_rent"][0] += 1
    with pytest.raises(ValueError, match="expected_sdlt"):
        sdlt_annualised(baseline)
    baseline.values["corporate_sdlt"][0] += 1
    with pytest.raises(ValueError, match="corporate_sdlt"):
        residential_corporate_sdlt(baseline)
