"""Synthetic checks for the printed report, including real final-pass TeX logs."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import report_guard as guard


@pytest.mark.parametrize("text", [
    "£2026", "x = 2026", "€ − 12", "USD 3", "4 GBP", "58\n.25%", "£1,\n234", "15 per cent",
    "7 mil lion", "1,234.5million", "13 bil-\nlion", "9 trillion", "10pounds", "0.8 basis points",
    "oﬃce 4per\ncent", "12¹ %", "£²", "Income     12    34 %\nWealth    45    67",
])
def test_printed_amounts(text):
    assert guard.amount_problems(text, {})


@given(st.integers(0, 10**12), st.sampled_from(["", " ", "\n", "\u2009", "\u00a0"]),
       st.sampled_from(["%", "per cent", "million", "billion", "trillion", "pounds"]))
def test_splitting_digits_and_units_cannot_hide_amounts(number, gap, unit):
    assert guard.amount_problems(gap.join(str(number)) + gap + unit, {})


def test_allowance_is_exact_used_once_and_explained():
    assert not guard.amount_problems("oﬃce 7%", {"office 7%": "ligature"})
    phrase = "more than £1 a year"
    allowed = {phrase: "threshold"}
    assert not guard.amount_problems("Oﬃce 2026–27. More results: more than £1\na year.", allowed)
    assert guard.amount_problems(phrase.replace("£1", "£10"), allowed)
    assert guard.amount_problems(phrase + " " + phrase, allowed)
    assert guard.amount_problems(phrase, {phrase: ""})
    assert guard.amount_problems("190% interval", {"90% interval": "coverage"})
    assert "unused" in guard.amount_problems("No threshold", allowed)[0]


@pytest.mark.parametrize("text", [
    "31 March 2026, 2024–25, 2026-12-16 and 2026/27.",
    "Smith (1998), Li (2025a,b) and Jones (2026).",
    "Section 2.3, Table 11, Figure 1, Equation (5), page 19.",
    "Version 2.7.3rc1 and v3.1.0.",
    "The lower group covers tenths 1 to 3, the middle group covers 4 to 7 "
    "and the upper group covers 8 to 10.",
    "References\nSmith (2025). Vol. 9, issue 4, pp. 32–50. Report No. 700.",
    "References\nSmith (2025). Journal, 12(3): 104–108.",
    "References\nJones 2025 pp. 31–32.",
])
def test_explained_numbers(text):
    assert guard.amount_problems(text, {}) == []


@pytest.mark.parametrize("text", [
    "7", "650 homes", "650 constituencies", "12 UK regions", "632 seats",
    "12 households", "0.783", "10 to 1", "18 seats",
    "£2025", "2026 bps", "2026p", "2026 pp", "in pounds: 7315", "GBP: 7314",
    "Table 1: Change\nNorth  1  5  10", "Report 900", "References\nSmith (2024). Gain 7314.",
    "The figure 0.78", "Figure 47.6", "A table 0.37", "Section 0.56",
])
def test_similar_looking_results_are_not_exceptions(text):
    assert guard.amount_problems(text, {})


@given(st.integers(min_value=0, max_value=10**12).filter(lambda n: not 1900 <= n < 2100))
def test_unlabelled_count_is_not_a_reference(number):
    assert guard.amount_problems(f"Average\nNorth   {number}", {})


def test_source_checks_words_and_final_notes_even_in_unprinted_text(tmp_path):
    (tmp_path / "main.tex").write_text(r"\newcommand{\todo}[1]{TODO: #1}")
    (tmp_path / "sections").mkdir()
    extra = tmp_path / "sections/extra"
    extra.write_text("% Grants co-funder budgetary\n")
    assert guard.source_problems(tmp_path, False)
    extra.write_text(r"\iffalse\todo {resolve}\fi")
    assert not guard.source_problems(tmp_path, False)
    assert len(guard.source_problems(tmp_path, True)) == 1


def test_final_needs_the_title_and_the_full_current_digest():
    digest = "abcd" * 16
    stamp = f"Source SHA256 {digest}"
    clean = f"{guard.TITLE}\n{stamp}"
    assert not guard.final_problems(clean, digest, False)
    for bad in (" \f", stamp, guard.TITLE, clean[:-1], clean.replace(digest, "0" * 64)):
        assert guard.final_problems(bad, digest, False)
    for marker in guard.FINAL_MARKERS:
        assert guard.final_problems(clean + "\n" + marker, digest, False)
    assert guard.final_problems(clean, digest, True)


@pytest.fixture(params=["latexmk", "tectonic"])
def engine(request, monkeypatch):
    engine = request.param
    if not shutil.which(engine) or not shutil.which("pdftotext"):
        pytest.skip(f"needs {engine} and pdftotext")
    monkeypatch.setenv("REPORT_ENGINE", engine)
    monkeypatch.setenv("PYTHON", sys.executable)
    return engine


def test_actual_tex_inputs_and_final_pass(tmp_path, engine):
    report = tmp_path / "report"
    (report / "results").mkdir(parents=True)
    shutil.copy(ROOT / "report/compile.sh", report)
    (report / "design_values.json").write_text("{}")
    (report / "results/macros.tex").write_text(r"\newcommand{\resDemo}{\pounds 999}")
    main = report / "main.tex"
    main.write_text(r"""
