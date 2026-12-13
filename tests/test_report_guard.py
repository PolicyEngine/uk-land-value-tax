"""Tests for the report source guard (scripts/report_guard.py, scripts/check_report.sh)."""

from __future__ import annotations

import importlib.util
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

ROOT = Path(__file__).resolve().parents[1]
CHECK_SH = ROOT / "scripts" / "check_report.sh"
MAIN = ROOT / "report" / "main.tex"
SECTIONS = sorted((ROOT / "report" / "sections").glob("*.tex"))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


guard = _load("report_guard", ROOT / "scripts" / "report_guard.py")

DIGIT = guard.DIGIT

# A clean section in the report's style, written for these tests.
CLEAN = r"""\section{Land values}
\label{sec:land}

Each home's latest sale is moved to calendar-2024 prices by the UK House Price
Index, and the counts at the end of March 2026 set the stock (see
Section~\ref{sec:model} and \citet{mirrlees2011}). The analysis year is
fiscal year 2026--27, and the households sector's land is \seriesid{E44N}.
The revenue-neutral rate is \resCtRate of land value a year, and
\resCtShareBetter of households are better off. \emph{Every result is a
macro}, and the open choices are notes \todo{OPEN: One option keeps the
residual; the other uses the pattern.}

\begin{table}[htbp]
\centering
\caption{Change in net income by decile, fiscal year 2026--27}
\begin{tabular}{l*{3}{r}}
\toprule
 & \multicolumn{3}{c}{Households} \\ \cmidrule(lr){2-4}
Decile & Change & Better off & Worse off \\
\midrule
\resTabIncomeDecile
\bottomrule
\end{tabular}
\end{table}
"""


CLEAN_WITHOUT_NOTES = CLEAN.replace(
    "\\todo{OPEN: One option keeps the\nresidual; the other uses the pattern.}", ""
)


def digit_violations(text: str):
    return [v for v in guard.find_violations(text) if v.kind == DIGIT]


def test_clean_section_passes():
    assert guard.find_violations(CLEAN) == []


def test_main_tex_passes():
    assert guard.find_violations(MAIN.read_text(encoding="utf-8")) == []


MUST_PASS = [
    "The analysis year is 2026.",
    "Between 2019 and 2028.",
    "In the 2020s.",
    "Fiscal year 2026--27.",
    "Fiscal year 2026-27.",
    "Fiscal year 2026/27.",
    "Fiscal year 2026/2027.",
    "From 2019--2028.",
    "Fiscal year 2026\u201327.",
    "At end-2024 and mid-2025.",
    "Prices at calendar-2024 levels.",
    "(2026)",
    r"\emph{2026}",
    r"\section{2026 onwards}",
    r"\todo{OPEN: from 2026, or from 2027}",
    "The year 2026, then 2027.",
    "In 2026\n% a comment\nper household.",
    "In 2026 households paid more.",
    r"See Section~\ref{sec:a1} and Table~\ref{tab:x2}.",
    r"\label{sec:results3}",
    r"\citet{mirrlees2011} and \citep{adam2020}; \citep[see][]{ons2025}",
    r"\eqref{eq:land1} and \Cref{fig:map2}",
    r"\input{sections/part2}",
    r"\include{sections/part2.tex}",
    r"\input{results/macros}",
    r"\url{https://www.ons.gov.uk/x/2025/table1}",
    r"\href{https://example.org/1}{the source}",
    r"\vspace{2pt} \vspace*{-1.5em} \hspace{3mm}",
    "line\\\\[0.15cm]",
    r"\includegraphics[width=0.8\linewidth]{figures/map2024.pdf}",
    r"\safefig[0.6\textwidth]{figures/seats1.pdf}",
    r"\setlength{\headheight}{14pt} \renewcommand{\headrulewidth}{0pt}",
    r"\rule[-2pt]{0.5\linewidth}{0.4pt}",
    r"\parbox[c][0.35\linewidth][c]{0.9\linewidth}{text}",
    r"\begin{minipage}[t]{0.45\textwidth}",
    r"\begin{tabular*}{0.9\linewidth}{lr}",
    r"\setcounter{secnumdepth}{2}",
    r"\begin{tabular}{l*{3}{r}}",
    r"\begin{tabular}{lp{2cm}crm{3cm}rb{4cm}}",
    r"\begin{tabular}{>{\raggedright\arraybackslash}p{0.32\linewidth}p{2cm}}",
    r"\multicolumn{3}{c}{Households} \\ \cmidrule(lr){2-4} \cline{1-2}",
    r"\multicolumn{2}{p{3cm}}{Note}",
    r"\multirow{2}{*}{Decile}",
    r"\newcommand{\x}[1]{#1}",
    r"\documentclass[11pt]{article} \usepackage[margin=1.1in]{geometry}",
    r"\definecolor{blue}{rgb}{0,0,0.7} \definecolor{teal}{HTML}{39C6C0}",
    r"\seriesid{E44N}, \seriesid{TS054} and \seriesid{CTSOP1.1}",
    r"The rate is \resCtRate a year.",
    "Grantham and Bourne is a constituency.",
    "Migrants and vagrants.",
    "A floor of three distinct survey households.",
]


