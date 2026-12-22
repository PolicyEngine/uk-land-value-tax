"""Valuation-basis and capitalisation sensitivities for the land value tax swap.

The main analysis is static: it shows who pays more and who pays less at
current ownership and current prices when a flat land value tax replaces
council tax (scenario ``"A"``) or council tax plus stamp duty land tax
(scenario ``"B"``). This module tests how much the distribution of gains and
losses depends on two of that analysis's choices:

1. **Valuation basis.** Tax the annual rental value of land instead of its
   capital value. Rental value is land value times a yield: the region's
   yield for land the household owns directly, and one national yield for
   land it holds through companies, which could be anywhere.
2. **Capitalisation.** A share ``theta`` of the tax's present value falls
   into land prices, so the tax base shrinks and the revenue-neutral rate
   has to rise.

Neither sensitivity models behaviour. Nobody moves, sells, builds or changes
what they consume; council tax and stamp duty are the amounts already
recorded for each household; rents and prices do not change except through
the capitalisation formula below. Each sensitivity re-solves the
revenue-neutral rate and returns per-household arrays (tax due, net change
and, for capitalisation, the one-off change in land wealth) that the
constituency aggregator can tabulate like any other.

Inputs follow the shared household-array contract: a dict of equal-length
numpy arrays, one entry per household (clones included), with at least
``weight``, ``land_value`` and ``council_tax``, and ``sdlt_annualised`` and
``residential_corporate_sdlt`` for scenario ``"B"``. Regional parameters also
need ``region`` and ``direct_land_value``; the rest of ``land_value`` is land
held through companies. ``council_tax`` is net of
council tax reduction, so it is negative where the reduction exceeds the bill.
:func:`validate_household_arrays` checks only the fields this module uses.

``REGION_CODES`` and the taxes each scenario replaces repeat small pieces of
the simulation (``constituency.MODEL_REGION_CODES`` and
``swap.replaced_revenue``). Import them from there once both are on one
branch.

Nothing here reads data or writes files. Parameter files under
``params/sensitivities/`` hold synthetic or illustrative values only, and the
loaders refuse files marked illustrative unless the caller asks for them.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from numbers import Real
from pathlib import Path

import numpy as np

SCENARIOS: dict[str, tuple[str, ...]] = {
    "A": ("council_tax",),
    "B": ("council_tax", "sdlt_annualised", "residential_corporate_sdlt"),
}
"""Revenue each scenario replaces: the household fields summed per household."""

CORPORATE_SDLT = "residential_corporate_sdlt"
"""Residential stamp duty paid by companies, split between their shareholders.
Scenario B needs it unless the caller passes ``allow_missing_corporate_sdlt``."""

NUMERIC_FIELDS = frozenset(
    {
        "weight",
        "land_value",
        "direct_land_value",
        "council_tax",
        "sdlt_annualised",
        CORPORATE_SDLT,
    }
)
SIGNED_FIELDS = frozenset({"council_tax"})
TEXT_FIELDS = frozenset({"region"})

REGION_CODES = {
    "NORTH_EAST": "E12000001",
    "NORTH_WEST": "E12000002",
    "YORKSHIRE": "E12000003",
    "EAST_MIDLANDS": "E12000004",
    "WEST_MIDLANDS": "E12000005",
    "EAST_OF_ENGLAND": "E12000006",
    "LONDON": "E12000007",
    "SOUTH_EAST": "E12000008",
    "SOUTH_WEST": "E12000009",
    "WALES": "W92000004",
    "SCOTLAND": "S92000003",
    "NORTHERN_IRELAND": "N92000002",
}
"""policyengine-uk region names and their ONS codes. Household arrays and
regional parameters may use either."""

_REGION_NAMES = {code: name for name, code in REGION_CODES.items()}

DEFAULT_ZERO_BAND = 1.0
"""Net changes within plus or minus this many pounds a year count as no change."""

MAX_CONTRACTION = 0.9
"""Largest contraction modulus the capitalisation solver accepts (see
:func:`solve_capitalised_rate`)."""

LAND_RTOL = 1e-6
"""Direct and total land may differ by this share of the total and still count
as equal. The simulation's 32-bit floats round each of them."""

PAYMENT_ROUNDOFF = 1e-12
"""Rounding allowed in a calculated payment, as a share of it. The solver
magnifies the rounding in the weighted totals as the contraction modulus nears
``MAX_CONTRACTION``, so a count of operations is not enough. In 20,000
synthetic regional cases of up to 1,000 households the largest error was below
2e-14 of the payment. Larger samples add rounding slowly, because NumPy sums
pairwise."""

MAX_ANNUAL_RATE = 1.0
"""Yields and discount rates are annual fractions. Values above 1 are refused
as a likely percentage typed in place of a fraction."""

_SOURCE_DIR = Path(__file__).resolve().parent.parent
PARAMS_DIR = _SOURCE_DIR.parent / "params" / "sensitivities"
SYNTHETIC_RENTAL_YIELDS_PATH = PARAMS_DIR / "rental_yields.synthetic.json"
ILLUSTRATIVE_CAPITALISATION_PATH = PARAMS_DIR / "capitalisation.illustrative.json"


class SensitivityInputError(ValueError):
    """Household arrays or parameters this module cannot use."""


class CapitalisationDomainError(ValueError):
    """Capitalisation parameters outside the range where the solver is proven."""


