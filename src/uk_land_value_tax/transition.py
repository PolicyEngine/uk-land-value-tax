"""Transition designs for replacing council tax with a land value tax.

Every design starts from the shared static swap in ``swap.py``. Both scenarios
replace council tax net of council tax reduction. The second also replaces
residential stamp duty land tax paid by households and companies. The tax base
includes land a household owns directly and its share of company land.

Each JSON file under ``params/transition/`` describes one design.

1. Deferral. Eligible households may defer the tax on their main home, or
   the part of it above a share of net income. Company land, second homes and
   other land never count.
2. Phase-in. The swap takes effect over N years, on a linear or a given
   schedule. The design returns each year's household net change.
3. Alternative rates. Each factor scales the revenue-neutral rate. The design
   returns household net changes and revenue relative to the taxes replaced.

The simulate step supplies one dict of equal-length arrays per scenario,
with one entry per household (survey clones included). It excludes Northern
Ireland before solving the swap. ``publish.py`` publishes deferral only.

* The analysis is static. Nobody moves, sells, rebuilds or changes behaviour,
  and land prices do not respond to the tax.
* The full swap sets the rate once. Deferral lowers first-year revenue, and a
  phase-in keeps the same underlying rate every year.
* The model records deferral and accrued interest for year one only. Interest
  increases the deferred balance and stays out of first-year receipts.
* Income is baseline household net income. Net income after the reform already
  has the land value tax taken off, so testing the tax against it would count
  the tax twice. Baseline net income is after council tax, which the swap
  abolishes, so a few more households pass than if it were added back.
* The engine takes the whole stamp duty on a main home bought this year off
  net income. It is a one-off cost, so the income rules add it back
  (``main_home_sdlt_in_income``). It covers England and Northern Ireland. The
  taxes Wales and Scotland charge buyers, and those on second homes, stay off.
* Net income below zero counts as zero in the share-of-income test and in the
  deferred amount. All the tax on the main home is then above the share.
* The land under a main home is ``supplied_home_land``, the value the dataset
  supplies. A home without one can't defer. Nothing is estimated for it.
* Deferral treats amounts within 1e-12 plus 1e-12 times the absolute threshold
  as equal. This keeps rounding in the weighted rate from creating an excess
  when tax equals a share of income.
* Every household that passes the tests defers the full eligible amount.

This module has run only on synthetic data.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import numbers
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np

from .constituency import GREAT_BRITAIN_CODE
from .swap import (
    STAMP_DUTY_LAND_TAX,
    SwapResult,
    SwapScenario,
    get_scenario,
    land_value_tax,
    replaced_revenue,
    revenue_neutral_swap,
    swap_at_rate,
)

TENURES = frozenset(
    {"owner_outright", "owner_mortgage", "private_rent", "social_rent", "other"}
)
OWNER_OCCUPIER_TENURES = frozenset({"owner_outright", "owner_mortgage"})

DEFAULT_SCENARIO = get_scenario("A").id
REVENUE_NEUTRAL = "revenue_neutral"
DESIGNS = ("deferral", "phase_in", "alternative_rates")
DEFERRED_AMOUNT_MODES = ("all", "above_share_of_income")
AGE_INCOME_JOINS = ("or", "and")

# Parameter files live beside the package in a source checkout.
DEFAULT_PARAMS_DIR = Path(__file__).resolve().parents[2] / "params" / "transition"

# Keys a parameter file may carry besides the design's own parameters.
_METADATA_KEYS = frozenset({"design", "illustrative", "description"})

RateSpec = str | float


# ---------------------------------------------------------------------------
# Household arrays
# ---------------------------------------------------------------------------

# Council tax is net of its reduction, so one household's can be below zero.
_NON_NEGATIVE_FIELDS = (
    "weight",
    "sdlt_annualised",
    "residential_corporate_sdlt",
    "land_value",
    "main_home_sdlt_in_income",
)
_FLOAT_FIELDS = (
    *_NON_NEGATIVE_FIELDS, "council_tax", "direct_land_value", "supplied_home_land",
    "baseline_net_income",
)


def _checked_scenario(value: str) -> SwapScenario:
    try:
        return get_scenario(value)
    except (KeyError, TypeError) as exc:
        raise ValueError(f"unknown scenario {value!r}") from exc


def required_fields(scenario: str = DEFAULT_SCENARIO) -> tuple[str, ...]:
    """Household fields the transition designs read for a given scenario."""
    fields = [
        "weight",
        "council_tax",
        "land_value",
        "direct_land_value",
        "supplied_home_land",
        "baseline_net_income",
        "main_home_sdlt_in_income",
        "tenure",
        "is_pension_age",
    ]
    if STAMP_DUTY_LAND_TAX in _checked_scenario(scenario).replaces:
        fields.extend(("sdlt_annualised", "residential_corporate_sdlt"))
    return tuple(fields)


def validate_households(
    households: Mapping[str, Any], scenario: str = DEFAULT_SCENARIO
) -> dict[str, np.ndarray]:
    """Check the household arrays this module needs and return clean copies.

    Raises ``ValueError`` on a missing field, unequal lengths, an empty input,
    a non-finite number, a negative weight, stamp duty or land value, a
    negative weighted total of council tax, direct land above the total,
    main-home land above direct land, an unknown tenure, a non-boolean
    pension-age flag, or a total weight of zero. Council tax is net of its
    reduction, so a household's own amount may be negative. Roundoff at either
    bound on direct and main-home land is clipped to the bound.
    """
    fields = required_fields(scenario)
    missing = [name for name in fields if name not in households]
    if missing:
        raise ValueError(f"household arrays are missing fields: {', '.join(missing)}")

    arrays: dict[str, np.ndarray] = {}
    for name in fields:
        array = np.asarray(households[name])
        if array.ndim != 1:
            raise ValueError(f"household field {name!r} must be one-dimensional")
        arrays[name] = array

    lengths = {name: len(array) for name, array in arrays.items()}
    if len(set(lengths.values())) != 1:
        raise ValueError(f"household arrays have unequal lengths: {lengths}")
    if next(iter(lengths.values())) == 0:
        raise ValueError("household arrays are empty")

    for name in _FLOAT_FIELDS:
        if name not in arrays:
            continue
        try:
            values = arrays[name].astype(float)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"household field {name!r} must be numeric") from exc
        if not np.all(np.isfinite(values)):
            raise ValueError(f"household field {name!r} has non-finite values")
        if name in _NON_NEGATIVE_FIELDS and np.any(values < 0):
            raise ValueError(f"household field {name!r} has negative values")
        arrays[name] = values

    direct, total = arrays["direct_land_value"], arrays["land_value"]
    if np.any(_threshold_difference(direct, 0.0) < 0):
        raise ValueError("direct_land_value has negative values")
    if np.any(_threshold_difference(direct, total) > 0):
        raise ValueError("direct_land_value must not exceed land_value")
    arrays["direct_land_value"] = direct = np.clip(direct, 0.0, total)

    # The engine stores direct land in 32 bits and main-home land in 64, so
    # the home can come out above the total that includes it.
    home = arrays["supplied_home_land"]
    if np.any(home < 0):
        raise ValueError("supplied_home_land has negative values")
    if np.any(home - direct > np.maximum(1e-6, 4 * np.spacing(direct.astype(np.float32)))):
        raise ValueError("supplied_home_land must not exceed direct_land_value")
    arrays["supplied_home_land"] = np.minimum(home, direct)

    if float(np.sum(arrays["weight"])) <= 0:
        raise ValueError("household weights sum to zero")
    if math.fsum(arrays["weight"] * arrays["council_tax"]) < 0:
        raise ValueError("the weighted total of 'council_tax' is negative")

    tenure = arrays["tenure"].astype(str)
    unknown = sorted(set(tenure.tolist()) - TENURES)
    if unknown:
        raise ValueError(f"unknown tenure values: {', '.join(unknown)}")
    arrays["tenure"] = tenure

    pension = arrays["is_pension_age"]
    if pension.dtype != bool:
        if not np.all(np.isin(pension, (0, 1))):
            raise ValueError("household field 'is_pension_age' must be boolean")
        pension = pension.astype(bool)
    arrays["is_pension_age"] = pension

    return arrays


def _weighted_sum(values: np.ndarray, weight: np.ndarray) -> float:
    return float(np.sum(values * weight))


def _design_inputs(
    households: Mapping[str, Any], scenario: str, rate: RateSpec = REVENUE_NEUTRAL
) -> tuple[dict[str, np.ndarray], SwapResult, np.ndarray]:
    """Use the pipeline's swap and apply any standalone rate override."""
    arrays = validate_households(households, scenario)
    selected = get_scenario(scenario)
    swap = (
        revenue_neutral_swap(arrays, selected)
        if isinstance(rate, str)
        else swap_at_rate(arrays, selected, rate)
    )
    return arrays, swap, replaced_revenue(arrays, selected)


