"""Tests for report/make_macros.py, which writes report/results/macros.tex."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "report"
STUB = REPORT / "results" / "synthetic_stub.json"
MACROS = REPORT / "results" / "macros.tex"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


mm = _load("make_macros", REPORT / "make_macros.py")

NEWCOMMAND_RE = re.compile(r"^\\newcommand\{\\(res[A-Z][A-Za-z]*)\}(?:\[1\])?\{(.*)$", re.MULTILINE)


def synthetic_illustrative_results(**values) -> dict:
    """A synthetic results file: illustrative, with made-up values."""
    return {
        "format": mm.FORMAT_ID,
        "format_version": mm.FORMAT_VERSION,
        "illustrative": True,
        "northern_ireland": "exclude",
        "year": mm.TEXT_YEAR,
        "sdlt_method": "annualised",
        "disclosure": json.loads(STUB.read_text())["disclosure"],
        "stamp": {
            "microcosm_release": "synthetic",
            "engine": {"policyengine": "synthetic", "policyengine_uk": "synthetic"},
            "land_dataset_commit": "synthetic",
            "built_at": "synthetic",
        },
        "values": values,
    }


def synthetic_final_results(**values) -> dict:
    """A synthetic results file shaped like a final build.

    The non-illustrative path is what refuses incomplete files, so this
    fixture sets "illustrative": false; its values are made up.
    """
    data = synthetic_illustrative_results(**values)
    data["illustrative"] = False
    data["stamp"] = {
        "microcosm_release": "microcosm-uk-2000-01-dense",
        "engine": {"policyengine": "1.2.3", "policyengine_uk": mm.TEXT_POLICYENGINE_UK},
        "land_dataset_commit": "0123456789abcdef" * 2 + "01234567",
        "built_at": "2001-02-03T04:05:06Z",
    }
    return data


def build(data: dict) -> str:
    return mm.build_macros(data, json.dumps(data).encode(), "synthetic.json", set(data["values"]))


def defined(text: str) -> dict[str, str]:
    return {name: body for name, body in NEWCOMMAND_RE.findall(text)}


# --- Number formatting --------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "decimals", "signed", "expected"),
    [
        (0, 0, False, "0"),
        (0, 0, True, "0"),
        (7, 0, False, "7"),
        (999, 0, False, "999"),
        (1234, 0, False, "1{,}234"),
        (1234567.891, 1, False, "1{,}234{,}567.9"),
        (-56, 0, True, "$-$56"),
        (-4321, 0, False, "$-$4{,}321"),
        (321, 0, True, "$+$321"),
        (0.445, 2, False, "0.45"),
        (0.125, 2, False, "0.13"),
        (2.5, 0, False, "3"),
        (-2.5, 0, False, "$-$3"),
        (999.5, 0, False, "1{,}000"),
        (-0.0001, 2, True, "0.00"),
        (12.0, 3, False, "12.000"),
    ],
)
def test_format_number(value, decimals, signed, expected):
    assert mm.format_number(value, decimals, signed=signed) == expected


@pytest.mark.parametrize("value", [True, False, "1", None, float("nan"), float("inf"), float("-inf")])
def test_format_number_rejects_non_numbers(value):
    with pytest.raises(mm.ResultsError):
        mm.format_number(value, 0)


@pytest.mark.parametrize("decimals", [-1, 7, 1.5, True])
def test_format_number_rejects_bad_decimals(decimals):
    with pytest.raises(mm.ResultsError):
        mm.format_number(1.0, decimals)


@settings(max_examples=500, deadline=None)
@given(
    value=st.one_of(
        st.integers(-(10**12), 10**12),
        st.floats(min_value=-1e12, max_value=1e12, allow_nan=False, allow_infinity=False),
    ),
    decimals=st.integers(0, 4),
    signed=st.booleans(),
)
def test_format_number_round_trips(value, decimals, signed):
    text = mm.format_number(value, decimals, signed=signed)
    expected = Decimal(str(value)).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
    sign = 1
    body = text
    if text.startswith("$-$"):
        sign, body = -1, text[3:]
    elif text.startswith("$+$"):
        body = text[3:]
        assert signed and expected > 0
    else:
        assert expected >= 0 and not (signed and expected > 0)
    assert re.fullmatch(r"\d{1,3}(\{,\}\d{3})*(\.\d+)?", body), text
    assert sign * Decimal(body.replace("{,}", "")) == expected
    integer = body.split(".")[0].replace("{,}", "")
    assert integer == "0" or not integer.startswith("0")


# --- Rendering by format ----------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "spec", "expected"),
    [
        (None, {"format": "gbp"}, r"\TBD"),
        (-56, {"format": "gbp", "signed": True}, r"$-$\pounds 56"),
        (1234, {"format": "gbp"}, r"\pounds 1{,}234"),
        (12.34, {"format": "gbp_bn"}, r"\pounds 12.3 billion"),
        (1.234, {"format": "gbp_tn"}, r"\pounds 1.23 trillion"),
        (0.4212, {"format": "percent", "decimals": 2}, "0.42 per cent"),
        (-0.12, {"format": "points", "signed": True}, "$-$0.12 percentage points"),
        (12345, {"format": "count"}, "12{,}345"),
        (0.1234, {"format": "number", "decimals": 3}, "0.123"),
    ],
)
def test_render_value(value, spec, expected):
    assert mm.render_value(value, spec, "x") == expected


@pytest.mark.parametrize("fmt", ["pounds", [], {}])
def test_render_value_rejects_unknown_format_even_for_null(fmt):
    with pytest.raises(mm.ResultsError, match="unknown format"):
        mm.render_value(None, {"format": fmt}, "resX")


def test_render_value_rejects_non_boolean_signed():
    with pytest.raises(mm.ResultsError, match="signed"):
        mm.render_value(1, {"format": "gbp", "signed": "yes"}, "resX")


def test_latex_escape():
    assert mm.latex_escape(r"R&D 50% #1 a_b {c} ~ ^ \ $") == (
        r"R\&D 50\% \#1 a\_b \{c\} \textasciitilde{} \textasciicircum{} \textbackslash{} \$"
    )


# --- The committed stub and macros.tex ---------------------------------------------


def test_stub_is_illustrative_and_holds_no_values():
    data = json.loads(STUB.read_text(encoding="utf-8"))
    assert data["illustrative"] is True
    assert "synthetic" in STUB.name
    for name, spec in data["values"].items():
        if spec.get("kind") == "table":
            for row in spec["rows"]:
                assert all(v is None for v in row["values"]), name
        else:
            assert spec.get("value") is None, name


def test_stub_generates_only_placeholders():
    data, raw = mm.load_results(STUB)
    text = mm.build_macros(data, raw, "report/results/synthetic_stub.json")
    assert "\\resultsillustrativetrue" in text
    bodies = defined(text)
    assert set(bodies) == set(data["values"])
    for name, body in bodies.items():
        if data["values"][name].get("kind") != "table":
            assert body == "\\TBD\\xspace}", name
    # Outside comments and the stamp, no digit reaches the PDF.
    printed = [
        line
        for line in text.splitlines()
        if not line.startswith(("%", r"\newcommand", r"\caption"))
    ]
    table_labels = {
        row["label"]
        for spec in data["values"].values()
        if spec.get("kind") == "table"
        for row in spec["rows"]
        if row["label"]
    }
    for line in printed:
        cells = [c.strip() for c in line.rstrip("\\ ").split("&")]
        if cells and cells[0] in table_labels:
            line = " & ".join(cells[1:])
        assert not re.search(r"\d", line), line


def test_committed_macros_match_the_recorded_source():
    assert mm.main(["--check"]) == 0


def test_disclosure_text_uses_release_settings_including_a_separate_effective_floor():
    data = synthetic_final_results(resA={"format": "count", "value": 1})
    data["disclosure"].update(
        min_sources=23, min_n_eff=14.5, max_top_share=0.425, min_rest_share=0.125, interval=0.95
    )
    text = build(data)
    for definition in (
        r"\sourceFloor}{23}", r"\effectiveFloor}{14.5 effective households}",
        r"\topShare}{42.5\%}", r"\restShare}{12.5\%}", r"\intervalCoverage}{95\%}",
    ):
        assert definition in text
    del data["disclosure"]["min_n_eff"]
    assert r"\effectiveFloor}{the minimum effective sample size" in build(data)


@pytest.mark.parametrize(("field", "bad"), [
    ("min_sources", False), ("min_sources", 2.5), ("min_n_eff", -1),
    ("max_top_share", 2), ("min_rest_share", 0), ("interval", 1), ("interval", "90%"),
])
def test_invalid_disclosure_settings(field, bad):
    data = synthetic_final_results(resA={"format": "count", "value": 1})
    data["disclosure"][field] = bad
    with pytest.raises(mm.ResultsError, match=field):
        build(data)
    del data["disclosure"]
    with pytest.raises(mm.ResultsError, match="disclosure"):
        build(data)


def test_coverage_controls_stamp_national_caption_seats_and_regions():
    data, _ = mm.load_results(STUB)
    text = build(data)
    assert r"\nationalArea}{Great Britain}" in text and "K03000001" in text
    assert "Both swaps exclude Northern Ireland" in text
    assert r"\niSeatCount}{18}" in text
    assert text.count(r"Northern Ireland (\niSeatCount{} seats) & not modelled & not modelled") == 2
    for suffix in ("", ", lower", ", middle", ", upper"):
        assert f"Northern Ireland{suffix} & not modelled & not modelled & not modelled" in text

    data["northern_ireland"] = "replace_domestic_rates"
    text = build(data)
    assert r"\nationalArea}{the United Kingdom}" in text and "K02000001" in text
    assert "replace domestic rates there" in text
    assert "not modelled" not in text
    assert r"Northern Ireland & \TBD" in text
    for bad in ("GB", None):
        data["northern_ireland"] = bad
        with pytest.raises(mm.ResultsError, match="northern_ireland"):
            build(data)


@pytest.mark.parametrize(("table", "code"), [
    ("resTabSeatsGain", "N05000001"), ("resTabSeatsLoss", "N05000018"),
    ("resTabRegion", "N92000002"), ("resTabRegionIncome", "N92000002|middle"),
])
def test_cannot_report_an_estimate_outside_coverage(table, code):
    data, _ = mm.load_results(STUB)
    row = data["values"][table]["rows"][0]
    row.update(label="Synthetic area", area_code=code)
    assert "Synthetic area & not modelled" in build(data)
    row["values"][0] = {"tier": "reported", "value": 1, "lo": 0, "hi": 1}
    with pytest.raises(mm.ResultsError, match="Northern Ireland"):
        build(data)


def test_check_fails_when_macros_are_edited(tmp_path):
    edited = tmp_path / "macros.tex"
    assert mm.main([str(STUB), "--output", str(edited)]) == 0
    edited.write_text(edited.read_text(encoding="utf-8").replace("\\TBD", "12.3", 1), encoding="utf-8")
    assert mm.main(["--output", str(edited), "--check"]) == 1
    assert mm.main([str(STUB), "--output", str(tmp_path / "absent.tex"), "--check"]) == 1


def test_main_writes_output(tmp_path):
    out = tmp_path / "out" / "macros.tex"
    assert mm.main(["--output", str(out)]) == 0
    data, raw = mm.load_results(STUB)
    assert out.read_text(encoding="utf-8") == mm.build_macros(data, raw, STUB.relative_to(ROOT).as_posix())


def test_output_is_deterministic_and_sorted():
    data = synthetic_illustrative_results(
        resB={"format": "gbp", "value": 1}, resA={"format": "gbp", "value": 2}
    )
    first, second = build(data), build(copy.deepcopy(data))
    assert first == second
    names = list(defined(first))
    assert names == sorted(names)


def test_header_records_source_and_digest():
    data = synthetic_illustrative_results(resA={"format": "gbp"})
    raw = json.dumps(data).encode()
    text = mm.build_macros(data, raw, "somewhere/results.json")
    assert text.startswith("% Generated by report/make_macros.py from somewhere/results.json.")
    assert hashlib.sha256(raw).hexdigest() in text


# --- Illustrative and final files ----------------------------------------------------


def test_illustrative_file_renders_synthetic_numbers_with_the_flag_set():
    text = build(synthetic_illustrative_results(resA={"format": "gbp", "value": -56, "signed": True}))
    assert "\\resultsillustrativetrue" in text
    assert defined(text)["resA"] == "$-$\\pounds 56\\xspace}"


def test_final_file_renders_values_and_stamp():
    data = synthetic_final_results(resA={"format": "percent", "decimals": 2, "value": 1.234})
    text = build(data)
    assert r"\resultsillustrativefalse" in text
    assert defined(text)["resA"] == r"1.23 per cent\xspace}"
    assert "Microcosm release microcosm-uk-2000-01-dense, policyengine 1.2.3" in text
    assert hashlib.sha256(json.dumps(data).encode()).hexdigest() in text.split(r"\resultsStamp")[1]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["stamp"].pop("built_at"),
        lambda d: d["stamp"].__setitem__("microcosm_release", ""),
        lambda d: d["stamp"]["engine"].pop("policyengine_uk"),
        lambda d: d["stamp"].__setitem__("engine", "x"),
        lambda d: d["stamp"].__setitem__("land_dataset_commit", "synthetic stub"),
        lambda d: d["stamp"].__setitem__("built_at", "TBD"),
        lambda d: d.__setitem__("stamp", None),
    ],
)
def test_final_file_needs_a_complete_stamp(mutate):
    data = synthetic_final_results(resA={"format": "gbp", "value": 1})
    mutate(data)
    with pytest.raises(mm.ResultsError, match="stamp"):
        build(data)


@pytest.mark.parametrize("field", mm.STAMP_FORMATS)
@pytest.mark.parametrize("ellipsis", ["…", "..."])
def test_final_stamp_refuses_ellipses_in_each_field(field, ellipsis):
    data = synthetic_final_results(resA={"format": "gbp", "value": 1})
    stamp = data["stamp"]
    if field.startswith("engine."):
        stamp = stamp["engine"]
    stamp[field.removeprefix("engine.")] = ellipsis
    with pytest.raises(mm.ResultsError, match=rf"stamp\.{field}"):
        build(data)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("microcosm_release", "latest"),
        ("microcosm_release", "synthetic-123"),
        ("microcosm_release", "release 123"),
        ("policyengine", "latest"),
        ("policyengine_uk", "0.0.0"),
        ("policyengine_uk", "1.2.3invalid"),
        ("land_dataset_commit", "abcdef"),
        ("land_dataset_commit", "g" * 40),
        ("land_dataset_commit", "0" * 40),
        ("built_at", "2001-02-03"),
        ("built_at", "2001-02-30T04:05:06Z"),
        ("built_at", "2001-02-03T25:05:06Z"),
    ],
)
def test_final_stamp_checks_formats(field, value):
    data = synthetic_final_results(resA={"format": "gbp", "value": 1})
    stamp = data["stamp"]
    if field.startswith("policyengine"):
        stamp = stamp["engine"]
    stamp[field] = value
    with pytest.raises(mm.ResultsError, match=field):
        build(data)


def test_final_stamp_accepts_an_offset_and_fractional_seconds():
    data = synthetic_final_results(resA={"format": "gbp", "value": 1})
    data["stamp"]["built_at"] = "2001-02-03T04:05:06.123456+01:00"
    assert data["stamp"]["built_at"] in build(data)


def test_final_file_refuses_missing_values():
    table = synthetic_table()
    table["rows"][0].update(label=None, values=[None] * 3)
    data = synthetic_final_results(resB={"format": "gbp"}, resTabIncomeDecile=table)
    with pytest.raises(mm.ResultsError) as excinfo:
        build(data)
    message = str(excinfo.value)
    assert "resB" in message and "row 0 column 0" in message and "row 0 label" in message


@pytest.mark.parametrize("name", ["resa", "res1", "foo", "resA_B", "resA1", "Res", "res", "resÄb"])
def test_bad_macro_names_are_refused(name):
    with pytest.raises(mm.ResultsError, match="macro name"):
        build(synthetic_illustrative_results(**{name: {"format": "gbp"}}))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.__setitem__("format", "other"),
        lambda d: d.__setitem__("format_version", 1),
        lambda d: d.__setitem__("illustrative", "yes"),
        lambda d: d.__setitem__("values", {}),
        lambda d: d["values"].__setitem__("resA", 5),
        lambda d: d["values"].__setitem__("resA", {"kind": "chart"}),
    ],
)
def test_malformed_files_are_refused(mutate):
    data = synthetic_illustrative_results(resA={"format": "gbp"})
    mutate(data)
    with pytest.raises(mm.ResultsError):
        build(data)


def synthetic_table():
    return {
        "kind": "table",
        "columns": [
            {"id": "average_change", "unit": "gbp_per_year"},
            {"id": "share_gaining", "unit": "fraction"},
            {"id": "share_losing", "unit": "fraction"},
        ],
        "rows": [{
            "label": "R&D",
            "values": [
                {"tier": "reported", "value": -40, "lo": -50, "hi": -30},
                {"tier": "approximate", "value": 0.123, "lo": 0.11, "hi": 0.14},
                {"tier": "withheld", "reason": "disclosure_control", "value": None, "lo": None, "hi": None},
            ],
        }],
    }


def test_headings_estimates_intervals_and_explicit_states():
    table = synthetic_table()
    table["rows"].append({"label": "Outside", "values": [{"tier": "not_modelled"}] * 3})
    text = build(synthetic_final_results(resTabIncomeDecile=table))
    assert r"Income tenth & Mean change (\pounds/year) & Gaining (\%) & Losing (\%)" in text
    assert r"R\&D & \shortstack[r]{$-$40" in text
    assert "[$-$50, $-$30]" in text
    assert r"12.3\textsuperscript{*}" in text and "[11, 14]" in text
    assert " & withheld" in text and "disclosure_control" not in text
    assert "Outside & not modelled & not modelled & not modelled" in text
    assert r"\TBD" not in text


@pytest.mark.parametrize("change", ["drop", "swap", "unit", "rename", "extra", "scalar"])
def test_table_layout_comes_from_the_report(change):
    table = synthetic_table()
    columns = table["columns"]
    if change == "drop":
        columns.pop(0)
        table["rows"][0]["values"].pop(0)
    elif change == "swap":
        columns[1], columns[2] = columns[2], columns[1]
    elif change == "unit":
        columns[0]["unit"] = "fraction"
    elif change == "rename":
        columns[0]["id"] = "mean"
    elif change == "extra":
        columns.append(columns[0])
    else:
        table = {"format": "number", "value": 1}
    with pytest.raises(mm.ResultsError, match="resTabIncomeDecile"):
        build(synthetic_final_results(resTabIncomeDecile=table))


@pytest.mark.parametrize("cell", [
    None, 1, {}, {"tier": "other"}, {"tier": "reported", "value": 1},
    {"tier": "withheld", "value": 0}, {"tier": "withheld", "reason": "floor"},
    {"tier": "withheld", "support_band": "thin"}, {"tier": "not_modelled", "hi": 1},
    {"tier": "approximate", "value": 0.2, "lo": None, "hi": 0.3},
    {"tier": "reported", "value": 0.2, "lo": 0.4, "hi": 0.5},
    {"tier": "reported", "value": 0.5, "lo": 0, "hi": 2},
])
def test_bad_or_missing_cell_cannot_pass_as_a_release(cell):
    table = synthetic_table()
    table["rows"][0]["values"][1] = cell
    with pytest.raises(mm.ResultsError):
        build(synthetic_final_results(resTabIncomeDecile=table))


@pytest.mark.parametrize("rows", [[], ["a"], [{"label": "x", "values": []}], [{"label": 3}], 1])
def test_malformed_tables_are_refused(rows):
    table = synthetic_table()
    table["rows"] = rows
    with pytest.raises(mm.ResultsError):
        build(synthetic_illustrative_results(resTabIncomeDecile=table))


def test_non_finite_json_is_refused(tmp_path):
    bad = tmp_path / "synthetic_nan.json"
    bad.write_text(
        json.dumps(synthetic_illustrative_results(resA={"format": "gbp", "value": 1})).replace(
            '"value": 1', '"value": NaN'
        ),
        encoding="utf-8",
    )
    with pytest.raises(mm.ResultsError, match="non-finite"):
        mm.load_results(bad)
    assert mm.main([str(bad), "--output", str(tmp_path / "m.tex")]) == 1


def test_invalid_json_is_refused(tmp_path):
    bad = tmp_path / "synthetic_bad.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(mm.ResultsError, match="not valid JSON"):
        mm.load_results(bad)


# --- Withheld figures, unknown fields and ranges ----------------------------------


@pytest.mark.parametrize(("extra", "printed"), [
    ({"tier": "withheld"}, r"\emph{withheld}"),
    ({"tier": "withheld", "reason": "disclosure_control", "value": None}, r"\emph{withheld}"),
    ({"tier": "not_modelled"}, r"\emph{not modelled}"),
    ({"tier": "reported", "value": 1234}, r"1{,}234"),
    ({"tier": "approximate", "value": 1234}, r"1{,}234\textsuperscript{*}"),
])
def test_figures_in_the_text_use_the_table_states(extra, printed):
    text = build(synthetic_final_results(resDeferralCount={"format": "count", **extra}))
    assert defined(text)["resDeferralCount"] == printed + r"\xspace}"


@pytest.mark.parametrize("extra", [
    {"tier": "withheld", "value": 4321}, {"tier": "not_modelled", "value": 4321},
    {"tier": "withheld", "value": 0}, {"tier": "withheld", "reason": "floor"},
    {"withheld": True, "value": 4321}, {"tier": "hidden", "value": 4321},
    {"tier": "reported"}, {"tier": None, "value": 4321}, {"reason": "disclosure_control", "value": 4321},
    {"lo": 1, "value": 4321},
])
@pytest.mark.parametrize("illustrative", [True, False])
def test_a_withheld_figure_with_a_value_or_unknown_field_is_an_error(extra, illustrative):
    make = synthetic_illustrative_results if illustrative else synthetic_final_results
    with pytest.raises(mm.ResultsError, match="resDeferralCount") as excinfo:
        build(make(resDeferralCount={"format": "count", **extra}))
    assert "4321" not in str(excinfo.value)


def test_unknown_fields_are_refused_at_every_level():
    def add(path):
        data = synthetic_final_results(resTabIncomeDecile=synthetic_table())
        item = data
        for key in path:
            item = item[key]
        item["withheld"] = True
        return data

    table = ["values", "resTabIncomeDecile"]
    for path in ([], table, [*table, "rows", 0], [*table, "rows", 0, "values", 0]):
        with pytest.raises(mm.ResultsError, match="unknown field withheld"):
            build(add(path))


def test_every_percentage_in_the_text_has_limits():
    values = json.loads(STUB.read_text(encoding="utf-8"))["values"]
    percentages = {name for name, spec in values.items() if spec.get("format") == "percent"}
    assert percentages <= mm.LIMITS.keys() <= values.keys()
    assert mm.SEAT_COUNTS == {name for name in values if name.startswith("resSeats")}


@pytest.mark.parametrize(("name", "fmt", "good", "bad"), [
    # 0.0045 would print as 0.00 per cent, and 0.0072 as 0.01.
    ("resCtRate", "percent", [0.45, 0.72], [0.0045, 0.0072, 0, -1, 72]),
    ("resCtSdltRateRouteB", "percent", [0.45], [0.0045]),
    ("resSensRentalRate", "percent", [15], [0.15]),
    ("resSensCapShareGainingMore", "percent", [55, 100], [0.55, 101]),
    ("resLandHouseholdPctSector", "percent", [95, 130], [0.95, 1300]),
    ("resSensRentalGainToLoss", "percent", [0, 0.3], [0.004, -1, 101]),
    ("resLandValueRatio", "number", [0.5], [50, -0.1]),
    ("resSensRentalRankCorr", "number", [-1, 0.9], [1.1]),
    ("resSeatsMostBetter", "count", [0, 632], [633, -1, 0.6]),
])
def test_figures_outside_their_range_are_refused(name, fmt, good, bad):
    for value in good:
        assert build(synthetic_final_results(**{name: {"format": fmt, "decimals": 2, "value": value}}))
    for value in bad:
        with pytest.raises(mm.ResultsError, match=name):
            build(synthetic_final_results(**{name: {"format": fmt, "decimals": 2, "value": value}}))


def test_seat_counts_follow_coverage_and_add_up():
    def seats(published, withheld, ni="exclude"):
        data = synthetic_final_results(
            resSeatsPublished={"format": "count", "value": published},
            resSeatsWithheld={"format": "count", "value": withheld},
        )
        data["northern_ireland"] = ni
        return build(data)

    assert seats(600, 32) and seats(600, 50, "replace_domestic_rates")
    for args in ((600, 33), (600, 31), (600, 51, "replace_domestic_rates")):
        with pytest.raises(mm.ResultsError, match="not the 6[35][20] modelled"):
            seats(*args)


# Invented figures that agree with each other and with the comparisons in the text.
INVENTED = {
    "resCtRate": 2, "resLandBase": 3, "resCtRevenue": 60, "resCtSdltRate": 3, "resSdltRevenue": 30,
    "resSdltHouseholdRevenue": 20, "resSdltCompanyRevenue": 10,
    "resCtRateRouteB": 4, "resCtSdltRateRouteB": 5, "resSensCostHighRate": 2,
    "resValueHomesEW": 4, "resLandHomesEW": 2, "resLandValueRatio": 0.5, "resLandHomesEWRouteB": 1,
    "resLandHouseholdPctSector": 120, "resLandHouseholdPctSectorRouteB": 110,
    "resSeatsPublished": 1, "resSeatsWithheld": 631, "resSeatMeanChangeHigh": 2, "resCtRateMhclg": 2,
    "resSeatsNotComparedMhclg": 631,
}


def invented(**changes):
    """The invented figures alone, in the stub's formats."""
    specs = json.loads(STUB.read_text(encoding="utf-8"))["values"]
    return synthetic_final_results(**{
        name: {**specs[name], "value": changes.get(name, INVENTED.get(name, 1))}
        for name in {**INVENTED, **changes, "resSensCostLowRate": 1, "resLandHomesEngland": 1, "resSeatMeanChangeLow": 1}
    })