\documentclass{article}
\usepackage{xspace,xcolor,natbib}
\newcommand{\TBD}{TBD}
\input{results/macros}
\begin{document}
\section{Control}\label{known}
\resDemo\quad \citep {present} \ref{known}
\input{extra}
\begin{thebibliography}{1}\bibitem[Smith(2000)]{present} Smith.\end{thebibliography}
\end{document}
""")
    extra = report / "extra"
    extra.write_text("Control.")
    assert not guard.placeholder_problems(report, {"resDemo"})
    extra.write_text(r"""
\citep {missing} \ref{unknown}
\pounds\underline{2026} and 37\textcolor{red}{\%}.
\begin{equation} x = 43 \end{equation}
\begin{tabular}{ll}Office & {\large 56} million \\ Rate & 78\textsuperscript{\%} \end{tabular}
""")
    problems = "\n".join(guard.placeholder_problems(report, {"resDemo"}))
    assert "missing" in problems and "unknown" in problems
    for digits in ("2026", "37", "43", "56", "78"):
        assert digits in problems
    assert "999" not in problems


def copy_report(tmp_path):
    return shutil.copytree(ROOT / "report", tmp_path / "report", ignore=shutil.ignore_patterns("build"))


def test_actual_tex_draft_and_unexplained_numbers(tmp_path, engine):
    report = copy_report(tmp_path)
    names = set(json.loads((report / "results/synthetic_stub.json").read_text())["values"])
    assert guard.placeholder_problems(report, names) == []

    with (report / "sections/intro.tex").open("a") as intro:
        intro.write(r"""
\par In this swap 7,313 households gain.
The rate rose by 25 bps. The change was 6.4 pp.
The fitted correlation was 0.783. The annual change was 65p.
""")
    with (report / "sections/results.tex").open("a") as results:
        results.write(r"""
\begin{table}[htbp]\centering
\caption{Mean gain and share gaining}
\begin{tabular}{lrr}
Region & Mean gain (\pounds/year) & Gaining (\%)\\
North & 7311 & 47.6\\
South & 7312 & 58.4\\
\end{tabular}
\end{table}
\begin{figure}[htbp]\caption{Change in household income (GBP): 7314}\end{figure}
The estimated rate\footnote{Annual loss in pounds: 7315.} was $\tau \approx 0.07316$.
\par GBP: 7317.
""")
    problems = guard.placeholder_problems(report, names)
    for token in ("7311", "47.6", "7312", "58.4", "7,313", "25", "6.4", "0.783",
                  "65", "7314", "7315", "0.07316", "7317"):
        # Match the diagnostic itself, not a nearby number in its context.
        assert any(re.match(rf"[^:]+: {re.escape(token)}(?!\d)", p) for p in problems), problems


def test_actual_tex_final_rejects_stale_text_with_unchanged_results(tmp_path, engine):
    report = copy_report(tmp_path)
    shutil.copytree(ROOT / "scripts", tmp_path / "scripts")
    main = report / "main.tex"
    main.write_text(main.read_text().replace(r"\todo{Acknowledgements to write.}", "Synthetic control."))
    for section in (report / "sections").glob("*.tex"):
        section.write_text("".join(
            line for line in section.read_text().splitlines(keepends=True)
            if not line.strip().startswith((r"\todo{", r"\safefig["))
        ))
    # Exercise the release path with complete, invented results.
    data = json.loads((report / "results/synthetic_stub.json").read_text())
    data.update(illustrative=False, stamp={
        "microcosm_release": "r2026.1", "engine": {"policyengine": "1.2.3", "policyengine_uk": "2.3.4"},
        "land_dataset_commit": "abcdef0123" * 4, "built_at": "2026-01-01T00:00:00Z",
    })
    for spec in data["values"].values():
        if spec.get("kind") != "table":
            spec["value"] = 1
            continue
        for row in spec["rows"]:
            row["label"] = row["label"] or "Example area"
            if not row["label"].startswith("Northern Ireland"):
                row["values"] = [{"tier": "reported", "value": 0.5, "lo": 0.4, "hi": 0.6}] * len(row["values"])
    (tmp_path / "synthetic_complete.json").write_text(json.dumps(data))
    subprocess.run([sys.executable, "report/make_macros.py", "synthetic_complete.json"], cwd=tmp_path, check=True)
    section = report / "sections/results.tex"
    clean = section.read_text()
    section.write_text(clean + "\n" + r"Mean gain \pounds 7399.")
    subprocess.run(["bash", "report/compile.sh"], cwd=tmp_path, check=True)
    section.write_text(clean)
    pdf = report / "build/main.pdf"
    assert "7399" in guard.read_build(pdf)[0]
    command = ["bash", "scripts/check_report.sh", "--pdf", pdf, "--final"]
    stale = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)
    assert stale.returncode == 1
    assert stale.stderr.splitlines() == ["FAIL: supplied PDF text differs from a fresh build of the current report"]
    assert "7399" in guard.read_build(pdf)[0]
    subprocess.run(["bash", "report/compile.sh"], cwd=tmp_path, check=True)
    subprocess.run(command, cwd=tmp_path, check=True)