# ---------------------------------------------------------------------------
# Parameter parsing helpers
# ---------------------------------------------------------------------------


def _is_boolean(value: Any) -> bool:
    return isinstance(value, (bool, np.bool_))


def _is_number(value: Any) -> bool:
    # numbers.Real covers Python ints and floats and numpy integer and float
    # scalars; booleans are refused even though Python counts them as ints.
    return isinstance(value, numbers.Real) and not _is_boolean(value)


def _finite_number(value: Any, name: str) -> float:
    if _is_number(value):
        try:
            number = float(value)
        except OverflowError:
            # An integer too large for a float, such as a JSON 1e400 written out.
            number = math.inf
        if math.isfinite(number):
            return number
    raise ValueError(f"{name} must be a finite number, got {value!r}")


def _non_negative_number(value: Any, name: str) -> float:
    number = _finite_number(value, name)
    if number < 0:
        raise ValueError(f"{name} must be zero or more, got {value!r}")
    return number


def _optional(value: Any, name: str, parse) -> float | None:
    """A number that may be left unset; ``None`` (JSON ``null``) leaves it unset."""
    if value is None:
        return None
    if _is_boolean(value):
        raise ValueError(
            f"{name} must be a number, or null to leave it unset, got {value!r}"
        )
    return parse(value, name)