def test_figures_that_agree_pass_and_every_check_is_exercised():
    assert build(invented())
    names = {n for parts, factors, _ in mm.TOTALS for n in (*parts, *factors)}
    names |= {side for low, high, _ in mm.ORDER for side in (low, high) if isinstance(side, str)}
    assert names <= invented()["values"].keys()
    # Printed rounding is allowed: 2.004 per cent of 2.996 trillion prints as 2.00, 3.00 and 60.0.
    assert build(invented(resCtRate=2.004, resLandBase=2.996, resCtRevenue=60.04))


@pytest.mark.parametrize(("changes", "message"), [
    ({"resCtRevenue": 61.5}, "resCtRevenue does not equal resCtRate times resLandBase"),
    ({"resCtSdltRate": 2.9}, r"resCtRevenue plus resSdltRevenue does not equal resCtSdltRate"),
    ({"resSdltCompanyRevenue": 11}, "resSdltCompanyRevenue does not equal resSdltRevenue"),
    ({"resLandValueRatio": 0.6}, "resLandHomesEW does not equal resLandValueRatio"),
    ({"resSeatsWithheld": 630}, "add up to 631, not the 632 modelled"),
    ({"resSeatsMostBetter": 600, "resSeatsHalfBetter": 3, "resSeatsShareWithheld": 30}, "add up to 633, more than"),
    ({"resSeatsMostBetterMhclg": 600, "resSeatsHalfBetterMhclg": 3, "resSeatsShareWithheldMhclg": 30}, "add up to 633, more than"),
    ({"resSeatsComparedMhclg": 600, "resSeatsNotComparedMhclg": 33}, "add up to 633, not the 632 modelled"),
    ({"resCtRateMhclg": 2.1}, "resCtRateMhclg does not equal resCtRate"),
    *(({low: INVENTED.get(high, 1)} if isinstance(low, str) else {high: low},
       f"{low} is not below {high}, but the text says") for low, high, _ in mm.ORDER),
])
def test_figures_that_disagree_are_refused_in_drafts_and_final_files(changes, message):
    data = invented(**changes)
    for illustrative in (False, True):
        data["illustrative"] = illustrative
        with pytest.raises(mm.ResultsError, match=re.escape(message)):
            build(data)


