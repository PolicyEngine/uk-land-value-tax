"""Run policyengine-uk on a pinned release and return household arrays.

This module runs policyengine-uk's baseline and the revenue-neutral reform on
Microcosm UK's local-area household data and returns one array per field per
household. Its tests use a mocked engine and made-up households, and this
repository holds no results from real data.

What it does:

1. Read the baseline household arrays of the shared contract (``weight``,
   ``constituency``, ``region``, ``source_household_id``,
   ``baseline_net_income``, ``council_tax``, ``sdlt_annualised``,
   ``main_home_sdlt_in_income``, ``land_value``, ``direct_land_value``, ``equivalised_net_income``,
   ``household_wealth``, ``household_income``, ``head_age``, ``tenure``,
   ``is_pension_age``).
2. Solve the revenue-neutral rate on those arrays (``swap``).
3. Run the reform: the replaced taxes abolished, the land value tax at that
   rate.
4. Add up each household's change from the taxes and benefits the swap moves,
   and check that everything else in net income is identical in both runs
   (``modelled_change``). Add ``reform_net_income`` and ``land_value_tax``.
5. Check that the reform raises the target revenue and that every household's
   change matches the closed form. Any failed check stops the run.

Definitions of the fields that need one:

* ``council_tax`` is what policyengine-uk's ``abolish_council_tax`` removes
  from household net income: every tax its programme registry drops under
  that switch, less every benefit it drops. That is the bill and its high value
  additions less the whole council tax reduction, so it is negative where the
  reduction exceeds the bill. ``council_tax_less_benefit`` stops at zero, so
  it would overstate the revenue replaced.
* ``domestic_rates`` is a Northern Ireland household's rates bill as the dataset
  supplies it. The array is there only under ``replace_domestic_rates``.
* ``land_value`` includes direct and company holdings by default.
  ``direct_land_value`` always holds the directly owned part.
* ``supplied_home_land`` is main-home land the dataset supplies. The rest of a
  household's property land comes from policyengine-uk's regional shares.
* ``sdlt_annualised`` is households' own residential SDLT: main homes,
  additional homes and leases. Under scenario B's default ``annualised``
  method, each owner's main home counts as the tax on it times their yearly
  chance of buying it. Under the ``drawn`` method, and always in scenario A,
  which doesn't use it, the households the dataset marks as this year's buyers
  carry the whole tax, so the name fits only the default. Additional homes and
  leases are always the year's own. Scenario B also replaces the residential
  part of corporate SDLT.
* ``main_home_sdlt_in_income`` is the stamp duty on a main home bought this
  year that ``baseline_net_income`` is after. It is zero under scenario B's
  ``annualised`` method, whose income has the yearly charge off it instead.
* ``baseline_net_income`` is the engine's. Under the ``annualised`` method,
  scenario B takes the drawn main-home charge out of it and the annualised one
  off instead, so incomes before and after are on one basis.
  ``reform_net_income`` has neither charge. ``publish`` divides both scenarios'
  relative changes by the engine's income.
* ``equivalised_net_income`` is the engine's. When scenario B is annualised,
  the drawn main-home charge is added back first, or this year's buyers would
  rank on an income that no longer counts. ``income_tenth`` follows it, and
  every scenario in the run has the same tenths.
* ``is_pension_age`` is true when any member of the household is of state
  pension age (policyengine-uk's ``is_SP_age`` summed over the household).
  ``head_age`` gives the head's age for a head-based definition.

Geography and lineage come from Microcosm UK's household table:

* ``constituency_code_oa`` is carried through from the dataset (as in
  policyengine.py's UK geography outputs).
* ``region`` is the dataset's ``region_code_oa``, the region of the area the
  clone was placed in, when the dataset has it; Microcosm writes the pseudo
  codes ``W99999999``, ``S99999999`` and ``N99999999`` outside England, which
  map to the nation codes. This must agree with the model's ``region`` in
  both runs. Without the area column the model supplies the region.
* The source survey household is Microcosm's ``source_household_key``
  (``"{source_year}:{source_household_id}"``) when the dataset has it, so
  households from pooled survey years stay distinct. Otherwise it is the
  ``source_household_id`` column, or the id recovered from Microcosm's clone
  ids, ``household_id = source_id + clone_index * multiplier``, with the
  multiplier pinned in the release manifest; either is prefixed with
  ``source_year`` when the dataset has that column.
"""

from __future__ import annotations

import gc
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import import_module
from math import fsum
from pathlib import Path
from typing import Protocol