def _above_threshold(
    value: float | np.ndarray,
    threshold: float | np.ndarray,
    roundoff: float | np.ndarray = 0.0,
) -> bool | np.ndarray:
    """Compare ranks, band edges and the contraction limit with one rounding rule.

    A value ties the threshold when their absolute difference is at most
    1e-12 + 1e-12 * abs(threshold). Only differences above that margin count
    as strictly greater. Negate both operands to test the lower band edge.
    For calculated net changes, add the payment roundoff estimated in
    ``compare_net_changes`` for each operand.
    """
    return value - threshold > 1e-12 + 1e-12 * abs(threshold) + roundoff


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


def replaced_fields(
    arrays: Mapping[str, object],
    scenario: str,
    *,
    allow_missing_corporate_sdlt: bool = False,
) -> tuple[str, ...]:
    """The household fields that make up the revenue ``scenario`` replaces.

    Scenario B includes ``residential_corporate_sdlt``. If the arrays lack it,
    the run stops unless ``allow_missing_corporate_sdlt=True``, because the
    rate would otherwise be too low with no warning.
    """
    if scenario not in SCENARIOS:
        raise SensitivityInputError(
            f"unknown scenario {scenario!r}; expected one of {sorted(SCENARIOS)}"
        )
    fields = SCENARIOS[scenario]
    if CORPORATE_SDLT in fields and CORPORATE_SDLT not in arrays:
        if allow_missing_corporate_sdlt is not True:
            raise SensitivityInputError(
                f"scenario {scenario} replaces {CORPORATE_SDLT}, which the household "
                "arrays lack; pass allow_missing_corporate_sdlt=True to leave it out"
            )
        fields = tuple(field for field in fields if field != CORPORATE_SDLT)
    return fields


def validate_household_arrays(
    arrays: Mapping[str, object], fields: Sequence[str]
) -> dict[str, np.ndarray]:
    """Check and convert the household fields this module uses.

    Each field must be present and one-dimensional, all fields must have the
    same non-zero length, numeric fields must be finite and, except for
    ``council_tax``, non-negative, and ``region`` must hold strings. Weights must not sum to zero. Returns
    float64 arrays for numeric fields and an object array of ``str`` for
    ``region``; fields not named are ignored.
    """
    if not isinstance(arrays, Mapping):
        raise SensitivityInputError("household arrays must be a mapping of field to array")
    missing = [field for field in fields if field not in arrays]
    if missing:
        raise SensitivityInputError(f"household arrays lack fields: {missing}")

    out: dict[str, np.ndarray] = {}
    length: int | None = None
    for field in fields:
        raw = np.asarray(arrays[field])
        if raw.ndim != 1:
            raise SensitivityInputError(f"{field} must be one-dimensional")
        if length is None:
            length = raw.shape[0]
        elif raw.shape[0] != length:
            raise SensitivityInputError(
                f"{field} has {raw.shape[0]} entries; expected {length}"
            )
        if field in TEXT_FIELDS:
            values = raw.astype(object)
            if not all(isinstance(value, str) for value in values):
                raise SensitivityInputError(f"{field} must hold strings")
            out[field] = values
            continue
        if field not in NUMERIC_FIELDS:
            raise SensitivityInputError(f"field {field!r} is not used by this module")
        if raw.dtype == bool or not np.issubdtype(raw.dtype, np.number):
            raise SensitivityInputError(f"{field} must be numeric")
        values = raw.astype(np.float64)
        if not np.all(np.isfinite(values)):
            raise SensitivityInputError(f"{field} must be finite")
        if field not in SIGNED_FIELDS and np.any(values < 0):
            raise SensitivityInputError(f"{field} must be non-negative")
        out[field] = values

    if not length:
        raise SensitivityInputError("household arrays must have at least one household")
    if "weight" in out and not out["weight"].sum() > 0:
        raise SensitivityInputError("weights must not all be zero")
    return out


def replaced_revenue(
    validated: Mapping[str, np.ndarray], fields: Sequence[str]
) -> np.ndarray:
    """Per-household revenue the land value tax replaces: the sum of ``fields``."""
    total = np.zeros_like(validated["weight"])
    for field in fields:
        total = total + validated[field]
    return total


def _region_lookup(
    regions: np.ndarray, values: Mapping[str, float], label: str
) -> np.ndarray:
    """Each household's value, matching region names and ONS codes to each other."""
    by_name: dict[str, float] = {}
    for region, value in values.items():
        name = _REGION_NAMES.get(region, region)
        if name in by_name:
            raise SensitivityInputError(f"two {label} values for region {name}")
        by_name[name] = float(value)
    names = [_REGION_NAMES.get(region, region) for region in regions]
    missing = sorted(set(names) - set(by_name))
    if missing:
        raise SensitivityInputError(f"no {label} for regions: {missing}")
    return np.array([by_name[name] for name in names], dtype=np.float64)


def _company_land(data: Mapping[str, np.ndarray]) -> np.ndarray:
    """Land each household holds through companies: total less direct land."""
    land, direct = data["land_value"], data["direct_land_value"]
    company = land - direct
    if np.any(company < -LAND_RTOL * land):
        raise SensitivityInputError("direct_land_value must not exceed land_value")
    return np.where(company > LAND_RTOL * land, company, 0.0)


