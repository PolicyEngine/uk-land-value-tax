"""Source guard for the report's sections.

Every figure in the report comes from a macro in report/results/macros.tex,
so the section files under report/sections/ should hold no digit at all,
apart from an explicit allowlist:

* years from 2019 to 2028, alone ("2026"), as a decade ("2020s"), as a fiscal
  year ("2026--27", "2026-27", "2026/27") or as a range of two allowed years
  ("2019--2028");
* the arguments of LaTeX commands that hold keys, paths or identifiers:
  cross-references and labels, citations, \\input and \\include, URLs, figure
  files, and \\seriesid{...} for published series and table codes such as
  \\seriesid{E44N};
* lengths: a number directly followed by a TeX unit (pt, em, ex, in, cm, mm,
  bp) or a length command such as \\linewidth;
* counters and table syntax: \\setcounter and \\addtocounter values,
  \\multicolumn and \\multirow spans, \\cmidrule and \\cline ranges, column
  repeats such as *{3}{r}, and macro parameters such as #1 and the argument
  count in \\newcommand{\\x}[1].

A year next to a currency sign or a unit (for example "\\pounds 2026" or
"2026 per cent") is a figure, not a year, and fails. Comments are checked as
well, since the repository is public.

The guard also fails on the words grant, funder and budget and their common
forms (grants, granted, funders, budgetary, budget-neutral and so on).

Usage: python scripts/report_guard.py [FILE ...]
With no files, it checks report/sections/*.tex.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GLOB = "report/sections/*.tex"

YEAR_MIN = 2019
YEAR_MAX = 2028

# Commands whose mandatory argument is a key, path or identifier.
KEY_COMMANDS = (
    "ref",
    "eqref",
    "pageref",
    "autoref",
    "nameref",
    "cref",
    "Cref",
    "label",
    "cite",
    "citet",
    "citep",
    "citealt",
    "citealp",
    "citeauthor",
    "citeyear",
    "citeyearpar",
    "nocite",
    "input",
    "include",
    "url",
    "href",
    "includegraphics",
    "safefig",
)

TEX_UNITS = ("pt", "em", "ex", "in", "cm", "mm", "bp")
LENGTH_COMMANDS = (
    "linewidth",
    "textwidth",
    "columnwidth",
    "textheight",
    "paperwidth",
    "paperheight",
    "baselineskip",
    "parindent",
    "parskip",
    "fboxsep",
    "fboxrule",
    "tabcolsep",
    "arraycolsep",
)

_OPTIONAL_ARGS = r"(?:\s*\[[^\[\]{}]*\])*"

KEY_ARG_RE = re.compile(
    r"\\(?:" + "|".join(KEY_COMMANDS) + r")(?![A-Za-z])\*?"
    + _OPTIONAL_ARGS
    + r"\s*(\{[^{}]*\})"
)
SERIES_ID_RE = re.compile(r"\\seriesid\s*(\{[A-Za-z][A-Za-z0-9.\-]*\})")
NUMBER = r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
LENGTH_RE = re.compile(
    r"(?<![A-Za-z0-9.])(-?"
    + NUMBER
    + r"(?:(?:"
    + "|".join(TEX_UNITS)
    + r")(?![A-Za-z])|(?=\\(?:"
    + "|".join(LENGTH_COMMANDS)
    + r")(?![A-Za-z]))))"
)
COUNTER_RE = re.compile(r"\\(?:setcounter|addtocounter)\s*\{[A-Za-z*]+\}\s*(\{-?[0-9]+\})")
SPAN_RE = re.compile(r"\\(?:multicolumn|multirow)\s*(\{[0-9]+\})")
RULE_RANGE_RE = re.compile(r"\\(?:cmidrule|cline)\s*(?:\([a-z]*\))?\s*(\{[0-9]+-[0-9]+\})")
COLUMN_REPEAT_RE = re.compile(r"\*(\{[0-9]+\})\s*\{")
MACRO_PARAM_RE = re.compile(r"(?<!\\)(#[1-9])")
ARG_COUNT_RE = re.compile(r"\\(?:new|renew|provide)command\*?\s*\{?\\[A-Za-z]+\}?\s*(\[[1-9]\])")

MASK_PATTERNS = (
    KEY_ARG_RE,
    SERIES_ID_RE,
    LENGTH_RE,
    COUNTER_RE,
    SPAN_RE,
    RULE_RANGE_RE,
    COLUMN_REPEAT_RE,
    MACRO_PARAM_RE,
    ARG_COUNT_RE,
)

# A run of digits with the separators a written number or year range can use.
NUMBER_TOKEN_RE = re.compile(r"\d(?:\d|[.,/]|\{,\}|--?|\u2013)*\d|\d")
YEAR_TOKEN_RE = re.compile(
    r"(?P<a>\d{4})(?:(?P<sep>--|-|/|\u2013)(?P<b>\d{4}|\d{2}))?"
)

CURRENCY_BEFORE = ("\\pounds", "\u00a3", "\\textsterling", "\\$", "\u20ac", "\\euro", "$", "+", "\u2212")
UNIT_AFTER_RE = re.compile(
    r"(?:\\%|%|per\s*cent|percent|percentage|pp\b|bn\b|billion|million|trillion|thousand)",
    re.IGNORECASE,
)

BANNED_RE = re.compile(
    r"\b(grant|funder|budget)(s|ed|ing|ary|ee|ees|or|ors)?\b", re.IGNORECASE
)


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    column: int
    kind: str
    snippet: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}:{self.column}: {self.kind}: {self.snippet!r}"


def mask_allowed(text: str) -> str:
    """Blank out every span the allowlist permits, keeping positions and newlines."""
    chars = list(text)
    for pattern in MASK_PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.span(1)
            for i in range(start, end):
                if chars[i] != "\n":
                    chars[i] = " "
    return "".join(chars)


def _is_allowed_year(value: str) -> bool:
    return value.isascii() and value.isdigit() and YEAR_MIN <= int(value) <= YEAR_MAX


def _year_token_ok(token: str) -> bool:
    match = YEAR_TOKEN_RE.fullmatch(token)
    if match is None or not _is_allowed_year(match["a"]):
        return False
    if match["sep"] is None:
        return True
    first, second = int(match["a"]), match["b"]
    if len(second) == 4:
        if not _is_allowed_year(second):
            return False
        if match["sep"] == "/":
            return int(second) == first + 1
        return int(second) > first
    return second.isascii() and int(second) == (first + 1) % 100


def _context_ok(text: str, start: int, end: int) -> bool:
    before = text[:start]
    if before and (before[-1].isalnum() or before[-1] in "._^\\"):
        return False
    stripped = before.rstrip(" ~\t")
    if stripped.endswith("{}"):
        stripped = stripped[:-2].rstrip(" ~\t")
    if any(stripped.endswith(sign) for sign in CURRENCY_BEFORE):
        return False
    if stripped.endswith("-") and not (len(stripped) >= 2 and stripped[-2].isalpha()):
        return False
    after = text[end:]
    if after[:1].isalpha():
        # Allow a decade such as "2020s", nothing else glued on.
        if not (after[:1] == "s" and not after[1:2].isalnum()):
            return False
    if UNIT_AFTER_RE.match(after.lstrip(" ~\t")):
        return False
    return True


def find_violations(text: str, path: str = "<text>") -> list[Violation]:
    """Return every digit outside the allowlist and every banned word in ``text``."""
    masked = mask_allowed(text)
    line_starts = [0] + [i + 1 for i, ch in enumerate(text) if ch == "\n"]

    def locate(offset: int) -> tuple[int, int]:
        lo, hi = 0, len(line_starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if line_starts[mid] <= offset:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1, offset - line_starts[lo] + 1

    violations: list[Violation] = []
    for match in NUMBER_TOKEN_RE.finditer(masked):
        token = match.group(0)
        if _year_token_ok(token) and _context_ok(text, match.start(), match.end()):
            continue
        line, column = locate(match.start())
        snippet = text[max(0, match.start() - 20) : match.end() + 20].replace("\n", " ")
        violations.append(Violation(path, line, column, "digit outside the allowlist", snippet))
    for match in BANNED_RE.finditer(text):
        line, column = locate(match.start())
        violations.append(Violation(path, line, column, "banned word", match.group(0)))
    violations.sort(key=lambda v: (v.line, v.column))
    return violations


def check_files(paths: list[Path]) -> list[Violation]:
    violations: list[Violation] = []
    for path in paths:
        try:
            label = str(path.resolve().relative_to(ROOT))
        except ValueError:
            label = str(path)
        violations.extend(find_violations(path.read_text(encoding="utf-8"), label))
    return violations


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if any(a in ("-h", "--help") for a in args):
        print(__doc__)
        return 0
    paths = [Path(a) for a in args] if args else sorted(ROOT.glob(DEFAULT_GLOB))
    if not paths:
        print(f"FAIL: no report sections found ({DEFAULT_GLOB})")
        return 1
    missing = [p for p in paths if not p.is_file()]
    if missing:
        for p in missing:
            print(f"FAIL: no such file: {p}")
        return 1
    violations = check_files(paths)
    for v in violations:
        print(f"FAIL: {v}")
    if violations:
        print(
            f"FAIL: {len(violations)} problem(s) in the report source. Put figures in "
            "report/results/macros.tex (via report/make_macros.py), not in the text."
        )
        return 1
    print(f"OK: report source checks passed ({len(paths)} file(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
