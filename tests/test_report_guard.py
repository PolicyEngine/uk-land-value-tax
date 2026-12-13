"""Tests for the report source guard (scripts/report_guard.py, scripts/check_report.sh)."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

ROOT = Path(__file__).resolve().parents[1]
CHECK_SH = ROOT / "scripts" / "check_report.sh"
SECTIONS = sorted((ROOT / "report" / "sections").glob("*.tex"))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


guard = _load("report_guard", ROOT / "scripts" / "report_guard.py")

DIGIT = "digit outside the allowlist"

# A clean section in the report's style, written for these tests.
CLEAN = r"""\section{Land values}
\label{sec:land}

Each home's latest sale is moved to calendar-2024 prices by the UK House Price
Index, and the counts at the end of March 2026 set the stock (see
Section~\ref{sec:model} and \citet{mirrlees2011}). The analysis year is
fiscal year 2026--27, and the households sector's land is \seriesid{E44N}.
The revenue-neutral rate is \resCtRate of land value a year, and
\resCtShareBetter of households are better off.

\begin{table}[htbp]
\centering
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


def digit_violations(text: str):
    return [v for v in guard.find_violations(text) if v.kind == DIGIT]


def test_clean_section_passes():
    assert guard.find_violations(CLEAN) == []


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
    r"See Section~\ref{sec:a1} and Table~\ref{tab:x2}.",
    r"\label{sec:results3}",
    r"\citet{mirrlees2011} and \citep{adam2020}; \citep[see][]{ons2025}",
    r"\eqref{eq:land1} and \Cref{fig:map2}",
    r"\input{sections/part2}",
    r"\url{https://www.ons.gov.uk/x/2025/table1}",
    r"\href{https://example.org/1}{the source}",
    r"\vspace{2pt} \vspace*{-1.5em} \hspace{3mm}",
    "line\\\\[0.15cm]",
    r"\includegraphics[width=0.8\linewidth]{figures/map2024.pdf}",
    r"\safefig[0.6\textwidth]{figures/seats1.pdf}",
    r"\setcounter{secnumdepth}{2}",
    r"\begin{tabular}{l*{3}{r}}",
    r"\multicolumn{3}{c}{Households} \\ \cmidrule(lr){2-4} \cline{1-2}",
    r"\multirow{2}{*}{Decile}",
    r"\newcommand{\x}[1]{#1}",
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
    "The rate is 0.79 per cent.",
    r"\pounds 58.5 billion",
    "650 constituencies",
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
    "$-0.523$",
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
    r"\seriesid{58.5}",
    "x_2026",
    "x^2026",
    "the 3 cells",
    "\u0662\u0660\u0662\u0666",
    "1,000",
    "2026, 2027 and 7",
]


@pytest.mark.parametrize("text", MUST_FAIL_DIGITS)
def test_planted_figures_fail(text):
    assert digit_violations(text), text


BANNED = [
    "a research grant",
    "Grants",
    "it was granted",
    "a funder",
    "Funders",
    "the budget",
    "a budget-neutral swap",
    "Budgetary",
    "the grantee",
    "BUDGETS",
]


@pytest.mark.parametrize("text", BANNED)
def test_banned_words_fail(text):
    kinds = {v.kind for v in guard.find_violations(text)}
    assert kinds == {"banned word"}, text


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


# --- Property tests -------------------------------------------------------


def prose_gaps(text: str) -> list[int]:
    """Offsets of spaces at brace and bracket depth zero: places a writer could type a word."""
    gaps, depth = [], 0
    for i, ch in enumerate(text):
        escaped = i > 0 and text[i - 1] == "\\"
        if ch in "{[" and not escaped:
            depth += 1
        elif ch in "}]" and not escaped:
            depth = max(0, depth - 1)
        elif ch == " " and depth == 0:
            gaps.append(i)
    return gaps


