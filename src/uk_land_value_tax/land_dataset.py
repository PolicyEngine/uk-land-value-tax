"""Write land under homes by local authority as flat files.

PolicyEngine/microcosm estimates the numbers. This module reads one of its
files at a pinned commit, checks it and rewrites it as CSV and JSON. It
estimates nothing itself.

The reading mirrors ``load_uk_la_land_shares`` and ``_variant_arrays`` in
Microcosm's ``microcosm/build/uk_runtime/stock_cells.py``, at the commit in
``SOURCE_COMMIT``. Microcosm isn't a dependency here, so if that reading
changes, change it here too when moving the pin.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

SOURCE_REPOSITORY = "PolicyEngine/microcosm"
SOURCE_COMMIT = "5e17bc7416856b08307df402a1ba27c456112a4f"
SOURCE_PATH = (
    "packages/microcosm-build/src/microcosm/build/uk/la_land_shares.json"
)
SOURCE_SHA256 = "97954e085e05859f9f169cb7d6d77609b731f00a9bdf0aba6030800c88e25658"
SOURCE_URL = (
    f"https://raw.githubusercontent.com/{SOURCE_REPOSITORY}/"
    f"{SOURCE_COMMIT}/{SOURCE_PATH}"
)
SOURCE_KIND = "uk_la_land_shares"
SOURCE_SCHEMA_VERSION = 1
SOURCE_COLUMNS = [
    "local_authority",
    "name",
    "region",
    "dwellings",
    "social_homes",
    "flags",
]

CENTRAL = "central"
NATIONS = ("E", "W")
# Microcosm lets land exceed value by up to £1, for rounding in its file.
LAND_TOLERANCE_GBP = 1.0
FLAG_SEPARATOR = ";"

MAIN_FILE = "land_by_local_authority.csv"
ALTERNATIVES_FILE = "land_by_local_authority_alternatives.csv"
METADATA_FILE = "metadata.json"

LOWER_LEVEL_COLUMN = "land_value_lower_level_gbp"
COMPARISON_COLUMN = "mhclg_pattern_land_value_gbp"

STATUS = "draft"
# The text proposed in docs/land-dataset-methods.md. A test keeps the two equal.
ATTRIBUTION = (
    "Contains HM Land Registry data © Crown copyright and database right 2021. "
    "This data is licensed under the Open Government Licence v3.0.\n\n"
    "Contains HM Land Registry data © Crown copyright and database right 2020. "
    "This data is licensed under the Open Government Licence v3.0.\n\n"
    "Source: Office for National Statistics licensed under the Open Government "
    "Licence v.3.0.\n"
    "Contains OS data © Crown copyright and database right 2026.\n"
    "Contains Royal Mail data © Royal Mail copyright and database right 2026.\n\n"
    "Contains public sector information licensed under the Open Government Licence "
    "v3.0, from: HM Revenue & Customs (Valuation Office), Council Tax: stock of "
    "properties 2026; the Ministry of Housing, Communities and Local Government, "
    "Land value estimates for policy appraisal 2023, Market Value Survey 2024 and "
    "energy performance certificate tables; the Scottish Government; and the "
    "Department of Finance (Northern Ireland).\n\n"
    "Uses Chi, B., Dennett, A., Oléron-Evans, T. and Morphet, R. (2025), House Price "
    "Per Square Metre in England and Wales, 1995-2023, UK Data Service ReShare, DOI "
    "10.5255/UKDA-SN-856542, licensed under CC BY 4.0. Combined with other sources "
    "and aggregated.\n\n"
    "Uses building costs from Tax Policy Associates' land value tax model, copyright "
    "(c) 2026 Tax Policy Associates Limited, MIT License.\n\n"
    "These estimates are PolicyEngine's. None of the organisations above has "
    "produced or endorsed them."
)
# Change this together with STATUS, once the text is confirmed.
ATTRIBUTION_STATUS = "Proposed text, awaiting legal confirmation."
# Its licence asks for the whole notice, as in the model's LICENSE at fef94f9.
TPA_LICENCE = """\
MIT License

Copyright (c) 2026 Tax Policy Associates Limited

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