@pytest.mark.parametrize("text", MUST_PASS)
def test_allowlisted_text_passes(text):
    assert guard.find_violations(text) == [], text


MUST_FAIL_DIGITS = [
    "The rate is 0.42 per cent.",
    r"\pounds 12.3 billion",
    "123 constituencies",
    "In 1991 prices.",
    "In 2018.",
    "In 2029.",
    "In 2025.5.",
    "2,026 homes",
    r"2026{,}000 homes",
    r"\pounds 2026",
    r"\pounds{}2026",
    "\u00a32025",
    "2026 per cent",
    r"2026\%",
    r"12\%",
    "$-0.111$",
    "$2026$",
    "$-$2026",
    "series E44N",
    "Decile 1",
    r"\citep[p.~5]{adam2020}",
    r"\href{https://example.org}{see table 5}",
    "% a comment with 42 in it",
    "Fiscal year 2026--28",
    "2026-275",
    "2028--2019",
    "2026/2028",
    "FY2026",
    "2026a",
    r"\#1 priority",
    r"\seriesid{12.3}",
    "x_2026",
    "x^2026",
    "the 3 cells",
    "\u0662\u0660\u0662\u0666",
    "1,000",
    "2026, 2027 and 7",
    # A currency sign or a unit joined by LaTeX spacing, braces or a comment.
    r"\pounds\,2026",
    r"\pounds{2026}",
    r"\pounds\ 2026",
    r"\pounds\nobreakspace 2026",
    r"\pounds\thinspace 2026",
    r"\pounds~2026",
    "\\pounds%\n2026",
    r"\textsterling\,2026",
    r"\textsterling{}2026",
    "\u00a3\\,2026",
    "\u00a3\u00a02026",
    r"\$\,2026",
    r"\textbf{\pounds}2026",
    r"2026\,\%",
    r"2026\ \%",
    r"\textbf{2026}\%",
    "2026~per~cent",
    r"2026\ per cent",
    r"2026 per\,cent",
    r"2026 per{}cent",
    "2026 per%\ncent",
    r"2026 basis\hspace{1pt}points",
    r"2026~basis~\emph{points}",
    r"2026\,\$",
    r"2026~\textsterling",
    "2026\u00a0per cent",
    "2026%\nper cent",
    "2026 pounds a year",
    "2026 pence",
    "2026 pc",
    "2026 pp",
    "2026 bn",
    "2026bn",
    "2026 bp",
    "2026 basis points",
    "2026 points",
    # Numbers with a TeX unit in running text are figures, not lengths.
    "a rise of 25bp",
    "a 150bp rise in the rate",
    "a 3pt gap",
    "the rate rises 0.25pt",
    r"\emph{a 150bp rise}",
    r"\caption{a 3pt gap}",
    r"\citep[150bp]{adam2020}",
    r"\item[3pt] a list",
    # Glued through braces or font commands; math mode.
    "FY\\emph{2026}",
    "x_{2026}",
    r"\resCtRate2026",
    "$x + 2026$",
    r"\(2026\)",
    r"\[2026\]",
    # Arguments that print, or are not what the allowlist expects.
    r"\url{3.2bn}",
    r"\href{42}{the source}",
    r"\seriesid{X42}",
    r"\nolinkurl{42}",
    # Numerals that are not decimal digits.
    "\u00bd of households",
    "x\u00b2",
    "\u216b",
]


