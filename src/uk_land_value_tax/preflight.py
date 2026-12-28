"""Find what would stop ``publish``, before its long run.

It makes the checks that ``publish`` makes, using the same code, and lists every
problem instead of stopping at the first. It opens the dataset only once its hash
matches the manifest. From the dataset it reports column names, yes or no, and
counts, never a household's values or a share.

It can't run the model, so it can't see the checks on the model's results: each
household's change, the revenue raised, how far annualised stamp duty is from the
drawn total, and the disclosure checks.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path

import numpy as np
import pandas as pd

from . import release as release_module
from .constituency import (
    MODEL_REGION_CODES,
    NUMERIC_ARRAYS,
    REGION_NAMES,
    check_constituency_names,
    validate_table_arrays,
)
from .constituency_pipeline import (
    DEFAULT_OUTPUT_DIR,
    check_confirmed,
    check_named,
    check_public_dir,
    check_writable,
    ensure_internal_dir,
    load_constituency_names,
)
from .land_pattern import (
    DEFAULT_LAND_PATTERN,
    LandPattern,
    check_pattern_options,
    load_land_pattern,
    mhclg_home_land,
)
from .release import (
    DATASET_ROLE,
    ReleaseManifest,
    VerifiedRelease,
    engine_problems,
    file_problem,
    load_manifest,
)
from .sdlt import (
    DEFAULT_SDLT_METHOD,
    MIN_OWNERS_WITH_CHANCE,
    check_drawn_buyers,
    household_values,
    share_with_chance,
)
from .simulate import (
    CONSTITUENCY_COLUMN,
    HOME_LAND,
    OWNER_TENURES,
    TENURE_CATEGORIES,
    check_options,
    dataset_file_problems,
    head_ages,
    regions,
    source_household_ids,
    supplied_home_land,
    tenures,
)
from .transition import DeferralFile, check_home_land, load_deferral

GUIDE = "docs/first-real-run.md"
# What the report's text describes: the engine version, and routes (a) and (b).
REPORT_POLICYENGINE_UK = "3.12.3"
REPORT_HOME_LAND_FACTORS = (1.0, 0.933)

IDENTIFIERS = {
    "person": ("person_id", "person_benunit_id", "person_household_id"),
    "benunit": ("benunit_id",),
    "household": ("household_id",),
}
# policyengine-uk fills these with a default if they are missing, without a warning.
SILENT_DEFAULTS = (
    "household_weight", "region", "tenure_type", "council_tax", "main_residence_value",
    "owned_land", "corporate_wealth", "property_purchased",
)
PRICE = "main_residential_property_purchased"
ANOTHER_METHOD = (
    "Use a build with yearly chances of buying, or rehearse with --sdlt-method drawn."
)


@dataclass
class Report:
    """What would stop ``publish`` or make its results wrong, and what to look at."""

    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def attempt(self, todo: str, check: Callable, *args, **kwargs):
        """Run a check. If it refuses, note why and what to do, and return None."""
        try:
            return check(*args, **kwargs)
        except (ValueError, RuntimeError, OSError, ImportError, KeyError) as error:
            self.problems.append(f"{str(error).rstrip('.')}. {todo}")
            return None


class _FileRun:
    """The dataset's own columns, for the checks ``publish`` makes on an engine run."""

    def __init__(self, household: pd.DataFrame, person: pd.DataFrame):
        self._tables = {"household": household, "person": person}

    def calculate(self, variable: str, map_to: str = "household") -> np.ndarray:
        if map_to == "person" and variable == "household_id":
            variable = "person_household_id"
        table = self._tables[map_to]
        # The engine reads a number the dataset lacks as zero.
        return table[variable].to_numpy() if variable in table else np.zeros(len(table))

    def household_column(self, column: str) -> np.ndarray | None:
        household = self._tables["household"]
        return household[column].to_numpy() if column in household else None