import numpy as np
import pandas as pd

from .constituency import MODEL_REGION_CODES, REGION_NAMES, normalise_ids
from .release import VerifiedRelease
from .sdlt import (
    DEFAULT_SDLT_METHOD,
    SDLT_METHODS,
    SDLT_TERMS,
    SDLT_UNCHANGED,
    check_sdlt_reform,
    drawn_main_home_sdlt,
    drawn_residential_sdlt,
    household_values,
    main_home_sdlt,
    residential_corporate_sdlt,
)
from .swap import (
    ABOLISH_COUNCIL_TAX,
    COUNCIL_TAX,
    DEFAULT_LAND_VARIABLE,
    DOMESTIC_RATES,
    STAMP_DUTY_LAND_TAX,
    SwapResult,
    SwapScenario,
    reform_parameters,
    revenue_neutral_swap,
)

HOME_LAND = "main_residence_land_value"
HOME_LAND_SUPPLIED = "main_residence_land_value_supplied"
REGIONAL_LAND_SHARES = "household.wealth.land.intensity.property_wealth_by_region"

NORTHERN_IRELAND_OPTIONS = ("replace_domestic_rates", "exclude")
DEFAULT_NORTHERN_IRELAND = "exclude"
NORTHERN_IRELAND_NOTE = (
    "Results for Northern Ireland are provisional. The land share of its homes is a "
    "placeholder, interpolated from the North East and North West of England. It also "
    "affects the tax rate, and so every other result."
)

CONSTITUENCY_COLUMN = "constituency_code_oa"
REGION_COLUMN = "region_code_oa"
SOURCE_KEY_COLUMN = "source_household_key"
SOURCE_ID_COLUMN = "source_household_id"
SOURCE_YEAR_COLUMN = "source_year"
CLONE_INDEX_COLUMN = "clone_index"

# Microcosm's region codes outside England are ONS pseudo codes; each of
# those nations is one region, named by its nation code.
AREA_REGION_CODES = {
    **{code: code for code in REGION_NAMES},
    "W99999999": "W92000004",
    "S99999999": "S92000003",
    "N99999999": "N92000002",
}

# Shared household array -> the policyengine-uk household variable it holds.
BASELINE_VARIABLES = {
    "weight": "household_weight",
    "baseline_net_income": "household_net_income",
    "direct_land_value": "household_land_value",
    "equivalised_net_income": "equiv_household_net_income",
    "household_wealth": "total_wealth",
    "household_income": "household_gross_income",
}

# How each kind of budget term, and each part of household net income outside
# the budget terms, enters it.
BUDGET_SIGNS = {"tax": -1, "benefit": 1}
OTHER_INCOME_SIGNS = {"household_market_income": 1, "pension_contributions": -1}
INCOME_TOTALS = (
    "household_market_income",
    "household_benefits",
    "household_tax",
    "household_net_income",
)

TENURE_CATEGORIES = {
    "OWNED_OUTRIGHT": "owner_outright",
    "OWNED_WITH_MORTGAGE": "owner_mortgage",
    "RENT_PRIVATELY": "private_rent",
    "RENT_FROM_COUNCIL": "social_rent",
    "RENT_FROM_HA": "social_rent",
}
OWNER_TENURES = ("owner_outright", "owner_mortgage")

# Rescaling weights rounds each one again. In 32-bit floats that moves a
# weighted rank by at most 2**-23 of the total, so a rank this close below a
# boundary between tenths counts as on it.
RANK_TOLERANCE = 2.0**-20

# The engine stores money as 32-bit floats, whose steps reach £1 at £8.4
# million. The checks below allow £1, or this much rounding if it is larger.
TOLERANCE_GBP = 1.0
# The engine rounds five times on the way to a net income. It stores total
# benefits and total tax, adds benefits to market income, takes off tax, and
# stores the result less pension contributions. Each rounds by at most half a
# step, and a change has two net incomes in it, so ten half steps.
NET_INCOME_STEPS = 5
# The engine rounds the land value tax rate, which moves the tax by less than
# one step, and then the tax itself, by at most half a step. Council tax adds
# no rounding of its own. ``SDLT_TERMS`` has the steps for stamp duty.
LAND_VALUE_TAX_STEPS = 2