def _boolean(value: Any, name: str) -> bool:
    if not _is_boolean(value):
        raise ValueError(f"{name} must be true or false, got {value!r}")
    return bool(value)


def _switch(value: Any, name: str) -> bool:
    """A yes-or-no eligibility test; ``None`` (JSON ``null``) switches it off."""
    return False if value is None else _boolean(value, name)


def _rate_spec(value: Any) -> RateSpec:
    if isinstance(value, str) and value == REVENUE_NEUTRAL:
        return REVENUE_NEUTRAL
    return _non_negative_number(value, "rate")


def _choice(value: Any, choices: Sequence[str], name: str) -> str:
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f"{name} must be one of {tuple(choices)}, got {value!r}")
    return value


def _mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object, got {value!r}")
    return value


def _reject_unknown(
    data: Mapping[str, Any], allowed: set[str] | frozenset[str], where: str
) -> None:
    unknown = sorted(set(data) - set(allowed))
    if unknown:
        raise ValueError(f"unknown {where} parameters: {', '.join(unknown)}")


# ---------------------------------------------------------------------------
# Design 1: deferral
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AgeOrIncomeTest:
    """Pension age, income below a threshold, or both.

    The test is on when ``pension_age`` is true or ``income_below`` is set.
    ``pension_age`` is switched off by ``False`` or ``None``, and
    ``income_below`` by ``None``. With ``join="or"`` a household passes if any
    enabled part passes; with ``join="and"`` it must pass every enabled part.
    So once one part is on, enabling the other widens the test under ``"or"``
    (it can add households) and narrows it under ``"and"``. Annual baseline
    net income must be strictly below the threshold.
    """

    pension_age: bool = False
    income_below: float | None = None
    join: str = "or"

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "pension_age",
            _switch(self.pension_age, "age_or_income.pension_age"),
        )
        object.__setattr__(
            self,
            "income_below",
            _optional(self.income_below, "age_or_income.income_below", _finite_number),
        )
        _choice(self.join, AGE_INCOME_JOINS, "age_or_income.join")

    @property
    def enabled(self) -> bool:
        return self.pension_age or self.income_below is not None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> AgeOrIncomeTest:
        if data is None:
            return cls()
        data = _mapping(data, "age_or_income")
        _reject_unknown(data, {"pension_age", "income_below", "join"}, "age_or_income")
        return cls(
            pension_age=data.get("pension_age"),
            income_below=data.get("income_below"),
            join=data.get("join", "or"),
        )


