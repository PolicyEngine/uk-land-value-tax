"""Fill the report's results file from the files ``publish`` writes.

    python report/from_release.py out/ .internal/report-results.json --route-b out-route-b/

Reads results.csv, results.meta.json and, if there, transitions.csv. It copies
published figures only and calculates nothing from households. ``--land`` adds
nine figures on land under homes from Microcosm's file for local authorities,
and ``--land-provenance`` its count of private homes. ``--comparisons`` sets that
land against public totals. ``--mhclg`` takes the run on MHCLG's land pattern.
Figures none of these hold keep the value in ``--base``, and are listed at the end.
See report/README.md.
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import math
import statistics
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_macros as mm  # noqa: E402

COUNCIL_TAX, WITH_SDLT = "council_tax_swap", "council_tax_sdlt_swap"
GB, NI, SCOTLAND = "K03000001", "N92000002", "S92000003"
CELL_FIELDS = ("value", "lo", "hi", "direction", "support_band")
OUTCOMES = {"share_unchanged": "share_no_change"}

REGIONS = {
    "E12000001": "North East", "E12000002": "North West", "E12000003": "Yorkshire and the Humber",
    "E12000004": "East Midlands", "E12000005": "West Midlands", "E12000006": "East of England",
    "E12000007": "London", "E12000008": "South East", "E12000009": "South West",
    "W92000004": "Wales", "S92000003": "Scotland", NI: "Northern Ireland",
}
TENURES = {
    "owner_outright": "Owned outright", "owner_mortgage": "Owned with a mortgage",
    "private_rent": "Rented privately", "social_rent": "Rented from a council or housing association",
}
AGES = {
    "under_35": "Under 35", "35_to_49": "35 to 49", "50_to_64": "50 to 64",
    "65_to_74": "65 to 74", "75_and_over": "75 and over",
}


def _national(groups: dict[str, str]) -> dict[str, str]:
    return {f"{GB}|{code}": label for code, label in groups.items()}


TENTHS = _national({str(n): str(n) for n in range(1, 11)})
REGION_GROUPS = {
    f"{code}|{group}": f"{name}, {group}"
    for code, name in REGIONS.items() for group in ("lower", "middle", "upper")
}
# Each table's level in the published file, and its rows in order.
ROWS = {
    "resTabIncomeDecile": ("national_by_income", TENTHS),
    "resTabWealthDecile": ("national_by_wealth", TENTHS),
    "resTabRegion": ("region", REGIONS),
    "resTabTenure": ("national_by_tenure", _national(TENURES)),
    "resTabAge": ("national_by_age", _national(AGES)),
}
TABLES = {
    **{name: (COUNCIL_TAX, *rows) for name, rows in ROWS.items()},
    **{f"{name}Sdlt": (WITH_SDLT, *rows) for name, rows in ROWS.items()},
    "resTabRegionIncome": (COUNCIL_TAX, "region_by_income", REGION_GROUPS),
    "resTabRegionWealth": (COUNCIL_TAX, "region_by_wealth", REGION_GROUPS),
}
DEFERRAL_TABLES = {
    "resTabDeferralIncome": ("national_by_income", TENTHS),
    "resTabDeferralWealth": ("national_by_wealth", TENTHS),
}
SWAPS = {COUNCIL_TAX: "Council tax", WITH_SDLT: "Council tax and residential SDLT"}
# Every figure this script can fill. None may come from the base file: a count
# from an earlier run would otherwise stand where this run withholds it.
OWNED = {
    *TABLES, *DEFERRAL_TABLES, "resTabSeatsGain", "resTabSeatsLoss", "resSeatsPublished", "resSeatsWithheld",
    "resSeatMeanChangeLow", "resSeatMeanChangeHigh",
    *(
        f"{name}{suffix}" for suffix in ("", "RouteB") for name in (
            "resCtRate", "resCtSdltRate", "resSeatsMostBetter", "resSeatsHalfBetter", "resSeatsMostBetterSdlt",
            "resSeatsHalfBetterSdlt", "resSeatsShareWithheld", "resSeatsShareWithheldSdlt", "resTabUK",
        )
    ),
    "resCostLevel", "resHomesSocial", "resLandHomesEW", "resLandHomesEngland", "resValueHomesEW",
    "resLandValueRatio", "resLandMhclgRankCorr", "resLandTpaRankCorr", "resLandHomesEWRouteB", "resHomesPrivate",
    "resLandHomesPctAllLand", "resLandOwnerPctHouseholdSector", "resLandHomesGapOnsDwellings",
    "resLandNewBuildRankCorr", "resLandNewBuildRatio",
    "resCtRateMhclg", "resSeatsMostBetterMhclg", "resSeatsHalfBetterMhclg", "resSeatsShareWithheldMhclg",
    "resSeatsComparedMhclg", "resSeatsNotComparedMhclg", "resMhclgSeatRankCorr", "resMhclgSeatShift",
    "resTabRegionMhclg",
}
# With fewer constituencies, the mean difference between two runs would say too much about each.
MIN_SEATS_COMPARED = 10


LAND_KIND = "uk_la_land_shares"
COMPARISONS_KIND = "uk_lvt_comparison_sources"
# The report describes this lower level and this deferral design. Change them with its text.
ROUTE_B_FACTOR = 0.933
DEFERRAL_RULE = {
    "eligibility": {
        "owner_occupier": True, "age_or_income": None, "tax_above_share_of_income": 0.1,
        "land_value_floor": None,
    },
    "deferred_amount": {"mode": "above_share_of_income", "share_of_income": None},
}


class Release:
    """The published files in one folder, checked against their hashes."""

    def __init__(self, folder: Path):
        self.meta = json.loads((folder / "results.meta.json").read_text())
        self.cells = self._read(folder / "results.csv", "results_sha256")
        self.deferral = {}
        if "transitions" in self.meta:
            self.deferral = self._read(folder / "transitions.csv", "transitions_sha256")
        self.scenarios = {each["reform"]: each for each in self.meta["scenarios"]}
        if set(self.scenarios) != set(SWAPS):
            raise mm.ResultsError(f"{folder}: expected both swaps")
        method = self.scenarios[WITH_SDLT].get("sdlt_method")
        if method not in mm.SDLT_METHODS:
            raise mm.ResultsError(f"{folder}: the metadata doesn't give the second swap's sdlt_method")
        self.sdlt_method = method

    def _read(self, path: Path, key: str) -> dict:
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != self.meta[key]:
            raise mm.ResultsError(f"{path.name} doesn't match its hash in the metadata")
        rows = csv.DictReader(raw.decode().splitlines())
        return {(r["reform"], r["level"], r["area_code"], r["outcome"]): r for r in rows}

    @property
    def rates(self) -> dict[str, float]:
        """In per cent."""
        return {reform: float(f"{each['lvt_rate'] * 100:.12g}") for reform, each in self.scenarios.items()}

    def seats(self, reform: str, outcome: str) -> list[dict]:
        return [
            row for (each, level, _, name), row in self.cells.items()
            if (each, level, name) == (reform, "constituency", outcome)
        ]


def _number(text: str) -> int | float:
    value = float(text)
    return int(value) if value.is_integer() else value


def _cell(row: dict) -> dict:
    if row["tier"] == "withheld":
        return {"tier": "withheld"}
    cell = {"tier": row["tier"], **{key: row[key] for key in CELL_FIELDS if row[key] != ""}}
    return {**cell, **{key: _number(cell[key]) for key in ("value", "lo", "hi")}}


def _row(cells: dict, reform: str, level: str, code: str, label: str, columns) -> dict:
    if code.partition("|")[0] == NI:
        return {"label": label, "area_code": code, "values": [{"tier": "not_modelled"}] * len(columns)}
    keys = [(reform, level, code, OUTCOMES.get(name, name)) for name in columns]
    if missing := [key for key in keys if key not in cells]:
        raise mm.ResultsError(f"the published file has no {' '.join(missing[0])}")
    return {"label": label, "area_code": code, "values": [_cell(cells[key]) for key in keys]}


def _pattern_regions(mhclg: Release, release: Release, name: str, old: dict) -> dict:
    """The region table on MHCLG's pattern, without what would undo the main run's withholding.

    Wales and Scotland are the same in both runs. If one run withholds either to
    protect another region and the other shows it, the hidden figure can be found
    from the Great Britain total. Leave the column out then. Otherwise leave out
    each figure that the main run withholds.
    """
    ids = mm.TABLES[name][1]
    rows, main_rows = (
        [_row(run.cells, COUNCIL_TAX, "region", code, label, ids) for code, label in REGIONS.items()]
        for run in (mhclg, release)
    )
    hidden, main_hidden = (
        [[cell["tier"] == "withheld" for cell in row["values"]] for row in each] for each in (rows, main_rows)
    )
    unmoved = [n for n, code in enumerate(REGIONS) if code[0] in "WS"]
    for column in range(len(ids)):
        whole = any(hidden[n][column] != main_hidden[n][column] for n in unmoved)
        for row, main_row in zip(rows, main_hidden, strict=True):
            if row["area_code"] != NI and (whole or main_row[column]):
                row["values"][column] = {"tier": "withheld"}
    return _table(name, rows, old)


def _table(name: str, rows: list[dict], old: dict) -> dict:
    columns = [{"id": key, "unit": mm.COLUMNS[key][0]} for key in mm.TABLES[name][1]]
    return {"kind": "table", "description": old["description"], "columns": columns, "rows": rows}


def _national_shares(release: Release, name: str, old: dict) -> dict:
    ids = mm.TABLES[name][1]
    rows = [_row(release.cells, reform, "national", GB, label, ids) for reform, label in SWAPS.items()]
    for row in rows:
        del row["area_code"]
    return _table(name, rows, old)


def _most_gain(release: Release, reform: str) -> tuple[int, int, int]:
    """Seats whose published share gaining is above half, exactly half, and withheld.

    Published shares are rounded, so a share shown as half can be on either
    side, and so can a withheld one. The report gives all three counts together.
    """
    rows = release.seats(reform, "share_gaining")
    if {row["area_code"] for row in rows} != {row["area_code"] for row in release.seats(reform, "average_change")}:
        raise mm.ResultsError("the published file needs a share gaining and a mean change for the same constituencies")
    shares = [float(row["value"]) for row in rows if row["tier"] != "withheld"]
    return sum(share > 0.5 for share in shares), shares.count(0.5), len(rows) - len(shares)


def _seat_means(release: Release) -> dict[str, float | None]:
    """Each seat's published mean change under the first swap, or None if withheld."""
    return {
        row["area_code"]: None if row["tier"] == "withheld" else float(row["value"])
        for row in release.seats(COUNCIL_TAX, "average_change")
    }