class EngineRun(Protocol):
    """One finished engine run over every household in the dataset."""

    # The year the dataset holds, before uprating.
    data_year: int

    def calculate(self, variable: str, map_to: str = "household") -> np.ndarray: ...

    def corporate_sdlt_revenues(self) -> tuple[float, float]: ...

    def budget_terms(self) -> dict[str, int]:
        """Each tax (-1) and benefit (+1) in this run's household net income."""
        ...

    def terms_dropped_by(self, switch: str) -> dict[str, int]:
        """Each tax (-1) and benefit (+1) that leaves net income under ``switch``."""
        ...

    def household_column(self, column: str) -> np.ndarray | None:
        """A column of the dataset's household table, or None if absent."""
        ...


class Engine(Protocol):
    def run(
        self,
        dataset_path: Path,
        *,
        year: int,
        dataset_year: int | None,
        reform: Mapping[str, object] | None,
        home_land_factor: float = 1.0,
        zero_domestic_rates: bool = False,
    ) -> EngineRun: ...


class _PolicyEngineUKRun:
    def __init__(self, simulation, year: int, household: pd.DataFrame, data_year: int):
        self.data_year = data_year
        self._simulation = simulation
        self._year = year
        self._household = household

    def calculate(self, variable: str, map_to: str = "household") -> np.ndarray:
        result = self._simulation.calculate(variable, self._year, map_to=map_to)
        return np.asarray(getattr(result, "values", result))

    def corporate_sdlt_revenues(self) -> tuple[float, float]:
        parameters = self._simulation.tax_benefit_system.parameters(str(self._year))
        stats = parameters.gov.hmrc.stamp_duty.statistics
        return stats.residential.corporate.revenue, stats.non_residential.corporate.revenue

    def budget_terms(self) -> dict[str, int]:
        programs = import_module("policyengine_uk.programs")
        parameters = self._simulation.tax_benefit_system.parameters(str(self._year))
        return {
            variable: sign
            for kind, sign in BUDGET_SIGNS.items()
            for variable in programs.budget_variables_in_effect(kind, parameters)
        }

    def terms_dropped_by(self, switch: str) -> dict[str, int]:
        programs = import_module("policyengine_uk.programs")
        return {
            term.variable: BUDGET_SIGNS[term.budget]
            for term in programs.budget_programs()
            if term.dropped_when == switch
        }

    def household_column(self, column: str) -> np.ndarray | None:
        if column not in self._household.columns:
            return None
        return self._household[column].to_numpy()


class PolicyEngineUKEngine:
    """policyengine-uk's Microsimulation over a local HDF5 household dataset.

    policyengine-uk loads the file itself, so the file's own year and its
    declarations (such as whether savings interest includes ISA interest) hold.
    A reform applies as parameter values over the analysis year.
    """

    def run(
        self,
        dataset_path: Path,
        *,
        year: int,
        dataset_year: int | None,
        reform: Mapping[str, object] | None,
        home_land_factor: float = 1.0,
        zero_domestic_rates: bool = False,
    ) -> EngineRun:
        try:
            from policyengine_uk import Microsimulation
            from policyengine_uk.data import UKSingleYearDataset
        except ImportError as exc:
            raise RuntimeError(
                "Running the constituency simulation requires policyengine-uk "
                "at the version the release manifest pins."
            ) from exc

        dataset = UKSingleYearDataset(file_path=str(dataset_path))
        file_year = int(str(dataset.time_period)[:4])
        if dataset_year is not None and dataset_year != file_year:
            raise ValueError(
                f"the manifest's dataset_year is {dataset_year}, but the file holds {file_year}"
            )
        household = dataset.household.copy()
        # policyengine-uk fills either gap without a warning: it assumes savings
        # interest includes ISA interest, and ignores the supplied land.
        isa_income = import_module("policyengine_uk.data.isa_income")
        if isa_income.read_h5_contract(dataset_path) is isa_income.MISSING_CONTRACT:
            raise ValueError("the file doesn't say whether savings interest includes ISA interest")
        if HOME_LAND in household and HOME_LAND_SUPPLIED not in household:
            raise ValueError(f"the file has {HOME_LAND} but not {HOME_LAND_SUPPLIED}")
        # They are an input, and 3.12.3 has no switch for them, so zero the input.
        if zero_domestic_rates:
            household = household.assign(**{DOMESTIC_RATES: 0.0})
            dataset.household = household
        parameters = dict(reform or {})
        if home_land_factor != 1:
            if HOME_LAND in household:
                scaled = household.assign(**{HOME_LAND: household[HOME_LAND] * home_land_factor})
                dataset.household = scaled
            shares = import_module("policyengine_uk.system").system.parameters(
                f"{year}-01-01"
            ).household.wealth.land.intensity.property_wealth_by_region
            parameters |= {
                f"{REGIONAL_LAND_SHARES}.{region}": float(shares[region]) * home_land_factor
                for region in (*MODEL_REGION_CODES, "UNKNOWN")
            }
        kwargs: dict = {"dataset": dataset}
        if parameters:
            window = f"{year}-01-01.{year}-12-31"
            kwargs["reform"] = {path: {window: value} for path, value in parameters.items()}
        return _PolicyEngineUKRun(Microsimulation(**kwargs), year, household, file_year)


