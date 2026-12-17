"""Consistency checks for the report skeleton under report/."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "report"
SECTIONS = sorted((REPORT / "sections").glob("*.tex"))
MAIN = REPORT / "main.tex"
STUB = REPORT / "results" / "synthetic_stub.json"

MACRO_USE_RE = re.compile(r"\\(res[A-Z][A-Za-z]*)")
INPUT_RE = re.compile(r"\\input\{sections/([A-Za-z_]+)\}")
LABEL_RE = re.compile(r"\\label\{([^}]+)\}")
REF_RE = re.compile(r"\\(?:ref|eqref|pageref|autoref|cref|Cref)\{([^}]+)\}")
CITE_RE = re.compile(r"\\cite[a-z]*\*?\s*(?:\[[^\]]*\]\s*)*\{([^}]+)\}")
BIBITEM_RE = re.compile(r"\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}")
TODO_OPEN_RE = re.compile(r"\\todo\{OPEN:")


def source_text() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in [MAIN, *SECTIONS])


def test_placeholders_print_markers_the_final_check_finds():
    main = MAIN.read_text(encoding="utf-8")
    assert re.search(r"\\newcommand\{\\todo\}\[1\]\{[^\n]*\[TODO: #1\]", main)
    assert "Figure pending" in main and "Illustrative data" in main


def test_main_inputs_every_section_and_nothing_else():
    inputs = INPUT_RE.findall(MAIN.read_text(encoding="utf-8"))
    assert len(inputs) == len(set(inputs))
    assert sorted(inputs) == sorted(p.stem for p in SECTIONS)


@pytest.mark.parametrize(
    "label",
    [
        "sec:intro",
        "sec:land",
        "sec:model",
        "sec:scenarios",
        "sec:results",
        "sec:transition",
        "sec:sensitivities",
        "sec:disclosure",
        "sec:limitations",
        "sec:sources",
    ],
)
def test_required_sections_exist(label):
    assert f"\\label{{{label}}}" in source_text()


def test_labels_are_unique_and_every_reference_resolves():
    text = source_text()
    labels = LABEL_RE.findall(text)
    assert len(labels) == len(set(labels))
    missing = set(REF_RE.findall(text)) - set(labels)
    assert not missing


def test_every_citation_has_a_bibliography_entry():
    keys = {k.strip() for group in CITE_RE.findall(source_text()) for k in group.split(",")}
    entries = set(BIBITEM_RE.findall((REPORT / "bibliography.tex").read_text(encoding="utf-8")))
    assert keys and keys <= entries


def test_every_result_macro_is_defined_and_every_value_is_used():
    used = set(MACRO_USE_RE.findall(source_text()))
    values = set(json.loads(STUB.read_text(encoding="utf-8"))["values"])
    assert used - values == set(), "used in the text but missing from the results file"
    assert values - used == set(), "in the results file but never used in the text"


def test_tables_use_regions_and_uk_wide_groups():
    values = json.loads(STUB.read_text())["values"]
    regions = [row["label"] for row in values["resTabRegion"]["rows"]]
    assert len(set(regions)) == 12
    assert "resTabNation" not in values
    for rank in ("Income", "Wealth"):
        assert len(values[f"resTab{rank}Decile"]["rows"]) == 10
        groups = values[f"resTabRegion{rank}"]["rows"]
        assert [row["label"] for row in groups] == [
            f"{region}, {group}" for region in regions for group in ("lower", "middle", "upper")
        ]
    assert not any(name.startswith("resWithheld") for name in values)


def test_open_choices_are_marked():
    text = source_text()
    # The scope's open choices each carry an OPEN note with both options.
    assert len(TODO_OPEN_RE.findall(text)) >= 5
    for topic in ("national level", "SDLT that companies pay", "Northern Ireland", "company land"):
        assert re.search(r"\\todo\{OPEN: [^}]*" + re.escape(topic), text, re.IGNORECASE), topic


def test_each_swap_reports_both_land_exclusions():
    values = json.loads(STUB.read_text())["values"]
    for swap in ("Ct", "CtSdlt"):
        for owner in ("Government", "NPISH"):
            spec = values[f"res{swap}{owner}LandExcluded"]
            assert spec["format"] == "gbp_bn"
            assert spec["value"] is None


def test_sections_carry_no_licence_or_attribution_wording():
    # Attribution lines stay as \todo placeholders until they are agreed.
    text = "\n".join(p.read_text(encoding="utf-8") for p in SECTIONS).lower()
    for phrase in ("licence", "license", "open government", "crown copyright", "\u00a9", "copyright"):
        assert phrase not in text, phrase
    assert "acknowledgements to write" in MAIN.read_text(encoding="utf-8").lower()