def compare_seats(main: dict, other: dict) -> tuple[int, int, float | None, float | None]:
    """English seats with a mean in both runs, the rest, their rank correlation and the mean absolute difference.

    No land moves in Wales or Scotland and the tax rate is the same, so their seats would only add zeros.
    """
    if main.keys() != other.keys():
        raise mm.ResultsError("the MHCLG run covers different constituencies")
    england = [code for code in main if code.startswith("E14")]
    pairs = [(main[code], other[code]) for code in england if None not in (main[code], other[code])]
    correlation = shift = None
    if len(pairs) >= MIN_SEATS_COMPARED:
        shift = statistics.fmean(abs(new - old) for old, new in pairs)
        try:
            correlation = statistics.correlation(*zip(*pairs), method="ranked")
        except statistics.StatisticsError:  # Every mean is the same in one run.
            pass
    return len(pairs), len(england) - len(pairs), correlation, shift


def _check_same_run(other: Release, release: Release, name: str) -> None:
    """Refuse a second run that differs from the main one in more than its land."""
    same = ("microcosm_release", "engine", "land_dataset_commit", "northern_ireland", "illustrative",
            "land_variable", "disclosure")
    differ = [key for key in same if other.meta[key] != release.meta[key]]
    if other.sdlt_method != release.sdlt_method:
        differ.append("sdlt_method")
    if other.scenarios[COUNCIL_TAX]["year"] != release.scenarios[COUNCIL_TAX]["year"]:
        differ.append("year")
    if differ:
        raise mm.ResultsError(f"the {name} run differs in {', '.join(differ)}")