def _need_company_value(value: object, company_land: np.ndarray, name: str) -> None:
    if value is None and np.any(company_land > 0):
        raise SensitivityInputError(
            f"some land is held through companies; pass one national {name} for it"
        )


# ---------------------------------------------------------------------------
# Revenue-neutral swap on any base
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SwapResult:
    """A revenue-neutral swap on one tax base.

    ``rate`` applies to ``base`` (land capital value, or annual land rental
    value). Per-household arrays: ``base``, ``tax`` (rate times base),
    ``replaced`` (the council tax, and stamp duty in scenario B, no longer
    paid) and ``net_change`` (replaced minus tax; positive means better off).
    ``revenue`` is the weighted total replaced, which the tax raises exactly.
    ``replaced_taxes`` names the household fields in ``replaced``.
    ``illustrative`` says whether the parameters are placeholders rather than
    estimates; None means the caller didn't say. The capital basis has no
    parameters, so it is False there. It says nothing about the households.
    """

    basis: str
    scenario: str
    replaced_taxes: tuple[str, ...]
    rate: float
    revenue: float
    base: np.ndarray
    tax: np.ndarray
    replaced: np.ndarray
    net_change: np.ndarray
    illustrative: bool | None = False


def revenue_neutral_rate(
    weights: np.ndarray, base: np.ndarray, replaced: np.ndarray
) -> tuple[float, float]:
    """Return ``(rate, revenue)`` with ``rate = sum(w * replaced) / sum(w * base)``.

    The rate raises the replaced revenue exactly from the given base. It
    refuses a base that sums to zero, since no flat rate on it raises
    anything, and a negative revenue total. Single households may have
    negative ``replaced``.
    """
    # Contiguous sums use NumPy's pairwise reduction. The comparison margin
    # below accounts for the depth of these two sums.
    revenue = float(np.sum(weights * replaced))
    base_total = float(np.sum(weights * base))
    if not base_total > 0:
        raise SensitivityInputError("the weighted tax base must be positive")
    if revenue < 0:
        raise SensitivityInputError("the weighted revenue replaced must not be negative")
    return revenue / base_total, revenue


def _swap(
    basis: str,
    scenario: str,
    replaced_taxes: tuple[str, ...],
    weights: np.ndarray,
    base: np.ndarray,
    replaced: np.ndarray,
) -> SwapResult:
    rate, revenue = revenue_neutral_rate(weights, base, replaced)
    tax = rate * base
    return SwapResult(
        basis=basis,
        scenario=scenario,
        replaced_taxes=replaced_taxes,
        rate=rate,
        revenue=revenue,
        base=base,
        tax=tax,
        replaced=replaced,
        net_change=replaced - tax,
    )


def capital_basis_swap(
    arrays: Mapping[str, object],
    scenario: str = "A",
    *,
    allow_missing_corporate_sdlt: bool = False,
) -> SwapResult:
    """The static swap: a flat annual rate on land capital value.

    This is the main analysis's own calculation, repeated here so the
    sensitivities compare against it without importing the pipeline.
    """
    taxes = replaced_fields(
        arrays, scenario, allow_missing_corporate_sdlt=allow_missing_corporate_sdlt
    )
    data = validate_household_arrays(arrays, ("weight", "land_value", *taxes))
    return _swap(
        "capital",
        scenario,
        taxes,
        data["weight"],
        data["land_value"],
        replaced_revenue(data, taxes),
    )


# ---------------------------------------------------------------------------
# Valuation basis: annual rental value
# ---------------------------------------------------------------------------


def _is_real_number(value: object) -> bool:
    """Accept Python and NumPy real scalars, excluding booleans."""
    return isinstance(value, Real) and not isinstance(value, (bool, np.bool_))


def validate_yields(yields: Mapping[str, float]) -> dict[str, float]:
    """Check regional yields: finite, above zero and at most 1 (annual fractions)."""
    if not isinstance(yields, Mapping) or not yields:
        raise SensitivityInputError("yields must be a non-empty mapping of region to yield")
    checked: dict[str, float] = {}
    for region, value in yields.items():
        if not isinstance(region, str):
            raise SensitivityInputError("yield keys must be region names or codes")
        checked[region] = _check_yield(value, region)
    return checked


def _check_yield(value: object, place: str) -> float:
    if not _is_real_number(value):
        raise SensitivityInputError(f"yield for {place} must be a number")
    number = float(value)
    if not math.isfinite(number) or not 0 < number <= MAX_ANNUAL_RATE:
        raise SensitivityInputError(
            f"yield for {place} must be in (0, {MAX_ANNUAL_RATE}]; got {value}"
        )
    return number


