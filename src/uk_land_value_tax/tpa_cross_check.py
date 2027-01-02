"""Compare two published estimates of land under homes by local authority.

One is Microcosm's, read by ``land_dataset``. The other is Tax Policy
Associates' (TPA) open model, read from the output file its web app uses. None
of TPA's code is run. Both files are pinned, and so is the UK House Price Index
file used to check how much the two price dates matter.

This module compares the numbers. It doesn't say which are better.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
import sys
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from uk_land_value_tax import land_dataset as ld
from uk_land_value_tax.land_dataset import LandDatasetError


@dataclass(frozen=True)
class Pin:
    """A file at an address, and the bytes expected there."""

    name: str
    url: str
    sha256: str


TPA_REPOSITORY = "DanNeidle/lvt_model_2026"
TPA_COMMIT = "fef94f9e7a36ada25a9c29f1f6827759a12eed07"
TPA_PATH = "webapp/cells.json"
TPA_PIN = Pin(
    "TPA's file",
    f"https://raw.githubusercontent.com/{TPA_REPOSITORY}/{TPA_COMMIT}/{TPA_PATH}",
    "995ce9b6efabcdd6b2aff9bd5a59ae1d90c9ba7e908ab6dfec192ab7de63b300",
)
PRICES_PIN = Pin(
    "The house price file",
    "https://publicdata.landregistry.gov.uk/market-trend-data/"
    "house-price-index-data/Average-prices-2026-04.csv",
    "35ecf785d565b4a600a5fda233f214b0c97fd6e2c5aaa1a5ba86fd118a1cb12e",
)

# The same areas under new codes: TPA and the price file use the 2025 codes,
# Microcosm the earlier ones.
NEW_TO_OLD_CODES = {
    "E08000038": "E08000016",  # Barnsley
    "E08000039": "E08000019",  # Sheffield
}
ENGLAND = "E92000001"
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
}
LARGEST = 10

COMPARISON_FILE = "tpa_comparison.csv"
SUMMARY_FILE = "tpa_summary.json"
TABLES_FILE = "tpa_tables.md"


def check_pin(payload: bytes, pin: Pin) -> None:
    digest = hashlib.sha256(payload).hexdigest()
    if digest != pin.sha256:
        raise LandDatasetError(
            f"{pin.name} has sha256 {digest}, not the pinned {pin.sha256}."
        )


def _old_code(code: str) -> str:
    return NEW_TO_OLD_CODES.get(code, code)


def _plain_name(name: str) -> str:
    """A name without TPA's "UA" suffix or differences in punctuation."""
    return re.sub(r"[^a-z]", "", re.sub(r" UA$", "", name).lower())


