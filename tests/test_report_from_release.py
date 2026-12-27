"""Tests for report/from_release.py, on invented published files only."""

from __future__ import annotations

import copy
import csv
import hashlib
import importlib.util
import io
import json
import random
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


def national_totals(council_tax, land, household, company):
    """The metadata block that publish writes with --national-totals, in its rounding."""
    amounts = {
        "council_tax_gbp": (council_tax, 10**8), "land_base_gbp": (land, 10**10),
        "sdlt_gbp": (household + company, 10**8), "household_sdlt_gbp": (household, 10**8),
        "company_sdlt_gbp": (company, 10**8),
    }
    return {
        "area_code": fr.GB, "year": 2026,
        **{name: round(amount / step) * step for name, (amount, step) in amounts.items()},
        "rounding_gbp": {name: step for name, (_, step) in amounts.items()}, "notes": ["Invented."],
    }


def test_national_totals_fill_five_figures(tmp_path):
    release = fr.Release(write(
        tmp_path / "a", rates=(0.008, 0.01),
        national_totals=national_totals(44.87872e9, 5.60984e12, 8.41476e9, 2.80492e9),
    ))
    data, missing = fr.fill(STUB, release)
    values = {name: data["values"][name]["value"] for name in fr.TOTALS}
    assert values == {
        "resCtRevenue": 44.9, "resLandBase": 5.61, "resSdltRevenue": 11.2,
        "resSdltHouseholdRevenue": 8.4, "resSdltCompanyRevenue": 2.8,
    }
    assert not set(fr.TOTALS) & set(missing)
    macros = fr.mm.build_macros(data, b"{}", "test")
    assert r"\pounds 44.9 billion" in macros and r"\pounds 5.61 trillion" in macros
    # The generator compares them with the rate.
    data["values"]["resLandBase"]["value"] = 6.0
    with pytest.raises(fr.mm.ResultsError, match="resCtRevenue does not equal"):
        fr.mm.build_macros(data, b"{}", "test")


def test_a_release_without_the_totals_leaves_them_empty(tmp_path):
    totals = national_totals(45e9, 5.6e12, 8e9, 3e9)
    del totals["company_sdlt_gbp"]
    for name, meta, absent in (
        ("none", {}, set(fr.TOTALS)),
        ("some", {"national_totals": totals}, {"resSdltCompanyRevenue"}),
    ):
        data, missing = fr.fill(STUB, fr.Release(write(tmp_path / name, rates=(0.008, 0.01), **meta)))
        assert set(fr.TOTALS) & set(missing) == absent
        assert all(data["values"][each]["value"] is None for each in absent)
        fr.mm.build_macros(data, b"{}", "test")


def test_totals_come_only_from_this_release_for_great_britain(tmp_path):
    totals = national_totals(45e9, 5.6e12, 8e9, 3e9)
    rates = {"rates": (0.008, 0.01)}
    base, _ = fr.fill(STUB, fr.Release(write(tmp_path / "a", national_totals=totals, **rates)))
    # The same release without them, as when publish refuses them.
    assert set(fr.TOTALS) <= set(fr.fill(base, fr.Release(write(tmp_path / "b", **rates)))[1])
    for name, change in (("uk", {"area_code": "K02000001"}), ("old", {"year": 1999})):
        with pytest.raises(fr.mm.ResultsError, match="must be Great Britain's"):
            fr.fill(STUB, fr.Release(write(tmp_path / name, national_totals={**totals, **change}, **rates)))


def test_rounded_totals_always_pass_the_consistency_checks():
    """The rates come in full, so only the totals' rounding can put them apart."""
    rng = random.Random(1)
    for _ in range(2_000):
        council_tax, household, company = (
            rng.uniform(*each) for each in ((30e9, 60e9), (2e9, 20e9), (0.5e9, 8e9))
        )
        land = rng.uniform(2e12, 9e12)
        totals = national_totals(council_tax, land, household, company)
        values = copy.deepcopy(STUB["values"])
        for name, (key, unit) in fr.TOTALS.items():
            values[name]["value"] = totals[key] / unit
        values["resCtRate"]["value"] = council_tax / land * 100
        values["resCtSdltRate"]["value"] = (council_tax + household + company) / land * 100
        fr.mm._check_ranges(values, True)


def test_other_figures_are_kept_only_for_the_same_release(tmp_path):
    first = fr.Release(write(tmp_path / "a"))
    base, _ = fr.fill(STUB, first)
    base["values"]["resSensCapRate"]["value"] = 7.0
    base["values"]["resDeferralCount"] = {"format": "count", "tier": "withheld"}
    again, missing = fr.fill(base, first)
    assert again["values"]["resSensCapRate"]["value"] == 7.0 and "resSensCapRate" not in missing
    assert "resDeferralCount" not in missing
    other = fr.Release(write(tmp_path / "b", microcosm_release="invented-2"))
    with pytest.raises(fr.mm.ResultsError, match="different release: resDeferralCount, resSensCapRate"):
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
