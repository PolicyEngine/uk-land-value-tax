"""Publish both swaps from one baseline using policyengine.disclosure."""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

import numpy as np
from policyengine.disclosure import (
    AreaWeights,
    DisclosureError,
    Release,
    estimate_change,
    validate_public,
)

from .constituency import GB_CODE, GB_NAME, REGION_NAMES, validate_table_arrays
from .protection import (
    DEFAULT_LIMITS,
    DEFAULT_PROTECTION_HOUSEHOLDS,
    DEFAULT_TIME_BUDGET_S,
    WorkLimits,
)
from .release import ReleaseManifest, sha256_of
from .release_checks import (
    DEFAULT_CANDIDATE_LIMIT,
    DEFAULT_STALLED_ROUNDS,
    read_prior,
    resolve,
)
from .simulate import CLOSED_FORM_TOLERANCE_GBP, SimulationResult, check_swap_change
from .swap import SCENARIOS, STAMP_DUTY_LAND_TAX

GEOGRAPHIES = ("constituency", "region", "national")
AXES = ("income", "wealth")
AVERAGE = "average_change"
GROUP_OUTCOMES = (AVERAGE, "share_gaining", "share_losing")
OUTCOMES = (*GROUP_OUTCOMES, "relative_change", "share_no_change")
A, B = (SCENARIOS[key].id for key in ("A", "B"))


def _levels(arrays):
    """The labels also give the layer each child area's parent in each tiling."""
    labels = {
        "constituency": arrays["constituency"],
        "region": arrays["region"],
        "national": np.full(len(arrays["weight"]), GB_CODE),
    }
    nestings = [("constituency", "region"), ("region", "national")]
    for axis in AXES:
        tenth = arrays[f"{axis}_tenth"]
        group = np.where(tenth <= 3, "lower", np.where(tenth <= 7, "middle", "upper"))
        seat, region, national = (f"{level}_by_{axis}" for level in GEOGRAPHIES)
        national_group = f"{national}_group"
        grouped = [(region, "region"), (national_group, "national")]
        # The synthetic two-margin check recovered a withheld seat group
        # with both breakdowns present. Keep only income within seats.
        if axis == "income":
            grouped.append((seat, "constituency"))
            nestings.extend([(seat, "constituency"), (seat, region)])
        for level, base in grouped:
            labels[level] = np.array([f"{code}|{g}" for code, g in zip(labels[base], group)])
        labels[national] = np.array([f"{GB_CODE}|{t}" for t in tenth])
        nestings.extend(
            [
                (region, "region"),
                (region, national_group),
                (national, national_group),
                (national_group, "national"),
            ]
        )
    return labels, nestings


def _components(result: SimulationResult) -> dict[str, np.ndarray]:
    arrays = result.arrays
    parts = {"council_tax": arrays["council_tax"]}
    if STAMP_DUTY_LAND_TAX in result.swap.scenario.replaces:
        parts["stamp_duty"] = arrays["sdlt_annualised"] + arrays["residential_corporate_sdlt"]
    parts["land_value_tax"] = -arrays["land_value_tax"]
    change = arrays["reform_net_income"] - arrays["baseline_net_income"]
    parts["other"] = change - sum(parts.values())
    return {f"{result.swap.scenario.id}.{key}": value for key, value in parts.items()}


def _check_other(swap: str, parts: dict[str, np.ndarray]) -> float:
    # The closed form uses rate times land. The engine's own household
    # liabilities can differ even when the weighted totals match.
    other = np.abs(parts[f"{swap}.other"])
    if not np.isfinite(other).all():
        raise ValueError(f"{swap}.other must be finite for every household")
    maximum = float(other.max(initial=0.0))
    if maximum > CLOSED_FORM_TOLERANCE_GBP:
        count = np.count_nonzero(other > CLOSED_FORM_TOLERANCE_GBP)
        raise ValueError(
            f"{swap}.other has maximum absolute value {maximum} GBP, "
            f"with {count} household{'s' if count != 1 else ''} over the "
            f"closed-form tolerance of {CLOSED_FORM_TOLERANCE_GBP} GBP"
        )
    return maximum