def _largest(rows: list[dict]) -> list[dict]:
    """The first five seats, and any level with the fifth."""
    return [row for row in rows if float(row["value"]) in {float(each["value"]) for each in rows[:5]}]


def land_figures(source: dict, route_b_factor: float | None = None) -> dict[str, float]:
    """Land under every home, from Microcosm's la_land_shares.json."""
    if source.get("kind") != LAND_KIND or source.get("schema_version") != 1:
        raise mm.ResultsError(f"--land needs Microcosm's {LAND_KIND} file, version 1")
    rows = [dict(zip(source["columns"], row, strict=True)) for row in source["rows"]]
    central, england = source["variants"]["central"], [row["local_authority"][0] == "E" for row in rows]
    land, homes = central["land"], central["value"]
    if not len(rows) == len(land) == len(homes) or {row["local_authority"][0] for row in rows} != {"E", "W"}:
        raise mm.ResultsError("the land file needs one row for each authority in England and Wales")
    shares = [part / whole for part, whole in zip(land, homes)]

    def rank_correlation(others: list) -> float:
        """Spearman's, over English authorities with both figures."""
        pairs = [
            pair for pair, inside in zip(zip(shares, others, strict=True), england) if inside and pair[1] is not None
        ]
        return statistics.correlation(*zip(*pairs), method="ranked")

    appraisal = [
        None if each is None else each / whole
        for each, whole in zip(source["mhclg_pattern"]["central"]["land"], homes, strict=True)
    ]
    social, total = sum(row["social_homes"] for row in rows), sum(land)
    figures = {
        "resCostLevel": central["kappa"],
        "resHomesSocial": round(social),
        "resLandHomesEW": total / 1e12,
        "resLandHomesEngland": sum(part for part, inside in zip(land, england) if inside) / 1e12,
        "resValueHomesEW": sum(homes) / 1e12,
        "resLandValueRatio": total / sum(homes),
        "resLandMhclgRankCorr": rank_correlation(appraisal),
        "resLandTpaRankCorr": rank_correlation(source["tpa_land_share"]),
    }
    if route_b_factor:
        figures["resLandHomesEWRouteB"] = total * route_b_factor / 1e12
    return figures


