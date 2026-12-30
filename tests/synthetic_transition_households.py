"""Synthetic household arrays for the transition design tests.

Every value here is made up to exercise the code; none comes from survey
data or describes any real household or area.
"""

from __future__ import annotations

import numpy as np
from hypothesis import strategies as st

TENURE_VALUES = (
    "owner_outright",
    "owner_mortgage",
    "private_rent",
    "social_rent",
    "other",
)


def synthetic_small_households() -> dict:
    """Five synthetic households with round numbers.

    Weighted council tax is 10,000 and the weighted land base 1,000,000, so
    the revenue-neutral rate is 1%. Rows 1 and 2 are clones of one survey
    household. Row 4 has a negative income.
    """
    return {
        "illustrative": True,
        "weight": np.array([1.0, 2.0, 1.0, 1.0, 3.0]),
        "constituency": np.array(
            ["SYN0001", "SYN0001", "SYN0002", "SYN0002", "SYN0003"]
        ),
        "region": np.array(["SYNTHETIC"] * 5),
        "source_household_id": np.array(
            ["synthetic-1", "synthetic-2", "synthetic-2", "synthetic-3", "synthetic-4"]
        ),
        "baseline_net_income": np.array([15000.0, 60000.0, 30000.0, 10000.0, -500.0]),
        "main_home_sdlt_in_income": np.zeros(5),
        "council_tax": np.array([1000.0, 1500.0, 2000.0, 400.0, 1200.0]),
        "sdlt_annualised": np.array([0.0, 200.0, 0.0, 0.0, 50.0]),
        "residential_corporate_sdlt": np.array([0.0, 100.0, 0.0, 0.0, 50.0]),
        "land_value": np.array([100000.0, 150000.0, 300000.0, 0.0, 100000.0]),
        "direct_land_value": np.array([100000.0, 150000.0, 300000.0, 0.0, 100000.0]),
        "supplied_home_land": np.array([100000.0, 150000.0, 300000.0, 0.0, 100000.0]),
        "head_age": np.array([70, 45, 68, 30, 52]),
        "tenure": np.array(
            [
                "owner_outright",
                "owner_mortgage",
                "owner_outright",
                "private_rent",
                "social_rent",
            ]
        ),
        "is_pension_age": np.array([True, False, True, False, False]),
    }


def synthetic_threshold_households(weights, council_tax=1300, income=26000) -> dict:
    """Illustrative owners whose default tax is exactly 5% of income."""
    n = len(weights)
    return {
        "illustrative": True,
        "weight": np.array(weights, dtype=float),
        "source_household_id": np.array([f"synthetic-{i}" for i in range(n)]),
        "tenure": np.full(n, "owner_outright"),
        "is_pension_age": np.ones(n, dtype=bool),
        "land_value": np.full(n, 100000.0),
        "direct_land_value": np.full(n, 100000.0),
        "supplied_home_land": np.full(n, 100000.0),
        "council_tax": np.full(n, council_tax, dtype=float),
        "baseline_net_income": np.full(n, income, dtype=float),
        "main_home_sdlt_in_income": np.zeros(n),
        "sdlt_annualised": np.full(n, 100.0),
        "residential_corporate_sdlt": np.full(n, 50.0),
    }


_FLOATS = {"allow_nan": False, "allow_infinity": False, "allow_subnormal": False}


def _zero_or(low: float, high: float):
    return st.one_of(st.just(0.0), st.floats(low, high, **_FLOATS))


@st.composite
def synthetic_households(draw, max_size: int = 25) -> dict:
    """Hypothesis strategy for synthetic household arrays.

    Some rows have zero weight or no land, and repeated survey ids stand for
    clones. The directly held share ranges from none to all of the land, and
    the main home's share of that does too.
    The first row always has weight, land and council tax, so the land base
    and council tax revenue are positive.
    """
    n = draw(st.integers(1, max_size))

    def column(elements):
        return draw(st.lists(elements, min_size=n, max_size=n))

    weight = column(_zero_or(0.01, 5000.0))
    land = column(_zero_or(1.0, 3e6))
    council_tax = column(_zero_or(1.0, 8000.0))
    sdlt = column(_zero_or(1.0, 5000.0))
    corporate_sdlt = column(_zero_or(1.0, 5000.0))
    income = column(st.floats(-20000.0, 300000.0, **_FLOATS))
    bought = column(_zero_or(1.0, 50000.0))
    tenure = column(st.sampled_from(TENURE_VALUES))
    pension = column(st.booleans())
    survey_ids = column(st.integers(0, max(0, n - 1)))
    weight[0] = max(weight[0], 1.0)
    land[0] = max(land[0], 1000.0)
    direct_share = np.array(column(st.integers(0, 4))) / 4
    home_share = np.array(column(st.integers(0, 4))) / 4
    council_tax[0] = max(council_tax[0], 100.0)
    return {
        "illustrative": True,
        "weight": np.array(weight, dtype=float),
        "source_household_id": np.array([f"synthetic-{i}" for i in survey_ids]),
        "council_tax": np.array(council_tax, dtype=float),
        "sdlt_annualised": np.array(sdlt, dtype=float),
        "residential_corporate_sdlt": np.array(corporate_sdlt, dtype=float),
        "land_value": np.array(land, dtype=float),
        "direct_land_value": np.array(land, dtype=float) * direct_share,
        "supplied_home_land": np.array(land, dtype=float) * direct_share * home_share,
        "baseline_net_income": np.array(income, dtype=float),
        "main_home_sdlt_in_income": np.array(bought, dtype=float),
        "tenure": np.array(tenure),
        "is_pension_age": np.array(pension, dtype=bool),
    }


def with_weights(households: dict, weight: np.ndarray) -> dict:
    """Copy of the household arrays with new weights."""
    copy = dict(households)
    copy["weight"] = np.asarray(weight, dtype=float)
    return copy