def rental_basis_swap(
    arrays: Mapping[str, object],
    yields: Mapping[str, float],
    scenario: str = "A",
    *,
    company_yield: float | None = None,
    illustrative: bool | None = None,
    allow_missing_corporate_sdlt: bool = False,
) -> SwapResult:
    """A flat annual rate on land rental value instead of capital value.

    Assumptions: a household's directly owned land has its region's yield,
    including any that lies in another region. Land it holds through companies
    has the national ``company_yield``, because where a shareholder lives says
    nothing about where the company's land is. ``company_yield`` is needed
    whenever there is such land. The rate is re-solved so the rental base
    raises the same revenue as the static swap. The rate is a share of annual
    rental value and is not comparable in size to the capital-value rate.

    With the same yield in every region and for company land the rental tax is the capital tax
    rescaled, so each household's tax and net change equal the static swap's.
    Differences come only from yields that vary between regions: a region
    with a high yield carries more of the tax than under the capital basis.
    """
    taxes = replaced_fields(
        arrays, scenario, allow_missing_corporate_sdlt=allow_missing_corporate_sdlt
    )
    data = validate_household_arrays(
        arrays, ("weight", "land_value", *taxes, "region", "direct_land_value")
    )
    household_yield = _region_lookup(data["region"], validate_yields(yields), "yield")
    land, company = data["land_value"], _company_land(data)
    _need_company_value(company_yield, company, "company_yield")
    if company_yield is None:
        company_yield = household_yield[0]
    company_yield = _check_yield(company_yield, "company land")
    base = (land - company) * household_yield + company * company_yield
    replaced = replaced_revenue(data, taxes)
    one_yield = np.all(household_yield == household_yield[0]) and (
        company_yield == household_yield[0] or not np.any(company)
    )
    if one_yield:
        # The common yield cancels out. Keep static payments bit for bit.
        static = _swap("capital", scenario, taxes, data["weight"], land, replaced)
        return replace(
            static,
            basis="rental",
            base=base,
            rate=static.rate / float(household_yield[0]),
            illustrative=illustrative,
        )
    swap = _swap("rental", scenario, taxes, data["weight"], base, replaced)
    return replace(swap, illustrative=illustrative)


def _read_parameter_file(
    path: Path | str | None, example: Path, allow_illustrative: bool
) -> dict:
    if path is None:
        if _SOURCE_DIR.name != "src" or not example.is_file():
            raise SensitivityInputError(
                "provide an explicit parameter path outside a source checkout"
            )
        path = example
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise SensitivityInputError(f"{path} must hold a JSON object")
    flagged = payload.get("illustrative")
    if not isinstance(flagged, bool):
        raise SensitivityInputError(f"{path} must say whether it is illustrative")
    if flagged and allow_illustrative is not True:
        raise SensitivityInputError(
            f"{path} holds illustrative values; pass allow_illustrative=True "
            "only for tests and examples"
        )
    return payload


def load_rental_yields(
    path: Path | str | None = None, *, allow_illustrative: bool = False
) -> dict[str, object]:
    """Read regional yields and the company land yield from a parameter file.

    The file is a JSON object with ``illustrative`` (bool), ``yields``
    (region name or code to annual yield) and ``company_yield`` (one national
    yield for land held through companies). The result has the same three keys,
    so ``compare_valuation_bases(arrays, **load_rental_yields(path))`` passes
    everything on. Files marked illustrative load only with
    ``allow_illustrative=True``, so synthetic test values cannot reach a real
    run by default. Outside a source checkout, pass an explicit path.
    """
    payload = _read_parameter_file(
        path, SYNTHETIC_RENTAL_YIELDS_PATH, allow_illustrative
    )
    return {
        "illustrative": payload["illustrative"],
        "yields": validate_yields(payload.get("yields", {})),
        "company_yield": _check_yield(payload.get("company_yield"), "company land"),
    }


def load_capitalisation_params(
    path: Path | str | None = None,
    *,
    allow_illustrative: bool = False,
) -> dict[str, object]:
    """Read a capitalisation parameter file: ``discount_rate`` and ``theta_grid``.

    Values are checked against the solver's domain except the contraction
    bound, which depends on the data. Outside a source checkout, pass an
    explicit path. Illustrative files require ``allow_illustrative=True``.
    """
    payload = _read_parameter_file(
        path, ILLUSTRATIVE_CAPITALISATION_PATH, allow_illustrative
    )
    discount_rate = _check_discount_rate(payload.get("discount_rate"))
    grid = payload.get("theta_grid")
    if not isinstance(grid, list) or not grid:
        raise SensitivityInputError(f"{path} needs a non-empty theta_grid list")
    thetas = [_check_theta(value) for value in grid]
    return {
        "illustrative": payload["illustrative"],
        "discount_rate": discount_rate,
        "theta_grid": thetas,
    }


# ---------------------------------------------------------------------------
# Comparing two sets of net changes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NetChangeComparison:
    """How each household's net change moves from one result to another.

    ``shift`` is ``net_b - net_a`` per household. Summary measures, all
    weighted by household weight:

    - ``rank_correlation``: Spearman correlation of the two net changes
      (NaN when either is constant, since ranks then carry no order);
    - ``share_sign_flipped``: share of households that gain under one and
      lose under the other, where gaining and losing mean a net change beyond
      plus or minus ``zero_band`` pounds a year;
    - ``share_gain_to_loss`` and ``share_loss_to_gain``: the two directions;
    - ``mean_absolute_shift``: weighted mean of ``abs(shift)``.

    These are computed for whatever arrays a caller passes. Results on real
    data are outputs of a run, not committed files.
    """

    shift: np.ndarray
    rank_correlation: float
    share_sign_flipped: float
    share_gain_to_loss: float
    share_loss_to_gain: float
    mean_absolute_shift: float
    zero_band: float