def _estimates(results, year, release):
    a, b = results
    if any(r.northern_ireland != "exclude" for r in results):
        raise ValueError("Publication requires Northern Ireland exclusion")
    common = validate_table_arrays(a.arrays)
    validate_table_arrays(b.arrays)
    for name in (
        "source_household_id",
        "weight",
        "region",
        "constituency",
        "baseline_net_income",
        "council_tax",
        "land_value",
        "direct_land_value",
        "income_tenth",
        "wealth_tenth",
    ):
        if not np.array_equal(a.arrays[name], b.arrays[name]):
            raise ValueError(f"scenarios must share the same baseline '{name}'")
    if (common["region"] == "N92000002").any():
        raise ValueError("excluded Northern Ireland households reached publication")
    for result in results:
        check_swap_change(result.arrays, result.swap)

    baseline = common["baseline_net_income"]
    components = {r.swap.scenario.id: _components(r) for r in results}
    # Both checked residuals count as zero. Apply that rule before
    # subtraction, as their raw difference could exceed the tolerance.
    for swap, parts in components.items():
        parts[f"{swap}.other"] = np.zeros_like(baseline)
    reforms = {r.swap.scenario.id: r.arrays["reform_net_income"] for r in results}
    packages = [(key, list(parts)) for key, parts in components.items()]
    for parts in components.values():
        reforms.update({key: baseline + values for key, values in parts.items()})

    # B also equals A plus residential duty and the differences in LVT and
    # other effects. These differences are for checking only.
    difference = [A, f"{B}.stamp_duty"]
    for component in ("land_value_tax", "other"):
        key = f"difference.{component}"
        delta = components[B][f"{B}.{component}"] - components[A][f"{A}.{component}"]
        reforms[key] = baseline + delta
        difference.append(key)
    packages.append((B, difference))

    # The bootstrap assigns draws in first-seen source order. Sort sources
    # and all varying clone attributes before passing arrays to the layer.
    labels, nestings = _levels({**a.arrays, **common})
    order = np.lexsort(
        (
            *reforms.values(),
            baseline,
            common["weight"],
            a.arrays["income_tenth"],
            a.arrays["wealth_tenth"],
            common["constituency"],
            common["source_household_id"],
        )
    )
    ids = common["source_household_id"][order]
    weights = common["weight"][order]
    areas = {
        level: AreaWeights.from_labels(codes[order], weights) for level, codes in labels.items()
    }
    for level, geography in areas.items():
        for reform, income in reforms.items():
            release.add(
                estimate_change(
                    level=level,
                    year=year,
                    areas=geography,
                    reform=reform,
                    source_ids=ids,
                    baseline=baseline[order],
                    reformed=income[order],
                    settings=release.settings,
                )
            )
            # Packages require estimates at every level. The contract never
            # shows components of a group. Mark these unavailable up front
            # so they cannot cause secondary suppression of visible margins.
            if level not in GEOGRAPHIES and reform not in (A, B):
                for code in geography.area_codes:
                    release.withhold(
                        level=level,
                        area_code=code,
                        reform=reform,
                        year=year,
                        outcome=AVERAGE,
                    )
    for child, parent in nestings:
        release.add_nesting(child, parent)
    for package, parts in packages:
        release.add_package(package, parts)
    return areas, packages


def _public_rows(release, names):
    # The layer checks every package at every level. Project only the rows
    # requested by the contract, without changing any public estimate.
    frame = release.to_public().to_frame()
    main = frame.reform.isin([A, B])
    geography = frame.level.isin(GEOGRAPHIES)
    frame = frame.loc[
        (main & geography & frame.outcome.isin(OUTCOMES))
        | (main & ~geography & frame.outcome.isin(GROUP_OUTCOMES))
        | (
            ~main
            & geography
            & ~frame.reform.str.startswith("difference.")
            & (frame.outcome == AVERAGE)
        )
    ].copy()
    lookup = {**(names or {}), **REGION_NAMES, GB_CODE: GB_NAME}
    frame["area_name"] = (
        frame.area_code.str.split("|", regex=False).str[0].map(lambda code: lookup.get(code, code))
    )
    return frame


def _metadata(results, manifest, year, settings, built_at):
    if settings.change_tolerance < CLOSED_FORM_TOLERANCE_GBP:
        raise ValueError(f"change_tolerance must be at least {CLOSED_FORM_TOLERANCE_GBP} GBP")
    scenarios = []
    for result in results:
        info = result.swap.scenario_block(year)
        if info.get("revenue_neutral") is not True:
            raise ValueError("Publication requires a revenue-neutral swap for each scenario")
        parts = _components(result)
        scenarios.append(
            {
                "reform": info["id"],
                "label": info["label"],
                "lvt_rate": info["lvt_rate"],
                "revenue_neutral": info["revenue_neutral"],
                "revenue_relative_gap": info["revenue_relative_gap"],
                "revenue_relative_tolerance": info["revenue_relative_tolerance"],
                "replaces": info["replaces"],
                "year": year,
                "components": list(parts),
                "max_abs_other_gbp": _check_other(info["id"], parts),
            }
        )
    return {
        "schema_version": "2",
        "illustrative": manifest.illustrative,
        **manifest.provenance(built_at or datetime.now(UTC).isoformat()),
        "land_variable": results[0].land_variable,
        "company_land_share": results[0].company_land_share,
        "northern_ireland": results[0].northern_ireland,
        "disclosure": settings.model_dump(
            include={
                "min_sources",
                "min_n_eff",
                "max_top_share",
                "min_rest_share",
                "noise",
                "interval",
            }
        ),
        "scenarios": scenarios,
    }