def read_tpa(payload: bytes) -> pd.DataFrame:
    """One row per English authority, summed over council tax bands.

    TPA gives each band's homes and the mean value and land of ten equal groups
    of them, so homes times the mean of the ten is the band's total.
    """
    try:
        data = json.loads(payload.decode("utf-8"))
    except ValueError as error:
        raise LandDatasetError(f"TPA's file is not valid JSON: {error}") from error
    data = ld._mapping(data, "TPA's file")
    rows = {}
    for tpa_code, raw_area in ld._mapping(data.get("las"), "TPA's las").items():
        area = ld._mapping(raw_area, f"TPA's {tpa_code}")
        code = _old_code(tpa_code)
        if code in rows:
            raise LandDatasetError(f"Authority {code} appears twice in TPA's file.")
        homes = value = land = zero = 0.0
        bands = ld._mapping(area.get("bands"), f"TPA's bands for {tpa_code}")
        for band, raw_cell in bands.items():
            what = f"TPA's {tpa_code} band {band}"
            cell = ld._mapping(raw_cell, what)
            count = ld._number(cell.get("count"), f"{what} count")
            groups = {}
            for key in ("value_deciles", "land_deciles"):
                ld._check_length(cell.get(key), 10, f"{what} {key}")
                groups[key] = np.array(
                    [ld._number(x, f"{what} {key}") for x in cell[key]]
                )
            homes += count
            value += count * groups["value_deciles"].mean()
            land += count * groups["land_deciles"].mean()
            zero += count * (groups["land_deciles"] == 0).mean()
        if homes == 0 or value == 0:
            raise LandDatasetError(f"TPA's {tpa_code} has no homes or no value.")
        rows[code] = {
            "tpa_name": ld._text(area.get("name"), f"TPA's name for {tpa_code}"),
            "tpa_region": ld._text(area.get("region"), f"TPA's region for {tpa_code}"),
            "tpa_dwellings": homes,
            "tpa_home_value_gbp": value,
            "tpa_land_value_gbp": land,
            "tpa_homes_in_zero_land_groups": zero / homes,
        }
    if not rows:
        raise LandDatasetError("TPA's file has no authorities.")
    table = pd.DataFrame.from_dict(rows, orient="index")

    # The file states its own totals, so check this reading against them.
    meta = ld._mapping(data.get("meta"), "TPA's meta")
    stated = ld._mapping(meta.get("national"), "TPA's national totals")
    for key, column in (
        ("dwellings", "tpa_dwellings"),
        ("value_total", "tpa_home_value_gbp"),
        ("land_total", "tpa_land_value_gbp"),
    ):
        total = ld._number(stated.get(key), f"TPA's national {key}")
        if not math.isclose(table[column].sum(), total, rel_tol=1e-6):
            raise LandDatasetError(
                f"TPA's authorities add up to a different {key} from the one it states."
            )
    # How far TPA scaled its values and its building costs.
    for key in ("value_scale", "kappa"):
        table.attrs[key] = ld._number(meta.get(key), f"TPA's {key}")
    return table


def read_price_change(payload: bytes, basis_year: int, date: str) -> dict[str, float]:
    """Average price at ``date`` over the mean of ``basis_year``, by area code."""
    later: dict[str, float] = {}
    base: dict[str, list[float]] = {}
    for row in csv.DictReader(io.StringIO(payload.decode("utf-8"))):
        try:
            code, when, price = row["Area_Code"], row["Date"], row["Average_Price"]
            if when == date:
                later[_old_code(code)] = float(price)
            elif when.startswith(f"{basis_year}-"):
                base.setdefault(_old_code(code), []).append(float(price))
        except (KeyError, TypeError, ValueError) as error:
            raise LandDatasetError(
                f"The house price file can't be read: {error!r}"
            ) from error
    change = {
        code: price / (sum(base[code]) / 12)
        for code, price in later.items()
        if len(base.get(code, [])) == 12
    }
    if ENGLAND not in change:
        raise LandDatasetError("The house price file has no change for England.")
    return change


def compare(
    source: ld.LandSource, tpa: pd.DataFrame, price_change: Mapping[str, float]
) -> pd.DataFrame:
    """English authorities in both, in Microcosm's order. Stops on a mismatch."""
    microcosm = pd.DataFrame(
        {
            "local_authority_name": source.names,
            "region_code": source.regions,
            "dwellings": source.dwellings,
            "social_rented_share": ld._ratio(
                source.social_dwellings, source.dwellings, if_zero=np.nan, what="A share"
            ),
            "home_value_gbp": source.value[ld.CENTRAL],
            "land_value_gbp": source.land[ld.CENTRAL],
        },
        index=pd.Index(source.codes, name="local_authority_code"),
    )
    england = microcosm[microcosm.index.str.startswith("E")]
    if unmatched := sorted(set(england.index) ^ set(tpa.index)):
        raise LandDatasetError(
            f"Authorities in only one of the two files: {', '.join(unmatched)}."
        )
    table = england.join(tpa)
    for code, row in table.iterrows():
        names = (row["local_authority_name"], row["tpa_name"])
        if _plain_name(names[0]) != _plain_name(names[1]):
            raise LandDatasetError(
                f"{code} is {names[0]} in one file and {names[1]} in the other."
            )
        if row["region_code"] != row["tpa_region"]:
            raise LandDatasetError(f"{code} is in a different region in each file.")
    if (table["dwellings"] == 0).any() or (table["home_value_gbp"] == 0).any():
        raise LandDatasetError(
            "Microcosm has an English authority with no homes or no value."
        )

    for prefix in ("", "tpa_"):
        homes, value = table[f"{prefix}dwellings"], table[f"{prefix}home_value_gbp"]
        land = table[f"{prefix}land_value_gbp"]
        table[f"{prefix}home_value_per_dwelling_gbp"] = value / homes
        table[f"{prefix}land_per_dwelling_gbp"] = land / homes
        table[f"{prefix}land_share"] = land / value
        table[f"{prefix}share_of_england_land"] = land / land.sum()
    # The land ratio is the value ratio times the share ratio, exactly.
    for name in ("home_value_per_dwelling_gbp", "land_share", "land_per_dwelling_gbp"):
        table[f"{name.removesuffix('_gbp')}_ratio"] = _over(
            table[name], table[f"tpa_{name}"]
        )
    table["relative_land_ratio"] = (
        table["land_per_dwelling_ratio"] / _england(table)["land_per_dwelling_ratio"]
    )
    table["price_change"] = [
        price_change.get(code, price_change[ENGLAND]) for code in table.index
    ]
    table["price_change_is_england"] = [code not in price_change for code in table.index]
    result = table.drop(columns=["tpa_name", "tpa_region"])
    result.attrs = dict(tpa.attrs)
    return result