class _SavedRun:
    """What the checks need from a baseline run, without the simulation behind it."""

    def __init__(self, run: EngineRun):
        self.data_year = run.data_year
        self._budget_terms = run.budget_terms()
        self._corporate_sdlt_revenues = run.corporate_sdlt_revenues()
        variables = {
            "household_id", *self._budget_terms, *OTHER_INCOME_SIGNS, *INCOME_TOTALS,
            *SDLT_UNCHANGED,
        }
        self._values = {name: np.array(run.calculate(name)) for name in variables}

    def calculate(self, variable: str) -> np.ndarray:
        return self._values[variable]

    def budget_terms(self) -> dict[str, int]:
        return self._budget_terms

    def corporate_sdlt_revenues(self) -> tuple[float, float]:
        return self._corporate_sdlt_revenues


@dataclass(frozen=True)
class SimulationResult:
    arrays: dict[str, np.ndarray]
    swap: SwapResult
    closed_form_gap: float
    land_variable: str
    northern_ireland: str
    home_land_factor: float = 1.0
    data_year: int | None = None
    # How stamp duty on main homes was measured. None if the swap keeps the tax.
    sdlt_method: str | None = None
    # Weighted main-home stamp duty on both methods, when annualised. Internal
    # only: the drawn total can rest on few buyers.
    main_home_sdlt_totals: dict[str, float] | None = None

    @property
    def supplied_home_land_share(self) -> float:
        """Share of the land base that is main-home land supplied by the dataset."""
        supplied = fsum(self.arrays["weight"] * self.arrays["supplied_home_land"])
        return supplied / self.swap.land_base

    @property
    def company_land_share(self) -> float:
        company = self.arrays["land_value"] - self.arrays["direct_land_value"]
        return fsum(self.arrays["weight"] * company) / self.swap.land_base


def source_household_ids(run: EngineRun, clone_id_multiplier: int | None) -> np.ndarray:
    """Source survey household id per household, as strings.

    Prefers Microcosm's ``source_household_key`` (``"{year}:{id}"``). Without
    it, takes the ``source_household_id`` column or recovers the id from the
    clone numbering, and prefixes ``source_year`` when the dataset has it, so
    survey households from pooled years never share an id.
    """
    columns = {}
    for name in (SOURCE_KEY_COLUMN, SOURCE_ID_COLUMN, "household_id", CLONE_INDEX_COLUMN):
        values = run.household_column(name)
        if values is not None:
            columns[name] = normalise_ids(values, name)
    if len({len(values) for values in columns.values()}) > 1:
        raise ValueError("household lineage columns must have equal lengths")
    if SOURCE_KEY_COLUMN in columns:
        return columns[SOURCE_KEY_COLUMN]
    if SOURCE_ID_COLUMN in columns:
        ids = columns[SOURCE_ID_COLUMN]
    else:
        household_id = columns.get("household_id")
        if household_id is None:
            household_id = normalise_ids(run.calculate("household_id"), "household_id")
        ids = _ids_from_clone_numbering(
            household_id, columns.get(CLONE_INDEX_COLUMN), clone_id_multiplier
        )
    years = run.household_column(SOURCE_YEAR_COLUMN)
    if years is None:
        return ids
    years = normalise_ids(years, SOURCE_YEAR_COLUMN)
    if len(years) != len(ids):
        raise ValueError(f"the dataset's '{SOURCE_YEAR_COLUMN}' column has the wrong length")
    return np.array([f"{year}:{id_}" for year, id_ in zip(years, ids)], dtype=object)