@pytest.mark.parametrize(("field", "bad"), [
    ("year", 2025), ("year", "2026"), ("year", None), ("sdlt_method", None), ("sdlt_method", "drawn_buyers"), ("sdlt_method", []),
])
def test_the_year_and_the_stamp_duty_method_are_checked(field, bad):
    data = synthetic_illustrative_results(resA={"format": "count", "value": 1})
    data[field] = bad
    with pytest.raises(mm.ResultsError, match=field):
        build(data)


def test_the_model_version_must_be_the_one_the_text_describes():
    data = synthetic_final_results(resA={"format": "count", "value": 1})
    assert build(data)
    data["stamp"]["engine"]["policyengine_uk"] = "9.8.7"
    with pytest.raises(mm.ResultsError, match="the text describes policyengine-uk"):
        build(data)


def test_the_text_states_the_stamp_duty_method():
    data = synthetic_illustrative_results(resA={"format": "count", "value": 1})
    for method, words in (("annualised", "use the annualised"), ("drawn", "drawn for one year")):
        data["sdlt_method"] = method
        assert words in re.search(r"\\newcommand\{\\sdltShareNote\}\{(.*)\}", build(data))[1]


def test_second_swap_shares_need_the_annualised_method():
    def cells(*values):
        return [value and {"tier": "reported", "value": value, "lo": 0, "hi": 1} for value in values]

    columns = [{"id": key, "unit": "fraction"} for key in mm.SHARES]
    values = {
        "resSeatsMostBetter": {"format": "count", "value": 1},
        "resSeatsMostBetterSdltRouteB": {"format": "count", "value": 1},
        "resSeatsHalfBetterSdlt": {"format": "count", "value": 1},
        "resSeatsShareWithheld": {"format": "count", "value": 1},
        "resSeatsShareWithheldSdlt": {"format": "count", "value": 1},
        "resTabUK": {"kind": "table", "columns": columns, "rows": [
            {"label": "Council tax", "values": cells(0.3, 0.3, 0.4)}, {"label": "Both", "values": cells(0.3, 0.3, 0.4)}]},
        "resTabUKRouteB": {"kind": "table", "columns": columns, "rows": [
            {"label": "Council tax", "values": cells(0.3, 0.3, 0.4)},
            {"label": "Both", "values": [{"tier": "not_modelled"}] * 3}]},
        "resTabRegion": {"kind": "table", "columns": columns[:1], "rows": [{"label": "A", "values": cells(0.3)}]},
        "resTabRegionSdlt": {"kind": "table", "columns": columns[:1], "rows": [{"label": "A", "values": cells(0.3)}]},
        "resTabAgeSdlt": {"kind": "table", "columns": [{"id": "average_change", "unit": "gbp_per_year"}],
                          "rows": [{"label": "A", "values": cells(3)}]},
    }
    data = synthetic_final_results(**values)
    assert mm.drawn_buyer_shares(data) == []
    data["sdlt_method"] = "drawn"
    assert mm.drawn_buyer_shares(data) == [
        "resSeatsMostBetterSdltRouteB", "resSeatsHalfBetterSdlt", "resSeatsShareWithheldSdlt", "resTabUK",
        "resTabRegionSdlt",
    ]


