"""Internal constituency, region and national checks from household arrays.

Input is one dict of equal-length arrays, one entry per household (Microcosm
UK clones included):

``weight``                 household weight
``constituency``           July 2024 Westminster constituency code
``region``                 ONS region code (``E12...``, ``W92000004``, ...)
``source_household_id``    the survey household a clone came from
``baseline_net_income``    £ a year
``reform_net_income``      £ a year
``council_tax``            baseline council tax less reduction, £ a year (can be negative)
``land_value_tax``         land value tax under the reform, £ a year
``land_value``             £

These summaries stay in .internal/.

Weighted sums use microdf's ``MicroDataFrame``. Means are weighted sums
divided by the summed weight, so a group whose weights sum to zero gets
``None`` rather than a division error. Households with zero weight add
nothing to any figure, so they are left out of the survey households counted
behind a cell.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

import numpy as np
import pandas as pd
from microdf import MicroDataFrame

CONSTITUENCY = "constituency"
REGION = "region"
NATIONAL = "national"
TABLES = (CONSTITUENCY, REGION, NATIONAL)

# The national row is the United Kingdom only if the households include some in
# Northern Ireland.
UK_CODE = "K02000001"
GREAT_BRITAIN_CODE = "K03000001"
NATIONAL_NAMES = {UK_CODE: "United Kingdom", GREAT_BRITAIN_CODE: "Great Britain"}

# ONS codes for the four nations, keyed by the first letter every ONS code
# in that nation shares.
NATION_CODES = {
    "E": "E92000001",
    "W": "W92000004",
    "S": "S92000003",
    "N": "N92000002",
}
# ONS codes for the nine English regions and the three other nations, which
# together make the twelve UK regions.
REGION_NAMES = {
    "E12000001": "North East",
    "E12000002": "North West",
    "E12000003": "Yorkshire and The Humber",
    "E12000004": "East Midlands",
    "E12000005": "West Midlands",
    "E12000006": "East of England",
    "E12000007": "London",
    "E12000008": "South East",
    "E12000009": "South West",
    "W92000004": "Wales",
    "S92000003": "Scotland",
    "N92000002": "Northern Ireland",
}

# policyengine-uk's ``region`` variable values mapped to ONS region codes.
MODEL_REGION_CODES = {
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

CONSTITUENCY_CODE_PATTERN = re.compile(r"^(E14|W07|S14|N05)[0-9]{6}$")


def nation_of(code: str) -> str:
    """The nation code of an ONS area code, from its first letter."""
    return NATION_CODES[str(code)[0]]


def region_of_constituency_code(code: str) -> str | None:
    """A constituency's region where its code alone fixes it.

    Wales, Scotland and Northern Ireland are each one region, so their
    constituencies' region follows from the code. An English constituency's
    region needs the data, so this returns None for it.
    """
    nation = nation_of(code)
    return None if nation == NATION_CODES["E"] else nation


def check_constituency_names(names: Mapping[str, str], constituency, weight) -> dict[str, str]:
    """The named constituencies outside Northern Ireland, which must be the ones with weight."""
    names = {code: name for code, name in names.items() if nation_of(code) != NATION_CODES["N"]}
    present = set(constituency[weight > 0])
    if missing := len(set(names) - present):
        raise ValueError(f"{missing} named constituencies have no households")
    if unknown := len(present - set(names)):
        raise ValueError(f"{unknown} constituencies missing from the names lookup")
    return names


# A household counts as better or worse off when its net income changes by
# more than £1 a year.
CHANGE_THRESHOLD_GBP = 1.0

NUMERIC_ARRAYS = (
    "weight",
    "baseline_net_income",
    "reform_net_income",
    "council_tax",
    "land_value_tax",
    "land_value",
)
LABEL_ARRAYS = ("constituency", "region", "source_household_id")
REQUIRED_ARRAYS = NUMERIC_ARRAYS + LABEL_ARRAYS

NUMERIC_FIELDS = (
    "households",
    "mean_net_change_gbp",
    "share_better_off",
    "share_worse_off",
    "mean_lvt_gbp",
    "mean_council_tax_gbp",
    "mean_land_value_gbp",
)

# Weighted sums for the internal checks.
_SUMMED = {
    "one": "households",
    "net_change": "mean_net_change_gbp",
    "better_off": "share_better_off",
    "worse_off": "share_worse_off",
    "land_value_tax": "mean_lvt_gbp",
    "council_tax": "mean_council_tax_gbp",
    "land_value": "mean_land_value_gbp",
}


def normalise_ids(values, column: str) -> np.ndarray:
    """Validate identifiers before string conversion or clone arithmetic.

    Source keys can be text, including pooled survey year prefixes. Household
    ids and clone indices must be non-negative integers. Keep Python integers
    for clone arithmetic so multiplication cannot wrap at an int64 boundary.
    """
    values = np.asarray(values, dtype=object)
    if values.ndim != 1:
        raise ValueError(f"'{column}' must be one-dimensional")
    integer = column in ("household_id", "clone_index")
    labels = []
    for value in values:
        if isinstance(value, bytes):
            value = value.decode()
        if pd.isna(value):
            raise ValueError(f"'{column}' column has missing values")
        if isinstance(value, (float, np.floating)):
            if not np.isfinite(value) or not value.is_integer():
                raise ValueError(f"'{column}' must contain finite integers")
            value = int(value)
        label = str(value).strip()
        if not label:
            raise ValueError(f"'{column}' column has blank values")
        if integer:
            if not label.isdecimal():
                raise ValueError(f"'{column}' must contain non-negative finite integers")
            labels.append(int(label))
        else:
            labels.append(label)
    return np.array(labels, dtype=object)


def validate_table_arrays(arrays: Mapping[str, Iterable]) -> dict[str, np.ndarray]:
    """Check the household arrays and return them as numpy arrays.

    Refuses missing arrays, unequal lengths, non-finite numbers, negative
    weights, malformed constituency codes, unknown region codes, a
    constituency spread over more than one region, and a constituency whose
    nation differs from its region's.
    """
    missing = [name for name in REQUIRED_ARRAYS if name not in arrays]
    if missing:
        raise ValueError(f"missing household arrays: {', '.join(missing)}")
    out: dict[str, np.ndarray] = {}
    for name in NUMERIC_ARRAYS:
        values = np.asarray(arrays[name], dtype=np.float64)
        if values.ndim != 1:
            raise ValueError(f"'{name}' must be one-dimensional")
        if not np.all(np.isfinite(values)):
            raise ValueError(f"'{name}' must be finite")
        out[name] = values
    for name in LABEL_ARRAYS:
        out[name] = normalise_ids(arrays[name], name)
    for name in ("household_id", "clone_index"):
        if name in arrays:
            out[name] = normalise_ids(arrays[name], name)
    lengths = {name: len(values) for name, values in out.items()}
    if len(set(lengths.values())) != 1:
        raise ValueError(f"household arrays must have equal lengths, got {lengths}")
    if np.any(out["weight"] < 0):
        raise ValueError("weights must be non-negative")

    bad_codes = sum(not CONSTITUENCY_CODE_PATTERN.match(code) for code in out["constituency"])
    if bad_codes:
        raise ValueError(f"malformed constituency codes in {bad_codes} rows")
    unknown_regions = sum(code not in REGION_NAMES for code in out["region"])
    if unknown_regions:
        raise ValueError(f"unknown region codes in {unknown_regions} rows")
    pairs = pd.DataFrame(
        {"constituency": out["constituency"], "region": out["region"]}
    ).drop_duplicates()
    split = pairs.groupby("constituency")["region"].nunique()
    if (split > 1).any():
        count = np.isin(out["constituency"], split[split > 1].index).sum()
        raise ValueError(f"constituencies assigned to more than one region in {count} rows")
    mismatched = pairs["constituency"].str[0] != pairs["region"].str[0]
    if mismatched.any():
        count = np.isin(out["constituency"], pairs.loc[mismatched, "constituency"]).sum()
        raise ValueError(
            f"constituency nation differs from region in {count} row{'s' if count != 1 else ''}"
        )
    return out


def _household_frame(arrays: Mapping[str, Iterable]) -> pd.DataFrame:
    checked = validate_table_arrays(arrays)
    net_change = checked["reform_net_income"] - checked["baseline_net_income"]
    national = UK_CODE if NATION_CODES["N"] in checked["region"] else GREAT_BRITAIN_CODE
    return pd.DataFrame(
        {
            CONSTITUENCY: checked["constituency"],
            REGION: checked["region"],
            NATIONAL: np.full(len(net_change), national, dtype=object),
            "source_household_id": checked["source_household_id"],
            "weight": checked["weight"],
            "one": np.ones(len(net_change)),
            "net_change": net_change,
            "better_off": (net_change > CHANGE_THRESHOLD_GBP).astype(np.float64),
            "worse_off": (net_change < -CHANGE_THRESHOLD_GBP).astype(np.float64),
            "land_value_tax": checked["land_value_tax"],
            "council_tax": checked["council_tax"],
            "land_value": checked["land_value"],
        }
    )


def _weighted_sums(frame: pd.DataFrame, key: str) -> pd.DataFrame:
    weighted = MicroDataFrame(
        frame[[key, *_SUMMED]].reset_index(drop=True),
        weights=frame["weight"].to_numpy(),
    )
    sums = weighted.groupby(key)[list(_SUMMED)].sum()
    return pd.DataFrame(sums)


def _shares(better: float, worse: float, total: float) -> tuple[float, float]:
    """Shares better and worse off, each in [0, 1] and summing to at most 1.

    Better and worse off are disjoint, but the three weighted sums are taken
    separately, so rounding can leave the two shares an ulp or so above 1.
    The larger share then exceeds 0.5, so ``1.0 - larger`` is exact (Sterbenz)
    and setting the smaller share to it makes the sum exactly 1. The change is
    at most a few ulps of 1, in constant time.
    """
    share_better = min(max(better / total, 0.0), 1.0)
    share_worse = min(max(worse / total, 0.0), 1.0)
    if share_better + share_worse > 1.0:
        if share_better >= share_worse:
            share_worse = 1.0 - share_better
        else:
            share_better = 1.0 - share_worse
    return share_better, share_worse


def _row(table: str, code: str, name: str, sums, sources: int) -> dict:
    row: dict = {"table": table, "code": code, "name": name}
    total = 0.0 if sums is None else float(sums["one"])
    row["households"] = total
    if total > 0:
        share_better, share_worse = _shares(
            float(sums["better_off"]), float(sums["worse_off"]), total
        )
        row["mean_net_change_gbp"] = float(sums["net_change"]) / total
        row["share_better_off"] = share_better
        row["share_worse_off"] = share_worse
        row["mean_lvt_gbp"] = float(sums["land_value_tax"]) / total
        row["mean_council_tax_gbp"] = float(sums["council_tax"]) / total
        row["mean_land_value_gbp"] = float(sums["land_value"]) / total
    else:
        for field in NUMERIC_FIELDS[1:]:
            row[field] = None
    row["distinct_survey_households"] = sources
    return row


def _table_codes(
    frame: pd.DataFrame,
    constituency_names: Mapping[str, str] | None,
    region_of: Mapping[str, str],
) -> dict[str, list[tuple[str, str]]]:
    present = set(frame[CONSTITUENCY])
    if constituency_names is None:
        constituencies = [(code, code) for code in sorted(present)]
    else:
        unknown = present - set(constituency_names)
        if unknown:
            raise ValueError(f"{len(unknown)} constituencies missing from the names lookup")
        constituencies = [(str(code), str(name)) for code, name in constituency_names.items()]
    regions_needed = {region_of[code] for code, _ in constituencies if code in region_of}
    return {
        CONSTITUENCY: constituencies,
        REGION: [(code, name) for code, name in REGION_NAMES.items() if code in regions_needed],
        NATIONAL: [
            (code, name) for code, name in NATIONAL_NAMES.items() if code in set(frame[NATIONAL])
        ],
    }


def build_internal_table(
    arrays: Mapping[str, Iterable],
    constituency_names: Mapping[str, str] | None = None,
) -> list[dict]:
    """Internal checks include named empty seats and count each source once.

    Without households in Northern Ireland the tables cover Great Britain, so
    named seats there are left out too.
    """
    frame = _household_frame(arrays)
    region_of = (
        frame[[CONSTITUENCY, REGION]].drop_duplicates().set_index(CONSTITUENCY)[REGION].to_dict()
    )
    if constituency_names is not None:
        malformed = sum(
            not CONSTITUENCY_CODE_PATTERN.match(str(code)) for code in constituency_names
        )
        if malformed:
            raise ValueError(f"{malformed} malformed constituency codes in the names lookup")
        if UK_CODE not in set(frame[NATIONAL]):
            constituency_names = {
                code: name for code, name in constituency_names.items()
                if nation_of(code) != NATION_CODES["N"]
            }
        for code in constituency_names:
            region = region_of_constituency_code(str(code))
            if region is not None:
                region_of.setdefault(str(code), region)
    codes = _table_codes(frame, constituency_names, region_of)
    rows: list[dict] = []
    contributing = frame.loc[frame["weight"] > 0]
    for table in TABLES:
        sums = _weighted_sums(frame, table)
        sources = contributing.groupby(table)["source_household_id"].nunique()
        for code, name in codes[table]:
            group_sums = sums.loc[code] if code in sums.index else None
            rows.append(_row(table, code, name, group_sums, int(sources.get(code, 0))))
    return rows