@pytest.mark.parametrize("text", MUST_FAIL_DIGITS)
def test_planted_figures_fail(text):
    assert digit_violations(text), text


BANNED = [
    "a research grant",
    "Grants",
    "it was granted",
    "grantmaking",
    "a grantmaker",
    "a funder",
    "Funders",
    "a cofunder",
    "a co-funder",
    "the budget",
    "a budget-neutral swap",
    "Budgetary",
    "the grantee",
    "BUDGETS",
    "the Autumn Budgets",
    "the office for budget responsibility",
    "a support grant",
    "The Office for Budget Responsibility's forecast.",
    "The Spring~Budget.",
]


@pytest.mark.parametrize("text", BANNED)
def test_banned_words_fail(text):
    kinds = {v.kind for v in guard.find_violations(text)}
    assert kinds == {guard.BANNED}, text


UNGUARDED = [
    r"\input{../results/handwritten}",
    r"\input{{../results/handwritten}}",
    r"\include{\pathToSection{appendix}}",
    r"\input{figures/table}",
    r"\include{appendix2}",
    r"\input sections/part",
    r"\import{dir}{file}",
    r"\subimport{dir}{file}",
    r"\InputIfFileExists{x}{}{}",
    r"\verbatiminput{notes}",
    r"\lstinputlisting{code}",
]


@pytest.mark.parametrize("text", UNGUARDED)
def test_inputs_of_unguarded_files_fail(text):
    assert guard.UNGUARDED_INPUT in {v.kind for v in guard.find_violations(text)}, text


def test_final_flags_todo_notes_but_not_their_definition_or_comments():
    text = (
        "% \\todo marks text still to write.\n"
        "\\newcommand{\\todo}[1]{[TODO: #1]}\n"
        "Text. \\todo{Attribution lines to add.}\n"
    )
    assert guard.find_violations(text) == []
    (violation,) = guard.find_violations(text, final=True)
    assert violation.kind == guard.TODO_LEFT and violation.line == 3


def test_violation_reports_line_and_column():
    text = "First line.\nSecond line has 42 in it.\n"
    (violation,) = guard.find_violations(text, "x.tex")
    assert (violation.path, violation.line, violation.column) == ("x.tex", 2, 17)
    assert "42" in violation.snippet
    assert str(violation).startswith("x.tex:2:17: digit outside the allowlist")


def test_mask_keeps_positions_and_newlines():
    text = "a \\ref{s1}\nb \\vspace{2pt}\n"
    masked = guard.mask_allowed(text)
    assert len(masked) == len(text)
    assert masked.count("\n") == text.count("\n")
    assert not any(ch.isdigit() for ch in masked)


def test_math_spans():
    text = r"a $x$ b \(y\) c \[z\] d \$ e \\[2pt] f $$w$$ % $not math"
    spans = [text[s:e] for s, e in guard.math_spans(text)]
    assert spans == ["$x$", r"\(y\)", r"\[z\]", "$$w$$"]


# --- PDF text checks ------------------------------------------------------------

PDF_CLEAN = "Replacing council tax\nwith a land value tax\n1 Introduction\nSee Section 2.\n"


def test_pdf_text_clean_passes_final():
    assert guard.pdf_text_problems(PDF_CLEAN, final=True) == []


