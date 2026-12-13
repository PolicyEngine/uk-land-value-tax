"""verify -> simulate -> constituency tables -> internal files.

The ``constituencies`` CLI subcommand runs this. It writes only internal
files, inside a ``.internal/`` folder (gitignored): the internal table and the
disclosure cells. Neither is a published file; the disclosure pass reads them
later and writes what may be published.

Not yet run on real data: the simulate step it calls has only run against a
mocked engine.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import pandas as pd

from . import release as release_module
from .constituency import build_tables_and_cells
from .release import CONSTITUENCY_NAMES_ROLE, VerifiedRelease, load_manifest, verify
from .simulate import Engine, PolicyEngineUKEngine, simulate
from .swap import DEFAULT_LAND_VARIABLE, get_scenario

INTERNAL_DIR_NAME = ".internal"
DEFAULT_OUTPUT_DIR = Path(INTERNAL_DIR_NAME) / "constituency"
INTERNAL_NOTE = (
    "Internal table: never commit or publish. The disclosure pass produces "
    "the files that may be published."
)


class OutputLocationError(ValueError):
    """The output directory is not inside a .internal folder."""


def default_engine() -> Engine:
    return PolicyEngineUKEngine()


def ensure_internal_dir(output_dir: Path) -> Path:
    """Refuse any output directory that is not inside a ``.internal`` folder."""
    resolved = Path(output_dir).expanduser().resolve()
    if INTERNAL_DIR_NAME not in resolved.parts:
        raise OutputLocationError(
            f"internal tables go only inside a '{INTERNAL_DIR_NAME}/' folder; "
            f"refusing to write to {resolved}"
        )
    return resolved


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
    engine: Engine | None = None,
    version_lookup: Callable[[str], str | None] | None = None,
    built_at: str | None = None,
) -> dict[str, Path]:
    """Run every step and write the internal table and cells; return their paths."""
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
    )
    rows, cells = build_tables_and_cells(result.arrays, constituency_names=names)

    built_at = built_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    header = {
        "internal": True,
        "note": INTERNAL_NOTE,
        "illustrative": manifest.illustrative,
        "provenance": manifest.provenance(built_at),
        "scenario": result.swap.scenario_block(year),
        "land_variable": land_variable,
        "closed_form_check": result.closed_form_check,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = _stem(manifest.release, swap_scenario.id, year)
    table_path = output_dir / f"{stem}.table.json"
    cells_path = output_dir / f"{stem}.cells.json"
    table_path.write_text(json.dumps({**header, "rows": rows}, indent=2) + "\n")
    serialisable_cells = [
        {**cell, "members": sorted(cell["members"])} for cell in cells
    ]
    cells_path.write_text(
        json.dumps({**header, "cells": serialisable_cells}, indent=2) + "\n"
    )
    return {"table": table_path, "cells": cells_path}
