"""Build internal checks in a gitignored .internal directory."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from . import release as release_module
from .constituency import CONSTITUENCY_CODE_PATTERN, build_internal_table
from .land_pattern import DEFAULT_LAND_PATTERN, check_pattern_options, load_land_pattern
from .release import (
    CONSTITUENCY_NAMES_ROLE,
    ReleaseManifest,
    VerifiedRelease,
    load_manifest,
    verify,
)
from .sdlt import DEFAULT_SDLT_METHOD
from .simulate import (
    DEFAULT_NORTHERN_IRELAND,
    Engine,
    PolicyEngineUKEngine,
    simulate,
    simulate_scenarios,
)
from .swap import DEFAULT_LAND_VARIABLE, LAND_BASE_DESCRIPTIONS, SCENARIOS, get_scenario

INTERNAL_DIR_NAME = ".internal"
# .gitignore lines that ignore a .internal folder beside the .gitignore.
_GITIGNORE_ENTRIES = frozenset({".internal", ".internal/", "/.internal", "/.internal/"})
DEFAULT_OUTPUT_DIR = Path(INTERNAL_DIR_NAME) / "constituency"
INTERNAL_NOTE = "Internal table: never commit or publish."


class OutputLocationError(ValueError):
    """The output directory is not inside a gitignored .internal folder."""


def default_engine() -> Engine:
    return PolicyEngineUKEngine()


def _lists_internal(gitignore: Path) -> bool:
    if not gitignore.is_file():
        return False
    lines = gitignore.read_text(encoding="utf-8", errors="replace").splitlines()
    return any(line.strip() in _GITIGNORE_ENTRIES for line in lines)


def ensure_internal_dir(output_dir: Path) -> Path:
    """Refuse any output directory outside a gitignored ``.internal`` folder.

    The path must run through a ``.internal`` folder whose parent directory
    holds a ``.gitignore`` listing it, as the repository root's does. So a
    ``.internal`` folder nested elsewhere, such as inside the dashboard's
    statically served ``public`` folder, is refused even though the root
    ``.gitignore`` pattern would also keep it out of git.
    """
    resolved = Path(output_dir).expanduser().resolve()
    if INTERNAL_DIR_NAME not in resolved.parts:
        raise OutputLocationError(
            f"internal tables go only inside a '{INTERNAL_DIR_NAME}/' folder; "
            f"refusing to write to {resolved}"
        )
    project_root = Path(*resolved.parts[: resolved.parts.index(INTERNAL_DIR_NAME)])
    if not _lists_internal(project_root / ".gitignore"):
        raise OutputLocationError(
            f"internal tables go only inside a '{INTERNAL_DIR_NAME}/' folder that "
            "sits beside a .gitignore listing it, as at the repository root; "
            f"refusing to write to {resolved}"
        )
    return resolved


def check_writable(directory: Path) -> None:
    """Refuse a folder that can't be written to, before a long run and not after it."""
    directory = Path(directory).expanduser().resolve()
    existing = next(each for each in (directory, *directory.parents) if each.exists())
    if not existing.is_dir() or not os.access(existing, os.W_OK | os.X_OK):
        raise OutputLocationError(f"can't write to {directory}")


def check_public_dir(public_dir: Path, deferral: object) -> None:
    """Refuse a folder for the public table that is private, or holds an old deferral file."""
    if INTERNAL_DIR_NAME in Path(public_dir).expanduser().resolve().parts:
        raise OutputLocationError("write the public table outside .internal/")
    if not deferral and (Path(public_dir) / "transitions.csv").exists():
        raise ValueError("remove the old transitions.csv, which these results wouldn't match")


def check_confirmed(manifest: ReleaseManifest, confirm_public: bool) -> None:
    if not manifest.illustrative and not confirm_public:
        raise ValueError("real results need --confirm-public")


def check_named(manifest: ReleaseManifest) -> None:
    if not manifest.illustrative and manifest.file_with_role(CONSTITUENCY_NAMES_ROLE) is None:
        raise ValueError("real results need a constituency_names file in the manifest")


def load_constituency_names(verified: VerifiedRelease) -> dict[str, str] | None:
    path = verified.path_for_role(CONSTITUENCY_NAMES_ROLE)
    if path is None:
        return None
    frame = pd.read_csv(path, dtype=str)
    missing = {"code", "name"} - set(frame.columns)
    if missing:
        raise ValueError(f"constituency names file lacks columns: {sorted(missing)}")
    if frame["code"].duplicated().any():
        raise ValueError("constituency names file repeats a code")
    if malformed := sum(not CONSTITUENCY_CODE_PATTERN.match(str(code)) for code in frame["code"]):
        raise ValueError(f"constituency names file has {malformed} malformed codes")
    return dict(zip(frame["code"], frame["name"]))


def _stem(*parts: object) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", "_".join(str(part) for part in parts))


