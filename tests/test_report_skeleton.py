"""Consistency checks for the report skeleton under report/."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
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
CITE_RE = re.compile(r"\\cite[a-z]*\*?(?:\[[^\]]*\])*\{([^}]+)\}")
BIBITEM_RE = re.compile(r"\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}")
TODO_OPEN_RE = re.compile(r"\\todo\{OPEN:")


def source_text() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in [MAIN, *SECTIONS])


def test_the_skeleton_passes_the_guard():
    env = dict(os.environ, PYTHON=sys.executable)
    result = subprocess.run(
        ["bash", str(ROOT / "scripts" / "check_report.sh")],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    # main.tex and every section.
    assert f"({len(SECTIONS) + 1} file(s))" in result.stdout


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


def test_disclosure_reports_a_count_for_each_withholding_reason():
    schema = json.loads((ROOT / "schemas" / "constituency_results.v1.json").read_text(encoding="utf-8"))
    reasons = schema["properties"]["rows"]["items"]["properties"]["withheld_reason"]["enum"]
    expected = {f"resWithheld{reason.title()}" for reason in reasons if reason}
    disclosure = (REPORT / "sections" / "disclosure.tex").read_text(encoding="utf-8")
    counts = {name for name in MACRO_USE_RE.findall(disclosure) if name.startswith("resWithheld")}
    assert counts == expected
    values = json.loads(STUB.read_text(encoding="utf-8"))["values"]
    assert all(values[name]["format"] == "count" for name in counts)


def test_open_choices_are_marked():
    text = source_text()
    # The scope's open choices each carry an OPEN note with both options.
    assert len(TODO_OPEN_RE.findall(text)) >= 5
    for topic in ("national level", "central land method", "stamp duty enters", "Northern Ireland", "design of the sensitivities"):
        assert re.search(r"\\todo\{OPEN: [^}]*" + re.escape(topic), text, re.IGNORECASE), topic


def test_sections_carry_no_licence_or_attribution_wording():
    # Attribution lines stay as \todo placeholders until they are agreed.
    text = "\n".join(p.read_text(encoding="utf-8") for p in SECTIONS).lower()
    for phrase in ("licence", "license", "open government", "crown copyright", "\u00a9", "copyright"):
        assert phrase not in text, phrase
    assert "acknowledgements to write" in MAIN.read_text(encoding="utf-8").lower()