def private_homes(provenance: dict, land: dict) -> int:
    """The stock table's private homes, from the record Microcosm keeps beside the land file."""
    try:
        receipts = provenance["receipts"]
        private, social = receipts["assignment"]["private_homes"], receipts["tenure"]["social_homes"]
    except (KeyError, TypeError):
        raise mm.ResultsError("--land-provenance needs Microcosm's stock_cells.provenance.json") from None
    if abs(social - sum(dict(zip(land["columns"], row))["social_homes"] for row in land["rows"])) > 1:
        raise mm.ResultsError("the land file and its provenance count different social homes")
    return round(private)


def comparison_figures(sources: dict, land: dict, provenance: dict) -> dict[str, dict]:
    """Land under homes against public totals, each with its edition and basis.

    Microcosm's record gives the land by tenure and the new homes sold. It also
    keeps the ONS figures it read, which must be the ones in ``sources``.
    """
    if sources.get("kind") != COMPARISONS_KIND or sources.get("schema_version") != 1:
        raise mm.ResultsError(f"--comparisons needs a {COMPARISONS_KIND} file, version 1")
    sheet, later = sources["balance_sheet"], sources["later_balance_sheet"]
    dwellings, prices, homes = sources["dwellings_land"], sources["house_prices"], sources["homes"]
    everyone, households = (sheet["series"][name]["value"] * 1e6 for name in ("E44R", "E44N"))
    growth = statistics.fmean(prices["months_of_2024"]) / prices["december_2021"]
    carried = dwellings["value"] * growth * 1e12
    total = sum(land["variants"]["central"]["land"])
    try:
        recorded = provenance["also_recorded"]
        ons = recorded["land_against_ons"]["ons"]
        ours, new_homes = recorded["land_against_ons"]["by_target"]["a"], recorded["new_build_like_for_like"]
        pairs = {
            "land under homes": (ours["all_tenures"], total),
            "E44R": (ons["e44r_uk_land_end_2024"], everyone),
            "E44N": (ons["e44n_uk_households_land_end_2024"], households),
            "land under UK dwellings": (ons["land_underlying_uk_dwellings_at_basis"], carried),
            **{
                f"homes in {nation.replace('_', ' ').title()}": (provenance["level"]["uk_split"][nation], each["value"])
                for nation, each in homes.items()
            },
        }
        counted_on = date.fromisoformat(provenance["stock_date"])
        owned = ours["owner_occupied"]
        correlation, ratio = new_homes["rank_correlation"], new_homes["median_ratio"]
        compared = new_homes["authorities_compared"]
    except (KeyError, TypeError):
        raise mm.ResultsError("--comparisons needs Microcosm's own comparisons in --land-provenance") from None
    if differ := [name for name, pair in pairs.items() if not math.isclose(*pair, rel_tol=1e-9)]:
        raise mm.ResultsError(f"Microcosm's record has another figure for {', '.join(differ)}")

    share = homes["england_and_wales"]["value"] / sum(each["value"] for each in homes.values())
    counted = homes["england_and_wales"]["reference"]
    if counted != f"{counted_on.day} {counted_on:%B %Y}":
        raise mm.ResultsError(f"Microcosm counted homes on {counted_on}, not on {counted}")
    ours_basis = f"Ours: England and Wales, homes at {counted}, average 2024 prices, route (a)"

    def percentage(part: float, series: str) -> dict:
        value, updated = (100 * part / (each["series"][series]["value"] * 1e6) for each in (sheet, later))
        return {"value": value, "basis": (
            f"{ours_basis}. ONS {series}: {sheet['basis']}, {sheet['edition']}, released {sheet['released']}. "
            f"On the {later['edition']}, released {later['released']}: {updated:.1f}. "
            f"Against {share:.4f} of the total, England and Wales's share of UK homes: {value / share:.1f}"
        )}

    def gap(whole: float) -> float:
        return 100 * (total / whole - 1)

    # Half the last printed digit, either way.
    low, high = (gap(carried * (1 + sign * dwellings["printed_to"] / 2 / dwellings["value"])) for sign in (1, -1))
    owner = percentage(owned, "E44N")
    owner["basis"] += ". Owner-occupied land is private land times each authority's Census 2021 share of owners"
    new_basis = f"{compared} authorities in England. {sources['new_homes']['basis']}"
    return {
        "resLandHomesPctAllLand": percentage(total, "E44R"),
        "resLandOwnerPctHouseholdSector": owner,
        # ONS rounds this total, so a decimal place would claim too much.
        "resLandHomesGapOnsDwellings": {"value": gap(carried), "decimals": 0, "basis": (
            f"{ours_basis}. ONS: {dwellings['basis']}, {dwellings['edition']}, carried to average 2024 prices by the "
            f"{prices['series']}, {prices['edition']}. Its rounding puts the gap between {low:.1f} and {high:.1f}. "
            f"Against {share:.4f} of the total, England and Wales's share of UK homes: {gap(carried * share):.1f}"
        )},
        "resLandNewBuildRankCorr": {"value": correlation, "basis": new_basis},
        "resLandNewBuildRatio": {"value": ratio, "basis": new_basis},
    }