allowed_years = st.integers(guard.YEAR_MIN, guard.YEAR_MAX)
plain_ints = st.integers(0, 10**9).filter(lambda n: not guard.YEAR_MIN <= n <= guard.YEAR_MAX).map(str)
decimals = st.tuples(st.integers(0, 10**6), st.integers(0, 999)).map(lambda t: f"{t[0]}.{t[1]}")
grouped = st.integers(1000, 10**9).map(lambda n: f"{n:,}".replace(",", "{,}"))
grouped_commas = st.integers(1000, 10**9).map(lambda n: f"{n:,}")
numberish = st.one_of(plain_ints, decimals, grouped, grouped_commas)
year_or_number = st.one_of(numberish, allowed_years.map(str))

digit_tokens = st.one_of(
    numberish,
    year_or_number.map(lambda x: rf"\pounds {x}"),
    year_or_number.map(lambda x: f"\u00a3{x}"),
    year_or_number.map(lambda x: rf"{x}\%"),
    year_or_number.map(lambda x: f"{x} per cent"),
    year_or_number.map(lambda x: f"{x} billion"),
    year_or_number.map(lambda x: f"$-${x}"),
    year_or_number.map(lambda x: f"${x}$"),
    st.tuples(st.sampled_from(["E", "x", "TS", "Band", "FY", "MJF"]), st.integers(0, 10**4)).map(
        lambda t: f"{t[0]}{t[1]}"
    ),
    st.one_of(st.integers(1000, 2018), st.integers(2029, 9999)).map(str),
    st.tuples(allowed_years, st.integers(1, 9)).map(lambda t: f"{t[0]}.{t[1]}"),
    st.tuples(allowed_years, st.integers(0, 99))
    .filter(lambda t: t[1] != (t[0] + 1) % 100)
    .map(lambda t: f"{t[0]}--{t[1]:02d}"),
)

clean_texts = st.sampled_from([CLEAN] + [p.read_text(encoding="utf-8") for p in SECTIONS])


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(text=clean_texts, token=digit_tokens, data=st.data())
def test_inserting_any_figure_into_a_clean_section_fails(text, token, data):
    assert guard.find_violations(text) == []
    gaps = prose_gaps(text)
    assert gaps
    at = data.draw(st.sampled_from(gaps), label="gap")
    planted = f"{text[:at]} {token} {text[at:]}"
    assert digit_violations(planted), token


allowed_tokens = st.one_of(
    allowed_years.map(str),
    allowed_years.map(lambda y: f"{y}--{(y + 1) % 100:02d}"),
    allowed_years.map(lambda y: f"{y}/{(y + 1) % 100:02d}"),
    st.integers(0, 10**6).map(lambda n: rf"Section~\ref{{sec:part{n}}}"),
    st.integers(0, 10**6).map(lambda n: rf"\citet{{source{n}}}"),
    st.integers(0, 10**6).map(lambda n: rf"\seriesid{{E{n}N}}"),
)


@settings(max_examples=200, deadline=None)
@given(token=allowed_tokens, data=st.data())
def test_inserting_allowlisted_tokens_keeps_a_section_clean(token, data):
    at = data.draw(st.sampled_from(prose_gaps(CLEAN)), label="gap")
    planted = f"{CLEAN[:at]} {token} {CLEAN[at:]}"
    assert guard.find_violations(planted) == [], token


# --- The shell entry point --------------------------------------------------


def run_check(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHON=sys.executable)
    return subprocess.run(
        ["bash", str(CHECK_SH), *args], capture_output=True, text=True, env=env, cwd=ROOT
    )


def test_check_report_passes_a_clean_file(tmp_path):
    clean = tmp_path / "clean.tex"
    clean.write_text(CLEAN, encoding="utf-8")
    result = run_check(str(clean))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK: report source checks passed" in result.stdout


@pytest.mark.parametrize("planted", [r"a rate of 0.79 per cent", r"\pounds 2026", "the budget"])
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