def test_switching_households_cannot_pass_the_total():
    with pytest.raises(mm.ResultsError, match="add up to more than 100"):
        build(synthetic_final_results(
            resSensRentalGainToLoss={"format": "percent", "value": 60},
            resSensRentalLossToGain={"format": "percent", "value": 41},
        ))


@pytest.mark.parametrize(("gaining", "losing", "allowed"), [
    (0.6, 0.4, True), (0.55, 0.46, True), (0.6, 0.5, False),
    (0.55, 0.47, False), (0.6, 0.6, False), (1, 0.2, False), (0.623, 0.379, False),
])
def test_table_shares_cannot_pass_the_total_beyond_rounding(gaining, losing, allowed):
    table = synthetic_table()
    for cell, value in ((1, gaining), (2, losing)):
        table["rows"][0]["values"][cell] = {"tier": "reported", "value": value, "lo": value, "hi": value}
    data = synthetic_final_results(resTabIncomeDecile=table)
    if allowed:
        assert build(data)
    else:
        with pytest.raises(mm.ResultsError, match="more than one"):
            build(data)


@pytest.mark.parametrize(("lo", "hi", "allowed"), [(-50, -30, True), (-40, -40, True), (-39, -30, False), (-50, -41, False)])
def test_an_estimate_lies_within_its_interval(lo, hi, allowed):
    table = synthetic_table()
    table["rows"][0]["values"][0] = {"tier": "reported", "value": -40, "lo": lo, "hi": hi}
    data = synthetic_final_results(resTabIncomeDecile=table)
    if allowed:
        assert build(data)
    else:
        with pytest.raises(mm.ResultsError, match="invalid interval"):
            build(data)