def fill(
    base: dict, release: Release, route_b: Release | None = None, land: dict | None = None,
    provenance: dict | None = None, comparisons: dict | None = None, mhclg: Release | None = None,
) -> tuple[dict, list[str]]:
    """The results file, and the names of the figures the release can't give."""
    meta = release.meta
    stamp = {key: meta[key] for key in ("microcosm_release", "engine", "land_dataset_commit", "built_at")}
    blank = json.loads(mm.DEFAULT_INPUT.read_text())["values"]
    base = {**base, "values": {**base["values"], **{name: blank[name] for name in OWNED}}}
    kept = {name for name, spec in base["values"].items() if spec.get("value") is not None or "tier" in spec or any(
        value is not None for row in spec.get("rows", []) for value in row["values"]
    )}
    data = copy.deepcopy(base)
    values, given = data["values"], set()
    data.update(
        illustrative=meta["illustrative"], northern_ireland=meta["northern_ireland"], stamp=stamp,
        year=release.scenarios[COUNCIL_TAX]["year"], sdlt_method=release.sdlt_method,
        disclosure={
            key: meta["disclosure"][key]
            for key in ("min_sources", "max_top_share", "min_rest_share", "noise", "interval")
        },
        description=f"Published figures from {meta['microcosm_release']}, filled in by report/from_release.py. "
                    f"results.csv sha256: {meta['results_sha256']}.",
    )

    def put(name: str, spec: dict) -> None:
        assert name in OWNED, name
        values[name] = spec
        given.add(name)

    def number(name: str, value, tier: str | None = None) -> None:
        if value is not None:
            spec = {key: each for key, each in values[name].items() if key not in ("tier", "reason")}
            put(name, {**spec, "value": value, **({"tier": tier} if tier else {})})

    for name, (reform, level, rows) in TABLES.items():
        ids = mm.TABLES[name][1]
        put(name, _table(name, [
            _row(release.cells, reform, level, code, label, ids) for code, label in rows.items()
        ], values[name]))
    if release.deferral:
        reform, params = meta["transitions"]["reform"], meta["transitions"]["params"]
        if any(params.get(key) != rule for key, rule in DEFERRAL_RULE.items()):
            raise mm.ResultsError(
                "the report describes deferral of tax above 10 per cent of net income, and this run used another rule"
            )
        # Made-up households can have land in Scotland. Real ones don't yet.
        left_out = set(meta["transitions"].get("regions_not_covered", ()))
        if left_out - {SCOTLAND} or not (left_out or meta["illustrative"]):
            raise mm.ResultsError(
                "the report says that homes can't defer in Scotland only, and this run leaves out "
                + (", ".join(sorted(left_out)) or "no region")
            )
        for name, (level, rows) in DEFERRAL_TABLES.items():
            put(name, _table(name, [
                _row(release.deferral, reform, level, code, label, mm.TABLES[name][1])
                for code, label in rows.items()
            ], values[name]))

    averages = release.seats(COUNCIL_TAX, "average_change")
    shown = sorted(
        (row for row in averages if row["tier"] != "withheld"),
        key=lambda row: (float(row["value"]), row["area_code"]),
    )
    number("resSeatsPublished", len(shown))
    number("resSeatsWithheld", len(averages) - len(shown))
    if shown:
        for name, row in (("resSeatMeanChangeLow", shown[0]), ("resSeatMeanChangeHigh", shown[-1])):
            number(name, _number(row["value"]), row["tier"])
    for name, rows in (
        ("resTabSeatsGain", [row for row in shown[::-1] if float(row["value"]) > 0]),
        ("resTabSeatsLoss", [row for row in shown if float(row["value"]) < 0]),
    ):
        if rows:
            put(name, _table(name, [
                _row(release.cells, COUNCIL_TAX, "constituency", row["area_code"], row["area_name"],
                     mm.TABLES[name][1])
                for row in _largest(rows)
            ], values[name]))

    runs = [("", release)]
    if route_b:
        _check_same_run(route_b, release, "route (b)")
        if route_b.meta["home_land_factor"] != ROUTE_B_FACTOR:
            raise mm.ResultsError(f"the route (b) run needs a home land factor of {ROUTE_B_FACTOR}")
        data["description"] += f" Route (b) multiplies the land under homes by {ROUTE_B_FACTOR}. "
        data["description"] += f"Its results.csv sha256: {route_b.meta['results_sha256']}."
        runs.append(("RouteB", route_b))
    if meta["home_land_factor"] != 1:
        raise mm.ResultsError("the main run needs a home land factor of 1, route (a)")
    # Runs on the dataset's own land don't name a pattern.
    if any(run.meta.get("land_pattern") for _, run in runs):
        raise mm.ResultsError("a run on MHCLG's land pattern can only be given as --mhclg")
    for suffix, run in runs:
        number(f"resCtRate{suffix}", run.rates[COUNCIL_TAX])
        number(f"resCtSdltRate{suffix}", run.rates[WITH_SDLT])
        for swap, reform in (("", COUNCIL_TAX), ("Sdlt", WITH_SDLT)):
            most, half, withheld = _most_gain(run, reform)
            number(f"resSeatsMostBetter{swap}{suffix}", most)
            number(f"resSeatsHalfBetter{swap}{suffix}", half)
            number(f"resSeatsShareWithheld{swap}{suffix}", withheld)
        put(f"resTabUK{suffix}", _national_shares(run, f"resTabUK{suffix}", values[f"resTabUK{suffix}"]))

    if mhclg:
        _check_same_run(mhclg, release, "MHCLG")
        if mhclg.meta.get("land_pattern") != "mhclg" or mhclg.meta["home_land_factor"] != 1:
            raise mm.ResultsError("the MHCLG run needs --land-pattern mhclg and a home land factor of 1")
        if mhclg.meta.get("land_pattern_ratio") != "per_private_home":
            raise mm.ResultsError("the MHCLG run needs the ratio per private home, which the report describes")
        if not all(math.isclose(mhclg.rates[swap], release.rates[swap], rel_tol=1e-5) for swap in SWAPS):
            raise mm.ResultsError("the MHCLG run needs the main run's tax rates, because it keeps the total land")
        data["description"] += f" MHCLG's land pattern: results.csv sha256: {mhclg.meta['results_sha256']}."
        most, half, withheld = _most_gain(mhclg, COUNCIL_TAX)
        compared, not_compared, correlation, shift = compare_seats(_seat_means(release), _seat_means(mhclg))
        for name, value in {
            "resCtRateMhclg": mhclg.rates[COUNCIL_TAX],
            "resSeatsMostBetterMhclg": most,
            "resSeatsHalfBetterMhclg": half,
            "resSeatsShareWithheldMhclg": withheld,
            "resSeatsComparedMhclg": compared,
            "resSeatsNotComparedMhclg": not_compared,
            "resMhclgSeatRankCorr": correlation,
            "resMhclgSeatShift": shift,
        }.items():
            number(name, value)
        name = "resTabRegionMhclg"
        put(name, _pattern_regions(mhclg, release, name, values[name]))

    if land:
        for name, value in land_figures(land, route_b.meta["home_land_factor"] if route_b else None).items():
            number(name, value)
        if provenance:
            number("resHomesPrivate", private_homes(provenance, land))
        if comparisons:
            # The stub's descriptions, so that filling a filled file doesn't repeat the basis.
            stub = json.loads(mm.DEFAULT_INPUT.read_text())["values"]
            for name, each in comparison_figures(comparisons, land, provenance or {}).items():
                basis = each.pop("basis")
                put(name, {**stub[name], **each, "description": f"{stub[name]['description']}. {basis}."})

    # A figure from another build must not pass under this build's stamp.
    if (kept - given) and (base["stamp"] != stamp or base["illustrative"] != meta["illustrative"]):
        raise mm.ResultsError(
            "the base file has figures from a different release: " + ", ".join(sorted(kept - given))
        )
    return data, sorted(set(values) - given - kept)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("release", type=Path, help="Folder with results.csv and results.meta.json.")
    parser.add_argument("output", type=Path, help="Results JSON to write for make_macros.py.")
    parser.add_argument("--route-b", type=Path, help="The same run with a lower --home-land-factor.")
    parser.add_argument("--mhclg", type=Path, help="The same run with --land-pattern mhclg.")
    parser.add_argument("--land", type=Path, help="Microcosm's la_land_shares.json, at the run's land commit.")
    parser.add_argument("--land-provenance", type=Path, help="stock_cells.provenance.json, from the same folder.")
    parser.add_argument("--comparisons", type=Path, help="Public totals: report/comparison_sources.json.")
    parser.add_argument("--base", type=Path, default=mm.DEFAULT_INPUT, help="Where other figures come from.")
    args = parser.parse_args(argv)
    if args.land_provenance and not args.land:
        parser.error("--land-provenance needs --land")
    if args.comparisons and not args.land_provenance:
        parser.error("--comparisons needs --land-provenance")
    if args.mhclg and not args.land:
        parser.error("--mhclg needs --land, to check that the run used that file")
    try:
        base = json.loads(args.base.read_text())
        route_b = Release(args.route_b) if args.route_b else None
        sources = {
            "Land file": args.land, "Its provenance": args.land_provenance, "Comparison sources": args.comparisons,
        }
        read = {name: path.read_bytes() for name, path in sources.items() if path}
        land, provenance, comparisons = (json.loads(read[name]) if name in read else None for name in sources)
        mhclg = Release(args.mhclg) if args.mhclg else None
        if mhclg and mhclg.meta.get("land_file_sha256") != hashlib.sha256(read["Land file"]).hexdigest():
            raise mm.ResultsError("the MHCLG run used another land file than --land")
        data, missing = fill(base, Release(args.release), route_b, land, provenance, comparisons, mhclg)
        for name, each in read.items():
            data["description"] += f" {name} sha256: {hashlib.sha256(each).hexdigest()}."
        raw = (json.dumps(data, indent=2, allow_nan=False, ensure_ascii=False) + "\n").encode()
        # Let the generator check a draft first, since it refuses gaps in a final file.
        mm.build_macros({**data, "illustrative": True}, raw, str(args.output))
    except (OSError, KeyError, json.JSONDecodeError, mm.ResultsError) as error:
        print(f"error: {error!r}" if isinstance(error, KeyError) else f"error: {error}", file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(raw)
    print(f"{len(data['values']) - len(missing)} of {len(data['values'])} figures filled. Still to come:")
    print("\n".join(f"  {name}: {data['values'][name]['description']}" for name in missing))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