def _over(top: pd.Series, bottom: pd.Series) -> pd.Series:
    """The ratio, empty where the bottom is 0."""
    return top / bottom.where(bottom > 0)


def _england(table: pd.DataFrame) -> dict[str, float]:
    """England's totals and ratios, Microcosm over TPA."""
    out: dict[str, float] = {}
    for prefix in ("", "tpa_"):
        homes = float(table[f"{prefix}dwellings"].sum())
        value = float(table[f"{prefix}home_value_gbp"].sum())
        land = float(table[f"{prefix}land_value_gbp"].sum())
        if land == 0:
            raise LandDatasetError("One of the files has no land value in England.")
        out |= {
            f"{prefix}dwellings": homes,
            f"{prefix}home_value_gbp": value,
            f"{prefix}land_value_gbp": land,
            f"{prefix}home_value_per_dwelling_gbp": value / homes,
            f"{prefix}land_per_dwelling_gbp": land / homes,
            f"{prefix}building_value_per_dwelling_gbp": (value - land) / homes,
            f"{prefix}land_share": land / value,
        }
    for name in ("home_value_per_dwelling_gbp", "land_share", "land_per_dwelling_gbp"):
        out[f"{name.removesuffix('_gbp')}_ratio"] = out[name] / out[f"tpa_{name}"]
    return out


def rank_correlation(left: pd.Series, right: pd.Series) -> float:
    """Spearman's correlation, with ties given their mean rank."""
    both = pd.DataFrame({"left": left, "right": right}).dropna()
    return float(both["left"].rank().corr(both["right"].rank()))


def _spread(ratio: pd.Series) -> dict[str, float]:
    return {
        name: float(ratio.quantile(q))
        for name, q in (("p10", 0.1), ("median", 0.5), ("p90", 0.9))
    }


def _partial_rank_correlation(
    left: pd.Series, right: pd.Series, given: pd.Series
) -> float:
    """Spearman's correlation of two columns among places alike on a third."""
    both = rank_correlation(left, right)
    one, two = rank_correlation(left, given), rank_correlation(right, given)
    return float((both - one * two) / np.sqrt((1 - one**2) * (1 - two**2)))