def _as_checked_vector(values: object, name: str, length: int | None = None) -> np.ndarray:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1 or array.shape[0] == 0:
        raise SensitivityInputError(f"{name} must be a non-empty one-dimensional array")
    if length is not None and array.shape[0] != length:
        raise SensitivityInputError(f"{name} has {array.shape[0]} entries; expected {length}")
    if not np.all(np.isfinite(array)):
        raise SensitivityInputError(f"{name} must be finite")
    return array


def _checked_weights(weights: object, length: int) -> np.ndarray:
    w = _as_checked_vector(weights, "weights", length)
    if np.any(w < 0) or not w.sum() > 0:
        raise SensitivityInputError("weights must be non-negative and not all zero")
    return w


def weighted_rank(values: object, weights: object) -> np.ndarray:
    """Weighted mid-ranks: weight of lower values plus half the weight of ties.

    Each group starts at its smallest value. Compare all candidates to that
    value using the rounding margin in ``_above_threshold``, so row order
    cannot affect membership and successive near-ties cannot extend a group.

    With whole-number weights this is the ordinary average rank of the data
    with each row repeated ``weight`` times, less one half, so correlations
    of these ranks match Spearman's on the repeated data.
    """
    v = _as_checked_vector(values, "values")
    w = _checked_weights(weights, v.shape[0])
    return _midranks(v, w, np.zeros_like(v))


def _midranks(v: np.ndarray, w: np.ndarray, roundoff: np.ndarray) -> np.ndarray:
    unique, inverse = np.unique(v, return_inverse=True)
    # Screen gaps in bulk. A gap wider than even the largest possible
    # margin always starts a group. Check smaller gaps against the anchor.
    gaps = _above_threshold(unique[1:], unique[:-1], 2 * roundoff.max())
    groups = inverse
    if not gaps.all():
        errors = np.zeros_like(unique)
        np.maximum.at(errors, inverse, roundoff)
        starts = np.r_[True, gaps]
        anchor = 0
        for i in np.flatnonzero(~starts):
            if starts[i - 1]:
                anchor = i - 1
            starts[i] = _above_threshold(
                unique[i], unique[anchor], errors[i] + errors[anchor]
            )
        groups = (np.cumsum(starts) - 1)[inverse]
    group_weight = np.bincount(groups, weights=w)
    below = np.cumsum(group_weight) - group_weight
    return (below + group_weight / 2.0)[groups]


def weighted_correlation(x: object, y: object, weights: object) -> float:
    """Weighted Pearson correlation; NaN when either variable has no variance."""
    a = _as_checked_vector(x, "x")
    b = _as_checked_vector(y, "y", a.shape[0])
    w = _checked_weights(weights, a.shape[0])
    counted = w > 0
    # Test constancy directly: rounding in the weighted mean can leave a
    # constant variable with a tiny positive variance.
    if np.ptp(a[counted]) == 0 or np.ptp(b[counted]) == 0:
        return math.nan
    total = w.sum()
    da = a - np.dot(w, a) / total
    db = b - np.dot(w, b) / total
    var_a = float(np.dot(w, da * da))
    var_b = float(np.dot(w, db * db))
    if var_a <= 0 or var_b <= 0:
        return math.nan
    corr = float(np.dot(w, da * db)) / (math.sqrt(var_a) * math.sqrt(var_b))
    return min(1.0, max(-1.0, corr))


def weighted_rank_correlation(x: object, y: object, weights: object) -> float:
    """Weighted Spearman correlation: the weighted correlation of weighted ranks."""
    a = _as_checked_vector(x, "x")
    b = _as_checked_vector(y, "y", a.shape[0])
    w = _checked_weights(weights, a.shape[0])
    return _rank_correlation(a, b, w, np.zeros_like(a), np.zeros_like(b))


def _rank_correlation(
    a: np.ndarray,
    b: np.ndarray,
    w: np.ndarray,
    error_a: np.ndarray,
    error_b: np.ndarray,
) -> float:
    # Zero-weight rows must not anchor ties. Rank in shares of total weight
    # so that changing the weight unit cannot overflow or underflow moments.
    counted = w > 0
    w = w[counted] / w.sum()
    return weighted_correlation(
        _midranks(a[counted], w, error_a[counted]),
        _midranks(b[counted], w, error_b[counted]),
        w,
    )


def compare_net_changes(
    net_a: object,
    net_b: object,
    weights: object,
    zero_band: float = DEFAULT_ZERO_BAND,
    *,
    replaced: object | None = None,
) -> NetChangeComparison:
    """Compare net changes, counting ties at either band edge as unchanged.

    The rounding rule in ``_above_threshold`` applies to ranks and signs only.
    Reported shifts use the original amounts. When both swaps replace the
    same revenue, pass its household amounts as ``replaced``. Subtracting a
    large payment can leave a small change with payment-sized rounding error.
    Allow ``PAYMENT_ROUNDOFF`` of each payment for it. Direct comparisons
    have no such addition.
    """
    a = _as_checked_vector(net_a, "net_a")
    b = _as_checked_vector(net_b, "net_b", a.shape[0])
    w = _checked_weights(weights, a.shape[0])
    if not _is_real_number(zero_band) or not math.isfinite(zero_band) or zero_band < 0:
        raise SensitivityInputError("zero_band must be finite and non-negative")
    zero_band = float(zero_band)
    if replaced is None:
        error_a = error_b = np.zeros_like(a)
    else:
        amounts = _as_checked_vector(replaced, "replaced", a.size)
        error_a = PAYMENT_ROUNDOFF * np.abs(amounts - a)
        error_b = PAYMENT_ROUNDOFF * np.abs(amounts - b)
    total = w.sum()
    gain_a = _above_threshold(a, zero_band, error_a)
    loss_a = _above_threshold(-a, zero_band, error_a)
    gain_b = _above_threshold(b, zero_band, error_b)
    loss_b = _above_threshold(-b, zero_band, error_b)
    gain_to_loss = float(np.dot(w, gain_a & loss_b)) / total
    loss_to_gain = float(np.dot(w, loss_a & gain_b)) / total
    shift = b - a
    return NetChangeComparison(
        shift=shift,
        rank_correlation=_rank_correlation(a, b, w, error_a, error_b),
        share_sign_flipped=gain_to_loss + loss_to_gain,
        share_gain_to_loss=gain_to_loss,
        share_loss_to_gain=loss_to_gain,
        mean_absolute_shift=float(np.dot(w, np.abs(shift))) / total,
        zero_band=float(zero_band),
    )