def run(
    manifest_path: Path,
    data_dir: Path,
    *,
    scenario: str = "A",
    year: int,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    land_variable: str = DEFAULT_LAND_VARIABLE,
    northern_ireland: str = DEFAULT_NORTHERN_IRELAND,
    home_land_factor: float = 1.0,
    sdlt_method: str = DEFAULT_SDLT_METHOD,
    allow_sdlt_gap: bool = False,
    engine: Engine | None = None,
    version_lookup: Callable[[str], str | None] | None = None,
    built_at: str | None = None,
) -> dict[str, Path]:
    """Write the internal table and return its path."""
    output_dir = ensure_internal_dir(output_dir)
    swap_scenario = get_scenario(scenario)
    manifest = load_manifest(manifest_path)
    verified = verify(
        manifest,
        data_dir,
        version_lookup=version_lookup or release_module.installed_version,
    )
    names = load_constituency_names(verified)

    result = simulate(
        verified,
        swap_scenario,
        year=year,
        engine=engine or default_engine(),
        land_variable=land_variable,
        northern_ireland=northern_ireland,
        home_land_factor=home_land_factor,
        sdlt_method=sdlt_method,
        allow_sdlt_gap=allow_sdlt_gap,
    )
    rows = build_internal_table(result.arrays, constituency_names=names)

    built_at = built_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    header = {
        "internal": True,
        "note": INTERNAL_NOTE,
        "illustrative": manifest.illustrative,
        "provenance": manifest.provenance(built_at),
        "scenario": result.swap.scenario_block(year),
        "land_variable": land_variable,
        "company_land_share": result.company_land_share,
        "supplied_home_land_share": result.supplied_home_land_share,
        "home_land_factor": home_land_factor,
        "data_year": result.data_year,
        "northern_ireland": northern_ireland,
        "land_base_description": LAND_BASE_DESCRIPTIONS[land_variable],
        "closed_form_gap_gbp": result.closed_form_gap,
    }
    if result.sdlt_method:
        header["sdlt_method"] = result.sdlt_method
    if result.main_home_sdlt_totals:
        header["main_home_sdlt_totals_gbp"] = result.main_home_sdlt_totals
    output_dir.mkdir(parents=True, exist_ok=True)
    parts = [manifest.release, swap_scenario.id, year, land_variable]
    if home_land_factor != 1:
        parts.append(f"homes-x{home_land_factor}")
    if result.sdlt_method:
        parts.append(f"sdlt-{result.sdlt_method}")
    stem = _stem(*parts)
    table_path = output_dir / f"{stem}.table.json"
    table_path.write_text(json.dumps({**header, "rows": rows}, indent=2) + "\n")
    return {"table": table_path}


def publish(
    manifest_path: Path,
    data_dir: Path,
    *,
    year: int,
    public_dir: Path,
    internal_dir: Path = DEFAULT_OUTPUT_DIR,
    land_variable: str = DEFAULT_LAND_VARIABLE,
    home_land_factor: float = 1.0,
    sdlt_method: str = DEFAULT_SDLT_METHOD,
    allow_sdlt_gap: bool = False,
    confirm_public: bool = False,
    engine: Engine | None = None,
    version_lookup: Callable[[str], str | None] | None = None,
    built_at: str | None = None,
    transition_params: Path | None = None,
    land_pattern: str = DEFAULT_LAND_PATTERN,
    land_file: Path | None = None,
) -> dict[str, Path]:
    """Run both swaps, then write the public table and private support counts.

    ``transition_params`` is a folder with a deferral design to publish too. The
    support counts then compare its test with the pension age test.
    ``land_pattern`` "mhclg" divides England's main-home land by authority as in
    ``land_file``, for the report's comparison with the main run.
    """
    # policyengine is an optional dependency, needed only here.
    from .publish import seat_group_support, write_table
    from .transition import deferral_support, load_deferral

    check_pattern_options(land_pattern, land_file, home_land_factor, transition_params)
    pattern = load_land_pattern(land_file) if land_file else None
    internal_dir = ensure_internal_dir(internal_dir)
    deferral = load_deferral(transition_params) if transition_params else None
    # Refuse before the long run, not after it.
    check_public_dir(public_dir, deferral)
    check_writable(public_dir)
    check_writable(internal_dir)
    manifest = load_manifest(manifest_path)
    check_confirmed(manifest, confirm_public)
    check_named(manifest)
    verified = verify(
        manifest, data_dir, version_lookup=version_lookup or release_module.installed_version
    )
    names = load_constituency_names(verified)
    results = simulate_scenarios(
        verified,
        tuple(SCENARIOS.values()),
        year=year,
        engine=engine or default_engine(),
        land_variable=land_variable,
        home_land_factor=home_land_factor,
        sdlt_method=sdlt_method,
        allow_sdlt_gap=allow_sdlt_gap,
        land_pattern=pattern,
    )
    support = {
        "internal": True,
        "note": INTERNAL_NOTE,
        "illustrative": manifest.illustrative,
        "microcosm_release": manifest.release,
        "year": year,
        "home_land_factor": home_land_factor,
        "sdlt_method": sdlt_method,
        # Never public: the drawn total can rest on few buyers.
        "main_home_sdlt_totals_gbp": {
            result.swap.scenario.id: result.main_home_sdlt_totals for result in results
        },
        "income_groups_within_constituencies": seat_group_support(results),
    }
    if pattern:
        support["land_pattern"] = pattern.name
        support["land_file_sha256"] = pattern.file_sha256
        support["land_pattern_effect"] = results[0].land_pattern_effect
    if deferral:
        [swap] = [each for each in results if each.swap.scenario.id == deferral.params.scenario]
        support["deferral"] = deferral_support(swap.arrays, deferral.params)
    paths = write_table(
        results, manifest, year=year, output_dir=public_dir, constituency_names=names,
        confirm_public=confirm_public, built_at=built_at, deferral=deferral,
    )
    internal_dir.mkdir(parents=True, exist_ok=True)
    parts = [
        manifest.release, year, land_variable, f"homes-x{home_land_factor}", f"sdlt-{sdlt_method}"
    ]
    if pattern:
        parts.append(f"land-{pattern.name}")
    support_path = internal_dir / f"{_stem(*parts)}.support.json"
    support_path.write_text(json.dumps(support, indent=2) + "\n")
    return {**paths, "support": support_path}