@pytest.mark.parametrize(
    ("planted", "final_only"),
    [
        ("see Section ??", False),
        ("a rate of TBD", True),
        ("[TODO: Data attribution lines to add.]", True),
        ("[TODO: OPEN: The national level.]", True),
        ("Illustrative data: every result in this draft is a placeholder", True),
        ("Figure pending: figures/constituency_map.pdf", True),
        ("Figure\npending: figures/x.pdf", True),
    ],
)
def test_pdf_text_problems(planted, final_only):
    text = PDF_CLEAN + planted
    assert guard.pdf_text_problems(text, final=True)
    assert bool(guard.pdf_text_problems(text, final=False)) is not final_only


# --- Property tests -------------------------------------------------------------

PROSE_COMMANDS = (
    "emph",
    "textbf",
    "textit",
    "caption",
    "todo",
    "section",
    "subsection",
    "subsubsection",
    "paragraph",
    "footnote",
    "title",
    "thanks",
    "mbox",
    "text",
)
_PROSE_OPENER_RE = re.compile(r"\\(?:" + "|".join(PROSE_COMMANDS) + r")\*?\s*(?:\[[^\[\]]*\])?\s*\Z")


def prose_gaps(text: str) -> list[int]:
    """Offsets of spaces where a writer could type a word.

    That is outside math and comments, and either at brace depth zero or
    inside the argument of a prose command such as \\emph, \\caption or \\todo,
    never inside a key, path, length or column spec.
    """
    gaps: list[int] = []
    stack: list[str] = []
    in_math = False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "%":
            newline = text.find("\n", i)
            i = len(text) if newline < 0 else newline + 1
            continue
        if ch == "$":
            in_math = not in_math
        elif ch == "{":
            stack.append("prose" if _PROSE_OPENER_RE.search(text[max(0, i - 40) : i]) else "other")
        elif ch == "[":
            stack.append("other")
        elif ch in "}]":
            if stack:
                stack.pop()
        elif ch == " " and not in_math and all(kind == "prose" for kind in stack):
            gaps.append(i)
        i += 1
    return gaps


def test_prose_gaps_reach_inside_prose_arguments_only():
    text = r"a \emph{b c} \ref{d e} \todo{f g} \vspace{1 pt} $h i$ % j k"
    inside = {text[g - 1 : g + 2] for g in prose_gaps(text)}
    assert "b c" in inside and "f g" in inside
    assert not {"d e", "1 p", "h i", "j k"} & inside


allowed_years = st.integers(guard.YEAR_MIN, guard.YEAR_MAX)
years = allowed_years.map(str)
plain_ints = st.integers(0, 10**9).filter(lambda n: not guard.YEAR_MIN <= n <= guard.YEAR_MAX).map(str)
decimals = st.tuples(st.integers(0, 10**6), st.integers(0, 999)).map(lambda t: f"{t[0]}.{t[1]}")
grouped = st.integers(1000, 10**9).map(lambda n: f"{n:,}".replace(",", "{,}"))
grouped_commas = st.integers(1000, 10**9).map(lambda n: f"{n:,}")
numberish = st.one_of(plain_ints, decimals, grouped, grouped_commas)
year_or_number = st.one_of(numberish, years)

# Ways to join a currency sign or a unit to a number without changing what prints.
joiners = st.sampled_from(
    [
        "", " ", "~", "\\,", "\\ ", "\\;", "\\:", "{}", "\u00a0", "\u202f",
        "\\thinspace ", "\\nobreakspace ", "\\quad ", "\\hspace{1pt}", "%\n",
    ]
)
currencies = st.sampled_from(
    ["\\pounds", "\u00a3", "\\textsterling", "\\$", "\u20ac", "\\euro", "GBP", "+", "\u2212", "$-$", "$+$"]
)
units = st.one_of(
    st.sampled_from(
        [
            "\\%", "percentage points", "pp", "pc", "bn", "billion", "million", "trillion",
            "thousand", "pence", "pounds", "bp", "bps", "points", "\\$", "\\textsterling", "€",
        ]
    ),
    joiners.map(lambda gap: f"per{gap}cent"),
    joiners.map(lambda gap: f"basis{gap}points"),
)
# Wrappers around the number itself.
wrappers = st.sampled_from(["{}", "{{{}}}", "\\textbf{{{}}}", "\\emph{{{}}}", "\\mbox{{{}}}"])
glue_before = st.sampled_from(["FY", "x_", "x^", "A."])