@dataclass(frozen=True)
class BasisComparison:
    """The capital and rental swaps for the same households, and how they differ."""

    capital: SwapResult
    rental: SwapResult
    comparison: NetChangeComparison


def compare_valuation_bases(
    arrays: Mapping[str, object],
    yields: Mapping[str, float],
    scenario: str = "A",
    zero_band: float = DEFAULT_ZERO_BAND,
    *,
    company_yield: float | None = None,
    illustrative: bool | None = None,
    allow_missing_corporate_sdlt: bool = False,
) -> BasisComparison:
    """Run both bases and compare net changes (capital first, rental second)."""
    options = {"allow_missing_corporate_sdlt": allow_missing_corporate_sdlt}
    capital = capital_basis_swap(arrays, scenario, **options)
    rental = rental_basis_swap(
        arrays,
        yields,
        scenario,
        company_yield=company_yield,
        illustrative=illustrative,
        **options,
    )
    weights = np.asarray(arrays["weight"], dtype=np.float64)
    return BasisComparison(
        capital=capital,
        rental=rental,
        comparison=compare_net_changes(
            capital.net_change,
            rental.net_change,
            weights,
            zero_band,
            replaced=capital.replaced,
        ),
    )


# ---------------------------------------------------------------------------
# Capitalisation
# ---------------------------------------------------------------------------


def _check_theta(value: object) -> float:
    if not _is_real_number(value):
        raise CapitalisationDomainError(f"theta must be a number; got {value!r}")
    theta = float(value)
    if not math.isfinite(theta) or not 0.0 <= theta <= 1.0:
        raise CapitalisationDomainError(f"theta must be in [0, 1]; got {value}")
    return theta


def _check_discount_rate(value: object) -> float:
    if not _is_real_number(value):
        raise CapitalisationDomainError(f"discount rate must be a number; got {value!r}")
    rate = float(value)
    if not math.isfinite(rate) or not 0.0 < rate <= MAX_ANNUAL_RATE:
        raise CapitalisationDomainError(
            f"discount rate must be in (0, {MAX_ANNUAL_RATE}]; got {value}"
        )
    return rate


def capitalisation_contraction(
    static_rate: float, theta_bar: float, discount_rate: float
) -> float:
    """The contraction modulus ``q = theta_bar * static_rate / discount_rate``."""
    return theta_bar * static_rate / discount_rate