def _ids_from_clone_numbering(household_id, clone_index, clone_id_multiplier) -> np.ndarray:
    if clone_index is None:
        raise ValueError(
            f"the dataset has neither a '{SOURCE_ID_COLUMN}' nor a "
            f"'{CLONE_INDEX_COLUMN}' column, so clones cannot be traced to "
            "their survey households"
        )
    if clone_id_multiplier is None:
        raise ValueError(
            "the release manifest must pin 'clone_id_multiplier' to recover "
            "source survey household ids from clone ids"
        )
    if household_id.shape != clone_index.shape:
        raise ValueError("household_id and clone_index must have equal lengths")
    source = household_id - clone_index * clone_id_multiplier
    if np.any(source < 0) or np.any(source >= clone_id_multiplier):
        raise ValueError(
            "clone ids do not match the pinned clone_id_multiplier: a recovered "
            "source id falls outside [0, multiplier)"
        )
    return np.array([str(value) for value in source], dtype=object)


def head_ages(run: EngineRun) -> np.ndarray:
    """Age of each household's head, in household order."""
    ages = np.asarray(run.calculate("age", map_to="person"), dtype=np.float64)
    is_head = np.asarray(run.calculate("is_household_head", map_to="person"), dtype=bool)
    person_household = np.asarray(run.calculate("household_id", map_to="person"))
    household_ids = np.asarray(run.calculate("household_id"))
    heads = pd.Series(ages[is_head], index=person_household[is_head])
    if heads.index.has_duplicates:
        raise ValueError("a household has more than one head")
    by_household = heads.reindex(household_ids)
    if by_household.isna().any():
        raise ValueError("a household has no head")
    return by_household.to_numpy().astype(np.int64)


def _region_codes(values, column: str, mapping: Mapping[str, str]) -> np.ndarray:
    codes = np.array([mapping.get(v) for v in normalise_ids(values, column)], dtype=object)
    unknown = sum(code is None for code in codes)
    if unknown:
        raise ValueError(f"unknown '{column}' codes in {unknown} rows")
    return codes


def _check_regions(first, second, columns: str) -> None:
    if first.shape != second.shape:
        raise ValueError(f"{columns} have {len(first)} and {len(second)} rows")
    mismatches = np.count_nonzero(first != second)
    if mismatches:
        raise ValueError(f"{columns} disagree in {mismatches} rows")


def regions(run: EngineRun) -> np.ndarray:
    """Use the model's region and check the clone's assigned area if present."""
    model = _region_codes(run.calculate("region"), "region", MODEL_REGION_CODES)
    area_regions = run.household_column(REGION_COLUMN)
    if area_regions is not None:
        area = _region_codes(area_regions, REGION_COLUMN, AREA_REGION_CODES)
        _check_regions(model, area, f"'region' and '{REGION_COLUMN}'")
    return model


def revenue_from(run: EngineRun, terms: Mapping[str, int]) -> np.ndarray:
    """What budget ``terms`` take from each household: its taxes less its benefits."""
    revenue = np.zeros(len(run.calculate("household_id")))
    for variable, sign in terms.items():
        revenue -= sign * household_values(run, variable)
    return revenue


def northern_ireland_rates(
    run: EngineRun, regions: np.ndarray, weights: np.ndarray, council_tax: np.ndarray
) -> np.ndarray:
    """Each household's domestic rates, once they look usable."""
    # The engine reads a column the dataset lacks as zero.
    if run.household_column(DOMESTIC_RATES) is None:
        raise ValueError(f"the dataset has no '{DOMESTIC_RATES}' column to replace")
    rates = household_values(run, DOMESTIC_RATES, regions.shape)
    if (rates < 0).any():
        raise ValueError(f"'{DOMESTIC_RATES}' must be non-negative")
    here = regions == MODEL_REGION_CODES["NORTHERN_IRELAND"]
    if outside := np.count_nonzero(rates[~here]):
        raise ValueError(f"{outside} households outside Northern Ireland have domestic rates")
    if not (rates * weights).any():
        raise ValueError("no household in Northern Ireland pays domestic rates")
    if both := np.count_nonzero(council_tax[here]):
        raise ValueError(f"{both} households in Northern Ireland have council tax too")
    return rates


