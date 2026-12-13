"""Constituency, region and nation tables from household arrays.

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
published file. The hierarchy is constituency -> region -> nation, where the
nation table holds one row for the United Kingdom.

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
TABLES = (CONSTITUENCY, REGION, NATION)

UK_CODE = "K02000001"
UK_NAME = "United Kingdom"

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
        values = np.asarray(arrays[name], dtype=object)
        if values.ndim != 1:
            raise ValueError(f"'{name}' must be one-dimensional")
        out[name] = np.array([str(value) for value in values], dtype=object)
    lengths = {name: len(values) for name, values in out.items()}
    if len(set(lengths.values())) != 1:
        raise ValueError(f"household arrays must have equal lengths, got {lengths}")
    if np.any(out["weight"] < 0):
        raise ValueError("weights must be non-negative")
    if np.any(out["source_household_id"] == ""):
        raise ValueError("every household needs a source survey household id")

    bad_codes = sorted(
        {code for code in out["constituency"] if not CONSTITUENCY_CODE_PATTERN.match(code)}
    )
    if bad_codes:
        raise ValueError(f"malformed constituency codes: {bad_codes[:5]}")
    unknown_regions = sorted(set(out["region"]) - set(REGION_NAMES))
    if unknown_regions:
        raise ValueError(
            f"unknown region codes: {unknown_regions[:5]}; use ONS region codes "
            "(MODEL_REGION_CODES maps policyengine-uk region names)"
        )
    pairs = pd.DataFrame(
        {"constituency": out["constituency"], "region": out["region"]}
    ).drop_duplicates()
    split = pairs.groupby("constituency")["region"].nunique()
    split = sorted(split[split > 1].index)
    if split:
        raise ValueError(f"constituencies assigned to more than one region: {split[:5]}")
    mismatched = sorted(
        pairs.loc[pairs["constituency"].str[0] != pairs["region"].str[0], "constituency"]
    )
    if mismatched:
        raise ValueError(
            f"constituencies whose nation differs from their region's: {mismatched[:5]}"
        )
    return out


def _household_frame(arrays: Mapping[str, Iterable]) -> pd.DataFrame:
    checked = validate_table_arrays(arrays)
    net_change = checked["reform_net_income"] - checked["baseline_net_income"]
    return pd.DataFrame(
        {
            CONSTITUENCY: checked["constituency"],
            REGION: checked["region"],
            NATION: np.full(len(net_change), UK_CODE, dtype=object),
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
    share_better = min(max(better / total, 0.0), 1.0)
    share_worse = min(max(worse / total, 0.0), 1.0)
    # Better and worse off are disjoint, so their shares sum to at most one;
    # guard against floating-point rounding pushing the sum past it.
    while share_better + share_worse > 1.0:
        share_worse = float(np.nextafter(share_worse, 0.0))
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
    frame: pd.DataFrame, constituency_names: Mapping[str, str] | None
) -> dict[str, list[tuple[str, str]]]:
    present = set(frame[CONSTITUENCY])
    if constituency_names is None:
        constituencies = [(code, code) for code in sorted(present)]
    else:
        unknown = sorted(present - set(constituency_names))
        if unknown:
            raise ValueError(f"constituencies missing from the names lookup: {unknown[:5]}")
        constituencies = [(str(code), str(name)) for code, name in constituency_names.items()]
    regions_present = set(frame[REGION])
    regions = [(code, name) for code, name in REGION_NAMES.items() if code in regions_present]
    return {
        CONSTITUENCY: constituencies,
        REGION: regions,
        NATION: [(UK_CODE, UK_NAME)],
    }


def _build(arrays, constituency_names):
    frame = _household_frame(arrays)
    codes = _table_codes(frame, constituency_names)
    region_of = (
        frame[[CONSTITUENCY, REGION]].drop_duplicates().set_index(CONSTITUENCY)[REGION].to_dict()
    )
    rows: list[dict] = []
    cells: list[dict] = []
    for table in TABLES:
        sums = _weighted_sums(frame, table)
        members = _members(frame, table)
        for code, name in codes[table]:
            group_sums = sums.loc[code] if code in sums.index else None
            group_members = members.get(code, frozenset())
            rows.append(_row(table, code, name, group_sums, group_members))
            if table == CONSTITUENCY:
                parents = [[NATION, UK_CODE]]
                if code in region_of:
                    parents.insert(0, [REGION, region_of[code]])
            elif table == REGION:
                parents = [[NATION, UK_CODE]]
            else:
                parents = []
            cells.append(
                {"table": table, "key": code, "members": group_members, "parents": parents}
            )
    return rows, cells


def build_internal_table(
    arrays: Mapping[str, Iterable],
    constituency_names: Mapping[str, str] | None = None,
) -> list[dict]:
    """Rows for the constituency, region and nation tables (internal only).

    With ``constituency_names`` (code -> name), every listed constituency gets
    a row, including any with no households in the data, and a household in
    an unlisted constituency is refused. Without it, rows cover the
    constituencies present and use the code as the name.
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
    into: a constituency's region and nation, a region's nation.
    """
    _, cells = _build(arrays, constituency_names)
    return cells


def build_tables_and_cells(
    arrays: Mapping[str, Iterable],
    constituency_names: Mapping[str, str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Both outputs from one grouping pass."""
    return _build(arrays, constituency_names)