def solve_capitalised_rate(
    static_rate: float,
    theta_bar: float,
    discount_rate: float,
    *,
    tol: float = 1e-12,
    max_iter: int = 2000,
) -> tuple[float, int]:
    """Solve the revenue-neutral annual rate after capitalisation.

    Returns ``(rate, iterations)``.

    Set-up. Household ``i`` has weight ``w_i`` and land value ``V_i``; let
    ``L = sum(w_i V_i) > 0`` and let ``R`` be the revenue replaced, so the
    static rate is ``tau0 = R / L``. An annual rate ``tau`` on capital value,
    with discount rate ``r``, lowers each household's land value to
    ``V_i * (1 - theta_i * tau / (r + tau))``: ``V tau / (r + tau)`` is the
    full fall in price when a perpetual tax at ``tau`` on the lower value is
    discounted at ``r``, and ``theta_i`` is the share of that fall that
    happens. ``theta_bar = sum(w_i theta_i V_i) / L`` is the land-weighted
    mean share (just ``theta`` when it is the same for everyone).

    Revenue neutrality on the reduced base, ``tau * sum(w_i V_i (1 - theta_i
    tau / (r + tau))) = R``, divides by ``L`` to give the fixed point

        tau = T(tau) = tau0 / (1 - theta_bar * tau / (r + tau)).

    Existence and uniqueness. Allowed: ``0 <= theta_bar <= 1``,
    ``0 < r <= 1``, ``tau0 >= 0`` and ``q = theta_bar * tau0 / r <=
    MAX_CONTRACTION < 1``. The inclusive limit uses the rounding margin in
    ``_above_threshold``, which still keeps the modulus strictly below 1.

    - ``T`` is defined on ``[tau0, inf)``: ``tau / (r + tau) < 1`` and
      ``theta_bar <= 1`` keep the denominator at least ``r / (r + tau) > 0``.
    - ``T(tau) >= tau0`` because the denominator is at most 1, so ``T`` maps
      ``[tau0, inf)`` into itself, and every fixed point on ``[0, inf)`` lies
      in that interval.
    - ``T'(tau) = tau0 * theta_bar * r / (r + (1 - theta_bar) tau) ** 2``
      falls as ``tau`` rises, so on ``[tau0, inf)`` it is at most
      ``T'(tau0) <= theta_bar * tau0 / r = q < 1``.

    So ``T`` is a contraction with modulus ``q`` on a closed interval, and
    Banach's theorem gives exactly one fixed point, reached by iterating from
    ``tau0`` with error at most ``q / (1 - q)`` times the last step. The
    solver stops when that bound is below ``tol`` relative to the rate. It
    refuses parameters outside the allowed ranges rather than iterate where
    the argument does not hold. (For ``theta_bar < 1`` a solution exists
    beyond ``q < 1`` too, and for ``theta_bar = 1`` none exists once
    ``tau0 >= r``; the bound ``MAX_CONTRACTION`` also keeps convergence fast
    and accurate in floating point.)

    Monotonicity. ``T`` rises with ``theta_bar`` at every ``tau``, so the
    iterates, and hence the solution, rise with ``theta_bar``; strictly when
    ``tau0 > 0``. With ``theta_bar = 0``, ``T`` is the constant ``tau0`` and
    the solver returns the static rate exactly.
    """
    if not _is_real_number(static_rate):
        raise CapitalisationDomainError(f"static rate must be a number; got {static_rate!r}")
    tau0 = float(static_rate)
    if not math.isfinite(tau0) or tau0 < 0:
        raise CapitalisationDomainError(f"static rate must be finite and >= 0; got {static_rate}")
    theta_bar = _check_theta(theta_bar)
    r = _check_discount_rate(discount_rate)
    q = capitalisation_contraction(tau0, theta_bar, r)
    if _above_threshold(q, MAX_CONTRACTION):
        raise CapitalisationDomainError(
            f"theta * static rate / discount rate = {q:.4g} exceeds {MAX_CONTRACTION}; "
            "the fixed point is not proven unique or quickly reached there"
        )
    if not (tol > 0 and max_iter >= 1):
        raise CapitalisationDomainError("tol must be positive and max_iter at least 1")

    if tau0 == 0.0:
        return tau0, 1
    bound_factor = q / (1.0 - q)
    tau = tau0
    for iteration in range(1, max_iter + 1):
        # Write tau / (r + tau) as 1 / (1 + r / tau). Each operation
        # is monotone in its input, so rounding cannot create a cycle.
        following = tau0 / (1.0 - theta_bar / (1.0 + r / tau))
        step = abs(following - tau)
        tau = following
        if step == 0.0 or bound_factor * step <= tol * tau:
            return tau, iteration
    raise RuntimeError(
        f"capitalised rate did not converge in {max_iter} iterations (q = {q:.4g})"
    )


def capitalisation_factor(
    rate: float, theta: object, discount_rate: float
) -> np.ndarray:
    """Land value after capitalisation as a share of land value before.

    ``1 - theta * rate / (r + rate)``, which lies in ``[1 - theta, 1]`` and
    so in ``[0, 1]`` for ``theta`` in ``[0, 1]`` and ``r > 0``.
    """
    theta_array = np.asarray(theta, dtype=np.float64)
    return 1.0 - theta_array * (rate / (discount_rate + rate))


@dataclass(frozen=True)
class CapitalisationResult:
    """One capitalisation scenario.

    Scalars: ``static_rate`` (the rate with no capitalisation), ``rate`` (the
    revenue-neutral annual rate on land value after capitalisation),
    ``theta_bar`` (land-weighted mean share capitalised), ``discount_rate``,
    ``revenue`` and ``iterations``. ``replaced_taxes`` names the household
    fields in ``replaced``.

    Per-household arrays: ``theta``; ``land_before`` and ``land_after``;
    ``land_wealth_change`` (``land_after - land_before``, a one-off change,
    never positive); ``tax`` (``rate * land_after``, paid every year);
    ``replaced``; and ``net_change`` (``replaced - tax``, the annual cash
    change for the household that owns the land now).
    """

    scenario: str
    replaced_taxes: tuple[str, ...]
    discount_rate: float
    theta_bar: float
    static_rate: float
    rate: float
    revenue: float
    iterations: int
    theta: np.ndarray
    land_before: np.ndarray
    land_after: np.ndarray
    land_wealth_change: np.ndarray
    tax: np.ndarray
    replaced: np.ndarray
    net_change: np.ndarray


def _household_theta(
    theta: float | Mapping[str, float], data: Mapping[str, np.ndarray]
) -> np.ndarray:
    if isinstance(theta, Mapping):
        if not theta:
            raise CapitalisationDomainError("a theta per region needs at least one region")
        checked = {region: _check_theta(value) for region, value in theta.items()}
        return _region_lookup(data["region"], checked, "theta")
    return np.full(data["weight"].shape[0], _check_theta(theta), dtype=np.float64)


