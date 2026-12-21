"""Publish both swaps from one baseline using policyengine.disclosure."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from policyengine.disclosure import (
    AreaWeights,
    DisclosureError,
    Release,
    estimate_change,
    validate_public,
)

from .constituency import REGION_NAMES, UK_CODE, UK_NAME, validate_table_arrays
from .release import ReleaseManifest, sha256_of
from .release_checks import read_prior, resolve
from .simulate import SimulationResult
from .swap import SCENARIOS, STAMP_DUTY_LAND_TAX
from .transition import DesignParams
from .transition_publish import FileDesign, TransitionReforms, transition_reforms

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
        "national": np.full(len(arrays["weight"]), UK_CODE),
    }
    nestings = [("constituency", "region"), ("region", "national")]
    for axis in AXES:
        tenth = arrays[f"{axis}_tenth"]
        group = np.where(tenth <= 3, "lower", np.where(tenth <= 7, "middle", "upper"))
        seat, region, national = (f"{level}_by_{axis}" for level in GEOGRAPHIES)
        uk_group = f"{national}_group"
        grouped = [(region, "region"), (uk_group, "national")]
        # The synthetic two-margin check recovered a withheld seat group
        # with both breakdowns present. Keep only income within seats.
        if axis == "income":
            grouped.append((seat, "constituency"))
            nestings.extend([(seat, "constituency"), (seat, region)])
        for level, base in grouped:
            labels[level] = np.array([f"{code}|{g}" for code, g in zip(labels[base], group)])
        labels[national] = np.array([f"{UK_CODE}|{t}" for t in tenth])
        nestings.extend(
            [
                (region, "region"),
                (region, uk_group),
                (national, uk_group),
                (uk_group, "national"),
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


def _add_static(release, estimate, *, has_designs):
    release.add(estimate)
    # Without designs, grouped parts are unavailable by construction.
    # For a joint release, check parts throughout the hierarchy. Marking
    # local parts withheld here can hide the matching national groups by
    # containment. The public projection still drops all grouped parts.
    if has_designs or estimate.level in GEOGRAPHIES or estimate.reform in (A, B):
        return
    for code in estimate.areas.area_codes:
        release.withhold(
            level=estimate.level,
            area_code=code,
            reform=estimate.reform,
            year=estimate.year,
            outcome=AVERAGE,
        )


def _estimates(results, year, release, transition_params, *, reference=None):
    a, b = results
    if [r.swap.scenario.id for r in results] != [A, B]:
        raise ValueError("publish requires scenarios A and B in order")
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

    baseline = common["baseline_net_income"]
    components = {r.swap.scenario.id: _components(r) for r in results}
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

    transitions = transition_reforms(results, transition_params)

    # The bootstrap assigns draws in first-seen source order. Sort sources
    # and all varying clone attributes before passing arrays to the layer.
    labels, nestings = _levels({**a.arrays, **common})
    order = np.lexsort(
        (
            *transitions.at_level("national").values(),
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
    runs = set()
    for level, geography in areas.items():
        extra = {key: baseline + change for key, change in transitions.at_level(level).items()}
        for reform, income in (reforms | extra).items():
            runs.add((level, reform))
            estimate = estimate_change(
                level=level,
                year=year,
                areas=geography,
                reform=reform,
                source_ids=ids,
                baseline=baseline[order],
                reformed=income[order],
                settings=release.settings,
            )
            if reform in extra:
                release.add(estimate)
            else:
                _add_static(release, estimate, has_designs=bool(transitions.net))
                if reference is not None:
                    _add_static(reference, estimate, has_designs=False)
    for target in (release, reference):
        if target is None:
            continue
        for child, parent in nestings:
            target.add_nesting(child, parent)
        for package, parts in packages:
            target.add_package(package, parts)
    for package, parts in transitions.packages:
        release.add_package(package, parts)
    return areas, packages + transitions.packages, runs, transitions


def _public_rows(release, names, transitions):
    # The layer checks every package at every level. Project only the rows
    # requested by the contract, without changing any public estimate.
    frame = release.to_public().to_frame()
    main = frame.reform.isin([A, B, *transitions.net])
    geography = frame.level.isin(GEOGRAPHIES)
    components = frame.reform.isin(
        f"{scenario}.{part}"
        for scenario in (A, B)
        for part in ("council_tax", "stamp_duty", "land_value_tax", "other")
    )
    frame = frame.loc[
        (main & geography & frame.outcome.isin(OUTCOMES))
        | (main & ~geography & frame.outcome.isin(GROUP_OUTCOMES))
        | (components & geography & (frame.outcome == AVERAGE))
        | (frame.reform.isin(transitions.deferred) & frame.outcome.isin([AVERAGE, "share_gaining"]))
        | (frame.reform.isin(transitions.receipts) & (frame.outcome == "total_change"))
    ].copy()
    lookup = {**(names or {}), **REGION_NAMES, UK_CODE: UK_NAME}
    frame["area_name"] = (
        frame.area_code.str.split("|", regex=False).str[0].map(lambda code: lookup.get(code, code))
    )
    return frame


def _metadata(results, manifest, year, settings, built_at):
    scenarios = []
    for result in results:
        info = result.swap.scenario_block(year)
        scenarios.append(
            {
                "reform": info["id"],
                "label": info["label"],
                "lvt_rate": info["lvt_rate"],
                "replaces": info["replaces"],
                "year": year,
                "components": list(_components(result)),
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
    transition_params: Sequence[DesignParams | FileDesign] | None = None,
) -> dict[str, Path]:
    """Check one joint release and validate all staged CSVs before replacing any files."""
    if not manifest.illustrative and not confirm_public:
        raise ValueError("Real results require --confirm-public")
    directory = Path(output_dir).expanduser().resolve()
    if audit_dir is not None:
        audit_dir = Path(audit_dir).expanduser().resolve()
        if audit_dir.is_relative_to(directory) or directory.is_relative_to(audit_dir):
            raise ValueError("Keep the private audit and public output directories separate")
    prior = read_prior(prior_public)
    release = Release(prior_public=prior, acknowledge=["unchecked_overlap"])
    # Share the static estimates, including bootstrap draws, with a reference
    # check. Only the joint release supplies rows for publication.
    reference = (
        Release(prior_public=prior, acknowledge=["unchecked_overlap"]) if transition_params else None
    )
    areas, packages, runs, transitions = _estimates(
        results, year, release, transition_params or (), reference=reference
    )
    resolve(release, areas, packages, prior, runs=runs, aliases=transitions.aliases)
    frame = _public_rows(release, constituency_names, transitions)
    metadata = _metadata(results, manifest, year, release.settings, built_at)
    tables = {"results": frame}
    if reference is not None:
        static_packages = [p for p in packages if p not in transitions.packages]
        resolve(reference, areas, static_packages, prior)
        expected = _public_rows(reference, constituency_names, TransitionReforms())
        extra = frame.reform.isin([*transitions.net, *transitions.deferred, *transitions.receipts])
        static = frame.loc[~extra]
        if not static.reset_index(drop=True).equals(expected.reset_index(drop=True)):
            raise DisclosureError("Joint disclosure checks would change the static results.csv")
        tables = {"results": static, "transitions": frame.loc[extra]}
        metadata["transitions"] = transitions.metadata
    if audit_dir is not None:
        _write_audit(release, frame, audit_dir)
    directory.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=directory) as staging:
        files = {}
        for name, table in tables.items():
            csv = Path(staging) / f"{name}.csv"
            table.to_csv(csv, index=False)
            if problems := validate_public(csv):
                raise DisclosureError(f"Invalid public {name}: " + "; ".join(problems))
            metadata[f"{name}_sha256"] = sha256_of(csv)
            files[name] = csv
        meta = Path(staging) / "results.meta.json"
        meta.write_text(json.dumps(metadata, indent=2, allow_nan=False) + "\n")
        files["meta"] = meta
        return {name: path.replace(directory / path.name) for name, path in files.items()}