def baseline_arrays(run: EngineRun, clone_id_multiplier: int | None, land_variable: str) -> dict:
    """The shared household arrays from a finished baseline run."""
    constituency = run.household_column(CONSTITUENCY_COLUMN)
    if constituency is None:
        raise ValueError(
            f"the dataset has no '{CONSTITUENCY_COLUMN}' column; constituency "
            "runs need Microcosm UK's local-area household data"
        )
    source_ids = source_household_ids(run, clone_id_multiplier)
    # Dataset columns line up with model output by position, so check the
    # engine kept the dataset's household order.
    dataset_ids = run.household_column("household_id")
    model_ids = run.calculate("household_id")
    if dataset_ids is None:
        normalise_ids(model_ids, "household_id")
    elif not np.array_equal(dataset_ids, model_ids):
        raise ValueError("the engine's household order differs from the dataset's")
    region = regions(run)
    tenure = [
        TENURE_CATEGORIES.get(str(value), "other") for value in run.calculate("tenure_type")
    ]
    arrays = {
        name: np.asarray(run.calculate(variable), dtype=np.float64)
        for name, variable in BASELINE_VARIABLES.items()
    }
    arrays.update(
        {
            "council_tax": revenue_from(run, run.terms_dropped_by(ABOLISH_COUNCIL_TAX)),
            "sdlt_annualised": drawn_residential_sdlt(run),
            "constituency": normalise_ids(constituency, CONSTITUENCY_COLUMN),
            "region": region,
            "source_household_id": source_ids,
            "land_value": np.asarray(run.calculate(land_variable), dtype=np.float64),
            "supplied_home_land": household_values(run, HOME_LAND)
            * (household_values(run, HOME_LAND_SUPPLIED) != 0),
            "head_age": head_ages(run),
            "tenure": np.array(tenure, dtype=object),
            "is_pension_age": np.asarray(run.calculate("is_SP_age"), dtype=np.float64) > 0,
        }
    )
    lengths = {len(values) for values in arrays.values()}
    if len(lengths) != 1:
        raise ValueError("engine returned household arrays of unequal length")
    return arrays


def _float32_step(amounts) -> np.ndarray:
    """The distance between neighbouring 32-bit floats at each amount."""
    return np.spacing(np.abs(np.asarray(amounts, dtype=np.float32)))


def _largest_running_total(run: EngineRun) -> np.ndarray:
    """The largest amount the engine rounds on the way to each net income.

    This repeats the engine's 32-bit sums. Market income plus benefits can be
    larger than every total the engine reports, where the steps are twice as
    big, so ``NET_INCOME_STEPS`` holds for this amount and not for those.
    """
    market, benefits, tax, net = (
        household_values(run, name).astype(np.float32) for name in INCOME_TOTALS
    )
    gross = market + benefits
    return np.max(np.abs([benefits, tax, gross, gross - tax, net]), axis=0)


def modelled_change(baseline: EngineRun, reformed: EngineRun, moved: set[str]) -> np.ndarray:
    """Each household's net income change, added up from the ``moved`` terms.

    Subtracting two net incomes would keep the rounding in both, which is
    several pounds for the largest. Add the taxes and benefits that move in
    64-bit floats instead. Every other part of net income must be identical in
    both runs, and the sum must explain the engine's own change.
    """
    before = {**OTHER_INCOME_SIGNS, **baseline.budget_terms()}
    after = {**OTHER_INCOME_SIGNS, **reformed.budget_terms()}
    net_change = household_values(reformed, "household_net_income") - household_values(
        baseline, "household_net_income"
    )
    absent = np.zeros_like(net_change)
    change = absent.copy()
    for variable in sorted({*before, *after}):
        # A term one run leaves out counts as zero there, whatever its raw value.
        old, new = (
            signs[variable] * household_values(run, variable) if variable in signs else absent
            for run, signs in ((baseline, before), (reformed, after))
        )
        if variable in moved:
            change += new - old
        elif not np.array_equal(old, new):
            raise ValueError(f"the reform must leave '{variable}' unchanged")

    largest = np.maximum(_largest_running_total(baseline), _largest_running_total(reformed))
    limit = np.maximum(TOLERANCE_GBP, NET_INCOME_STEPS * _float32_step(largest))
    if (np.abs(net_change - change) > limit).any():
        raise ValueError("the taxes and benefits do not add up to the change in net income")
    return change


def closed_form_gap(
    change: np.ndarray, swap: SwapResult, sdlt: Mapping[str, np.ndarray]
) -> float:
    """The largest gap from the closed form, which must hold for every household.

    ``sdlt`` holds the baseline amount of each stamp duty term the swap moves.
    """
    gap = np.abs(change - swap.net_change)
    rounding = LAND_VALUE_TAX_STEPS * _float32_step(swap.land_value_tax)
    for term, amounts in sdlt.items():
        rounding = rounding + SDLT_TERMS[term] * _float32_step(amounts)
    if (gap > np.maximum(TOLERANCE_GBP, rounding)).any():
        raise ValueError(
            "the change in net income does not match the replaced taxes less the land value tax"
        )
    return float(gap.max())