def test_deferral_tables_keep_the_common_signs_and_say_what_they_count():
    pays_less = {"tier": "reported", "value": 40, "lo": 30, "hi": 50}
    share = {"tier": "reported", "value": 0.2, "lo": 0.1, "hi": 0.3}
    table = {
        "kind": "table",
        "columns": [{"id": key, "unit": mm.COLUMNS[key][0]} for key in ("average_change", "share_losing")],
        "rows": [{"label": "1", "values": [pays_less, share]}],
    }
    text = build(synthetic_final_results(resTabDeferralIncome=table))
    assert "Cash saving in year one" in text and "above zero = pays less" in text and r"Paying more cash (\%)" in text
    assert r"\shortstack[r]{40\\" in text
    assert "Losing" not in text
    # The largest losses use the same two columns, but count annual changes in net income.
    losses = build(synthetic_final_results(resTabSeatsLoss=table))
    assert "Cash saving" not in losses and r"Mean change (\pounds/year)" in losses and r"Losing (\%)" in losses


def test_national_shares_include_households_seeing_no_change():
    cell = {"tier": "reported", "value": 0.4, "lo": 0.4, "hi": 0.4}
    table = {
        "kind": "table", "columns": [{"id": key, "unit": "fraction"} for key in mm.SHARES],
        "rows": [{"label": "Council tax", "values": [cell, cell, {**cell, "value": 0.2, "lo": 0.2}]}],
    }
    assert r"No change (\%)" in build(synthetic_final_results(resTabUK=table))
    table["rows"][0]["values"][2] = cell
    with pytest.raises(mm.ResultsError, match="more than one"):
        build(synthetic_final_results(resTabUK=table))
    for share, refused in ((0.333, False), (0.3, True)):
        table["rows"][0]["values"] = [{**cell, "value": share, "lo": 0}] * 3
        if refused:
            with pytest.raises(mm.ResultsError, match="less than one"):
                build(synthetic_final_results(resTabUK=table))
        else:
            assert build(synthetic_final_results(resTabUK=table))