def _write_audit(release, frame, directory):
    # The layer guards this directory against use inside any git checkout.
    destination = directory / "disclosure_audit.csv"
    if destination.is_symlink() or (destination.exists() and destination.stat().st_nlink > 1):
        raise ValueError("Refusing to write a private audit through a link")
    audit = release.write_audit(directory)
    counts = (frame.tier == "withheld").groupby([frame.level, frame.reform]).sum()
    path = audit.with_name("withheld_by_level_and_reform.csv")
    with TemporaryDirectory(dir=audit.parent) as temp:
        summary = Path(temp) / path.name
        counts.rename("withheld").to_csv(summary)
        summary.chmod(0o600)
        summary.replace(path)


def _replace_outputs(directory: Path, staged: dict[str, Path]) -> dict[str, Path]:
    """Install the staged files in order, rolling back the set on failure."""
    outputs = {key: directory / path.name for key, path in staged.items()}
    backup = Path(mkdtemp(prefix=".previous-", dir=directory))
    keep_backup = False
    attempted = []
    try:
        # Make every backup before touching any destination. Preserve links
        # themselves so restoring a release never writes through a link.
        for dest in outputs.values():
            if dest.exists() or dest.is_symlink():
                shutil.copy2(dest, backup / dest.name, follow_symlinks=False)
        for key, path in staged.items():
            attempted.append(key)
            path.replace(outputs[key])
    except BaseException as failure:
        for key in reversed(attempted):
            dest = outputs[key]
            old = backup / dest.name
            try:
                if staged[key].exists():
                    continue  # The failed replace left this destination untouched.
                if old.exists() or old.is_symlink():
                    try:
                        old.replace(dest)
                    except OSError:
                        # Retry with a same-filesystem rename on POSIX.
                        old.rename(dest)
                else:
                    dest.unlink(missing_ok=True)
            except OSError as error:
                # Still restore the other files. Preserve any remaining
                # backups if the filesystem refuses both attempts.
                keep_backup = True
                failure.add_note(f"Could not restore {dest} ({error}). Check {backup}")
        raise
    finally:
        if not keep_backup:
            shutil.rmtree(backup)
    return outputs


def publish(
    results: list[SimulationResult],
    manifest: ReleaseManifest,
    *,
    year: int,
    output_dir: Path,
    constituency_names: dict[str, str] | None = None,
    built_at: str | None = None,
    prior_public: Path | None = None,
    audit_dir: Path | None = None,
    confirm_public: bool = False,
    protection_households: int = DEFAULT_PROTECTION_HOUSEHOLDS,
    time_budget_s: float = DEFAULT_TIME_BUDGET_S,
    limits: WorkLimits = DEFAULT_LIMITS,
    candidate_limit: int = DEFAULT_CANDIDATE_LIMIT,
    stalled_rounds: int = DEFAULT_STALLED_ROUNDS,
) -> dict[str, Path]:
    """Check one joint release and validate the staged CSV before replacing any files."""
    if not manifest.illustrative and not confirm_public:
        raise ValueError("Real results require --confirm-public")
    directory = Path(output_dir).expanduser().resolve()
    if audit_dir is not None:
        audit_dir = Path(audit_dir).expanduser().resolve()
        if audit_dir.is_relative_to(directory) or directory.is_relative_to(audit_dir):
            raise ValueError("Keep the private audit and public output directories separate")
    prior = read_prior(prior_public)
    release = Release(prior_public=prior, acknowledge=["unchecked_overlap"])
    if [r.swap.scenario.id for r in results] != [A, B]:
        raise ValueError("publish requires scenarios A and B in order")
    metadata = _metadata(results, manifest, year, release.settings, built_at)
    areas, packages = _estimates(results, year, release)
    counts = []
    frame = resolve(
        release,
        areas,
        packages,
        prior,
        rates={r.swap.scenario.id: r.swap.rate for r in results},
        select=lambda: _public_rows(release, constituency_names),
        protection_households=protection_households,
        time_budget_s=time_budget_s,
        limits=limits,
        candidate_limit=candidate_limit,
        stalled_rounds=stalled_rounds,
        protection_counts=counts,
    )
    metadata["disclosure"].update(
        protection_households=protection_households,
        time_budget_s=time_budget_s,
        **asdict(limits),
        candidate_limit=candidate_limit,
        stalled_rounds=stalled_rounds,
        protection_counts=counts,
    )
    if audit_dir is not None:
        _write_audit(release, frame, audit_dir)
    directory.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=directory) as staging:
        csv = Path(staging) / "results.csv"
        meta = Path(staging) / "results.meta.json"
        frame.to_csv(csv, index=False)
        if problems := validate_public(csv):
            raise DisclosureError("Invalid public results: " + "; ".join(problems))
        metadata["results_sha256"] = sha256_of(csv)
        meta.write_text(json.dumps(metadata, indent=2, allow_nan=False) + "\n")
        return _replace_outputs(directory, {"results": csv, "meta": meta})