# The source's flags that only describe MHCLG's patterns.
MHCLG_FLAG_PREFIX = "mhclg_"
MHCLG_IMPUTED_FLAG = "scilly_imputed"

# The source's flag for an authority that has a newer code, and the newer codes.
OLD_CODE_FLAG = "code_alias"
CURRENT_CODES = {"E08000016": "E08000038", "E08000019": "E08000039"}

_SHARE_DESCRIPTION = (
    "Land value divided by home value, from the unrounded numbers. "
    "0 where home value is 0."
)
MAIN_COLUMNS = {
    "local_authority_code": "The authority's code, exactly as in the source.",
    "local_authority_name": "The authority's name, as in the source.",
    "region_code": "The region's code, as in the source. Wales has one code.",
    "nation": "First letter of the authority's code: E for England, W for Wales.",
    "dwellings": (
        "The source's count of dwellings. Land per dwelling divides by this count."
    ),
    "social_rented_dwellings": (
        "Modelled, not counted: dwellings times the authority's social rented share "
        "in Census 2021."
    ),
    "home_value_gbp": (
        "Total value of homes, land and buildings together, in the central setting."
    ),
    "land_value_gbp": "Value of the land under homes, in the central setting.",
    "building_value_gbp": (
        "Home value less land value, both as shown in this file. The source's "
        "format lets land exceed value by up to £1, so this can be negative: by up "
        "to £1 unrounded, by up to £2 if the values are rounded to the nearest £1, "
        "or by one rounding multiple if they are rounded to a larger one."
    ),
    "land_share": _SHARE_DESCRIPTION,
    "land_per_dwelling_gbp": (
        "Land value as shown in this file, divided by dwellings. The result isn't "
        "rounded. Empty where dwellings is 0."
    ),
    "source_flags": (
        "The source's flags for the authority, in its order, separated by "
        f"'{FLAG_SEPARATOR}'."
    ),
}
ALTERNATIVES_COLUMNS = {
    "local_authority_code": "The authority's code, exactly as in the source.",
    "setting": "The source's name for the setting.",
    "land_value_gbp": "Value of the land under homes in this setting.",
    "home_value_gbp": (
        "Total value of homes in this setting. A setting without its own values "
        "uses the central setting's."
    ),
    "land_share": _SHARE_DESCRIPTION,
}


class LandDatasetError(ValueError):
    """The source or the options can't be used."""


@dataclass(frozen=True)
class LandSource:
    """The checked source. Every array lines up with ``codes`` by position."""

    codes: list[str]
    names: list[str]
    regions: list[str]
    dwellings: np.ndarray
    social_dwellings: np.ndarray
    flags: list[list[str]]
    land: dict[str, np.ndarray]
    value: dict[str, np.ndarray]
    kappa: dict[str, float]
    mhclg_central: np.ndarray | None
    built_on: str
    basis_year: int
    stock_date: str
    method: str


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LandDatasetError(f"{what} is not a number: {value!r}.")
    try:
        number = float(value)
    except OverflowError:
        number = math.inf
    if not math.isfinite(number):
        raise LandDatasetError(f"{what} is not a finite number.")
    if number < 0:
        raise LandDatasetError(f"{what} is negative.")
    return number


def _numbers(
    values: Any, codes: list[str], what: str, *, allow_null: bool = False
) -> np.ndarray:
    """One number per row, as floats, with NaN for an allowed null."""
    _check_length(values, len(codes), what)
    return np.array(
        [
            math.nan
            if value is None and allow_null
            else _number(value, f"{what} for {code}")
            for code, value in zip(codes, values, strict=True)
        ],
        dtype=float,
    )


def _check_length(values: Any, length: int, what: str) -> None:
    if not isinstance(values, list):
        raise LandDatasetError(f"{what} is not a list.")
    if len(values) != length:
        raise LandDatasetError(
            f"{what} has {len(values)} entries, but there are {length} rows."
        )