digit_tokens = st.one_of(
    numberish,
    numberish.map(lambda x: f"{{{x}}}"),
    st.tuples(currencies, joiners, wrappers, year_or_number).map(lambda t: t[0] + t[1] + t[2].format(t[3])),
    st.tuples(wrappers, year_or_number, joiners, units).map(lambda t: t[0].format(t[1]) + t[2] + t[3]),
    st.tuples(year_or_number, st.sampled_from(guard.TEX_UNITS)).map(lambda t: f"{t[0]}{t[1]}"),
    st.tuples(glue_before, wrappers, years).map(lambda t: t[0] + t[1].format(t[2])),
    st.tuples(st.sampled_from(["${}$", "$x + {}$", "\\({}\\)", "$\\kappa = {}$"]), year_or_number).map(
        lambda t: t[0].format(t[1])
    ),
    st.tuples(st.sampled_from(["E", "x", "TS", "Band", "FY", "MJF"]), st.integers(0, 10**4)).map(
        lambda t: f"{t[0]}{t[1]}"
    ),
    st.one_of(st.integers(1000, 2018), st.integers(2029, 9999)).map(str),
    st.tuples(allowed_years, st.integers(1, 9)).map(lambda t: f"{t[0]}.{t[1]}"),
    st.tuples(allowed_years, st.integers(0, 99))
    .filter(lambda t: t[1] != (t[0] + 1) % 100)
    .map(lambda t: f"{t[0]}--{t[1]:02d}"),
    st.sampled_from(["\u00bd", "\u00be of", "x\u00b2", "\u216b"]),
)

clean_texts = st.sampled_from(
    [CLEAN, MAIN.read_text(encoding="utf-8")] + [p.read_text(encoding="utf-8") for p in SECTIONS]
)