names = st.from_regex(r"res[A-Z][A-Za-z]{0,12}", fullmatch=True)
scalar_values = st.one_of(
    st.none(),
    st.integers(-(10**9), 10**9),
    st.floats(min_value=-1e9, max_value=1e9, allow_nan=False, allow_infinity=False),
)


@settings(max_examples=200, deadline=None)
@given(values=st.dictionaries(names, scalar_values, min_size=1, max_size=20), fmt=st.sampled_from(sorted(mm.FORMATS)))
def test_every_value_becomes_exactly_one_macro(values, fmt):
    # A percentage that prints as zero is refused; see the range checks below.
    assume(fmt != "percent" or all(not value or abs(value) >= 0.1 for value in values.values()))
    data = synthetic_illustrative_results(**{n: {"format": fmt, "value": v} for n, v in values.items()})
    bodies = defined(build(data))
    assert set(bodies) == set(values)
    for name, value in values.items():
        assert (bodies[name] == "\\TBD\\xspace}") == (value is None)


# --- Edge cases and the report's macro set ---------------------------------------


@pytest.mark.parametrize("name", ["resFoo\n", "resFoo\nbar", " resFoo", "resFoo "])
def test_names_must_match_whole(name):
    with pytest.raises(mm.ResultsError, match="macro name"):
        build(synthetic_illustrative_results(**{name: {"format": "gbp"}}))