def capitalisation_swap(
    arrays: Mapping[str, object],
    theta: float | Mapping[str, float],
    discount_rate: float,
    scenario: str = "A",
    *,
    allow_missing_corporate_sdlt: bool = False,
) -> CapitalisationResult:
    """The revenue-neutral swap when part of the tax capitalises into land prices.

    Assumptions, stated plainly:

    - The tax is a constant annual rate on land capital value, expected to
      last forever, and land values are otherwise unchanged (no growth in
      land rents, no other price changes).
    - A share ``theta`` of the full price fall ``V * rate / (r + rate)``
      happens at once, so ``land_after = V * (1 - theta * rate / (r +
      rate))``. ``theta`` is a number in ``[0, 1]`` for everyone, or a
      mapping from region to such a number.
    - The rate is re-solved so tax on ``land_after`` raises the replaced
      revenue (see :func:`solve_capitalised_rate` for why the solution
      exists and is unique in the allowed range).
    - Households own the same land as now. ``land_wealth_change`` is the
      one-off loss of land wealth for today's owner; ``net_change`` is the
      annual cash change (replaced council tax, and stamp duty in scenario
      B, minus the tax on the lower value). The two are reported separately
      and not added together.

    A consequence worth knowing: with one ``theta`` for everyone, every
    household's land falls by the same proportion, so the higher rate on the
    lower base collects exactly the static payment from each household.
    Return that payment directly to avoid introducing solver error. The
    annual distribution of gains and losses does not move; the whole effect
    is a one-off loss of land wealth proportional to land value. A theta that
    varies by region does move the annual distribution.
    """
    taxes = replaced_fields(
        arrays, scenario, allow_missing_corporate_sdlt=allow_missing_corporate_sdlt
    )
    fields = ("weight", "land_value", *taxes)
    if isinstance(theta, Mapping):
        fields = (*fields, "region")
    data = validate_household_arrays(arrays, fields)
    weights, land = data["weight"], data["land_value"]
    replaced = replaced_revenue(data, taxes)
    household_theta = _household_theta(theta, data)
    r = _check_discount_rate(discount_rate)

    static_rate, revenue = revenue_neutral_rate(weights, land, replaced)
    uniform = np.all(household_theta == household_theta[0])
    if uniform:
        theta_bar = float(household_theta[0])
    else:
        weighted_land = weights * land
        theta_bar = float(np.average(household_theta, weights=weighted_land))
        theta_bar = min(1.0, max(0.0, theta_bar))
    # Resolve the rate to near machine precision before subtracting annual
    # payments from similar-sized amounts at the unchanged band.
    rate, iterations = solve_capitalised_rate(
        static_rate, theta_bar, r, tol=math.ulp(1.0)
    )

    land_after = land * capitalisation_factor(rate, household_theta, r)
    tax = static_rate * land if uniform else rate * land_after
    return CapitalisationResult(
        scenario=scenario,
        replaced_taxes=taxes,
        discount_rate=r,
        theta_bar=theta_bar,
        static_rate=static_rate,
        rate=rate,
        revenue=revenue,
        iterations=iterations,
        theta=household_theta,
        land_before=land,
        land_after=land_after,
        land_wealth_change=land_after - land,
        tax=tax,
        replaced=replaced,
        net_change=replaced - tax,
    )


@dataclass(frozen=True)
class CapitalisationScenario:
    """A capitalisation result and how its annual net changes differ from the static swap."""

    result: CapitalisationResult
    comparison_to_static: NetChangeComparison


def capitalisation_scenarios(
    arrays: Mapping[str, object],
    thetas: Sequence[float | Mapping[str, float]],
    discount_rate: float,
    scenario: str = "A",
    zero_band: float = DEFAULT_ZERO_BAND,
    *,
    allow_missing_corporate_sdlt: bool = False,
) -> list[CapitalisationScenario]:
    """Run :func:`capitalisation_swap` for each theta and compare with the static swap."""
    options = {"allow_missing_corporate_sdlt": allow_missing_corporate_sdlt}
    static = capital_basis_swap(arrays, scenario, **options)
    weights = np.asarray(arrays["weight"], dtype=np.float64)
    scenarios = []
    for theta in thetas:
        result = capitalisation_swap(arrays, theta, discount_rate, scenario, **options)
        scenarios.append(
            CapitalisationScenario(
                result=result,
                comparison_to_static=compare_net_changes(
                    static.net_change,
                    result.net_change,
                    weights,
                    zero_band,
                    replaced=static.replaced,
                ),
            )
        )
    return scenarios


__all__ = [
    "ILLUSTRATIVE_CAPITALISATION_PATH",
    "MAX_CONTRACTION",
    "PARAMS_DIR",
    "REGION_CODES",
    "SCENARIOS",
    "SYNTHETIC_RENTAL_YIELDS_PATH",
    "BasisComparison",
    "CapitalisationDomainError",
    "CapitalisationResult",
    "CapitalisationScenario",
    "NetChangeComparison",
    "SensitivityInputError",
    "SwapResult",
    "capital_basis_swap",
    "capitalisation_contraction",
    "capitalisation_factor",
    "capitalisation_scenarios",
    "capitalisation_swap",
    "compare_net_changes",
    "compare_valuation_bases",
    "load_capitalisation_params",
    "load_rental_yields",
    "rental_basis_swap",
    "replaced_fields",
    "replaced_revenue",
    "revenue_neutral_rate",
    "solve_capitalised_rate",
    "validate_household_arrays",
    "validate_yields",
    "weighted_correlation",
    "weighted_rank",
    "weighted_rank_correlation",
]