def _mapping(value: Any, what: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise LandDatasetError(f"{what} is missing or is not an object.")
    return value


def _text(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise LandDatasetError(f"{what} is missing or is not text.")
    return value


def _read_variants(
    variants: Mapping[str, Any], codes: list[str]
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], dict[str, float]]:
    """Mirrors Microcosm's ``_variant_arrays``."""
    central = _mapping(variants.get(CENTRAL), "The central setting")
    for key in ("land", "value"):
        if central.get(key) is None:
            raise LandDatasetError(f"The central setting has no {key} list.")
    land, value, kappa = {}, {}, {}
    for name, raw_entry in variants.items():
        entry = _mapping(raw_entry, f"Setting {name}")
        land[name] = _numbers(entry.get("land"), codes, f"Land in setting {name}")
        value[name] = _numbers(
            entry.get("value", central["value"]), codes, f"Value in setting {name}"
        )
        kappa[name] = _number(entry.get("kappa"), f"kappa in setting {name}")
        above = land[name] > value[name] + LAND_TOLERANCE_GBP
        if above.any():
            code = codes[int(np.argmax(above))]
            raise LandDatasetError(
                f"Land in setting {name} is above value + 1 for {code}."
            )
    return land, value, kappa


def read_source(payload: bytes) -> LandSource:
    """Parse and check the source. Mirrors ``load_uk_la_land_shares``."""
    try:
        data = json.loads(payload.decode("utf-8"))
    except ValueError as error:
        raise LandDatasetError(f"The source is not valid JSON: {error}") from error
    data = _mapping(data, "The source")
    if data.get("kind") != SOURCE_KIND:
        raise LandDatasetError(
            f"The source's kind is {data.get('kind')!r}, not {SOURCE_KIND!r}."
        )
    if data.get("schema_version") != SOURCE_SCHEMA_VERSION:
        raise LandDatasetError(
            f"The source's schema_version is {data.get('schema_version')!r}, "
            f"not {SOURCE_SCHEMA_VERSION}."
        )
    if data.get("columns") != SOURCE_COLUMNS:
        raise LandDatasetError("The source's columns are not the expected ones.")

    rows = data.get("rows")
    if not isinstance(rows, list) or not rows:
        raise LandDatasetError("The source has no rows.")
    for position, row in enumerate(rows):
        _check_length(row, len(SOURCE_COLUMNS), f"Row {position}")
    codes = [_text(row[0], f"The code in row {i}") for i, row in enumerate(rows)]
    seen: set[str] = set()
    for code in codes:
        if code in seen:
            raise LandDatasetError(f"Authority {code} appears twice.")
        seen.add(code)
        if code[0] not in NATIONS:
            raise LandDatasetError(
                f"Authority {code} is in neither England (E) nor Wales (W)."
            )
    for code, row in zip(codes, rows, strict=True):
        if not isinstance(row[5], list) or not all(
            isinstance(flag, str) and FLAG_SEPARATOR not in flag for flag in row[5]
        ):
            raise LandDatasetError(f"The flags for {code} are not a list of names.")

    land, value, kappa = _read_variants(
        _mapping(data.get("variants"), "The source's variants"), codes
    )

    patterns = _mapping(data.get("mhclg_pattern") or {}, "mhclg_pattern")
    mhclg = {
        name: _numbers(
            _mapping(entry, f"MHCLG pattern {name}").get("land"),
            codes,
            f"Land in MHCLG pattern {name}",
            allow_null=True,
        )
        for name, entry in patterns.items()
    }
    # Not exported, but a wrong length would mean the file's lists have slipped.
    for name in ("mhclg_land_per_new_home", "tpa_land_share"):
        if name in data:
            _check_length(data[name], len(codes), name)

    basis_year = data.get("basis_year")
    if isinstance(basis_year, bool) or not isinstance(basis_year, int):
        raise LandDatasetError("The source's basis_year is missing or not a year.")
    return LandSource(
        codes=codes,
        names=[_text(row[1], f"The name of {row[0]}") for row in rows],
        regions=[_text(row[2], f"The region of {row[0]}") for row in rows],
        dwellings=_numbers([row[3] for row in rows], codes, "Dwellings"),
        social_dwellings=_numbers([row[4] for row in rows], codes, "Social homes"),
        flags=[row[5] for row in rows],
        land=land,
        value=value,
        kappa=kappa,
        mhclg_central=mhclg.get(CENTRAL),
        built_on=_text(data.get("built_on"), "The source's built_on"),
        basis_year=basis_year,
        stock_date=_text(data.get("stock_date"), "The source's stock_date"),
        method=_text(data.get("method"), "The source's method"),
    )


def check_digest(payload: bytes, *, allow_unpinned: bool = False) -> bool:
    """Whether the bytes are the pinned file. Stops if not, unless allowed."""
    digest = hashlib.sha256(payload).hexdigest()
    if digest == SOURCE_SHA256:
        return True
    if allow_unpinned:
        return False
    raise LandDatasetError(
        f"The source's sha256 is {digest}, not the pinned {SOURCE_SHA256}. "
        "Pass --allow-unpinned to use it anyway."
    )


def _ratio(
    top: np.ndarray, bottom: np.ndarray, *, if_zero: float, what: str
) -> np.ndarray:
    ratio = np.full_like(top, if_zero)
    with np.errstate(over="ignore"):
        np.divide(top, bottom, out=ratio, where=bottom > 0)
    if np.isinf(ratio).any():
        raise LandDatasetError(f"{what} is not a finite number.")
    return ratio


def _share(
    land: np.ndarray, value: np.ndarray, decimals: int | None = None
) -> np.ndarray:
    share = _ratio(land, value, if_zero=0.0, what="A land share")
    if decimals is None:
        return share
    return np.array([round(number, decimals) for number in share.tolist()])


def _pounds(values: np.ndarray, round_gbp: int | None) -> pd.Series:
    """Pounds as given, or as whole numbers rounded to the nearest multiple."""
    if round_gbp is None:
        return pd.Series(values)
    # Python integers, so that sums and differences of rounded values are exact.
    return pd.Series(
        [
            None if math.isnan(value) else round(value / round_gbp) * round_gbp
            for value in values.tolist()
        ],
        dtype=object,
    )


def _is_mhclg_flag(flag: str) -> bool:
    return flag.startswith(MHCLG_FLAG_PREFIX) or flag == MHCLG_IMPUTED_FLAG


def main_table(
    source: LandSource,
    *,
    lower_level: str | None = None,
    lower_level_factor: float | None = None,
    round_gbp: int | None = None,
    round_share: int | None = None,
    round_per_dwelling_gbp: int | None = None,
    include_comparison: bool = False,
) -> pd.DataFrame:
    """One row per authority, in the source's order."""
    land, value = source.land[CENTRAL], source.value[CENTRAL]
    shown_land, shown_value = _pounds(land, round_gbp), _pounds(value, round_gbp)
    land_per_dwelling = _ratio(
        # From the land shown, so it can't give back the unrounded land.
        shown_land.to_numpy(dtype=float),
        source.dwellings,
        if_zero=np.nan,
        what="Land per dwelling",
    )
    table = pd.DataFrame(
        {
            "local_authority_code": source.codes,
            "local_authority_name": source.names,
            "region_code": source.regions,
            "nation": [code[0] for code in source.codes],
            "dwellings": source.dwellings,
            "social_rented_dwellings": source.social_dwellings,
            "home_value_gbp": shown_value,
            "land_value_gbp": shown_land,
            "building_value_gbp": shown_value - shown_land,
            "land_share": _share(land, value, round_share),
            "land_per_dwelling_gbp": _pounds(land_per_dwelling, round_per_dwelling_gbp),
            "source_flags": [
                FLAG_SEPARATOR.join(
                    flag
                    for flag in flags
                    if include_comparison or not _is_mhclg_flag(flag)
                )
                for flags in source.flags
            ],
        }
    )
    if lower_level is not None:
        table[LOWER_LEVEL_COLUMN] = _pounds(source.land[lower_level], round_gbp)
    if lower_level_factor is not None:
        table[LOWER_LEVEL_COLUMN] = _pounds(land * lower_level_factor, round_gbp)
    if include_comparison:
        table[COMPARISON_COLUMN] = _pounds(source.mhclg_central, round_gbp)
    return table


def alternatives_table(
    source: LandSource,
    settings: Sequence[str],
    *,
    round_gbp: int | None = None,
    round_share: int | None = None,
) -> pd.DataFrame:
    """One row per setting and authority, in the source's order."""
    return pd.concat(
        [
            pd.DataFrame(
                {
                    "local_authority_code": source.codes,
                    "setting": name,
                    "land_value_gbp": _pounds(source.land[name], round_gbp),
                    "home_value_gbp": _pounds(source.value[name], round_gbp),
                    "land_share": _share(
                        source.land[name], source.value[name], round_share
                    ),
                }
            )
            for name in settings
        ],
        ignore_index=True,
    )


def _attribution(pinned: bool) -> dict[str, str | None]:
    if not pinned:
        return {
            "attribution": None,
            "attribution_status": (
                "Left out, with the licence: they are written for the pinned source "
                "file, and this isn't it."
            ),
            "tax_policy_associates_licence": None,
        }
    return {
        "attribution": ATTRIBUTION,
        "attribution_status": ATTRIBUTION_STATUS,
        "tax_policy_associates_licence": TPA_LICENCE,
    }


def _source_notes(source: LandSource, include_comparison: bool) -> dict[str, Any]:
    """What the source's own flags and settings show, worked out from its rows."""
    common = [
        flag
        for flag in dict.fromkeys(source.flags[0])
        if all(flag in flags for flags in source.flags)
        and (include_comparison or not _is_mhclg_flag(flag))
    ]
    same = [
        name
        for name in source.land
        if name != CENTRAL
        and np.array_equal(source.land[name], source.land[CENTRAL])
        and np.array_equal(source.value[name], source.value[CENTRAL])
    ]
    return {
        "flags_on_every_row": common,
        "flags_on_every_row_note": (
            "Flags that every authority has, so they don't tell authorities apart."
        ),
        "settings_same_as_central": same,
        "settings_same_as_central_note": (
            "Settings whose land and home values equal the central setting's for "
            "every authority."
        ),
        "superseded_codes": {
            code: CURRENT_CODES.get(code)
            for code, flags in zip(source.codes, source.flags, strict=True)
            if OLD_CODE_FLAG in flags
        },
        "superseded_codes_note": (
            f"Codes in the files that the source flags {OLD_CODE_FLAG}, each with the "
            "current code. Map them before joining to data on current codes. null "
            "means the exporter doesn't know the current code."
        ),
    }


def _metadata(
    source: LandSource,
    *,
    sha256: str,
    pinned: bool,
    settings: Sequence[str],
    lower_level: str | None,
    lower_level_factor: float | None,
    round_gbp: int | None,
    round_share: int | None,
    round_per_dwelling_gbp: int | None,
    include_comparison: bool,
) -> dict[str, Any]:
    main_columns = dict(MAIN_COLUMNS)
    alternatives_columns = dict(ALTERNATIVES_COLUMNS)
    if lower_level is not None:
        main_columns[LOWER_LEVEL_COLUMN] = (
            f"Value of the land under homes in the setting {lower_level}."
        )
    if lower_level_factor is not None:
        main_columns[LOWER_LEVEL_COLUMN] = (
            f"The central land value times {lower_level_factor}, the same factor for "
            "every authority, applied before any rounding. It isn't one of the source's settings. Home value is "
            "unchanged, so buildings at this level are home value less this column."
        )
    if include_comparison:
        main_columns[COMPARISON_COLUMN] = (
            "PolicyEngine's spread of England's land in proportion to MHCLG's land "
            "value per new home times the authority's homes, with no authority above "
            "its total home value. For comparison only. It isn't MHCLG's estimate of the "
            "land under an authority's homes. MHCLG says its estimates \"should not "
            "be used for purposes other than policy appraisal\". Empty where the "
            "source has none."
        )
    else:
        main_columns["source_flags"] += (
            " Flags about MHCLG's patterns are left out, because no MHCLG column is here."
        )
    if round_gbp is None:
        rounding = "None. Values are as in the source"
        if lower_level_factor is not None:
            rounding += f", except {LOWER_LEVEL_COLUMN}, which this export works out"
        rounding += "."
    else:
        rounding = (
            f"Land and home values are rounded to the nearest £{round_gbp:,}, with "
            "ties to the even multiple. Building value is the difference of the "
            "rounded values, so where land almost equals home value it can be minus "
            "one multiple, or minus two if the multiple is £1. Land per dwelling "
            "uses the rounded land. Shares use the unrounded values."
        )
    if round_gbp is None and (round_share or round_per_dwelling_gbp):
        rounding = "Land and home values are as in the source."
    if round_share is not None:
        places = f"{round_share} decimal place{'s' if round_share > 1 else ''}"
        rounding += f" The shares themselves are rounded to {places}."
        rounded_share = f"{_SHARE_DESCRIPTION} Rounded to {places}."
        main_columns["land_share"] = rounded_share
        alternatives_columns["land_share"] = rounded_share
    if round_per_dwelling_gbp is not None:
        rounding += (
            " Land per dwelling is rounded to the nearest "
            f"£{round_per_dwelling_gbp:,}, with ties to the even multiple."
        )
        main_columns["land_per_dwelling_gbp"] = (
            "Land value as shown in this file, divided by dwellings, then rounded to "
            f"the nearest £{round_per_dwelling_gbp:,}. Empty where dwellings is 0."
        )
    return {
        "status": STATUS,
        **_attribution(pinned),
        "source": {
            # An unpinned file's origin is unknown, so don't claim the pinned one.
            "repository": SOURCE_REPOSITORY if pinned else None,
            "commit": SOURCE_COMMIT if pinned else None,
            "path": SOURCE_PATH if pinned else None,
            "sha256": sha256,
            "pinned": pinned,
            "built_on": source.built_on,
            "basis_year": source.basis_year,
            "stock_date": source.stock_date,
            "method": source.method,
        },
        "settings": {name: {"kappa": k} for name, k in source.kappa.items()},
        "settings_note": (
            "Every setting in the source. kappa is the setting's multiplier on "
            "building costs."
        ),
        "settings_in_alternatives": list(settings),
        **_source_notes(source, include_comparison),
        "lower_level_setting": lower_level,
        "lower_level_factor": lower_level_factor,
        "includes_mhclg_comparison": include_comparison,
        "round_gbp": round_gbp,
        "round_share": round_share,
        "round_per_dwelling_gbp": round_per_dwelling_gbp,
        "rounding": rounding,
        "rows_by_nation": {
            nation: sum(code[0] == nation for code in source.codes)
            for nation in NATIONS
        },
        "coverage": (
            "England (E) and Wales (W) only. The source has no rows for Scotland "
            "or Northern Ireland."
        ),
        "columns": {
            MAIN_FILE: main_columns,
            ALTERNATIVES_FILE: alternatives_columns,
        },
    }


def build_files(
    payload: bytes,
    *,
    allow_unpinned: bool = False,
    settings: Sequence[str] | None = None,
    lower_level: str | None = None,
    lower_level_factor: float | None = None,
    round_gbp: int | None = None,
    round_share: int | None = None,
    round_per_dwelling_gbp: int | None = None,
    include_comparison: bool = False,
) -> dict[str, bytes]:
    """Every output file's name and content. Writes nothing."""
    pinned = check_digest(payload, allow_unpinned=allow_unpinned)
    source = read_source(payload)

    requested = [*(settings or ()), *([] if lower_level is None else [lower_level])]
    for name in requested:
        if name not in source.land:
            raise LandDatasetError(
                f"Unknown setting {name!r}. The source has: {', '.join(source.land)}."
            )
    if settings is not None and not settings:
        raise LandDatasetError("No settings were picked.")
    if lower_level is not None and lower_level_factor is not None:
        raise LandDatasetError("Pick a lower-level setting or a factor, not both.")
    # Written so that NaN is refused too.
    if lower_level_factor is not None and not 0 < lower_level_factor < 1:
        raise LandDatasetError("The lower-level factor must be above 0 and below 1.")
    for pounds in (round_gbp, round_per_dwelling_gbp):
        if pounds is not None and pounds < 1:
            raise LandDatasetError(
                "Rounding must be to a whole number of pounds, 1 or more."
            )
    if round_share is not None and round_share < 1:
        raise LandDatasetError("Shares must be rounded to 1 or more decimal places.")
    if include_comparison and source.mhclg_central is None:
        raise LandDatasetError("The source has no central MHCLG pattern.")
    # The source's order, so the order they were picked in changes nothing.
    chosen = [name for name in source.land if settings is None or name in settings]

    metadata = _metadata(
        source,
        sha256=hashlib.sha256(payload).hexdigest(),
        pinned=pinned,
        settings=chosen,
        lower_level=lower_level,
        lower_level_factor=lower_level_factor,
        round_gbp=round_gbp,
        round_share=round_share,
        round_per_dwelling_gbp=round_per_dwelling_gbp,
        include_comparison=include_comparison,
    )
    main = main_table(
        source,
        lower_level=lower_level,
        lower_level_factor=lower_level_factor,
        round_gbp=round_gbp,
        round_share=round_share,
        round_per_dwelling_gbp=round_per_dwelling_gbp,
        include_comparison=include_comparison,
    )
    alternatives = alternatives_table(
        source, chosen, round_gbp=round_gbp, round_share=round_share
    )
    return {
        MAIN_FILE: _csv(main),
        ALTERNATIVES_FILE: _csv(alternatives),
        METADATA_FILE: (
            json.dumps(metadata, indent=2, ensure_ascii=False) + "\n"
        ).encode("utf-8"),
    }


def _csv(table: pd.DataFrame) -> bytes:
    return table.to_csv(index=False, lineterminator="\n").encode("utf-8")


def write_files(files: Mapping[str, bytes], output_dir: Path) -> None:
    """Write every file under a temporary name, then rename them all.

    A failed write then leaves an earlier run's files as they were.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    parts = {name: output_dir / f".{name}.part" for name in files}
    try:
        for name, content in files.items():
            parts[name].write_bytes(content)
        for name, part in parts.items():
            part.replace(output_dir / name)
    finally:
        for part in parts.values():
            part.unlink(missing_ok=True)


def download_source() -> bytes:
    with urllib.request.urlopen(SOURCE_URL, timeout=60) as response:
        return response.read()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Write Microcosm's land values by local authority as flat files.",
        allow_abbrev=False,
    )
    origin = parser.add_mutually_exclusive_group(required=True)
    origin.add_argument("--input", type=Path, help="A local copy of the source JSON.")
    origin.add_argument(
        "--download", action="store_true", help="Download the pinned source JSON."
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--allow-unpinned",
        action="store_true",
        help="Accept a file that isn't the pinned one. The metadata records it.",
    )
    parser.add_argument(
        "--settings",
        nargs="+",
        metavar="NAME",
        help="Settings to put in the alternatives file. All of them if not given.",
    )
    lower = parser.add_mutually_exclusive_group()
    lower.add_argument(
        "--lower-level",
        metavar="NAME",
        help=f"Setting to add to the main file as {LOWER_LEVEL_COLUMN}.",
    )
    lower.add_argument(
        "--lower-level-factor",
        type=float,
        metavar="FACTOR",
        help=(
            "Fill that column with central land times this factor instead. "
            "Above 0 and below 1."
        ),
    )
    parser.add_argument(
        "--round-gbp",
        type=int,
        metavar="POUNDS",
        help=(
            "Round land and home values to this multiple. Unrounded if not given. "
            "Shares stay unrounded, and can give back the unrounded values, unless "
            "--round-share is given too."
        ),
    )
    parser.add_argument(
        "--round-share",
        type=int,
        metavar="DECIMALS",
        help="Round land shares to this many decimal places.",
    )
    parser.add_argument(
        "--round-per-dwelling-gbp",
        type=int,
        metavar="POUNDS",
        help="Round land per dwelling to this multiple.",
    )
    parser.add_argument(
        "--include-comparison",
        action="store_true",
        help=(
            f"Add MHCLG's central pattern to the main file as {COMPARISON_COLUMN}, "
            "and keep the source's flags about MHCLG's patterns."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        payload = download_source() if args.download else args.input.read_bytes()
        files = build_files(
            payload,
            allow_unpinned=args.allow_unpinned,
            settings=args.settings,
            lower_level=args.lower_level,
            lower_level_factor=args.lower_level_factor,
            round_gbp=args.round_gbp,
            round_share=args.round_share,
            round_per_dwelling_gbp=args.round_per_dwelling_gbp,
            include_comparison=args.include_comparison,
        )
        # Everything has passed by now, so a refusal never leaves files behind.
        write_files(files, args.output_dir)
    except (LandDatasetError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for name in files:
        print(f"Wrote {args.output_dir / name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