@pytest.mark.parametrize("value", [10**30, 1e30, 1e300, -(10**40)])
def test_numbers_too_large_to_format_are_refused(value):
    with pytest.raises(mm.ResultsError, match="too large"):
        mm.format_number(value, 2)
    with pytest.raises(mm.ResultsError, match="too large"):
        build(synthetic_illustrative_results(resA={"format": "gbp", "value": value}))


def test_report_macro_names_match_the_stub():
    names = mm.report_macro_names()
    assert names == set(json.loads(STUB.read_text(encoding="utf-8"))["values"])


def test_required_names_refuse_missing_and_unused_macros():
    data = synthetic_final_results(resA={"format": "gbp", "value": 1}, resB={"format": "gbp", "value": 2})
    raw = json.dumps(data).encode()
    assert mm.build_macros(data, raw, "x.json", {"resA", "resB"})
    with pytest.raises(mm.ResultsError, match="does not define: resC"):
        mm.build_macros(data, raw, "x.json", {"resA", "resB", "resC"})
    with pytest.raises(mm.ResultsError, match="does not use: resB"):
        mm.build_macros(data, raw, "x.json", {"resA"})


def test_main_refuses_a_final_file_missing_a_macro_the_report_uses(tmp_path):
    stub = json.loads(STUB.read_text(encoding="utf-8"))
    values = {}
    for name, spec in stub["values"].items():
        spec = copy.deepcopy(spec)
        if spec.get("kind") == "table":
            for row in spec["rows"]:
                row["label"] = row["label"] or "row"
                row["values"] = [{"tier": "reported", "value": 0.3, "lo": 0, "hi": 1}] * len(row["values"])
                if len(row["values"]) == 3:
                    row["values"][2] = {"tier": "reported", "value": 0.4, "lo": 0, "hi": 1}
        else:
            spec["value"] = INVENTED.get(name, 1)
        values[name] = spec
    complete = synthetic_final_results(**values)
    complete["northern_ireland"] = "replace_domestic_rates"
    complete["values"]["resSeatsWithheld"]["value"] = 649
    complete["values"]["resSeatsNotComparedMhclg"]["value"] = 649
    good = tmp_path / "synthetic_final.json"
    good.write_text(json.dumps(complete), encoding="utf-8")
    assert mm.main([str(good), "--output", str(tmp_path / "ok.tex")]) == 0
    del complete["values"]["resCostLevel"]
    bad = tmp_path / "synthetic_final_missing.json"
    bad.write_text(json.dumps(complete), encoding="utf-8")
    with pytest.raises(mm.ResultsError, match="does not define: resCostLevel"):
        mm.build_macros(complete, bad.read_bytes(), bad.name)
    assert mm.main([str(bad), "--output", str(tmp_path / "bad.tex")]) == 1
    assert not (tmp_path / "bad.tex").exists()