def preflight(
    manifest_path: Path,
    data_dir: Path,
    *,
    year: int,
    public_dir: Path,
    internal_dir: Path = DEFAULT_OUTPUT_DIR,
    home_land_factor: float = 1.0,
    sdlt_method: str = DEFAULT_SDLT_METHOD,
    allow_sdlt_gap: bool = False,
    confirm_public: bool = False,
    transition_params: Path | None = None,
    land_pattern: str = DEFAULT_LAND_PATTERN,
    land_file: Path | None = None,
) -> Report:
    """Check what ``publish`` needs. It takes the same arguments."""
    report = Report()
    check = report.attempt
    check("Correct the options.", check_options, sdlt_method, home_land_factor)
    check(
        "Correct the options.", check_pattern_options, land_pattern, land_file, home_land_factor,
        transition_params,
    )
    pattern = None
    if land_file:
        pattern = check(
            "Use the file from the Microcosm commit in the manifest.", load_land_pattern, land_file
        )
    check(
        "Use --internal-dir .internal/constituency from the repository root.",
        ensure_internal_dir, internal_dir,
    )
    deferral = None
    if transition_params:
        deferral = check(
            "Use --transition-params params/transition.", load_deferral, transition_params
        )
    # A design that can't be read is one problem, not two.
    check("Choose another --output-dir.", check_public_dir, public_dir, bool(transition_params))
    for directory in (public_dir, internal_dir):
        check("Choose a folder you can write to.", check_writable, directory)
    if (Path(public_dir) / "results.csv").exists():
        report.warnings.append(
            f"{public_dir} already has a results.csv, which publish replaces. Give each run "
            "its own --output-dir."
        )
    check(
        f"Install the versions in {GUIDE}.", import_module, ".publish", package=__package__
    )
    if sdlt_method == "drawn":
        report.warnings.append(
            "The final report refuses second-swap shares from the drawn stamp duty method. Use this run as a rehearsal."
        )
    if home_land_factor not in REPORT_HOME_LAND_FACTORS:
        report.warnings.append(
            "The report uses a home land factor of 1 for route (a) and 0.933 for route (b)."
        )

    manifest = check(
        f"Write this project's own manifest, as in {GUIDE}. Microcosm's release_manifest.json "
        "is a different file.",
        load_manifest, manifest_path,
    )
    if manifest is None:
        return report
    if manifest.illustrative:
        report.warnings.append(
            "The manifest says the data is made up. For real households, remove 'illustrative'."
        )
    if manifest.policyengine_uk_version != REPORT_POLICYENGINE_UK:
        report.warnings.append(
            f"The report's text describes policyengine-uk {REPORT_POLICYENGINE_UK}, not "
            f"{manifest.policyengine_uk_version}."
        )
    check(
        "It writes files on this computer and sends nothing anywhere.",
        check_confirmed, manifest, confirm_public,
    )
    check(f"Add one, as in {GUIDE}.", check_named, manifest)
    for problem in engine_problems(manifest, release_module.installed_version):
        report.problems.append(f"{problem}. Install the versions the manifest pins.")
    matching = set()
    for data_file in manifest.files:
        if problem := file_problem(data_file, data_dir):
            report.problems.append(f"{problem}. Get the file the manifest pins.")
        else:
            matching.add(data_file.role)
    release = VerifiedRelease(
        manifest, Path(data_dir), {each.name: Path(data_dir) / each.name for each in manifest.files}
    )
    names = None
    if release_module.CONSTITUENCY_NAMES_ROLE in matching:
        names = check(
            "Use a file of July 2024 constituencies with 'code' and 'name' columns.",
            load_constituency_names, release,
        )
    if DATASET_ROLE not in matching:
        report.warnings.append("The dataset's contents weren't checked, because of the above.")
        return report
    # Reading can fail in many ways, and each leaves nothing more to check.
    check(
        "Fix this first, then run preflight again. More checks may follow.",
        _check_dataset, report, release.dataset_path, manifest, names, deferral, sdlt_method,
        year, pattern,
    )
    return report


def _check_dataset(
    report: Report, path: Path, manifest: ReleaseManifest, names: dict | None,
    deferral: DeferralFile | None, sdlt_method: str, year: int, pattern: LandPattern | None,
) -> None:
    import_module("policyengine_uk.data").UKSingleYearDataset.validate_file_path(str(path))
    with pd.HDFStore(path, mode="r") as store:
        # No rows, so this gives column names and types only.
        columns = {table: list(store.select(table, stop=0)) for table in IDENTIFIERS}
        file_year = int(str(store["time_period"].iloc[0])[:4])
        for problem in dataset_file_problems(
            path, columns["household"], file_year, manifest.dataset_year, year
        ):
            report.problems.append(f"{problem}. Correct the year or use another build.")
        missing = [
            f"{table}.{name}" for table, needed in IDENTIFIERS.items()
            for name in needed if name not in columns[table]
        ]
        if CONSTITUENCY_COLUMN not in columns["household"]:
            missing.append(f"household.{CONSTITUENCY_COLUMN}")
        if missing:
            report.problems.append(
                f"the dataset lacks {', '.join(missing)}. Use Microcosm's dense build."
            )
        defaults = [name for name in SILENT_DEFAULTS if name not in columns["household"]]
        if defaults:
            report.problems.append(
                f"the dataset lacks {', '.join(defaults)}. publish wouldn't stop, but "
                "policyengine-uk would use a default for every household. Use Microcosm's "
                "dense build."
            )
        if HOME_LAND not in columns["household"]:
            report.warnings.append(
                f"The dataset lacks {HOME_LAND}, so land under every home would come from "
                "policyengine-uk's regional shares."
            )
        if missing or defaults:
            report.warnings.append("The dataset's values weren't checked, because of the above.")
            return
        tables = {table: store[table] for table in IDENTIFIERS}
    _check_values(
        report, *tables.values(), manifest, names, deferral, sdlt_method, pattern, year,
    )