@settings(max_examples=1500, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(text=clean_texts, token=digit_tokens, data=st.data())
def test_inserting_any_figure_into_a_clean_section_fails(text, token, data):
    assert guard.find_violations(text) == []
    gaps = prose_gaps(text)
    assert gaps
    at = data.draw(st.sampled_from(gaps), label="gap")
    planted = f"{text[:at]} {token} {text[at:]}"
    # A finding elsewhere in the section must not hide a missed figure.
    starts = [0] + [match.end() for match in re.finditer("\n", planted)]
    offsets = [starts[v.line - 1] + v.column - 1 for v in digit_violations(planted)]
    assert any(at < offset <= at + len(token) for offset in offsets), token


allowed_tokens = st.one_of(
    years,
    allowed_years.map(lambda y: f"{y}--{(y + 1) % 100:02d}"),
    allowed_years.map(lambda y: f"{y}/{(y + 1) % 100:02d}"),
    allowed_years.map(lambda y: f"\\emph{{{y}}}"),
    allowed_years.map(lambda y: f"({y})"),
    st.integers(0, 10**6).map(lambda n: rf"Section~\ref{{sec:part{n}}}"),
    st.integers(0, 10**6).map(lambda n: rf"\citet{{source{n}}}"),
    st.integers(0, 10**6).map(lambda n: rf"\seriesid{{E{n}N}}"),
    st.tuples(st.integers(0, 99), st.sampled_from(guard.TEX_UNITS)).map(lambda t: rf"\vspace{{{t[0]}{t[1]}}}"),
)


@settings(max_examples=300, deadline=None)
@given(token=allowed_tokens, data=st.data())
def test_inserting_allowlisted_tokens_keeps_a_section_clean(token, data):
    at = data.draw(st.sampled_from(prose_gaps(CLEAN)), label="gap")
    planted = f"{CLEAN[:at]} {token} {CLEAN[at:]}"
    assert guard.find_violations(planted) == [], token


# --- The shell entry point ------------------------------------------------------


def run_check(*args: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHON=sys.executable, **(env_extra or {}))
    return subprocess.run(["bash", str(CHECK_SH), *args], capture_output=True, text=True, env=env, cwd=ROOT)


def test_check_report_passes_a_clean_file(tmp_path):
    clean = tmp_path / "clean.tex"
    clean.write_text(CLEAN, encoding="utf-8")
    result = run_check(str(clean))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK: report source checks passed" in result.stdout


@pytest.mark.parametrize("planted", [r"a rate of 0.42 per cent", r"\pounds\,2026", "the budget", r"\input{../x}"])
def test_check_report_fails_a_planted_file(tmp_path, planted):
    bad = tmp_path / "planted.tex"
    bad.write_text(CLEAN + planted + "\n", encoding="utf-8")
    result = run_check(str(bad))
    assert result.returncode == 1
    assert "FAIL:" in result.stdout


def test_check_report_fails_on_a_missing_file(tmp_path):
    result = run_check(str(tmp_path / "missing.tex"))
    assert result.returncode == 1
    assert "no such file" in result.stdout


def test_check_report_fails_on_a_missing_pdf(tmp_path):
    clean = tmp_path / "clean.tex"
    clean.write_text(CLEAN, encoding="utf-8")
    result = run_check("--pdf", str(tmp_path / "missing.pdf"), str(clean))
    assert result.returncode == 1
    assert "no PDF" in result.stdout


def test_check_report_final_needs_a_pdf(tmp_path):
    clean = tmp_path / "clean.tex"
    clean.write_text(CLEAN, encoding="utf-8")
    result = run_check("--final", str(clean))
    assert result.returncode == 2
    assert "--pdf" in result.stdout


def _fake_pdftotext(tmp_path: Path, pdf_text: str) -> dict:
    """A pdftotext stand-in that prints ``pdf_text``, so the PDF checks run without a PDF."""
    text_file = tmp_path / "pdf.txt"
    text_file.write_text(pdf_text, encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "pdftotext"
    tool.write_text(f'#!/bin/sh\ncat "{text_file}"\n', encoding="utf-8")
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    return {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}


@pytest.mark.parametrize(
    ("pdf_text", "final", "returncode"),
    [
        (PDF_CLEAN, False, 0),
        (PDF_CLEAN, True, 0),
        (PDF_CLEAN + "Section ??", False, 1),
        (PDF_CLEAN + "Figure pending: figures/constituency_map.pdf", False, 0),
        (PDF_CLEAN + "Figure pending: figures/constituency_map.pdf", True, 1),
        (PDF_CLEAN + "[TODO: Data attribution lines to add.]", True, 1),
        (PDF_CLEAN + "TBD", True, 1),
    ],
)
def test_check_report_pdf_checks(tmp_path, pdf_text, final, returncode):
    clean = tmp_path / "clean.tex"
    clean.write_text(CLEAN_WITHOUT_NOTES, encoding="utf-8")
    pdf = tmp_path / "report.pdf"
    pdf.write_bytes(b"%PDF-1.4 stand-in")
    args = ["--pdf", str(pdf), *(["--final"] if final else []), str(clean)]
    result = run_check(*args, env_extra=_fake_pdftotext(tmp_path, pdf_text))
    assert result.returncode == returncode, result.stdout + result.stderr


def test_check_report_final_fails_on_a_todo_in_the_source(tmp_path):
    with_todo = tmp_path / "todo.tex"
    with_todo.write_text(CLEAN, encoding="utf-8")
    pdf = tmp_path / "report.pdf"
    pdf.write_bytes(b"%PDF-1.4 stand-in")
    result = run_check("--pdf", str(pdf), "--final", str(with_todo), env_extra=_fake_pdftotext(tmp_path, PDF_CLEAN))
    assert result.returncode == 1
    assert guard.TODO_LEFT in result.stdout