@dataclass(frozen=True)
class DeferralEligibility:
    """Eligibility tests for deferral; a household must pass every enabled test.

    * ``owner_occupier``: tenure is ``owner_outright`` or ``owner_mortgage``.
    * ``age_or_income``: ``None`` gives a disabled :class:`AgeOrIncomeTest`.
    * ``tax_above_share_of_income``: first-year land value tax on the main
      home is strictly above this share of net income (negative income counts
      as zero); tax exactly equal to the share fails.
    * ``land_value_floor``: the land value of the main home meets or exceeds
      the floor.

    ``None`` switches any test off; the yes-or-no tests (``owner_occupier``
    and ``age_or_income.pension_age``) are also switched off by ``False``.
    With every test off, every household with tax to pay on its main home is
    eligible. A household with only other land has nothing to defer.
    """

    owner_occupier: bool = False
    age_or_income: AgeOrIncomeTest | None = None
    tax_above_share_of_income: float | None = None
    land_value_floor: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "owner_occupier",
            _switch(self.owner_occupier, "eligibility.owner_occupier"),
        )
        if self.age_or_income is None:
            object.__setattr__(self, "age_or_income", AgeOrIncomeTest())
        elif not isinstance(self.age_or_income, AgeOrIncomeTest):
            raise ValueError(
                "eligibility.age_or_income must be an AgeOrIncomeTest or None"
            )
        object.__setattr__(
            self,
            "tax_above_share_of_income",
            _optional(
                self.tax_above_share_of_income,
                "eligibility.tax_above_share_of_income",
                _non_negative_number,
            ),
        )
        object.__setattr__(
            self,
            "land_value_floor",
            _optional(
                self.land_value_floor,
                "eligibility.land_value_floor",
                _non_negative_number,
            ),
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> DeferralEligibility:
        if data is None:
            return cls()
        data = _mapping(data, "eligibility")
        _reject_unknown(
            data,
            {
                "owner_occupier",
                "age_or_income",
                "tax_above_share_of_income",
                "land_value_floor",
            },
            "eligibility",
        )
        return cls(
            owner_occupier=data.get("owner_occupier"),
            age_or_income=AgeOrIncomeTest.from_dict(data.get("age_or_income")),
            tax_above_share_of_income=data.get("tax_above_share_of_income"),
            land_value_floor=data.get("land_value_floor"),
        )


@dataclass(frozen=True)
class DeferralParams:
    """Parameters for the deferral design.

    * ``deferred_amount_mode``: ``"all"`` defers the tax on the main home.
      ``"above_share_of_income"`` defers the part of that tax above a share of
      net income. That share is
      ``deferred_amount_share_of_income`` when it is set; when it is ``None``
      it is the eligibility test's ``tax_above_share_of_income``, and one of
      the two must be set. :attr:`amount_share_of_income` gives the share in
      use. It is looked up each time it is read, so a copy made with
      ``dataclasses.replace`` and new eligibility follows the new test.
    * ``annual_interest_rate``: interest charged on deferred sums.
    * ``year_one_accrual_fraction``: the part of a year over which year-one
      deferred sums accrue interest before the year ends. 1 treats every sum
      as deferred from the first day of the year; 0.5 treats sums as falling
      due evenly through the year. Interest is recorded for year one only.
    """

    scenario: str = DEFAULT_SCENARIO
    rate: RateSpec = REVENUE_NEUTRAL
    eligibility: DeferralEligibility = field(default_factory=DeferralEligibility)
    deferred_amount_mode: str = "all"
    deferred_amount_share_of_income: float | None = None
    annual_interest_rate: float = 0.0
    year_one_accrual_fraction: float = 0.5

    def __post_init__(self) -> None:
        object.__setattr__(self, "scenario", _checked_scenario(self.scenario).id)
        object.__setattr__(self, "rate", _rate_spec(self.rate))
        if not isinstance(self.eligibility, DeferralEligibility):
            raise ValueError("eligibility must be a DeferralEligibility")
        _choice(
            self.deferred_amount_mode, DEFERRED_AMOUNT_MODES, "deferred_amount.mode"
        )
        object.__setattr__(
            self,
            "deferred_amount_share_of_income",
            _optional(
                self.deferred_amount_share_of_income,
                "deferred_amount.share_of_income",
                _non_negative_number,
            ),
        )
        if (
            self.deferred_amount_mode == "above_share_of_income"
            and self.amount_share_of_income is None
        ):
            raise ValueError(
                "deferred_amount.mode 'above_share_of_income' needs "
                "deferred_amount.share_of_income or the "
                "eligibility.tax_above_share_of_income test"
            )
        object.__setattr__(
            self,
            "annual_interest_rate",
            _non_negative_number(self.annual_interest_rate, "interest.annual_rate"),
        )
        fraction = _finite_number(
            self.year_one_accrual_fraction, "interest.year_one_accrual_fraction"
        )
        if not 0 <= fraction <= 1:
            raise ValueError(
                "interest.year_one_accrual_fraction must be between 0 and 1"
            )
        object.__setattr__(self, "year_one_accrual_fraction", fraction)

    @property
    def amount_share_of_income(self) -> float | None:
        """The share of income kept as tax due now under ``above_share_of_income``."""
        if self.deferred_amount_share_of_income is not None:
            return self.deferred_amount_share_of_income
        return self.eligibility.tax_above_share_of_income

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DeferralParams:
        data = _mapping(data, "deferral parameters")
        _reject_unknown(
            data,
            _METADATA_KEYS
            | {"scenario", "rate", "eligibility", "deferred_amount", "interest"},
            "deferral",
        )
        amount = _mapping(data.get("deferred_amount", {}), "deferred_amount")
        _reject_unknown(amount, {"mode", "share_of_income"}, "deferred_amount")
        interest = _mapping(data.get("interest", {}), "interest")
        _reject_unknown(
            interest, {"annual_rate", "year_one_accrual_fraction"}, "interest"
        )
        return cls(
            scenario=data.get("scenario", DEFAULT_SCENARIO),
            rate=data.get("rate", REVENUE_NEUTRAL),
            eligibility=DeferralEligibility.from_dict(data.get("eligibility")),
            deferred_amount_mode=amount.get("mode", "all"),
            deferred_amount_share_of_income=amount.get("share_of_income"),
            annual_interest_rate=interest.get("annual_rate", 0.0),
            year_one_accrual_fraction=interest.get("year_one_accrual_fraction", 0.5),
        )


@dataclass(frozen=True)
class DeferralResult:
    """Per-household arrays and weighted totals for deferral.

    * ``eligible``: passes every test and owes tax on the main home. It may
      still have nothing above the share of income to defer.
    * ``tax_due_before_deferral``: first-year land value tax under the swap.
    * ``tax_due_now``: what the household pays in year one after deferral.
    * ``amount_deferred``: ``tax_due_before_deferral - tax_due_now``.
    * ``interest_year_one``: interest accrued on the deferred sum by the end
      of year one (added to the household's deferred balance, not paid).
    * ``net_change_first_year``: tax replaced minus ``tax_due_now``. This is
      the cash saving in year one: above zero means paying less than before
      the swap. The household still owes ``amount_deferred``.

    ``totals`` holds weighted totals for internal analysis.
    """

    params: DeferralParams
    swap: SwapResult
    eligible: np.ndarray
    tax_due_before_deferral: np.ndarray
    tax_due_now: np.ndarray
    amount_deferred: np.ndarray
    interest_year_one: np.ndarray
    net_change_first_year: np.ndarray
    totals: dict[str, float]


def _threshold_difference(
    values: np.ndarray, threshold: float | np.ndarray
) -> np.ndarray:
    """Return signed distances from the threshold, treating roundoff as a tie."""
    tied = np.isclose(values, threshold, rtol=1e-12, atol=1e-12)
    return np.where(tied, 0.0, values - threshold)


def income_before_purchase(households: Mapping[str, Any]) -> np.ndarray:
    """The income that deferral's rules use.

    Net income before the swap, and before the one-off stamp duty on a main
    home bought this year. It can be below zero.
    """
    return np.asarray(households["baseline_net_income"], dtype=float) + np.asarray(
        households["main_home_sdlt_in_income"], dtype=float
    )


def deferral_eligibility(
    households: Mapping[str, Any],
    eligibility: DeferralEligibility,
    home_tax: np.ndarray,
) -> np.ndarray:
    """Households that pass every enabled test and owe tax on their main home.

    Each test is monotone in its threshold: raising ``income_below`` never
    removes a household, and raising ``tax_above_share_of_income`` or
    ``land_value_floor`` never adds one. Switching a whole test on, from off,
    never adds a household. Within the age-or-income test, enabling a second
    part (pension age alongside an income threshold, or the reverse) widens
    the test under ``join="or"``, so it can add households, and narrows it
    under ``join="and"``.
    """
    home_tax = np.asarray(home_tax, dtype=float)
    eligible = _threshold_difference(home_tax, 0.0) > 0

    if eligibility.owner_occupier:
        eligible &= np.isin(
            np.asarray(households["tenure"]).astype(str), list(OWNER_OCCUPIER_TENURES)
        )

    test = eligibility.age_or_income
    if test is not None and test.enabled:
        parts = []
        if test.pension_age:
            parts.append(np.asarray(households["is_pension_age"], dtype=bool))
        if test.income_below is not None:
            income = income_before_purchase(households)
            parts.append(_threshold_difference(income, test.income_below) < 0)
        combine = np.logical_or if test.join == "or" else np.logical_and
        passed = parts[0]
        for part in parts[1:]:
            passed = combine(passed, part)
        eligible &= passed

    if eligibility.tax_above_share_of_income is not None:
        income = np.maximum(income_before_purchase(households), 0.0)
        threshold = eligibility.tax_above_share_of_income * income
        eligible &= _threshold_difference(home_tax, threshold) > 0

    if eligibility.land_value_floor is not None:
        land = np.asarray(households["supplied_home_land"], dtype=float)
        eligible &= _threshold_difference(land, eligibility.land_value_floor) >= 0

    return eligible


def run_deferral(
    households: Mapping[str, Any], params: DeferralParams
) -> DeferralResult:
    """Model first-year deferral for eligible households."""
    arrays, swap, replaced = _design_inputs(households, params.scenario, params.rate)
    tax = swap.land_value_tax
    home_tax = land_value_tax(arrays["supplied_home_land"], swap.rate)
    eligible = deferral_eligibility(arrays, params.eligibility, home_tax)

    if params.deferred_amount_mode == "all":
        home_tax_now = np.where(eligible, 0.0, home_tax)
    else:
        kept = params.amount_share_of_income * np.maximum(income_before_purchase(arrays), 0.0)
        above_share = _threshold_difference(home_tax, kept) > 0
        home_tax_now = np.where(eligible & above_share, kept, home_tax)
    deferred = home_tax - home_tax_now
    # Add the tax due on other land. Taking the deferred amount off the whole
    # tax would lose precision on a payment near zero.
    tax_now = np.where(deferred > 0, (tax - home_tax) + home_tax_now, tax)
    interest = deferred * params.annual_interest_rate * params.year_one_accrual_fraction

    weight = arrays["weight"]
    deferring = deferred > 0
    total_deferred = _weighted_sum(deferred, weight)
    total_interest = _weighted_sum(interest, weight)
    totals = {
        "rate": swap.rate,
        "weighted_households": float(np.sum(weight)),
        "weighted_eligible_households": _weighted_sum(eligible.astype(float), weight),
        "weighted_deferring_households": _weighted_sum(deferring.astype(float), weight),
        "revenue_replaced": swap.revenue_replaced,
        "land_value_tax_before_deferral": _weighted_sum(tax, weight),
        "land_value_tax_collected_year_one": _weighted_sum(tax_now, weight),
        "total_deferred": total_deferred,
        "first_year_revenue_effect": -total_deferred,
        "interest_accrued_year_one": total_interest,
        "deferred_balance_end_of_year_one": total_deferred + total_interest,
    }
    return DeferralResult(
        params=params,
        swap=swap,
        eligible=eligible,
        tax_due_before_deferral=tax,
        tax_due_now=tax_now,
        amount_deferred=deferred,
        interest_year_one=interest,
        net_change_first_year=replaced - tax_now,
        totals=totals,
    )


# ---------------------------------------------------------------------------
# Design 2: phase-in
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PhaseInParams:
    """Parameters for phasing council tax out and the land value tax in.

    In year t a household pays ``(1 - s_t)`` of the tax replaced plus ``s_t``
    of its full land value tax, so its net change is ``s_t`` times its full
    swap net change. ``s_0 = 0`` (the baseline) and ``s_N = 1`` (the full swap).

    ``schedule`` is ``"linear"`` (``s_t = t / years``) or a list of ``years``
    shares for years 1 to N that never fall, lie in [0, 1] and end at 1.
    """

    scenario: str = DEFAULT_SCENARIO
    rate: RateSpec = REVENUE_NEUTRAL
    years: int = 5
    schedule: str | tuple[float, ...] = "linear"

    def __post_init__(self) -> None:
        object.__setattr__(self, "scenario", _checked_scenario(self.scenario).id)
        object.__setattr__(self, "rate", _rate_spec(self.rate))
        if (
            _is_boolean(self.years)
            or not isinstance(self.years, numbers.Integral)
            or self.years < 1
        ):
            raise ValueError(
                f"years must be a whole number of at least 1, got {self.years!r}"
            )
        object.__setattr__(self, "years", int(self.years))
        schedule = self.schedule
        if isinstance(schedule, str):
            if schedule != "linear":
                raise ValueError(
                    f"schedule must be 'linear' or a list of shares, got {schedule!r}"
                )
            return
        if isinstance(schedule, np.ndarray):
            schedule = schedule.tolist()
        if isinstance(schedule, (bytes, bytearray)) or not isinstance(
            schedule, Sequence
        ):
            raise ValueError(
                f"schedule must be 'linear' or a list of shares, got {schedule!r}"
            )
        shares = tuple(_finite_number(value, "schedule share") for value in schedule)
        if len(shares) != self.years:
            raise ValueError(
                f"schedule has {len(shares)} shares but years is {self.years}; "
                "give one share for each year from 1 to N"
            )
        if any(not 0 <= value <= 1 for value in shares):
            raise ValueError("schedule shares must lie between 0 and 1")
        if any(later < earlier for earlier, later in itertools.pairwise(shares)):
            raise ValueError(
                "schedule shares must never fall from one year to the next"
            )
        if shares[-1] != 1:
            raise ValueError("the last schedule share must be 1, the full swap")
        object.__setattr__(self, "schedule", shares)

    def shares(self) -> np.ndarray:
        """Shares of the full swap for years 0 to N (``s_0 = 0``, ``s_N = 1``)."""
        if isinstance(self.schedule, str):
            return np.arange(self.years + 1, dtype=float) / self.years
        return np.array((0.0, *self.schedule), dtype=float)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PhaseInParams:
        data = _mapping(data, "phase_in parameters")
        _reject_unknown(
            data, _METADATA_KEYS | {"scenario", "rate", "years", "schedule"}, "phase_in"
        )
        schedule = data.get("schedule", "linear")
        if isinstance(schedule, list):
            schedule = tuple(schedule)
            years = data.get("years", len(schedule))
        else:
            years = data.get("years", 5)
        return cls(
            scenario=data.get("scenario", DEFAULT_SCENARIO),
            rate=data.get("rate", REVENUE_NEUTRAL),
            years=years,
            schedule=schedule,
        )


@dataclass(frozen=True)
class PhaseInResult:
    """Year-by-year results of a phase-in.

    ``net_change`` and ``payment`` have one row per year from 0 to N and one
    column per household. ``revenue`` is weighted annual revenue from
    council tax (and stamp duty, where replaced) plus land value tax in each
    year, and ``revenue_change`` is that minus the baseline revenue replaced.
    """

    params: PhaseInParams
    swap: SwapResult
    years: np.ndarray
    shares: np.ndarray
    net_change: np.ndarray
    payment: np.ndarray
    revenue: np.ndarray
    revenue_change: np.ndarray


def run_phase_in(households: Mapping[str, Any], params: PhaseInParams) -> PhaseInResult:
    """Model each year of a phase-in from council tax to land value tax."""
    arrays, swap, replaced = _design_inputs(households, params.scenario, params.rate)
    shares = params.shares()
    # s_t x full change is exactly 0 at s = 0, exactly the full change at s = 1,
    # and monotone in s for every household.
    net_change = shares[:, None] * swap.net_change[None, :]
    payment = replaced[None, :] - net_change
    revenue = np.sum(payment * arrays["weight"][None, :], axis=1)
    return PhaseInResult(
        params=params,
        swap=swap,
        years=np.arange(params.years + 1),
        shares=shares,
        net_change=net_change,
        payment=payment,
        revenue=revenue,
        revenue_change=revenue - swap.revenue_replaced,
    )


# ---------------------------------------------------------------------------
# Design 3: alternative rates
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AlternativeRatesParams:
    """Factors that scale the revenue-neutral rate (1 is the revenue-neutral swap)."""

    scenario: str = DEFAULT_SCENARIO
    factors: tuple[float, ...] = (1.0,)

    def __post_init__(self) -> None:
        object.__setattr__(self, "scenario", _checked_scenario(self.scenario).id)
        values = self.factors
        if isinstance(values, np.ndarray):
            values = values.tolist()
        if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
            raise ValueError("factors must be a list of numbers")
        factors = tuple(_non_negative_number(value, "factor") for value in values)
        if not factors:
            raise ValueError("factors must name at least one factor")
        object.__setattr__(self, "factors", factors)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AlternativeRatesParams:
        data = _mapping(data, "alternative_rates parameters")
        _reject_unknown(
            data, _METADATA_KEYS | {"scenario", "factors"}, "alternative_rates"
        )
        factors = data.get("factors", [1.0])
        if not isinstance(factors, list):
            raise ValueError("factors must be a list of numbers")
        return cls(
            scenario=data.get("scenario", DEFAULT_SCENARIO), factors=tuple(factors)
        )


@dataclass(frozen=True)
class AlternativeRatesResult:
    """Results for each factor, in the order the factors were given.

    ``land_value_tax`` and ``net_change`` have one row per factor and one
    column per household. ``revenue_relative_to_council_tax`` divides weighted
    land value tax revenue by weighted council tax revenue (net of council tax
    reduction); ``revenue_relative_to_replaced`` divides it by all revenue
    replaced, which differs only when stamp duty is replaced too. Ratios are
    NaN when their denominator is zero.
    """

    params: AlternativeRatesParams
    swap: SwapResult
    factors: np.ndarray
    rates: np.ndarray
    land_value_tax: np.ndarray
    net_change: np.ndarray
    revenue: np.ndarray
    revenue_change: np.ndarray
    revenue_relative_to_council_tax: np.ndarray
    revenue_relative_to_replaced: np.ndarray


def _ratio(numerator: np.ndarray, denominator: float) -> np.ndarray:
    if denominator == 0:
        return np.full_like(numerator, np.nan, dtype=float)
    return numerator / denominator


def run_alternative_rates(
    households: Mapping[str, Any], params: AlternativeRatesParams
) -> AlternativeRatesResult:
    """Scale the revenue-neutral rate by each factor and report the results."""
    arrays, swap, replaced = _design_inputs(households, params.scenario)
    factors = np.array(params.factors, dtype=float)
    rates = factors * swap.rate
    land_value_tax = rates[:, None] * arrays["land_value"][None, :]
    net_change = replaced[None, :] - land_value_tax
    revenue = np.sum(land_value_tax * arrays["weight"][None, :], axis=1)
    return AlternativeRatesResult(
        params=params,
        swap=swap,
        factors=factors,
        rates=rates,
        land_value_tax=land_value_tax,
        net_change=net_change,
        revenue=revenue,
        revenue_change=revenue - swap.revenue_replaced,
        revenue_relative_to_council_tax=_ratio(
            revenue, _weighted_sum(arrays["council_tax"], arrays["weight"])
        ),
        revenue_relative_to_replaced=_ratio(revenue, swap.revenue_replaced),
    )


# ---------------------------------------------------------------------------
# Parameter files
# ---------------------------------------------------------------------------

DesignParams = DeferralParams | PhaseInParams | AlternativeRatesParams
DesignResult = DeferralResult | PhaseInResult | AlternativeRatesResult

_PARAM_CLASSES = {
    "deferral": DeferralParams,
    "phase_in": PhaseInParams,
    "alternative_rates": AlternativeRatesParams,
}


def params_from_dict(data: Mapping[str, Any]) -> DesignParams:
    """Parse a parameter dict; its ``design`` key picks the design."""
    data = _mapping(data, "parameters")
    design = data.get("design")
    if not isinstance(design, str) or design not in _PARAM_CLASSES:
        raise ValueError(f"design must be one of {DESIGNS}, got {design!r}")
    if "illustrative" in data:
        _boolean(data["illustrative"], "illustrative")
    if "description" in data and not isinstance(data["description"], str):
        raise ValueError("description must be text")
    return _PARAM_CLASSES[design].from_dict(data)


def load_params(path: str | Path) -> DesignParams:
    """Read and parse one JSON parameter file."""
    with Path(path).open(encoding="utf-8") as handle:
        return params_from_dict(json.load(handle))


def run_design(households: Mapping[str, Any], params: DesignParams) -> DesignResult:
    """Run whichever design the parameters describe."""
    if isinstance(params, DeferralParams):
        return run_deferral(households, params)
    if isinstance(params, PhaseInParams):
        return run_phase_in(households, params)
    if isinstance(params, AlternativeRatesParams):
        return run_alternative_rates(households, params)
    raise TypeError(f"unknown parameter type {type(params).__name__}")


def run_from_file(households: Mapping[str, Any], path: str | Path) -> DesignResult:
    """Load a parameter file and run its design on the household arrays."""
    return run_design(households, load_params(path))


@dataclass(frozen=True)
class DeferralFile:
    """A deferral design, with the file it came from."""

    params: DeferralParams
    contents: dict[str, Any]
    sha256: str

    def run(self, households: Mapping[str, Any]) -> DeferralResult:
        return run_deferral(households, self.params)


def load_deferral(directory: str | Path) -> DeferralFile:
    """Read the one deferral file in a folder, checking any other designs.

    Only one design can be published: owner-occupiers defer the part of the
    tax on their main home above a share of net income, under the council tax
    swap. A second design beside it, such as the pension age test, would show
    by subtraction the amount deferred by the few households that only one of
    them covers.
    """
    found = []
    for path in sorted(Path(directory).glob("*.json")):
        raw = path.read_bytes()
        data = json.loads(raw)
        params = params_from_dict(data)
        if isinstance(params, DeferralParams):
            found.append(DeferralFile(params, data, hashlib.sha256(raw).hexdigest()))
    if len(found) != 1:
        raise ValueError(f"{directory} needs exactly one deferral file, found {len(found)}")
    params = found[0].params
    if params.rate != REVENUE_NEUTRAL:
        raise ValueError("published deferral uses the revenue-neutral rate")
    if params.scenario != DEFAULT_SCENARIO:
        raise ValueError(f"published deferral covers {DEFAULT_SCENARIO} only")
    share = params.eligibility.tax_above_share_of_income
    tax_share_test = DeferralEligibility(owner_occupier=True, tax_above_share_of_income=share)
    if (
        share is None
        or params.eligibility != tax_share_test
        or params.deferred_amount_mode != "above_share_of_income"
        or params.amount_share_of_income != share
    ):
        raise ValueError(
            "published deferral is the tax share test alone: owner-occupiers defer the part "
            "of the tax above that share. Other designs, such as pension age, stay internal"
        )
    return found[0]


# ---------------------------------------------------------------------------
# Internal comparison of the two deferral tests
# ---------------------------------------------------------------------------


def pension_age_test(params: DeferralParams) -> DeferralParams:
    """The pension age test, with the same rule for how much is deferred."""
    return replace(
        params,
        eligibility=DeferralEligibility(
            owner_occupier=True, age_or_income=AgeOrIncomeTest(pension_age=True)
        ),
        deferred_amount_share_of_income=params.amount_share_of_income,
    )


def _covered_owners(households: Mapping[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """Owner-occupiers with weight, and which of them have main-home land."""
    owners = np.isin(
        np.asarray(households["tenure"]).astype(str), list(OWNER_OCCUPIER_TENURES)
    ) & (np.asarray(households["weight"]) > 0)
    return owners, owners & (np.asarray(households["supplied_home_land"]) > 0)


def regions_not_covered(households: Mapping[str, Any]) -> list[str]:
    """Regions where no owner-occupier has a main-home land value to defer tax on."""
    regions = np.asarray(households["region"]).astype(str)
    _, covered = _covered_owners(households)
    held = np.asarray(households["weight"]) > 0
    return sorted(set(regions[held]) - set(regions[covered]))


def check_home_land(households: Mapping[str, Any]) -> list[str]:
    """``regions_not_covered``, which can't be every region."""
    not_covered = regions_not_covered(households)
    regions = np.asarray(households["region"]).astype(str)
    if set(not_covered) == set(regions[np.asarray(households["weight"]) > 0]):
        raise ValueError("no main home has a land value, so nobody can defer")
    return not_covered


def deferral_support(households: Mapping[str, Any], params: DeferralParams) -> list[dict]:
    """How many households each test covers and how much they defer, by region.

    For internal use only: these counts have no disclosure checks. Survey
    households count once however many clones they have. ``either_test`` equals
    the two tests added together, less ``both_tests``.
    """
    share, pension = (
        run_deferral(households, each) for each in (params, pension_age_test(params))
    )
    amounts = share.amount_deferred, pension.amount_deferred
    tests = {
        "tax_share": (share.eligible, amounts[0]),
        "pension_age": (pension.eligible, amounts[1]),
        "either_test": (share.eligible | pension.eligible, np.maximum(*amounts)),
        "both_tests": (share.eligible & pension.eligible, np.minimum(*amounts)),
    }
    weight = np.asarray(households["weight"], dtype=float)
    sources = np.asarray(households["source_household_id"]).astype(str)
    regions = np.asarray(households["region"]).astype(str)
    zero_income = income_before_purchase(households) <= 0
    owners, covered = _covered_owners(households)

    def count(chosen):
        return {
            "survey_households": len(set(sources[chosen & (weight > 0)])),
            "weighted_households": float(weight[chosen].sum()),
        }

    everywhere = [(GREAT_BRITAIN_CODE, np.ones(len(weight), dtype=bool))]
    return [
        {
            "area_code": code,
            # Either not supplied, or supplied as zero: the arrays don't say which.
            "owner_occupiers_without_home_land": count(here & owners & ~covered),
            "tests": {
                name: {
                    "eligible": count(here & eligible),
                    "deferring": count(here & (amount > 0)),
                    "eligible_with_zero_or_negative_income": count(here & eligible & zero_income),
                    "total_deferred": _weighted_sum(amount[here], weight[here]),
                }
                for name, (eligible, amount) in tests.items()
            },
        }
        for code, here in everywhere + [(code, regions == code) for code in sorted(set(regions))]
    ]
