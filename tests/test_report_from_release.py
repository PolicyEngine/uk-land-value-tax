"""Tests for report/from_release.py, on invented published files only."""

from __future__ import annotations

import copy
import csv
import hashlib
import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

REPORT = Path(__file__).resolve().parents[1] / "report"
STUB = json.loads((REPORT / "results" / "synthetic_stub.json").read_text())


def _load():
    spec = importlib.util.spec_from_file_location("from_release", REPORT / "from_release.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["from_release"] = module
    spec.loader.exec_module(module)
    return module


fr = _load()
COLUMNS = ("level", "area_code", "reform", "outcome", "value", "lo", "hi", "direction", "tier",
           "support_band", "area_name")
SHARES = {"share_gaining": 0.6, "share_losing": 0.3, "share_no_change": 0.1}
# Seven seats whose average moves, and the rest at zero.
SEATS = {f"E14{n:06d}": 100 * n - 350 if n < 8 else 0 for n in range(1, 633)}


def row(level, code, reform, outcome, value):
    cell = dict(value=value, lo=value, hi=value, direction="gain", tier="reported", support_band="30+")
    return {"level": level, "area_code": code, "reform": reform, "outcome": outcome,
            "area_name": f"Invented {code}", **cell}


def withhold(row):
    row.update(value="", lo="", hi="", direction="", tier="withheld", support_band="")


def invented_rows():
    areas = [("national", fr.GB), *(("constituency", code) for code in SEATS)]
    for _, level, rows in fr.TABLES.values():
        areas += [(level, code) for code in rows if code.partition("|")[0] != fr.NI]
    found = []
    for reform in fr.SWAPS:
        for level, code in dict.fromkeys(areas):
            found.append(row(level, code, reform, "average_change", SEATS.get(code, -120.0)))
            found += [row(level, code, reform, name, value) for name, value in SHARES.items()]
    return found


def deferral_rows():
    return [
        row(level, code, "council_tax_swap.deferral", outcome, value)
        for level, rows in fr.DEFERRAL_TABLES.values() for code in rows
        for outcome, value in (("average_change", 40.0), ("share_losing", 0.25))
    ]


def write(folder, rows=None, deferral=None, rates=(0.0051, 0.0062), rule=None, **meta):
    folder.mkdir()
    files = {"results": rows or invented_rows()}
    if deferral:
        files["transitions"] = deferral
        meta["transitions"] = {
            "reform": "council_tax_swap.deferral", "params": copy.deepcopy(fr.DEFERRAL_RULE), **(rule or {}),
        }
    for name, each in files.items():
        text = io.StringIO()
        writer = csv.DictWriter(text, COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(each)
        (folder / f"{name}.csv").write_text(text.getvalue())
        meta[f"{name}_sha256"] = hashlib.sha256(text.getvalue().encode()).hexdigest()
    contents = {
        "illustrative": True, "northern_ireland": "exclude", "land_variable": "land_value",
        "home_land_factor": 1.0, "microcosm_release": "invented-1", "land_dataset_commit": "0" * 40,
        "engine": {"policyengine": "9.9.9", "policyengine_uk": "9.9.9"},
        "built_at": "2026-12-25T00:00:00Z",
        "disclosure": {"min_sources": 10, "max_top_share": 0.5, "min_rest_share": 0.1,
                       "noise": False, "interval": 0.9, "change_tolerance": 1.0},
        "scenarios": [
            {"reform": reform, "lvt_rate": rate, "year": 2026, "sdlt_method": method}
            for reform, rate, method in zip(fr.SWAPS, rates, (None, "annualised"))
        ],
        **meta,
    }
    (folder / "results.meta.json").write_text(json.dumps(contents))
    return folder


def test_the_published_files_fill_the_report(tmp_path, capsys):
    main_run = write(tmp_path / "a", deferral=deferral_rows())
    route_b = write(tmp_path / "b", rates=(0.0055, 0.0067), home_land_factor=0.933)
    output = tmp_path / "results.json"
    assert fr.main([str(main_run), str(output), "--route-b", str(route_b)]) == 0
    data = json.loads(output.read_text())
    values = data["values"]
    assert set(values) == set(STUB["values"])
    assert values["resCtRate"]["value"] == 0.51 and values["resCtRateRouteB"]["value"] == 0.55
    assert values["resSeatsPublished"]["value"] == 632 and values["resSeatsWithheld"]["value"] == 0
    assert values["resSeatsMostBetter"]["value"] == 632
    assert values["resSeatMeanChangeLow"]["value"] == -250
    assert values["resSeatMeanChangeHigh"]["value"] == 350
    # The largest first, and only seats on that side of zero.
    gains, losses = (
        [each["values"][0]["value"] for each in values[name]["rows"]]
        for name in ("resTabSeatsGain", "resTabSeatsLoss")
    )
    assert gains == [350, 250, 150, 50] and losses == [-250, -150, -50]
    assert values["resTabDeferralIncome"]["rows"][0]["values"][0]["value"] == 40
    assert values["resTabRegion"]["rows"][-1]["values"] == [{"tier": "not_modelled"}] * 3
    assert [each["label"] for each in values["resTabTenure"]["rows"]] == list(fr.TENURES.values())
    assert values["resTabUK"]["rows"][0]["values"][2]["value"] == 0.1
    macros = fr.mm.build_macros(data, output.read_bytes(), "test")
    assert r"0.51 per cent" in macros and "Rented from a council or housing association" in macros
    # It says what it can't fill, and leaves it empty.
    assert "resLandBase:" in capsys.readouterr().out
    assert values["resLandBase"]["value"] is None


def test_withheld_figures_stay_withheld(tmp_path):
    rows = invented_rows()
    for each in rows:
        if each["area_code"] in ("E14000007", "E12000001") and each["reform"] == fr.COUNCIL_TAX:
            withhold(each)
    data, missing = fr.fill(STUB, fr.Release(write(tmp_path / "a", rows)))
    values = data["values"]
    assert values["resTabRegion"]["rows"][0]["values"] == [{"tier": "withheld"}] * 3
    assert values["resSeatsPublished"]["value"] == 631 and values["resSeatsWithheld"]["value"] == 1
    assert values["resSeatMeanChangeHigh"]["value"] == 250
    assert "Invented E14000007" not in json.dumps(data)
    # A withheld seat might be one where most gain, so it is counted apart.
    assert [values[f"resSeats{kind}"]["value"] for kind in ("MostBetter", "HalfBetter", "ShareWithheld")] == [631, 0, 1]
    assert values["resSeatsShareWithheldSdlt"]["value"] == 0
    assert "resTabDeferralIncome" in missing


@pytest.mark.parametrize(("change", "message"), [
    ("hash", "doesn't match its hash"),
    ("method", "doesn't give the second swap's sdlt_method"),
    ("area", "has no council_tax_swap region E12000009"),
    ("factor", "needs a home land factor of 1"),
])
def test_files_that_do_not_fit_are_refused(tmp_path, capsys, change, message):
    rows = [each for each in invented_rows() if change != "area" or each["area_code"] != "E12000009"]
    folder = write(tmp_path / "a", rows, home_land_factor=0.933 if change == "factor" else 1.0)
    if change == "hash":
        (folder / "results.csv").write_text((folder / "results.csv").read_text() + "\n")
    if change == "method":
        meta = json.loads((folder / "results.meta.json").read_text())
        del meta["scenarios"][1]["sdlt_method"]
        (folder / "results.meta.json").write_text(json.dumps(meta))
    output = tmp_path / "results.json"
    assert fr.main([str(folder), str(output)]) == 2
    assert message in capsys.readouterr().err and not output.exists()


@pytest.mark.parametrize(("meta", "message"), [
    ({"home_land_factor": 1.0}, "a home land factor of 0.933"),
    ({"home_land_factor": 0.9}, "a home land factor of 0.933"),
    ({"home_land_factor": 0.933, "microcosm_release": "invented-2"}, "differs in microcosm_release"),
])
def test_route_b_must_be_the_same_run_with_less_land(tmp_path, meta, message):
    main_run, route_b = (fr.Release(write(tmp_path / name, **each)) for name, each in (("a", {}), ("b", meta)))
    with pytest.raises(fr.mm.ResultsError, match=message):
        fr.fill(STUB, main_run, route_b)


def test_other_figures_are_kept_only_for_the_same_release(tmp_path):
    first = fr.Release(write(tmp_path / "a"))
    base, _ = fr.fill(STUB, first)
    base["values"]["resLandBase"]["value"] = 7.0
    base["values"]["resDeferralCount"] = {"format": "count", "tier": "withheld"}
    again, missing = fr.fill(base, first)
    assert again["values"]["resLandBase"]["value"] == 7.0 and "resLandBase" not in missing
    assert "resDeferralCount" not in missing
    other = fr.Release(write(tmp_path / "b", microcosm_release="invented-2"))
    with pytest.raises(fr.mm.ResultsError, match="different release: resDeferralCount, resLandBase"):
        fr.fill(base, other)


def test_a_figure_from_an_earlier_run_never_stands_where_this_one_withholds_it(tmp_path):
    base, _ = fr.fill(STUB, fr.Release(write(tmp_path / "a")))
    assert base["values"]["resSeatMeanChangeHigh"]["value"] is not None
    rows = invented_rows()
    for each in rows:
        if (each["level"], each["reform"]) == ("constituency", fr.COUNCIL_TAX):
            withhold(each)
    again, missing = fr.fill(base, fr.Release(write(tmp_path / "b", rows)))
    assert again["values"]["resSeatMeanChangeHigh"].get("value") is None
    assert {"resSeatMeanChangeLow", "resSeatMeanChangeHigh"} <= set(missing)
    assert again["values"]["resSeatsMostBetter"]["value"] == 0
    assert again["values"]["resSeatsShareWithheld"]["value"] == 632


def test_a_seat_without_a_share_stops_the_fill(tmp_path):
    rows = invented_rows()
    rows.remove(next(
        each for each in rows if (each["level"], each["outcome"]) == ("constituency", "share_gaining")
    ))
    with pytest.raises(fr.mm.ResultsError, match="for the same constituencies"):
        fr.fill(STUB, fr.Release(write(tmp_path / "a", rows)))


def test_a_real_run_is_not_printed_until_it_is_complete(tmp_path):
    """The file says it isn't illustrative, and the generator then refuses gaps and another version."""
    for version, message in ((fr.mm.TEXT_POLICYENGINE_UK, "missing: "), ("9.9.9", "the text describes")):
        folder = write(
            tmp_path / version, illustrative=False, microcosm_release="invented-2026.12.1",
            engine={"policyengine": "9.9.9", "policyengine_uk": version},
            land_dataset_commit="1f3c5a7e9b2d4f6081a3c5e7f9b1d3052746a8ce",
        )
        output = tmp_path / "new" / f"{version}.json"
        assert fr.main([str(folder), str(output)]) == 0
        data = json.loads(output.read_text())
        assert data["illustrative"] is False
        with pytest.raises(fr.mm.ResultsError, match=message):
            fr.mm.build_macros(data, output.read_bytes(), "test")


def invented_land_file():
    """Three English authorities and one Welsh one."""
    return {
        "kind": "uk_la_land_shares", "schema_version": 1,
        "columns": ["local_authority", "name", "region", "dwellings", "social_homes", "flags"],
        "rows": [
            ["E1", "Invented A", "R", 100.0, 20.4, []], ["E2", "Invented B", "R", 200.0, 30.0, []],
            ["E3", "Invented C", "R", 300.0, 0.0, []], ["W1", "Invented D", "W", 400.0, 50.0, []],
        ],
        "variants": {"central": {
            "kappa": 0.8, "land": [1e12, 1.5e12, 1e12, 0.5e12], "value": [2e12, 2e12, 4e12, 2e12],
        }},
        # As shares of value: A 0.8, B 0.6 and C 0.1. Ours are 0.5, 0.75 and 0.25, so A and B swap places.
        "mhclg_pattern": {"central": {"land": [1.6e12, 1.2e12, 0.4e12, None]}},
        "tpa_land_share": [0.4, 0.7, 0.2, None],
    }


def invented_provenance():
    """Private homes needn't be the authorities' homes less the social ones."""
    return {"receipts": {"assignment": {"private_homes": 905.4}, "tenure": {"social_homes": 100.4}}}


def test_the_land_files_add_ten_figures(tmp_path):
    main_run = fr.Release(write(tmp_path / "a"))
    route_b = fr.Release(write(tmp_path / "b", home_land_factor=0.933))
    land = invented_land_file()
    before = fr.fill(STUB, main_run, route_b)[1]
    data, missing = fr.fill(STUB, main_run, route_b, land, invented_provenance())
    assert len(before) - len(missing) == 10
    value = {name: spec.get("value") for name, spec in data["values"].items()}
    assert value["resHomesPrivate"] == 905 and value["resHomesSocial"] == 100
    assert value["resLandHomesEW"] == 4 and value["resLandHomesEngland"] == 3.5
    assert value["resLandHomesEWRouteB"] == pytest.approx(4 * 0.933)
    assert value["resLandValueRatio"] == 0.4 and value["resCostLevel"] == 0.8
    # Wales has no figure to compare, so both correlations are over England.
    assert value["resLandTpaRankCorr"] == pytest.approx(1)
    assert value["resLandMhclgRankCorr"] == pytest.approx(0.5)
    assert {"resLandHomesEWRouteB", "resHomesPrivate"} <= set(fr.fill(STUB, main_run, None, land)[1])
    for other, message in (({}, "stock_cells.provenance.json"), (
        {"receipts": {"assignment": {"private_homes": 905.4}, "tenure": {"social_homes": 90.0}}}, "different social homes",
    )):
        with pytest.raises(fr.mm.ResultsError, match=message):
            fr.fill(STUB, main_run, None, land, {"other": 1, **other})
    with pytest.raises(fr.mm.ResultsError, match="--land needs"):
        fr.fill(STUB, main_run, None, {**land, "kind": "another file"})
    with pytest.raises(fr.mm.ResultsError, match="one row for each authority"):
        fr.fill(STUB, main_run, None, {**land, "rows": land["rows"][:3]})


def test_the_file_records_its_inputs(tmp_path):
    land, provenance, output = (tmp_path / name for name in ("land.json", "provenance.json", "results.json"))
    land.write_text(json.dumps(invented_land_file()))
    provenance.write_text(json.dumps(invented_provenance()))
    route_b = write(tmp_path / "b", rates=(0.0055, 0.0067), home_land_factor=0.933)
    folders = [str(write(tmp_path / "a")), str(output), "--route-b", str(route_b)]
    assert fr.main([*folders, "--land", str(land), "--land-provenance", str(provenance)]) == 0
    description = json.loads(output.read_text())["description"]
    for path in (land, provenance):
        assert hashlib.sha256(path.read_bytes()).hexdigest() in description
    assert "by 0.933" in description
    for folder in (tmp_path / "a", route_b):
        assert hashlib.sha256((folder / "results.csv").read_bytes()).hexdigest() in description
    with pytest.raises(SystemExit):
        fr.main([*folders, "--land-provenance", str(provenance)])


def test_shares_that_round_to_half_are_counted_apart(tmp_path):
    rows = invented_rows()
    shares = {"E14000001": 0.5, "E14000002": 0.5, "E14000003": 0.45, "E14000004": 0.55}
    for each in rows:
        if each["outcome"] == "share_gaining" and each["reform"] == fr.WITH_SDLT:
            each["value"] = shares.get(each["area_code"], each["value"])
    values = fr.fill(STUB, fr.Release(write(tmp_path / "a", rows)))[0]["values"]
    assert (values["resSeatsMostBetterSdlt"]["value"], values["resSeatsHalfBetterSdlt"]["value"]) == (629, 2)
    assert (values["resSeatsMostBetter"]["value"], values["resSeatsHalfBetter"]["value"]) == (632, 0)


def test_seats_level_with_the_fifth_are_all_listed(tmp_path):
    rows = invented_rows()
    moves = {f"E14{n:06d}": value for n, value in enumerate((900, 800, 700, 600, 500, 500, 500, 400), 100)}
    for each in rows:
        if each["outcome"] == "average_change" and each["area_code"] in moves:
            each["value"] = moves[each["area_code"]]
    values = fr.fill(STUB, fr.Release(write(tmp_path / "a", rows)))[0]["values"]
    shown = [each["values"][0]["value"] for each in values["resTabSeatsGain"]["rows"]]
    assert shown == [900, 800, 700, 600, 500, 500, 500]
    assert len(values["resTabSeatsLoss"]["rows"]) == 3


@pytest.mark.parametrize("change", [
    {"eligibility": {**fr.DEFERRAL_RULE["eligibility"], "tax_above_share_of_income": 0.25}},
    {"deferred_amount": {"mode": "above_share_of_income", "share_of_income": 0.25}},
])
def test_deferral_under_another_rule_is_refused(tmp_path, change):
    folder = write(tmp_path / "a", deferral=deferral_rows(), rule={"params": {**fr.DEFERRAL_RULE, **change}})
    with pytest.raises(fr.mm.ResultsError, match="used another rule"):
        fr.fill(STUB, fr.Release(folder))


@pytest.mark.parametrize(("illustrative", "left_out", "message"), [
    (False, [fr.SCOTLAND], None),
    (True, [], None),
    (False, [], "leaves out no region"),
    (True, [fr.SCOTLAND, "W92000004"], "leaves out S92000003, W92000004"),
])
def test_only_scottish_homes_may_be_left_out_of_deferral(tmp_path, illustrative, left_out, message):
    folder = write(tmp_path / "a", deferral=deferral_rows(), rule={"regions_not_covered": left_out},
                   illustrative=illustrative)
    if not message:
        assert "resTabDeferralIncome" not in fr.fill(STUB, fr.Release(folder))[1]
        return
    with pytest.raises(fr.mm.ResultsError, match=message):
        fr.fill(STUB, fr.Release(folder))


SOURCES = json.loads((REPORT / "comparison_sources.json").read_text())


def invented_comparisons():
    """UK land 8, households' land 4 and land under UK dwellings 2.5 times 120 over 100, in trillions."""
    sources = copy.deepcopy(SOURCES)
    for sheet, (land, households) in (("balance_sheet", (8e6, 4e6)), ("later_balance_sheet", (5e6, 2e6))):
        sources[sheet]["series"]["E44R"]["value"] = land
        sources[sheet]["series"]["E44N"]["value"] = households
    sources["dwellings_land"].update(value=2.5, printed_to=0.1)
    sources["house_prices"].update(december_2021=100.0, months_of_2024=[110.0] * 7 + [134.0] * 5)
    counts = {"england_and_wales": 80, "scotland": 15, "northern_ireland": 5}
    for nation, homes in counts.items():
        sources["homes"][nation]["value"] = homes
    # Of the four trillion under homes, owners hold three.
    level = {"level": {"uk_split": counts}, "stock_date": "2026-03-31"}
    provenance = {**invented_provenance(), **level, "also_recorded": {
        "land_against_ons": {
            "by_target": {"a": {"all_tenures": 4e12, "owner_occupied": 3e12}},
            "ons": {"e44r_uk_land_end_2024": 8e12, "e44n_uk_households_land_end_2024": 4e12,
                    "land_underlying_uk_dwellings_at_basis": 3e12},
        },
        "new_build_like_for_like": {"authorities_compared": 3, "rank_correlation": 0.5, "median_ratio": 2.25},
    }}
    return sources, provenance


def test_comparisons_with_public_totals(tmp_path):
    run, land = fr.Release(write(tmp_path / "a")), invented_land_file()
    sources, provenance = invented_comparisons()
    before, missing_before = fr.fill(STUB, run, None, land, provenance)
    data, missing = fr.fill(STUB, run, None, land, provenance, sources)
    values = data["values"]
    expected = {
        "resLandHomesPctAllLand": 50, "resLandOwnerPctHouseholdSector": 75,
        "resLandHomesGapOnsDwellings": 100 / 3, "resLandNewBuildRankCorr": 0.5, "resLandNewBuildRatio": 2.25,
    }
    assert set(missing_before) - set(missing) == set(expected)
    for name, value in expected.items():
        assert values[name]["value"] == pytest.approx(value)
    assert {name for name in values if values[name] != before["values"][name]} == set(expected)
    # The landlords' part of rented land is in no public file.
    assert {"resLandHouseholdPctSector", "resLandHouseholdPctSectorRouteB"} <= set(missing)
    # On the later edition, 4 of 5 and 3 of 2. For the nations' 0.8 of UK homes, 4 of 6.4 and 3 of 3.2.
    for name, texts in {
        "resLandHomesPctAllLand": ("2025 edition", "2026 edition, released 2026-12-18: 80.0.", "homes: 62.5."),
        "resLandOwnerPctHouseholdSector": ("2025 edition", "released 2026-12-18: 150.0.", "homes: 93.8."),
        # From 2.55 and 2.45 trillion before the index, then 4 over 2.4.
        "resLandHomesGapOnsDwellings": ("27 June 2022", "between 30.7 and 36.1.", "homes: 66.7."),
        "resLandNewBuildRatio": ("3 authorities in England", "1 October 2023"),
    }.items():
        assert all(text in values[name]["description"] for text in texts), values[name]["description"]
    macros = fr.mm.build_macros(data, b"", "test")
    assert r"\resLandHomesGapOnsDwellings}{$+$33 per cent" in macros
    # Filling a filled file changes nothing.
    assert fr.fill(data, run, None, land, provenance, sources)[0] == data


@pytest.mark.parametrize(("change", "message"), [
    (lambda sources, record: sources.update(kind="other"), "--comparisons needs"),
    (lambda sources, record: sources["balance_sheet"]["series"]["E44R"].update(value=7e6), "another figure for E44R$"),
    (lambda sources, record: sources["house_prices"].update(december_2021=99.0), "another figure for land under UK"),
    (lambda sources, record: record["land_against_ons"]["by_target"]["a"].update(all_tenures=5e12), "land under homes$"),
    (lambda sources, record: sources["homes"]["scotland"].update(value=99), "another figure for homes in Scotland$"),
    (lambda sources, record: sources["homes"]["england_and_wales"].update(reference="1 January 1900"), "counted homes on"),
    (lambda sources, record: record.pop("new_build_like_for_like"), "own comparisons in --land-provenance"),
])
def test_comparisons_need_the_figures_microcosm_used(change, message):
    sources, provenance = invented_comparisons()
    change(sources, provenance["also_recorded"])
    with pytest.raises(fr.mm.ResultsError, match=message):
        fr.comparison_figures(sources, invented_land_file(), provenance)


def test_the_file_records_the_comparison_sources(tmp_path):
    sources, provenance = invented_comparisons()
    paths = {name: tmp_path / f"{name}.json" for name in ("land", "provenance", "sources")}
    for name, each in (("land", invented_land_file()), ("provenance", provenance), ("sources", sources)):
        paths[name].write_text(json.dumps(each))
    output = tmp_path / "results.json"
    command = [str(write(tmp_path / "a")), str(output), "--land", str(paths["land"])]
    with pytest.raises(SystemExit):
        fr.main([*command, "--comparisons", str(paths["sources"])])
    command += ["--land-provenance", str(paths["provenance"]), "--comparisons", str(paths["sources"])]
    assert fr.main(command) == 0
    digest = hashlib.sha256(paths["sources"].read_bytes()).hexdigest()
    assert f"Comparison sources sha256: {digest}." in json.loads(output.read_text())["description"]


def test_the_pinned_public_totals():
    """What the text says of them: the later edition has less land, and ONS prints 2021 to one decimal place."""
    sheets = [SOURCES[name]["series"] for name in ("balance_sheet", "later_balance_sheet")]
    assert all(new["value"] < old["value"] for old, new in zip(*(each.values() for each in sheets)))
    assert SOURCES["dwellings_land"]["printed_to"] == 0.1
    assert len(SOURCES["house_prices"]["months_of_2024"]) == 12
    pinned = [SOURCES[name] for name in ("balance_sheet", "later_balance_sheet", "dwellings_land", "house_prices")]
    for each in [*pinned, *SOURCES["homes"].values()]:
        assert len(each["sha256"]) == 64 and each["url"].startswith("https://") and each["unit"]


LAND_HASH = "a" * 64
MHCLG = {
    "land_pattern": "mhclg", "land_pattern_ratio": "per_private_home", "land_file_sha256": LAND_HASH,
}


def mhclg_rows(means, withheld=()):
    """The invented rows, with other means for some seats under the first swap."""
    rows = invented_rows()
    for each in rows:
        if (each["level"], each["reform"]) == ("constituency", fr.COUNCIL_TAX):
            if each["area_code"] in withheld:
                withhold(each)
            elif each["outcome"] == "average_change":
                each.update(dict.fromkeys(("value", "lo", "hi"), means.get(each["area_code"], each["value"])))
    return rows


def test_mhclgs_pattern_is_compared_over_seats_published_in_both_runs(tmp_path):
    seats = list(SEATS)
    # Leave twelve seats in the main run and eleven of those in the other, with means 0 to 10.
    main_rows = mhclg_rows({code: n for n, code in enumerate(seats)}, withheld=seats[12:])
    # The first two seats swap means, which are 0 and 1, and the third moves by 9, from 2 to 11.
    moved = {code: n for n, code in enumerate(seats)} | {seats[0]: 1, seats[1]: 0, seats[2]: 11}
    rows = mhclg_rows(moved, withheld=[*seats[11:20], seats[30]])
    for each in rows:
        if (each["level"], each["outcome"]) == ("region", "average_change"):
            each.update(value=-75.0, lo=-75.0, hi=-75.0)
        if each["area_code"] == seats[25] and each["outcome"] == "share_gaining":
            each.update(value=0.5, lo=0.5, hi=0.5)
    main_run = fr.Release(write(tmp_path / "a", main_rows))
    mhclg = fr.Release(write(tmp_path / "b", rows, **MHCLG))
    missing_before = fr.fill(STUB, main_run)[1]
    data, missing = fr.fill(STUB, main_run, mhclg=mhclg)
    values = data["values"]
    value = {name: spec.get("value") for name, spec in values.items()}
    assert set(missing_before) - set(missing) == {name for name in STUB["values"] if name.endswith("Mhclg")} | {
        "resMhclgSeatRankCorr", "resMhclgSeatShift"}
    assert value["resCtRateMhclg"] == value["resCtRate"] == 0.51
    assert (value["resSeatsMostBetterMhclg"], value["resSeatsHalfBetterMhclg"], value["resSeatsShareWithheldMhclg"]) == (621, 1, 10)
    assert (value["resSeatsComparedMhclg"], value["resSeatsNotComparedMhclg"]) == (11, 621)
    # Differences of 1, 1 and 9 over 11 seats.
    assert value["resMhclgSeatShift"] == pytest.approx(1)
    # Ranks move by 1, 1 and 8, and eight seats fall by one: 1 - 6 x 74 / (11 x 120).
    assert value["resMhclgSeatRankCorr"] == pytest.approx(1 - 6 * 74 / 1320)
    assert values["resTabRegionMhclg"]["rows"][0]["values"][0]["value"] == -75
    assert values["resTabRegion"]["rows"][0]["values"][0]["value"] == -120
    assert mhclg.meta["results_sha256"] in data["description"]
    assert fr.mm.build_macros(data, b"{}", "test")


WALES, LONDON, NORTH_EAST = "W92000004", "E12000007", "E12000001"


@pytest.mark.parametrize(("main_hides", "mhclg_hides", "left_out"), [
    ((), (), set()),
    # Each run hides its own English regions. The table leaves out both.
    ((LONDON,), (NORTH_EAST,), {LONDON, NORTH_EAST}),
    ((WALES, LONDON), (WALES,), {WALES, LONDON}),
    # Wales is the same in both runs, so showing it in one would give the figure it protects in the other.
    ((WALES, LONDON), (), set(fr.REGIONS) - {fr.NI}),
    ((), (WALES, LONDON), set(fr.REGIONS) - {fr.NI}),
])
def test_the_two_region_tables_cannot_undo_withholding(tmp_path, main_hides, mhclg_hides, left_out):
    runs = []
    for name, hides, meta in (("a", main_hides, {}), ("b", mhclg_hides, MHCLG)):
        rows = invented_rows()
        for each in rows:
            if (each["level"], each["reform"], each["outcome"]) == ("region", fr.COUNCIL_TAX, "average_change"):
                if each["area_code"] in hides:
                    withhold(each)
        runs.append(fr.Release(write(tmp_path / name, rows, **meta)))
    data, _ = fr.fill(STUB, runs[0], mhclg=runs[1])
    table = data["values"]["resTabRegionMhclg"]
    column = [each["id"] for each in table["columns"]].index("average_change")
    assert {row["area_code"] for row in table["rows"] if row["values"][column]["tier"] == "withheld"} == left_out
    # The other columns stay.
    assert all(
        cell["tier"] != "withheld" for row in table["rows"] for n, cell in enumerate(row["values"]) if n != column
    )
    assert fr.mm.build_macros(data, b"{}", "test")


@pytest.mark.parametrize("count, filled", [(9, False), (10, True)])
def test_a_comparison_of_few_seats_is_left_empty(count, filled):
    means = {f"E14{n:06d}": float(n) if n < count else None for n in range(20)}
    # Seats outside England don't count.
    means |= {"W07000001": 5.0, "S14000001": None}
    compared, other, correlation, shift = fr.compare_seats(means, means)
    assert (compared, other) == (count, 20 - count)
    assert (correlation, shift) == ((pytest.approx(1), 0) if filled else (None, None))


def test_equal_means_have_no_rank_correlation():
    first, second = ({f"E14{n:06d}": each * n for n in range(10)} for each in (0.0, 1.0))
    assert fr.compare_seats(first, second) == (10, 0, None, 4.5)
    with pytest.raises(fr.mm.ResultsError, match="different constituencies"):
        fr.compare_seats(first, {"E14000000": 0.0})


@pytest.mark.parametrize(("meta", "message"), [
    ({"land_pattern": None}, "needs --land-pattern mhclg"),
    # A run from before the ratio left social homes out has no such key.
    ({"land_pattern_ratio": None}, "needs the ratio per private home"),
    ({"home_land_factor": 0.933}, "a home land factor of 1"),
    ({"rates": (0.0052, 0.0062)}, "needs the main run's tax rates"),
    ({"rates": (0.0051, 0.0063)}, "needs the main run's tax rates"),
    ({"microcosm_release": "invented-2"}, "MHCLG run differs in microcosm_release"),
    ({"land_dataset_commit": "1" * 40, "land_variable": "other"}, "differs in land_dataset_commit, land_variable"),
    ({"disclosure": {}}, "differs in disclosure"),
])
def test_the_mhclg_run_may_differ_only_in_its_pattern(tmp_path, meta, message):
    main_run = fr.Release(write(tmp_path / "a"))
    other = fr.Release(write(tmp_path / "b", **{**MHCLG, **meta}))
    with pytest.raises(fr.mm.ResultsError, match=message):
        fr.fill(STUB, main_run, mhclg=other)


def test_the_mhclg_run_must_match_in_method_and_year(tmp_path):
    main_run, other = fr.Release(write(tmp_path / "a")), fr.Release(write(tmp_path / "b", **MHCLG))
    other.sdlt_method = "drawn"
    other.scenarios[fr.COUNCIL_TAX]["year"] = 2027
    with pytest.raises(fr.mm.ResultsError, match="differs in sdlt_method, year"):
        fr.fill(STUB, main_run, mhclg=other)


def test_a_run_on_the_pattern_cannot_stand_for_another_run(tmp_path):
    plain, pattern = fr.Release(write(tmp_path / "a")), fr.Release(write(tmp_path / "b", **MHCLG))
    route_b = fr.Release(write(tmp_path / "c", home_land_factor=0.933, **MHCLG))
    for runs in ((pattern,), (plain, route_b)):
        with pytest.raises(fr.mm.ResultsError, match="only be given as --mhclg"):
            fr.fill(STUB, *runs)


def test_the_mhclg_run_and_the_report_use_one_land_file(tmp_path, capsys):
    land, output = tmp_path / "land.json", tmp_path / "results.json"
    land.write_text(json.dumps(invented_land_file()))
    digest = hashlib.sha256(land.read_bytes()).hexdigest()
    main_run = str(write(tmp_path / "a"))
    for name, each, code in (("same", digest, 0), ("other", LAND_HASH, 2)):
        folder = write(tmp_path / name, **{**MHCLG, "land_file_sha256": each})
        assert fr.main([main_run, str(output), "--mhclg", str(folder), "--land", str(land)]) == code
    assert "used another land file" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        fr.main([main_run, str(output), "--mhclg", str(tmp_path / "same")])