# --- The source recorded in macros.tex ---------------------------------------------


def test_header_names_the_committed_source():
    source, digest = mm.header_source(MACROS)
    assert source.is_relative_to(ROOT)
    assert digest == hashlib.sha256(source.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    "header",
    [
        "",
        "plain text\n",
        "% Generated by report/make_macros.py from synthetic.json. Do not edit by hand.\n% Source sha256: abc\n",
    ],
)
def test_invalid_header_requires_explicit_input(tmp_path, header):
    plain = tmp_path / "macros.tex"
    plain.write_text(header, encoding="utf-8")
    with pytest.raises(mm.ResultsError, match="invalid source header"):
        mm.header_source(plain)
    assert mm.main(["--output", str(plain), "--check"]) == 1
    assert mm.main(["--output", str(plain)]) == 1
    assert plain.read_text(encoding="utf-8") == header
    assert mm.main([str(STUB), "--output", str(plain)]) == 0
    assert mm.main(["--output", str(plain), "--check"]) == 0


def test_header_source_outside_the_repository_is_refused(tmp_path):
    outside = tmp_path / "macros.tex"
    outside.write_text(
        "% Generated by report/make_macros.py from ../elsewhere.json. Do not edit by hand.\n"
        f"% Source sha256: {'0' * 64}\n",
        encoding="utf-8",
    )
    with pytest.raises(mm.ResultsError, match="not a file in the repository"):
        mm.header_source(outside)
    assert mm.main(["--output", str(outside), "--check"]) == 1


def test_check_and_regeneration_follow_a_nondefault_source(tmp_path, monkeypatch):
    monkeypatch.setattr(mm, "ROOT", tmp_path)
    source = tmp_path / "synthetic_alternate.json"
    out = tmp_path / "macros.tex"
    data, _ = mm.load_results(STUB)
    data["values"]["resCtRate"]["value"] = 1
    source.write_text(json.dumps(data), encoding="utf-8")
    args = ["--output", str(out)]
    assert mm.main([str(source), *args]) == 0
    assert mm.header_source(out)[0] == source.resolve()
    assert mm.main([*args, "--check"]) == 0
    data["values"]["resCtRate"]["value"] = 2
    source.write_text(json.dumps(data), encoding="utf-8")
    assert mm.main([*args, "--check"]) == 1
    assert mm.main(args) == 0
    assert defined(out.read_text(encoding="utf-8"))["resCtRate"] == "2.00 per cent\\xspace}"
    assert mm.main([*args, "--check"]) == 0


@pytest.mark.parametrize("change", ["header", "source", "header_and_flag"])
def test_switching_to_illustrative_data_requires_explicit_input(tmp_path, monkeypatch, change):
    monkeypatch.setattr(mm, "ROOT", tmp_path)
    monkeypatch.setattr(mm, "report_macro_names", lambda: {"resA"})
    final = tmp_path / "synthetic_final.json"
    stub = tmp_path / "synthetic_stub.json"
    out = tmp_path / "macros.tex"
    args = ["--output", str(out)]
    final.write_text(json.dumps(synthetic_final_results(resA={"format": "gbp", "value": 1})))
    stub.write_text(json.dumps(synthetic_illustrative_results(resA={"format": "gbp"})))
    assert mm.main([str(final), *args]) == 0
    if change == "source":
        final.write_bytes(stub.read_bytes())
    else:
        text = out.read_text().replace(final.name, stub.name, 1)
        if change == "header_and_flag":
            text = text.replace("% Illustrative: false", "% Illustrative: true", 1)
        out.write_text(text)
    before = out.read_bytes()
    assert mm.main([*args, "--check"]) == 1
    assert mm.main(args) == 1
    assert out.read_bytes() == before
    assert mm.main([str(stub), *args]) == 0
    assert r"\resultsillustrativetrue" in out.read_text()


def test_check_fails_when_the_recorded_source_changed(tmp_path, capsys):
    stale = tmp_path / "macros.tex"
    lines = MACROS.read_text(encoding="utf-8").splitlines(keepends=True)
    lines[1] = f"% Source sha256: {'0' * 64}\n"
    stale.write_text("".join(lines), encoding="utf-8")
    assert mm.main(["--output", str(stale), "--check"]) == 1
    assert "has changed since" in capsys.readouterr().err


def test_check_fails_when_the_recorded_source_is_missing(tmp_path):
    stale = tmp_path / "macros.tex"
    stale.write_text(
        "% Generated by report/make_macros.py from report/results/synthetic_missing.json. Do not edit by hand.\n"
        f"% Source sha256: {'0' * 64}\n",
        encoding="utf-8",
    )
    assert mm.main(["--output", str(stale), "--check"]) == 1


def test_write_without_input_regenerates_from_the_recorded_source(tmp_path):
    out = tmp_path / "macros.tex"
    out.write_text(MACROS.read_text(encoding="utf-8"), encoding="utf-8")
    assert mm.main(["--output", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == MACROS.read_text(encoding="utf-8")
