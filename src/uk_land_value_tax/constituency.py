"""Constituency, region, nation and UK tables from household arrays.

Input is one dict of equal-length arrays, one entry per household (Microcosm
UK clones included):

``weight``                 household weight
``constituency``           July 2024 Westminster constituency code
``region``                 ONS region code (``E12...``, ``W92000004``, ...)
``source_household_id``    the survey household a clone came from
``baseline_net_income``    £ a year
``reform_net_income``      £ a year
``council_tax``            baseline council tax net of reduction, £ a year
``land_value_tax``         land value tax under the reform, £ a year
``land_value``             £

``build_internal_table`` returns the internal table of the shared interface:
every published field plus ``table`` and ``distinct_survey_households``.
``disclosure_cells`` returns the cells the disclosure pass reads. Both stay
internal: they go to the gitignored ``.internal/`` folder, never to a
published file.

Four tables nest: constituency -> region -> nation -> uk. The region table
holds the twelve ONS regions (nine English regions plus Wales, Scotland and
Northern Ireland). The nation table holds England, Wales, Scotland and
Northern Ireland, taken from each constituency code's prefix (``E14`` England,
``W07`` Wales, ``S14`` Scotland, ``N05`` Northern Ireland). The uk table holds
one row for the United Kingdom. A constituency's cell names its region and
nation as parents, a region's its nation, a nation's the United Kingdom.

Weighted sums use microdf's ``MicroDataFrame``. Means are weighted sums
divided by the summed weight, so a group whose weights sum to zero gets
``None`` rather than a division error. Households with zero weight add
nothing to any figure, so they are left out of the survey households counted
behind a cell.
"""

from __future__ import annotations

import re
from typing import Iterable, Mapping

import numpy as np
import pandas as pd
from microdf import MicroDataFrame

CONSTITUENCY = "constituency"
REGION = "region"
NATION = "nation"
UK = "uk"
TABLES = (CONSTITUENCY, REGION, NATION, UK)

UK_CODE = "K02000001"
UK_NAME = "United Kingdom"

# ONS codes for the four nations, keyed by the first letter every ONS code
# in that nation shares.
NATION_CODES = {
    "E": "E92000001",
    "W": "W92000004",
    "S": "S92000003",
    "N": "N92000002",
}
NATION_NAMES = {
    "E92000001": "England",
    "W92000004": "Wales",
    "S92000003": "Scotland",
    "N92000002": "Northern Ireland",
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

# Weighted sums behind each published mean or share.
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
    return pd.DataFrame(
        {
            CONSTITUENCY: checked["constituency"],
            REGION: checked["region"],
            NATION: np.array([nation_of(code) for code in checked["constituency"]], dtype=object),
            UK: np.full(len(net_change), UK_CODE, dtype=object),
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


def _members(frame: pd.DataFrame, key: str) -> dict[str, frozenset[str]]:
    contributing = frame.loc[frame["weight"] > 0, [key, "source_household_id"]]
    grouped = contributing.groupby(key)["source_household_id"]
    return {str(code): frozenset(ids) for code, ids in grouped}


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


def _row(table: str, code: str, name: str, sums, members: frozenset[str]) -> dict:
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
    row["withheld"] = False
    row["withheld_reason"] = None
    row["distinct_survey_households"] = len(members)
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
    # Every region and nation a listed constituency sits in gets a row, so
    # every parent a cell names is itself a cell.
    regions_needed = {region_of[code] for code, _ in constituencies if code in region_of}
    nations_needed = {nation_of(code) for code, _ in constituencies}
    return {
        CONSTITUENCY: constituencies,
        REGION: [(code, name) for code, name in REGION_NAMES.items() if code in regions_needed],
        NATION: [(code, name) for code, name in NATION_NAMES.items() if code in nations_needed],
        UK: [(UK_CODE, UK_NAME)],
    }


def _parents(table: str, code: str, region_of: Mapping[str, str]) -> list[list[str]]:
    if table == CONSTITUENCY:
        parents = [[NATION, nation_of(code)]]
        if code in region_of:
            parents.insert(0, [REGION, region_of[code]])
        return parents
    if table == REGION:
        return [[NATION, nation_of(code)]]
    if table == NATION:
        return [[UK, UK_CODE]]
    return []


def _build(arrays, constituency_names):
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
        for code in constituency_names:
            region = region_of_constituency_code(str(code))
            if region is not None:
                region_of.setdefault(str(code), region)
    codes = _table_codes(frame, constituency_names, region_of)
    rows: list[dict] = []
    cells: list[dict] = []
    for table in TABLES:
        sums = _weighted_sums(frame, table)
        members = _members(frame, table)
        for code, name in codes[table]:
            group_sums = sums.loc[code] if code in sums.index else None
            group_members = members.get(code, frozenset())
            rows.append(_row(table, code, name, group_sums, group_members))
            cells.append(
                {
                    "table": table,
                    "key": code,
                    "members": group_members,
                    "parents": _parents(table, code, region_of),
                }
            )
    return rows, cells


def build_internal_table(
    arrays: Mapping[str, Iterable],
    constituency_names: Mapping[str, str] | None = None,
) -> list[dict]:
    """Rows for the constituency, region, nation and uk tables (internal only).

    With ``constituency_names`` (code -> name), every listed constituency gets
    a row, including any with no households in the data, and a household in
    an unlisted constituency is refused. Without it, rows cover the
    constituencies present and use the code as the name. Region and nation
    rows cover every region and nation those constituencies sit in; an empty
    listed constituency outside England takes its region from its code, and
    an empty English one has no known region.
    """
    rows, _ = _build(arrays, constituency_names)
    return rows


def disclosure_cells(
    arrays: Mapping[str, Iterable],
    constituency_names: Mapping[str, str] | None = None,
) -> list[dict]:
    """Disclosure cells for the same tables, in the shared interface's shape.

    ``{"table", "key", "members", "parents"}``: ``members`` is the frozenset
    of source survey household ids behind the cell (clones counted once,
    zero-weight households left out) and ``parents`` lists the cells it sums
    into: a constituency's region and nation, a region's nation, a nation's
    the United Kingdom.
    """
    _, cells = _build(arrays, constituency_names)
    return cells


def build_tables_and_cells(
    arrays: Mapping[str, Iterable],
    constituency_names: Mapping[str, str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Both outputs from one grouping pass."""
    return _build(arrays, constituency_names)
