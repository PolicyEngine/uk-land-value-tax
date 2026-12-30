"""Divide the land under main homes in England as MHCLG's estimates would.

Microcosm's ``la_land_shares.json`` has the land under homes in each local
authority twice: its own estimate (``variants.central``), which the dataset's
main-home land comes from, and the same English total divided in proportion to
MHCLG's appraisal values (``mhclg_pattern.central``). MHCLG's pattern gives every
home in an authority the same land. Microcosm's estimate usually gives social
homes less than private ones, and the main homes moved here are owners'. So each
English main home's land is multiplied by the pattern's land per home over
Microcosm's land per private home, and then scaled so England's weighted total
stays the same. The land under social homes comes from
``stock_cells_structure.json``, in the same folder.

Microcosm limits a home's land to 0.9 of the home's value. Where it divides
England's land among authorities, it holds any authority above the full value of
its homes there, and scales up the others until the total is right
(``scale_cap_rescale``). This does the same with homes, at Microcosm's limit for
homes.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .constituency import MODEL_REGION_CODES, normalise_ids

LAND_PATTERNS = ("central", "mhclg")
DEFAULT_LAND_PATTERN = "central"
# Goes in the metadata, so the report can refuse a run made with another rule.
LAND_PATTERN_RATIO = "per_private_home"
LAND_FILE_KIND = "uk_la_land_shares"
STRUCTURE_FILE = "stock_cells_structure.json"
STRUCTURE_FILE_KIND = "uk_stock_cells_structure"

HOME_LAND = "main_residence_land_value"
HOME_LAND_SUPPLIED = "main_residence_land_value_supplied"
HOME_VALUE = "main_residence_value"
AUTHORITY_COLUMN = "la_code_oa"
# Microcosm's DEFAULT_LAND_CAP_SHARE, in household_land_overlay.py.
LAND_CAP_SHARE = 0.9
ENGLISH_REGIONS = [name for name, code in MODEL_REGION_CODES.items() if code.startswith("E")]


@dataclass(frozen=True)
class LandPattern:
    """MHCLG's land per home over Microcosm's per private home, by English authority."""

    name: str
    file_sha256: str
    ratios: Mapping[str, float]


def check_pattern_options(
    land_pattern: str, land_file: Path | None, home_land_factor: float,
    transition_params: Path | None,
) -> None:
    if land_pattern not in LAND_PATTERNS:
        raise ValueError(f"unknown land pattern {land_pattern!r}; choose from {LAND_PATTERNS}")
    if land_pattern == DEFAULT_LAND_PATTERN:
        if land_file:
            raise ValueError("--land-file is only for --land-pattern mhclg")
        return
    problems = []
    if not land_file:
        problems.append("--land-pattern mhclg needs --land-file, Microcosm's la_land_shares.json")
    if home_land_factor != 1:
        problems.append(
            "--land-pattern mhclg can't go with --home-land-factor, because the test keeps "
            "England's total"
        )
    if transition_params:
        problems.append(
            "--land-pattern mhclg can't go with --transition-params, because the report has no "
            "deferral on this pattern"
        )
    if problems:
        raise ValueError("; ".join(problems))


def _read(path: Path, kind: str) -> tuple[bytes, dict]:
    raw = path.read_bytes()
    source = json.loads(raw)
    if (source["kind"], source["schema_version"]) != (kind, 1):
        raise ValueError("another kind of file")
    return raw, source


def _by_authority(table: Mapping, column: str) -> dict[str, object]:
    code, wanted = table["columns"].index("local_authority"), table["columns"].index(column)
    found = {row[code]: row[wanted] for row in table["rows"]}
    if len(found) != len(table["rows"]):
        raise ValueError("an authority has more than one row")
    return found


def _content_sha256(source: Mapping) -> str:
    """Microcosm's ``resource_digest``: a file's content without its build date."""
    content = {key: value for key, value in source.items() if key != "built_on"}
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def load_land_pattern(path: Path) -> LandPattern:
    """MHCLG's pattern from Microcosm's la_land_shares.json and the file beside it."""
    path = Path(path)
    beside = path.with_name(STRUCTURE_FILE)
    reading, kind = path, LAND_FILE_KIND
    try:
        raw, source = _read(path, kind)
        homes, social = (_by_authority(source, name) for name in ("dwellings", "social_homes"))
        lands = (source["variants"]["central"]["land"], source["mhclg_pattern"]["central"]["land"])
        central, mhclg = (dict(zip(homes, land, strict=True)) for land in lands)
        expected = source["digests"]["structure_block_sha256"]
        reading, kind = beside, STRUCTURE_FILE_KIND
        _, structure = _read(beside, kind)
        social_land = _by_authority(structure["social"], "land_per_home_central")
        english = {
            code: [each.get(code) for each in (homes, social, central, mhclg, social_land)]
            for code in homes if code.startswith("E")
        }
        if any(isinstance(each, (str, bool, list, dict)) for row in english.values() for each in row):
            raise TypeError("a figure that isn't a number")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
        raise ValueError(
            f"{reading} isn't Microcosm's {kind} file, version 1 ({type(error).__name__})"
        ) from None
    if _content_sha256(structure) != expected:
        raise ValueError(f"{beside} isn't the file that {path.name} was made with")
    if not english:
        raise ValueError(f"{path} has no English authority")
    ratios = {code: _ratio(*row) for code, row in english.items()}
    if unusable := sum(ratio is None for ratio in ratios.values()):
        raise ValueError(f"{path} lacks usable land on both patterns for {unusable} authorities")
    return LandPattern("mhclg", hashlib.sha256(raw).hexdigest(), ratios)


def _ratio(homes, social, central, mhclg, social_land_per_home) -> float | None:
    """The pattern's land per home over Microcosm's per private home, or None."""
    figures = (homes, social, central, mhclg, social_land_per_home)
    if any(each is None or not 0 <= each < np.inf for each in figures):
        return None
    private_homes, private_land = homes - social, central - social * social_land_per_home
    if not (private_homes > 0 and private_land > 0):
        return None
    return (mhclg / homes) / (private_land / private_homes)


def mhclg_home_land(
    household: pd.DataFrame, pattern: LandPattern
) -> tuple[np.ndarray, dict[str, float]]:
    """Main-home land on MHCLG's pattern, and how much the limit on each home matters.

    Only land the dataset supplies in England moves. The second result covers all
    of England: ``land_over_limit_share`` is the share of the land that one scaling
    would put above homes' limits, and ``scale`` multiplies the homes below them.
    """
    needed = (HOME_LAND, HOME_LAND_SUPPLIED, HOME_VALUE, AUTHORITY_COLUMN, "household_weight", "region")
    if missing := [name for name in needed if name not in household]:
        raise ValueError(f"MHCLG's land pattern needs {', '.join(missing)}, which the dataset lacks")
    england = np.isin(normalise_ids(household["region"], "region"), ENGLISH_REGIONS)
    authority = normalise_ids(household[AUTHORITY_COLUMN][england], AUTHORITY_COLUMN)
    if unknown := sum(code not in pattern.ratios for code in authority):
        raise ValueError(f"the land file lacks the local authority of {unknown} households in England")
    ratio = np.zeros(len(household))
    ratio[england] = [pattern.ratios[code] for code in authority]
    old = household[HOME_LAND].to_numpy(dtype=float)
    moves = england & (household[HOME_LAND_SUPPLIED].to_numpy() != 0) & (old > 0)
    weight = household["household_weight"].to_numpy(dtype=float)[moves]
    limit = LAND_CAP_SHARE * household[HOME_VALUE].to_numpy(dtype=float)[moves]
    total = weight @ old[moves]
    if not (np.isfinite(limit).all() and np.isfinite(total)):
        raise ValueError("a home in England has land without a usable value or weight")
    if not total > 0:
        raise ValueError("the dataset supplies no land under main homes in England")
    moved, effect = _scale_to_total(ratio[moves] * old[moves], limit, weight, total)
    new = old.copy()
    new[moves] = moved
    return new, effect


def _scale_to_total(land, limit, weight, total) -> tuple[np.ndarray, dict[str, float]]:
    """Scale ``land`` to the weighted ``total``, holding each home at its ``limit``."""
    held = np.zeros(len(land), dtype=bool)
    scale, over_share = 0.0, None
    while True:
        left = total - weight[held] @ limit[held]
        free = weight[~held] @ land[~held]
        if free > 0:
            scale = left / free
        elif left > 1e-9 * total:
            raise ValueError("England's land doesn't fit under the limit on each home's land")
        scaled = np.where(held, limit, scale * land)
        over = scaled > limit
        if over_share is None:
            over_share = float(weight @ np.maximum(scaled - limit, 0) / total)
        if not over.any():
            return scaled, {"land_over_limit_share": over_share, "scale": float(scale)}
        held |= over