def _at_tpa_land_share(table: pd.DataFrame) -> dict[str, float]:
    """A rough test of how much the national level explains.

    Every authority's building value is raised or cut by one factor, with land
    stopped at zero, until England's land share is TPA's.
    """
    value = table["home_value_gbp"]
    building = value - table["land_value_gbp"]
    target = table["tpa_land_value_gbp"].sum() / table["tpa_home_value_gbp"].sum()

    def land(factor: float) -> pd.Series:
        return (value - factor * building).clip(lower=0)

    low, high = 0.0, 1.0
    while land(high).sum() / value.sum() > target:
        high *= 2
    for _ in range(100):
        middle = (low + high) / 2
        if land(middle).sum() / value.sum() > target:
            low = middle
        else:
            high = middle

    def over_tpa(area: pd.Series) -> pd.Series:
        return _over(area / table["dwellings"], table["tpa_land_per_dwelling_gbp"])

    # Authorities with no land left have a rank but no logarithm.
    ratio = over_tpa(land(high))
    before, after = (
        np.log(each.where(each > 0))
        for each in (over_tpa(table["land_value_gbp"]), ratio)
    )
    spread = [each.quantile(0.9) - each.quantile(0.1) for each in (before, after)]
    return {
        "building_value_factor": high,
        "rank_correlation_of_ratio_with_home_value": rank_correlation(
            ratio, table["home_value_per_dwelling_gbp"]
        ),
        "fall_in_log_ratio_p10_to_p90": float(1 - spread[1] / spread[0]),
        "fall_in_log_ratio_standard_deviation": float(1 - after.std() / before.std()),
    }


def _against_tpa(
    land: pd.Series, value: pd.Series, table: pd.DataFrame
) -> dict[str, Any]:
    """The headline measures for any Microcosm land and home values."""
    per_dwelling = land / table["dwellings"]
    ratio = _over(per_dwelling, table["tpa_land_per_dwelling_gbp"])
    tpa = table["tpa_land_value_gbp"].sum() / table["tpa_dwellings"].sum()
    england = land.sum() / table["dwellings"].sum() / tpa
    relative = ratio / england
    return {
        "land_value_gbp": float(land.sum()),
        "land_share": float(land.sum() / value.sum()),
        "land_per_dwelling_ratio": float(england),
        "rank_correlation_land_per_dwelling": rank_correlation(
            per_dwelling, table["tpa_land_per_dwelling_gbp"]
        ),
        "rank_correlation_land_share": rank_correlation(
            land / value, table["tpa_land_share"]
        ),
        "relative_land_ratio": _spread(relative),
        "authorities_within_25_percent": float(relative.between(1 / 1.25, 1.25).mean()),
    }


def summarise(source: ld.LandSource, table: pd.DataFrame) -> dict[str, Any]:
    position = [source.codes.index(code) for code in table.index]
    land, value = table["land_value_gbp"], table["home_value_gbp"]
    settings = {
        name: {"kappa": source.kappa[name]}
        | _against_tpa(
            pd.Series(source.land[name][position], index=table.index),
            pd.Series(source.value[name][position], index=table.index),
            table,
        )
        for name in source.land
    }
    # All of the price change goes to land: buildings keep their value.
    later_value = value * table["price_change"]
    later = _against_tpa((later_value - (value - land)).clip(lower=0), later_value, table)
    relative = table["relative_land_ratio"]
    points = (table["share_of_england_land"] - table["tpa_share_of_england_land"]) * 100
    return {
        "sources": {
            "microcosm": {
                "url": ld.SOURCE_URL,
                "sha256": ld.SOURCE_SHA256,
                "built_on": source.built_on,
                "price_basis": source.basis_year,
                "stock_date": source.stock_date,
            },
            "tpa": {"url": TPA_PIN.url, "sha256": TPA_PIN.sha256} | table.attrs,
            "prices": {"url": PRICES_PIN.url, "sha256": PRICES_PIN.sha256},
        },
        "authorities_compared": len(table),
        "welsh_authorities_left_out": len(source.codes) - len(table),
        "recoded": NEW_TO_OLD_CODES,
        "largest_difference_in_homes_percent": float(
            100 * (table["dwellings"] / table["tpa_dwellings"] - 1).abs().max()
        ),
        "england": _england(table),
        "central": settings[ld.CENTRAL],
        "tpa_homes_in_zero_land_groups": float(
            np.average(
                table["tpa_homes_in_zero_land_groups"], weights=table["tpa_dwellings"]
            )
        ),
        "rank_correlation_home_value_per_dwelling": rank_correlation(
            table["home_value_per_dwelling_gbp"], table["tpa_home_value_per_dwelling_gbp"]
        ),
        "authority_ratios": {
            name: _spread(table[name])
            for name in (
                "home_value_per_dwelling_ratio",
                "land_share_ratio",
                "land_per_dwelling_ratio",
            )
        },
        "authorities_where_microcosm_land_per_dwelling_is_lower": int(
            (table["land_per_dwelling_ratio"] < 1).sum()
        ),
        "rank_correlation_of_relative_land_ratio_with": {
            name: rank_correlation(relative, table[name])
            for name in (
                "home_value_per_dwelling_gbp",
                "tpa_homes_in_zero_land_groups",
                "social_rented_share",
            )
        },
        "partial_rank_correlation_with_social_rented_share_given_home_value": (
            _partial_rank_correlation(
                relative,
                table["social_rented_share"],
                table["home_value_per_dwelling_gbp"],
            )
        ),
        "rank_correlation_home_value_per_dwelling_with_tpa_land_share": rank_correlation(
            table["home_value_per_dwelling_gbp"], table["tpa_land_share"]
        ),
        "at_tpa_land_share": _at_tpa_land_share(table),
        "england_land_in_a_different_authority_percent": float(points.abs().sum() / 2),
        "prices_moved_to_tpa_date": later
        | {
            # Weighted by home value, so not the index's own change for England.
            "value_weighted_price_change": float(later_value.sum() / value.sum()),
            "authorities_given_englands_change": list(
                table.index[table["price_change_is_england"]]
            ),
        },
        "settings": settings,
    }