def weighted_tenths(values, weights) -> np.ndarray:
    """Put a tie in the tenth containing the midpoint of its UK weight.

    A boundary belongs to the higher tenth. The result doesn't depend on the
    scale of the weights: the midpoint is read as a share of the total, and
    ``RANK_TOLERANCE`` absorbs the rounding that rescaling adds. Sort weights
    within ties too, so floating-point accumulation never follows record order.
    """
    values = np.asarray(values, dtype=float)
    weights = np.asarray(weights, dtype=float)
    if values.ndim != 1 or weights.shape != values.shape:
        raise ValueError("rank values and weights must have one entry per household")
    if not np.isfinite(values).all() or not np.isfinite(weights).all() or (weights < 0).any():
        raise ValueError("rank values and weights must be finite with non-negative weights")
    if not weights.any():
        raise ValueError("ranking requires positive total weight")
    weights = weights / weights.max()
    order = np.lexsort((weights, values))
    _, starts, inverse = np.unique(values[order], return_index=True, return_inverse=True)
    mass = np.add.reduceat(weights[order], starts)
    ends = np.cumsum(mass)
    midpoint = (ends - mass / 2) / ends[-1]
    boundaries = np.arange(1, 10) / 10 - RANK_TOLERANCE
    tenths = np.searchsorted(boundaries, midpoint, side="right") + 1
    result = np.empty(len(values), dtype=int)
    result[order] = tenths[inverse]
    return result


def simulate(
    release: VerifiedRelease,
    scenario: SwapScenario,
    *,
    year: int,
    engine: Engine | None = None,
    land_variable: str = DEFAULT_LAND_VARIABLE,
    northern_ireland: str = DEFAULT_NORTHERN_IRELAND,
    home_land_factor: float = 1.0,
    sdlt_method: str = DEFAULT_SDLT_METHOD,
    allow_sdlt_gap: bool = False,
) -> SimulationResult:
    """Run one scenario against a verified release. Tested on synthetic data only."""
    return simulate_scenarios(
        release, (scenario,), year=year, engine=engine, land_variable=land_variable,
        northern_ireland=northern_ireland, home_land_factor=home_land_factor,
        sdlt_method=sdlt_method, allow_sdlt_gap=allow_sdlt_gap,
    )[0]