def _check_values(
    report, person, benunit, household, manifest, names, deferral, sdlt_method, pattern, year
) -> None:
    check = report.attempt
    another_build = "Use another build, or ask Microcosm's maintainers."
    run = _FileRun(household, person)
    linked = check(another_build, _check_ids, household, person, benunit["benunit_id"])
    if empty := [
        name for table in (person, benunit, household) for name in table if table[name].isna().any()
    ]:
        report.problems.append(
            f"policyengine-uk refuses missing values, as in {', '.join(empty)}. {another_build}"
        )
    # The engine sorts households by id and stores each id in 32 bits.
    ids = household["household_id"].to_numpy()
    if not np.issubdtype(ids.dtype, np.integer):
        # Converting them would fail with a message that shows an id.
        report.problems.append(f"household_id isn't a whole number. {another_build}")
        return
    if not np.array_equal(ids, np.sort(ids).astype(np.int32)):
        report.problems.append(
            "households aren't in order of household_id, or an id doesn't fit in 32 bits, so "
            f"the engine's order would differ from the dataset's. {another_build}"
        )
    if linked and "is_household_head" in person:
        check(another_build, head_ages, run)
    sources = check(
        "Set clone_id_multiplier in the manifest, or use a build with source_household_key.",
        source_household_ids, run, manifest.clone_id_multiplier,
    )
    region = check(another_build, regions, run)
    if region is None:
        return
    weight = check(another_build, household_values, run, "household_weight")
    if weight is None:
        return
    if pattern:
        check(
            "Use the land file from the Microcosm commit the dataset was built from.",
            mhclg_home_land, household, pattern,
        )
    if not household["tenure_type"].isin(TENURE_CATEGORIES).all():
        report.problems.append(f"tenure_type has a value policyengine-uk refuses. {another_build}")
    included = region != MODEL_REGION_CODES["NORTHERN_IRELAND"]
    tenure = tenures(run)
    if sources is not None:
        # Only the labels and weights come from the file. The rest is for the engine.
        labels = {
            **{name: np.zeros(included.sum()) for name in NUMERIC_ARRAYS},
            "weight": weight[included],
            "constituency": household[CONSTITUENCY_COLUMN].to_numpy()[included],
            "region": region[included],
            "source_household_id": sources[included],
        }
        checked = check(another_build, validate_table_arrays, labels)
        if checked and names:
            check(
                "Name exactly the constituencies in the dataset. Those in Northern Ireland "
                "don't matter.",
                check_constituency_names, names, checked["constituency"], checked["weight"],
            )
    owners = np.isin(tenure, OWNER_TENURES)
    # Stamp duty land tax covers England and Northern Ireland.
    liable = ~np.isin(region, [MODEL_REGION_CODES[each] for each in ("WALES", "SCOTLAND")])
    if sdlt_method == "annualised":
        _check_chances(report, run, weight * (owners & included & liable))
    value = run.calculate("main_residence_value")
    price = run.household_column(PRICE)
    stored = price is not None
    if not stored:
        price = value * run.calculate("property_purchased")
    bought = liable & (price > 0)
    if stored and year > manifest.dataset_year and bought.any():
        report.problems.append(
            f"the dataset stores what this year's buyers paid in {manifest.dataset_year}, and "
            f"policyengine-uk brings only the homes' values up to {year}, so a price wouldn't "
            f"be its home's value. Use a build without {PRICE}."
        )
    # The drawn method needs the right price too, but lets a tenant be a buyer.
    tenants_stop = sdlt_method == "annualised" and not (price != value)[bought].any()
    check(
        ANOTHER_METHOD if tenants_stop else another_build,
        check_drawn_buyers, price, value, bought, included & ~owners if tenants_stop else None,
    )
    if deferral:
        not_covered = check(
            "Leave out --transition-params, or use a build with land under main homes.",
            check_home_land,
            {
                "region": region[included], "tenure": tenure[included],
                "weight": weight[included], "supplied_home_land": supplied_home_land(run)[included],
            },
        )
        if not_covered:
            report.warnings.append(
                "Deferral leaves out regions without land values for owners' homes: "
                f"{', '.join(REGION_NAMES[code] for code in not_covered)}."
            )


def _check_ids(household, person, benunit_id) -> bool:
    contract = import_module("policyengine_uk.data.entity_contract")
    try:
        contract.check_entity_tables(
            *(person[name] for name in IDENTIFIERS["person"]), benunit_id,
            household["household_id"],
        )
    except contract.UKDatasetContractError:
        # Its message points at a row, so don't repeat it.
        raise ValueError(
            "ids of people, benefit units or households repeat, or don't match between tables"
        ) from None
    return True


def _check_chances(report, run, covered) -> None:
    share = report.attempt(ANOTHER_METHOD, share_with_chance, run, covered)
    if share is not None and share < MIN_OWNERS_WITH_CHANCE:
        report.problems.append(
            "too few owners have a chance of buying above zero where stamp duty applies: at "
            f"least {MIN_OWNERS_WITH_CHANCE:.0%} must. {ANOTHER_METHOD}"
        )