def _markdown(header: list[str], rows: list[list[str]]) -> str:
    lines = [header, ["---"] * len(header), *rows]
    return "\n".join(f"| {' | '.join(line)} |" for line in lines) + "\n"


def tables(table: pd.DataFrame, summary: Mapping[str, Any]) -> str:
    """The tables in docs/tpa-cross-check.md."""
    england = summary["england"]
    levels = [
        [label, *(show(england[f"{p}{key}"]) for p in ("", "tpa_"))]
        + [f"{england[key] / england[f'tpa_{key}']:.2f}"]
        for label, key, show in (
            ("Homes", "dwellings", lambda x: f"{x / 1e6:.2f}m"),
            ("Home value", "home_value_gbp", lambda x: f"£{x / 1e12:.2f}tn"),
            ("Land value", "land_value_gbp", lambda x: f"£{x / 1e12:.2f}tn"),
            ("Home value per home", "home_value_per_dwelling_gbp", _thousands),
            ("Land value per home", "land_per_dwelling_gbp", _thousands),
            ("Building value per home", "building_value_per_dwelling_gbp", _thousands),
            ("Land share of home value", "land_share", _percent),
        )
    ]
    regions = table.groupby("region_code")[
        [
            f"{p}{c}"
            for p in ("", "tpa_")
            for c in ("dwellings", "land_value_gbp", "home_value_gbp")
        ]
    ].sum()
    regional = []
    for code, row in regions.iterrows():
        ours = row["land_value_gbp"] / row["dwellings"]
        theirs = row["tpa_land_value_gbp"] / row["tpa_dwellings"]
        regional.append(
            [
                REGION_NAMES.get(str(code), str(code)),
                _thousands(ours),
                _thousands(theirs),
                f"{ours / theirs:.2f}" if theirs else "",
                _percent(row["land_value_gbp"] / row["home_value_gbp"]),
                _percent(row["tpa_land_value_gbp"] / row["tpa_home_value_gbp"]),
            ]
        )
    checks = summary["settings"] | {
        "central, prices moved to April 2026": summary["prices_moved_to_tpa_date"]
    }
    settings = [
        [
            name,
            _percent(entry["land_share"]),
            f"{entry['land_per_dwelling_ratio']:.2f}",
            f"{entry['rank_correlation_land_per_dwelling']:.3f}",
            f"{entry['rank_correlation_land_share']:.3f}",
            " to ".join(f"{entry['relative_land_ratio'][q]:.2f}" for q in ("p10", "p90")),
            f"{100 * entry['authorities_within_25_percent']:.0f}%",
        ]
        for name, entry in checks.items()
    ]
    ranked = table.dropna(subset=["relative_land_ratio"]).sort_values(
        "relative_land_ratio"
    )
    points = 100 * (table["share_of_england_land"] - table["tpa_share_of_england_land"])
    points = points.sort_values()
    largest = [
        [
            row["local_authority_name"],
            _thousands(row["land_per_dwelling_gbp"]),
            _thousands(row["tpa_land_per_dwelling_gbp"]),
            f"{row['land_per_dwelling_ratio']:.2f}",
            f"{row['relative_land_ratio']:.2f}",
            f"{row['home_value_per_dwelling_ratio']:.2f}",
            f"{row['land_share_ratio']:.2f}",
            f"{100 * row['tpa_homes_in_zero_land_groups']:.0f}%",
        ]
        for _, row in ranked.iterrows()
    ]
    largest_header = [
        "Authority",
        "Microcosm land per home",
        "TPA land per home",
        "Ratio",
        "Ratio ÷ England's",
        "Home value ratio",
        "Land share ratio",
        "TPA homes in zero-land groups",
    ]
    sections = {
        "England": _markdown(["", "Microcosm", "TPA", "Ratio"], levels),
        "Regions": _markdown(
            [
                "Region",
                "Microcosm land per home",
                "TPA land per home",
                "Ratio",
                "Microcosm land share",
                "TPA land share",
            ],
            regional,
        ),
        "Settings": _markdown(
            [
                "Microcosm setting",
                "Land share",
                "England ratio",
                "Rank correlation, land per home",
                "Rank correlation, land share",
                "Ratio ÷ England's, 10th to 90th percentile",
                "0.80 to 1.25",
            ],
            settings,
        ),
        "Highest relative to England's ratio": _markdown(
            largest_header, largest[::-1][:LARGEST]
        ),
        "Lowest relative to England's ratio": _markdown(
            largest_header, largest[:LARGEST]
        ),
        "Largest differences in share of England's land, percentage points": _markdown(
            ["Authority", "Microcosm less TPA"],
            [
                [table.at[code, "local_authority_name"], f"{gap:+.2f}"]
                for code, gap in points.loc[
                    points.abs().sort_values(ascending=False).index[:LARGEST]
                ].items()
            ],
        ),
    }
    return "\n".join(f"## {title}\n\n{body}" for title, body in sections.items())