def simulate_scenarios(
    release: VerifiedRelease,
    scenarios: tuple[SwapScenario, ...],
    *,
    year: int,
    engine: Engine | None = None,
    land_variable: str = DEFAULT_LAND_VARIABLE,
    northern_ireland: str = DEFAULT_NORTHERN_IRELAND,
    home_land_factor: float = 1.0,
    sdlt_method: str = DEFAULT_SDLT_METHOD,
    allow_sdlt_gap: bool = False,
) -> list[SimulationResult]:
    """Use one UK baseline for every reform and restrict both sides of each swap.

    ``home_land_factor`` scales property land in every run: supplied main-home
    land and policyengine-uk's regional shares. Land owned separately and
    company land stay as they are. ``sdlt_method`` sets how a swap that replaces
    stamp duty measures it on main homes, and has no effect on other swaps.
    ``allow_sdlt_gap`` accepts annualised and drawn totals that are far apart.

    ``northern_ireland`` either leaves Northern Ireland out of both sides of each
    swap, or keeps it in and replaces its domestic rates along with council tax.
    """
    if sdlt_method not in SDLT_METHODS:
        raise ValueError(f"unknown stamp duty method {sdlt_method!r}; choose from {SDLT_METHODS}")
    if not (np.isfinite(home_land_factor) and home_land_factor > 0):
        raise ValueError("the home land factor must be finite and positive")
    if northern_ireland not in NORTHERN_IRELAND_OPTIONS:
        raise ValueError("unknown Northern Ireland setting")
    replace_rates = northern_ireland == "replace_domestic_rates"
    engine = engine or PolicyEngineUKEngine()
    manifest = release.manifest
    run_args = {
        "year": year,
        "dataset_year": manifest.dataset_year,
        "home_land_factor": home_land_factor,
    }
    baseline = engine.run(release.dataset_path, **run_args, reform=None)
    uk = baseline_arrays(baseline, manifest.clone_id_multiplier, land_variable)
    council_tax_terms = baseline.terms_dropped_by(ABOLISH_COUNCIL_TAX)
    if replace_rates:
        uk["domestic_rates"] = northern_ireland_rates(
            baseline, uk["region"], uk["weight"], uk["council_tax"]
        )
        included = np.ones(len(uk["region"]), dtype=bool)
    else:
        included = uk["region"] != MODEL_REGION_CODES["NORTHERN_IRELAND"]
    annualise = sdlt_method == "annualised" and any(
        STAMP_DUTY_LAND_TAX in scenario.replaces for scenario in scenarios
    )
    if annualise:
        owners = np.isin(uk["tenure"], OWNER_TENURES)
        main_homes = main_home_sdlt(
            baseline, owners, included, uk["weight"], allow_gap=allow_sdlt_gap
        )
        drawn, annualised = main_homes.drawn[included], main_homes.annualised[included]
        uk["equivalised_net_income"] = uk["equivalised_net_income"] + (
            main_homes.drawn / household_values(baseline, "household_equivalisation_bhc")
        )
    # The one-off charge that baseline_net_income is after, whichever taxes are replaced.
    uk["main_home_sdlt_in_income"] = (
        main_homes.drawn if annualise else drawn_main_home_sdlt(baseline)
    )
    # Free each run, this one included, before the next one starts. The engine's
    # simulations sit in reference cycles, so dropping the name isn't enough.
    baseline = _SavedRun(baseline)
    gc.collect()
    # UK ranks include Northern Ireland even when the reform excludes it.
    uk["income_tenth"] = weighted_tenths(uk["equivalised_net_income"], uk["weight"])
    uk["wealth_tenth"] = weighted_tenths(uk["household_wealth"], uk["weight"])
    common = {name: values[included] for name, values in uk.items()}
    results = []
    for scenario in scenarios:
        arrays = common.copy()
        # The budget terms this swap changes: the tax it adds and those it replaces.
        moved = {"LVT"}
        sdlt = {}
        if COUNCIL_TAX in scenario.replaces:
            moved.update(council_tax_terms)
            if replace_rates:
                moved.add(DOMESTIC_RATES)
        if STAMP_DUTY_LAND_TAX in scenario.replaces:
            moved.update(SDLT_TERMS)
            sdlt = {term: household_values(baseline, term)[included] for term in SDLT_TERMS}
            arrays["residential_corporate_sdlt"] = residential_corporate_sdlt(baseline)[included]
            if annualise:
                # The engine takes the drawn charge off net income. Swap in the
                # annualised one, in the target and in income before the reform.
                arrays["sdlt_annualised"] = arrays["sdlt_annualised"] - drawn + annualised
                arrays["baseline_net_income"] = arrays["baseline_net_income"] + drawn - annualised
                arrays["main_home_sdlt_in_income"] = np.zeros_like(drawn)
        swap = revenue_neutral_swap(arrays, scenario)
        reformed = engine.run(
            release.dataset_path, **run_args,
            reform=reform_parameters(scenario, swap.rate, land_variable),
            **({"zero_domestic_rates": True} if replace_rates else {}),
        )
        # Check the engine's entire run before selecting the modelled households.
        if not np.array_equal(baseline.calculate("household_id"), reformed.calculate("household_id")):
            raise ValueError("baseline and reform runs list households in different orders")
        _check_regions(uk["region"], regions(reformed), "baseline and reform 'region'")
        if replace_rates and household_values(reformed, DOMESTIC_RATES).any():
            raise ValueError("the reform must zero 'domestic_rates' for every household")
        if STAMP_DUTY_LAND_TAX in scenario.replaces:
            check_sdlt_reform(baseline, reformed, sdlt_method)
        change = modelled_change(baseline, reformed, moved)[included]
        if annualise and STAMP_DUTY_LAND_TAX in scenario.replaces:
            change = change - drawn + annualised
        arrays["reform_net_income"] = arrays["baseline_net_income"] + change
        arrays["land_value_tax"] = np.asarray(reformed.calculate("LVT"), dtype=float)[included]
        swap = swap.with_modelled_revenue(arrays["weight"], arrays["land_value_tax"])
        gap = closed_form_gap(change, swap, sdlt)
        results.append(SimulationResult(
            arrays, swap, gap, land_variable, northern_ireland, home_land_factor,
            baseline.data_year,
            sdlt_method if STAMP_DUTY_LAND_TAX in scenario.replaces else None,
            main_homes.totals
            if annualise and STAMP_DUTY_LAND_TAX in scenario.replaces else None,
        ))
        del reformed
        gc.collect()
    return results
