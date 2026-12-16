"""Synthetic checks for the printed report, including real final-pass TeX logs."""

import shutil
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


@pytest.mark.parametrize("engine", ["latexmk", "tectonic"])
def test_actual_tex_inputs_and_final_pass(tmp_path, monkeypatch, engine):
    if not shutil.which(engine) or not shutil.which("pdftotext"):
        pytest.skip(f"needs {engine} and pdftotext")
    monkeypatch.setenv("REPORT_ENGINE", engine)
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