def _thousands(pounds: float) -> str:
    return f"£{round(pounds, -3):,.0f}"


def _percent(share: float) -> str:
    return f"{100 * share:.1f}%"


def build_files(microcosm: bytes, tpa: bytes, prices: bytes) -> dict[str, bytes]:
    """Every output file's name and content. Writes nothing."""
    ld.check_digest(microcosm)
    check_pin(tpa, TPA_PIN)
    check_pin(prices, PRICES_PIN)
    source = ld.read_source(microcosm)
    table = compare(
        source, read_tpa(tpa), read_price_change(prices, source.basis_year, "2026-04-01")
    )
    summary = summarise(source, table)
    return {
        COMPARISON_FILE: ld._csv(table.reset_index()),
        SUMMARY_FILE: (json.dumps(summary, indent=2, ensure_ascii=False) + "\n").encode(),
        TABLES_FILE: tables(table, summary).encode(),
    }


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compare Microcosm's land values with Tax Policy Associates'.",
        epilog="Files not given are downloaded. Every file must match its pin.",
        allow_abbrev=False,
    )
    parser.add_argument("--microcosm", type=Path, help="A local la_land_shares.json.")
    parser.add_argument("--tpa", type=Path, help="A local copy of TPA's cells.json.")
    parser.add_argument("--prices", type=Path, help="A local average prices CSV.")
    parser.add_argument("--output-dir", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        payloads = [
            path.read_bytes() if path else _download(url)
            for path, url in (
                (args.microcosm, ld.SOURCE_URL),
                (args.tpa, TPA_PIN.url),
                (args.prices, PRICES_PIN.url),
            )
        ]
        files = build_files(*payloads)
        ld.write_files(files, args.output_dir)
    except (LandDatasetError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for name in files:
        print(f"Wrote {args.output_dir / name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
