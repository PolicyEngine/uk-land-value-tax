"""Fill the report's results file from the files ``publish`` writes.

    python report/from_release.py out/ .internal/report-results.json --route-b out-route-b/

Reads results.csv, results.meta.json and, if there, transitions.csv. It copies
published figures only and calculates nothing from households. ``--land`` adds
nine figures on land under homes from Microcosm's file for local authorities,
and ``--land-provenance`` its count of private homes. Figures none of these hold
keep the value in ``--base``, and are listed at the end.
See report/README.md.
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import statistics
import sys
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
# Great Britain's totals, if the release has them, and pounds in one printed unit.
TOTALS = {
    "resCtRevenue": ("council_tax_gbp", 1e9),
    "resLandBase": ("land_base_gbp", 1e12),
    "resSdltRevenue": ("sdlt_gbp", 1e9),
    "resSdltHouseholdRevenue": ("household_sdlt_gbp", 1e9),
    "resSdltCompanyRevenue": ("company_sdlt_gbp", 1e9),
}
SWAPS = {COUNCIL_TAX: "Council tax", WITH_SDLT: "Council tax and residential SDLT"}
# Every figure this script can fill. None may come from the base file: a count
# from an earlier run would otherwise stand where this run withholds it.
OWNED = {
    *TABLES, *DEFERRAL_TABLES, *TOTALS, "resTabSeatsGain", "resTabSeatsLoss", "resSeatsPublished", "resSeatsWithheld",
    "resSeatMeanChangeLow", "resSeatMeanChangeHigh",
    *(
        f"{name}{suffix}" for suffix in ("", "RouteB") for name in (
            "resCtRate", "resCtSdltRate", "resSeatsMostBetter", "resSeatsHalfBetter", "resSeatsMostBetterSdlt",
            "resSeatsHalfBetterSdlt", "resSeatsShareWithheld", "resSeatsShareWithheldSdlt", "resTabUK",
        )
    ),
    "resCostLevel", "resHomesSocial", "resLandHomesEW", "resLandHomesEngland", "resValueHomesEW",
    "resLandValueRatio", "resLandMhclgRankCorr", "resLandTpaRankCorr", "resLandHomesEWRouteB", "resHomesPrivate",
}


LAND_KIND = "uk_la_land_shares"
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


def fill(
    base: dict, release: Release, route_b: Release | None = None, land: dict | None = None,
    provenance: dict | None = None,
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

    totals = meta.get("national_totals", {})
    if totals and (totals["area_code"], totals["year"]) != (GB, data["year"]):
        raise mm.ResultsError("the national totals must be Great Britain's, for the run's year")
    for name, (key, unit) in TOTALS.items():
        if key in totals:
            number(name, totals[key] / unit)

    runs = [("", release)]
    if route_b:
        same = ("microcosm_release", "engine", "land_dataset_commit", "northern_ireland", "illustrative",
                "land_variable")
        if differ := [key for key in same if route_b.meta[key] != meta[key]]:
            raise mm.ResultsError(f"the route (b) run differs in {', '.join(differ)}")
        if route_b.sdlt_method != release.sdlt_method:
            raise mm.ResultsError("the route (b) run differs in sdlt_method")
        if route_b.scenarios[COUNCIL_TAX]["year"] != data["year"]:
            raise mm.ResultsError("the route (b) run differs in year")
        if route_b.meta["home_land_factor"] != ROUTE_B_FACTOR:
            raise mm.ResultsError(f"the route (b) run needs a home land factor of {ROUTE_B_FACTOR}")
        data["description"] += f" Route (b) multiplies the land under homes by {ROUTE_B_FACTOR}. "
        data["description"] += f"Its results.csv sha256: {route_b.meta['results_sha256']}."
        runs.append(("RouteB", route_b))
    if meta["home_land_factor"] != 1:
        raise mm.ResultsError("the main run needs a home land factor of 1, route (a)")
    for suffix, run in runs:
        number(f"resCtRate{suffix}", run.rates[COUNCIL_TAX])
        number(f"resCtSdltRate{suffix}", run.rates[WITH_SDLT])
        for swap, reform in (("", COUNCIL_TAX), ("Sdlt", WITH_SDLT)):
            most, half, withheld = _most_gain(run, reform)
            number(f"resSeatsMostBetter{swap}{suffix}", most)
            number(f"resSeatsHalfBetter{swap}{suffix}", half)
            number(f"resSeatsShareWithheld{swap}{suffix}", withheld)
        put(f"resTabUK{suffix}", _national_shares(run, f"resTabUK{suffix}", values[f"resTabUK{suffix}"]))

    if land:
        for name, value in land_figures(land, route_b.meta["home_land_factor"] if route_b else None).items():
            number(name, value)
        if provenance:
            number("resHomesPrivate", private_homes(provenance, land))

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
    parser.add_argument("--land", type=Path, help="Microcosm's la_land_shares.json, at the run's land commit.")
    parser.add_argument("--land-provenance", type=Path, help="stock_cells.provenance.json, from the same folder.")
    parser.add_argument("--base", type=Path, default=mm.DEFAULT_INPUT, help="Where other figures come from.")
    args = parser.parse_args(argv)
    if args.land_provenance and not args.land:
        parser.error("--land-provenance needs --land")
    try:
        base = json.loads(args.base.read_text())
        route_b = Release(args.route_b) if args.route_b else None
        sources = {"Land file": args.land, "Its provenance": args.land_provenance}
        read = {name: path.read_bytes() for name, path in sources.items() if path}
        land, provenance = (json.loads(read[name]) if name in read else None for name in sources)
        data, missing = fill(base, Release(args.release), route_b, land, provenance)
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
