"""Source guard for the report.

Every figure in the report comes from a macro in report/results/macros.tex,
so the report's own source (report/main.tex and the section files under
report/sections/) should hold no digit at all, apart from an explicit
allowlist:

* years from 2019 to 2028, alone ("2026"), as a decade ("2020s"), as a fiscal
  year ("2026--27", "2026-27", "2026/27") or as a range of two allowed years
  ("2019--2028");
* the arguments of LaTeX commands that hold keys, paths or identifiers:
  cross-references and labels, citations, \\input and \\include of the
  report's own files, URLs that look like URLs, figure files, and
  \\seriesid{...} for published series and table codes such as
  \\seriesid{E44N} (a single letter followed only by a number is not a code);
* lengths, only where LaTeX reads a length: \\vspace, \\hspace, \\setlength,
  \\addtolength, a length macro such as \\renewcommand{\\headrulewidth}{0pt},
  \\rule, the optional argument of a line break (\\\\[...]),
  \\includegraphics and \\safefig, \\parbox, \\makebox, \\framebox, \\raisebox
  and minipage, the width of tabular* and tabularx, and p{}, m{} and b{}
  column specs;
* counters and table syntax: \\setcounter and \\addtocounter values,
  \\multicolumn and \\multirow spans, \\cmidrule and \\cline ranges, column
  repeats such as *{3}{r} in a column spec, and macro parameters such as #1
  and the argument count in \\newcommand{\\x}[1];
* preamble settings that never print: class and package options and
  \\definecolor values.

A year is a figure, and fails, when it sits next to a currency sign or a
sign, before a unit (per cent, \\%, billion, pence, basis points and the
like), glued to letters, or inside math mode. The check looks through LaTeX
spacing (\\, \\; \\: \\  ~ \\thinspace and non-breaking spaces), braces, font
commands such as \\emph and \\textbf, and comments that swallow a line end,
so "\\pounds\\,2026", "\\pounds{2026}" and "2026~per~cent" all fail. A year
followed by a plain word, such as "2026 households", cannot be told from a
year by its syntax and passes: write counts as macros. Comments are checked
too, since the repository is public.

The guard also fails on:

* \\input or \\include of anything but sections/..., results/macros or
  bibliography, and on other commands that read a file (\\import,
  \\subimport, \\InputIfFileExists, \\verbatiminput, \\lstinputlisting,
  \\subfile), so no figure enters through an unguarded file;
* the words grant, funder and budget and their common forms (grants,
  granted, grantmaking, funders, cofunder, budgetary, budget-neutral and so
  on). Three proper names are allowed as written: Office for Budget
  Responsibility, Autumn (or Spring) Budget and Revenue Support Grant;
* with --final, any \\todo note left outside comments.

With --pdf-text it instead checks text extracted from the built PDF (by
pdftotext): no unresolved reference ("??") and, with --final, no "TBD", no
"TODO:" or "OPEN:" note, no "Illustrative data" banner and no "Figure
pending" box.

Usage:
    python scripts/report_guard.py [--final] [FILE ...]
    python scripts/report_guard.py --pdf-text TEXT_FILE [--final]
With no files, it checks report/main.tex and report/sections/*.tex. A
TEXT_FILE of "-" reads standard input.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FILES = ("report/main.tex",)
DEFAULT_GLOB = "report/sections/*.tex"

YEAR_MIN = 2019
YEAR_MAX = 2028

DIGIT = "digit outside the allowlist"
BANNED = "banned word"
UNGUARDED_INPUT = "input of an unguarded file"
TODO_LEFT = "todo note left in the source"

# --- Spans the allowlist permits ---------------------------------------------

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
URL_COMMANDS = ("url", "href")
INPUT_COMMANDS = ("input", "include")
# Report files a guarded file may \input: the sections (guarded), the
# generated macros and the bibliography.
ALLOWED_INPUT_RE = re.compile(r"(?:sections/[A-Za-z0-9_\-]+|results/macros|bibliography)(?:\.tex)?")
URL_SHAPE_RE = re.compile(r"(?:https?|ftp)://\S+|mailto:\S+|www\.\S+")
OTHER_FILE_READERS_RE = re.compile(
    r"\\(?:import|subimport|InputIfFileExists|verbatiminput|lstinputlisting|subfile|includeonly)(?![A-Za-z])"
    r"|\\(?:input|include)(?![A-Za-z])(?!\s*\{)"
)

_OPT = r"\[[^\[\]]*\]"
_ARG = r"\{[^{}]*\}"

KEY_ARG_RE = re.compile(
    r"\\(?P<cmd>" + "|".join(KEY_COMMANDS) + r")(?![A-Za-z])\*?"
    + r"(?:\s*\[[^\[\]{}]*\])*"
    + r"\s*(?P<arg>" + _ARG + ")"
)
SERIES_ID_RE = re.compile(r"\\seriesid\s*(?P<arg>\{(?P<code>[A-Za-z][A-Za-z0-9.\-]*)\})")
# A single letter followed only by a number reads as a figure, not a code.
NOT_A_CODE_RE = re.compile(r"[A-Za-z][0-9]+(?:\.[0-9]+)?")

TEX_UNITS = ("pt", "em", "ex", "in", "cm", "mm", "bp", "pc", "dd", "cc", "sp")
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
NUMBER = r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
# A length: a number directly followed by a TeX unit or a length command.
# It is masked only inside the length positions below, never in running text.
LENGTH_RE = re.compile(
    r"(?<![A-Za-z0-9.])(-?"
    + NUMBER
    + r"(?:(?:"
    + "|".join(TEX_UNITS)
    + r")(?![A-Za-z])|(?=\\(?:"
    + "|".join(LENGTH_COMMANDS)
    + r")(?![A-Za-z]))))"
)
# Places LaTeX reads a length. Named groups starting with "len" are the
# length arguments.
LENGTH_POSITION_RES = (
    re.compile(r"\\(?:vspace|hspace)\*?\s*(?P<len>" + _ARG + ")"),
    re.compile(r"\\(?:setlength|addtolength)\s*(?:\{\\[A-Za-z@]+\}|\\[A-Za-z@]+)\s*(?P<len>" + _ARG + ")"),
    # A length kept in a macro, such as \renewcommand{\headrulewidth}{0pt}.
    re.compile(
        r"\\(?:re)?newcommand\*?\s*(?:\{\\[A-Za-z]*(?:width|sep|skip|height|depth|indent)\}"
        r"|\\[A-Za-z]*(?:width|sep|skip|height|depth|indent))\s*(?P<len>" + _ARG + ")"
    ),
    re.compile(r"\\rule\s*(?P<len1>" + _OPT + r")?\s*(?P<len2>" + _ARG + r")\s*(?P<len3>" + _ARG + ")"),
    re.compile(r"(?<!\\)\\\\\*?\s*(?P<len>" + _OPT + ")"),
    re.compile(r"\\(?:includegraphics|safefig)\*?\s*(?P<len>" + _OPT + ")"),
    re.compile(r"\\parbox\s*(?P<len1>(?:" + _OPT + r"\s*)*)(?P<len2>" + _ARG + ")"),
    re.compile(r"\\(?:makebox|framebox)\s*(?P<len>(?:" + _OPT + r"\s*)+)"),
    re.compile(r"\\raisebox\s*(?P<len1>" + _ARG + r")\s*(?P<len2>(?:" + _OPT + r"\s*)*)"),
    re.compile(r"\\begin\s*\{minipage\}\s*(?P<len1>(?:" + _OPT + r"\s*)*)(?P<len2>" + _ARG + ")"),
    re.compile(r"\\begin\s*\{(?:tabular\*|tabularx|tabulary)\}\s*(?P<len>" + _ARG + ")"),
)
# Openings of a column spec: the brace group that follows each match.
COLUMN_SPEC_OPENERS = (
    re.compile(r"\\begin\s*\{(?:tabular|array|longtable)\}(?:\s*" + _OPT + r")?\s*(?=\{)"),
    re.compile(r"\\begin\s*\{(?:tabular\*|tabularx|tabulary)\}\s*" + _ARG + r"(?:\s*" + _OPT + r")?\s*(?=\{)"),
    re.compile(r"\\multicolumn\s*\{[0-9]+\}\s*(?=\{)"),
)
SPEC_LENGTH_RE = re.compile(r"(?<![A-Za-z\\])[pmb]\s*(?P<len>" + _ARG + ")")
SPEC_REPEAT_RE = re.compile(r"\*\s*(?P<mask>\{[0-9]+\})\s*\{")

# Spans masked whole: named groups starting with "mask".
WHOLE_MASKS = (
    re.compile(r"\\(?:setcounter|addtocounter)\s*\{[A-Za-z*]+\}\s*(?P<mask>\{-?[0-9]+\})"),
    re.compile(r"\\(?:multicolumn|multirow)\s*(?P<mask>\{[0-9]+\})"),
    re.compile(r"\\(?:cmidrule|cline)\s*(?:\([a-z]*\))?\s*(?P<mask>\{[0-9]+-[0-9]+\})"),
    re.compile(r"(?<!\\)(?P<mask>#[1-9])"),
    re.compile(r"\\(?:new|renew|provide)command\*?\s*\{?\\[A-Za-z]+\}?\s*(?P<mask>\[[1-9]\])"),
    re.compile(
        r"\\(?:documentclass|usepackage|RequirePackage|PassOptionsToPackage)\s*"
        r"(?P<mask>(?:" + _OPT + r"\s*)*)(?P<mask2>" + _ARG + ")"
    ),
    re.compile(r"\\definecolor\s*" + _ARG + r"\s*" + _ARG + r"\s*(?P<mask>" + _ARG + ")"),
)

# --- Tokens and their context ------------------------------------------------

# A run of digits with the separators a written number or year range can use.
NUMBER_TOKEN_RE = re.compile(r"\d(?:\d|[.,/]|\{,\}|--?|\u2013)*\d|\d")
YEAR_TOKEN_RE = re.compile(r"(?P<a>\d{4})(?:(?P<sep>--|-|/|\u2013)(?P<b>\d{4}|\d{2}))?")

# What the context check looks through. "Tight" tokens print nothing and add
# no space, so letters on either side stay glued to the number; "loose" ones
# add space as well.
_TIGHT = (
    r"[{}]"
    r"|\\(?:emph|textbf|textit|textrm|textsf|texttt|textup|textsc|textmd|textnormal|text|mbox|hbox"
    r"|mathrm|mathbf|mathit|ensuremath|num|relax|bfseries|itshape|normalfont|rmfamily)(?![A-Za-z])[ \t]*"
)
_LOOSE = (
    r"[ \t\n~\u00a0\u2007\u2009\u202f]"
    r"|\\[,;:! ]"
    r"|\\\\\*?(?:\[[^\[\]]*\])?"
    r"|\\(?:thinspace|nobreakspace|enspace|enskip|space|quad|qquad|xspace|newline|linebreak|par)"
    r"(?![A-Za-z])[ \t]*"
    r"|\\hspace\*?\s*\{[^{}]*\}"
)
# A comment swallows its line end and the next line's indent.
_COMMENT_TAIL = r"(?<!\\)%[^\n]*\n[ \t]*"
_COMMENT_HEAD = r"%[^\n]*(?:\n[ \t]*|\Z)"
TIGHT_TAIL_RE = re.compile(r"(?:" + _TIGHT + "|" + _COMMENT_TAIL + r")\Z")
LOOSE_TAIL_RE = re.compile(r"(?:" + _TIGHT + "|" + _LOOSE + "|" + _COMMENT_TAIL + r")\Z")
TIGHT_HEAD_RE = re.compile(r"(?:" + _TIGHT + "|" + _COMMENT_HEAD + ")")
LOOSE_HEAD_RE = re.compile(r"(?:" + _TIGHT + "|" + _LOOSE + "|" + _COMMENT_HEAD + ")")
CONTROL_WORD_TAIL_RE = re.compile(r"\\[A-Za-z]+\*?\Z")
CONTEXT_WINDOW = 200

# Currency signs and signs that make the number after them a figure.
CURRENCY_BEFORE = (
    "\\pounds",
    "\u00a3",
    "\\textsterling",
    "$",
    "\\textdollar",
    "\u20ac",
    "\\euro",
    "\\texteuro",
    "GBP",
    "EUR",
    "USD",
    "+",
    "\u2212",
    "\\textminus",
    "\u00b1",
    "\\pm",
)
_SP = r"(?:[ \t\n~\u00a0\u2009\u202f]|\\[,;: ]|\\(?:thinspace|nobreakspace)(?![A-Za-z])[ \t]*)*"
# Units that make the number before them a figure.
UNIT_AFTER_RE = re.compile(
    r"(?:\\%|\\textperthousand|\u2030|\uff05"
    r"|per" + _SP + r"cent\b|percent(?:age)?s?\b|pp\b|pc\b|pts?\b|bps?\b"
    r"|basis" + _SP + r"points?\b|points?\b"
    r"|bn\b|billions?\b|millions?\b|trillions?\b|thousands?\b"
    r"|pence\b|pounds?\b|sterling\b|gbp\b|euros?\b|dollars?\b|\\pounds|\u00a3)",
    re.IGNORECASE,
)

BANNED_RE = re.compile(
    r"\b(?:co-?)?(grant|funder|budget)(s|ed|ing|ary|ee|ees|or|ors|mak(?:er|ers|ing))?\b",
    re.IGNORECASE,
)
_NAME_SPACE = r"(?:[ \t\n~]|\\ )+"
# Proper names a report on council tax may need, allowed only as written.
ALLOWED_NAMES_RE = re.compile(
    r"\bOffice" + _NAME_SPACE + "for" + _NAME_SPACE + "Budget" + _NAME_SPACE + r"Responsibility\b"
    r"|\b(?:Autumn|Spring)" + _NAME_SPACE + r"Budget\b"
    r"|\bRevenue" + _NAME_SPACE + "Support" + _NAME_SPACE + r"Grant\b"
)
# A \todo use; its definition in main.tex is not one.
TODO_RE = re.compile(r"(?<!command\{)(?<!command)\\todo(?![A-Za-z])")

# Text in a built PDF that must not be there.
PDF_ALWAYS = (("??", "an unresolved reference"),)
PDF_FINAL = (
    ("TBD", "a TBD placeholder"),
    ("TODO:", "a \\todo note"),
    ("OPEN:", "an open choice"),
    ("Illustrative data", "the illustrative-data banner"),
    ("Figure pending", "a missing figure"),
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


def _balanced_end(text: str, start: int) -> int | None:
    """Index just past the brace group that opens at ``start``."""
    depth = 0
    i = start
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def allowed_spans(text: str) -> list[tuple[int, int]]:
    """Every span of ``text`` the allowlist permits to hold digits."""
    spans: list[tuple[int, int]] = []
    for match in KEY_ARG_RE.finditer(text):
        cmd, inner = match["cmd"], match["arg"][1:-1].strip()
        if cmd in URL_COMMANDS and not URL_SHAPE_RE.fullmatch(inner):
            continue
        if cmd in INPUT_COMMANDS and not ALLOWED_INPUT_RE.fullmatch(inner):
            continue
        spans.append(match.span("arg"))
    for match in SERIES_ID_RE.finditer(text):
        if not NOT_A_CODE_RE.fullmatch(match["code"]):
            spans.append(match.span("arg"))

    length_positions: list[tuple[int, int]] = []
    for pattern in LENGTH_POSITION_RES:
        for match in pattern.finditer(text):
            for name, value in match.groupdict().items():
                if name.startswith("len") and value:
                    length_positions.append(match.span(name))
    for opener in COLUMN_SPEC_OPENERS:
        for match in opener.finditer(text):
            end = _balanced_end(text, match.end())
            if end is None:
                continue
            for inner in SPEC_LENGTH_RE.finditer(text, match.end(), end):
                length_positions.append(inner.span("len"))
            for inner in SPEC_REPEAT_RE.finditer(text, match.end(), end):
                spans.append(inner.span("mask"))
    for start, end in length_positions:
        for match in LENGTH_RE.finditer(text, start, end):
            spans.append(match.span(1))

    for pattern in WHOLE_MASKS:
        for match in pattern.finditer(text):
            for name, value in match.groupdict().items():
                if name.startswith("mask") and value:
                    spans.append(match.span(name))
    return spans


def mask_allowed(text: str) -> str:
    """Blank out every span the allowlist permits, keeping positions and newlines."""
    chars = list(text)
    for start, end in allowed_spans(text):
        for i in range(start, end):
            if chars[i] != "\n":
                chars[i] = " "
    return "".join(chars)


def blank_comments(text: str) -> str:
    """Blank every comment, keeping positions and newlines."""
    return re.sub(r"(?<!\\)%[^\n]*", lambda m: " " * len(m.group(0)), text)


def math_spans(text: str) -> list[tuple[int, int]]:
    """Spans of inline and display math: $...$, $$...$$, \\(...\\) and \\[...\\]."""
    spans: list[tuple[int, int]] = []
    i, n = 0, len(text)
    opened: tuple[str, int] | None = None
    while i < n:
        ch = text[i]
        if ch == "%" and opened is None:
            newline = text.find("\n", i)
            i = n if newline < 0 else newline + 1
            continue
        if ch == "\\":
            nxt = text[i + 1 : i + 2]
            if opened is None and nxt in ("(", "["):
                opened = ("\\)" if nxt == "(" else "\\]", i)
            elif opened is not None and opened[0] == "\\" + nxt:
                spans.append((opened[1], i + 2))
                opened = None
            i += 2
            continue
        if ch == "$":
            delim = "$$" if text[i : i + 2] == "$$" else "$"
            if opened is None:
                opened = (delim, i)
            elif opened[0] == delim:
                spans.append((opened[1], i + len(delim)))
                opened = None
            i += len(delim)
            continue
        i += 1
    if opened is not None:
        spans.append((opened[1], n))
    return spans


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


def _strip_tail(text: str, pattern: re.Pattern) -> str:
    while True:
        match = pattern.search(text)
        if match is None or match.start() == len(text):
            return text
        text = text[: match.start()]


def _strip_head(text: str, pattern: re.Pattern) -> str:
    while True:
        match = pattern.match(text)
        if match is None or match.end() == 0:
            return text
        text = text[match.end() :]


def _glued_before(text: str) -> bool:
    return bool(text) and (text[-1].isalnum() or text[-1] in "._^\\")


def _context_ok(text: str, start: int, end: int) -> bool:
    """Whether a year-shaped token at text[start:end] reads as a year, not a figure."""
    before = text[max(0, start - CONTEXT_WINDOW) : start]
    after = text[end : end + CONTEXT_WINDOW]

    # Glued to what comes before, directly or through braces and font
    # commands ("FY2026", "x_{2026}", "FY\emph{2026}"). A control word that
    # opens a group, as in "\section{2026 ...}", is not glue.
    if _glued_before(before):
        return False
    tight = _strip_tail(before, TIGHT_TAIL_RE)
    if tight != before and not CONTROL_WORD_TAIL_RE.search(tight) and _glued_before(tight):
        return False
    loose = _strip_tail(before, LOOSE_TAIL_RE)
    if any(loose.endswith(sign) for sign in CURRENCY_BEFORE):
        return False
    if loose.endswith("-") and not (len(loose) >= 2 and loose[-2].isalpha()):
        return False

    tight = _strip_head(after, TIGHT_HEAD_RE)
    if tight[:1].isalnum() and not (tight[:1] == "s" and not tight[1:2].isalnum()):
        # Allow a decade such as "2020s", nothing else glued on.
        return False
    if UNIT_AFTER_RE.match(_strip_head(after, LOOSE_HEAD_RE)):
        return False
    return True


def _inside(spans: list[tuple[int, int]], offset: int) -> bool:
    return any(start <= offset < end for start, end in spans)


def find_violations(text: str, path: str = "<text>", *, final: bool = False) -> list[Violation]:
    """Return every digit outside the allowlist, banned word and unguarded input in ``text``."""
    masked = mask_allowed(text)
    maths = math_spans(text)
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

    def add(offset: int, kind: str, snippet: str) -> None:
        line, column = locate(offset)
        violations.append(Violation(path, line, column, kind, snippet))

    def around(start: int, end: int) -> str:
        return text[max(0, start - 20) : end + 20].replace("\n", " ")

    for match in NUMBER_TOKEN_RE.finditer(masked):
        if (
            _year_token_ok(match.group(0))
            and not _inside(maths, match.start())
            and _context_ok(text, match.start(), match.end())
        ):
            continue
        add(match.start(), DIGIT, around(match.start(), match.end()))
    for i, ch in enumerate(masked):
        # Numerals \d does not match: fractions such as ½, superscripts, Roman numerals.
        if ch.isnumeric() and not re.match(r"\d", ch):
            add(i, DIGIT, around(i, i + 1))

    names_blanked = ALLOWED_NAMES_RE.sub(lambda m: " " * len(m.group(0)), text)
    for match in BANNED_RE.finditer(names_blanked):
        add(match.start(), BANNED, match.group(0))

    for match in KEY_ARG_RE.finditer(text):
        if match["cmd"] in INPUT_COMMANDS and not ALLOWED_INPUT_RE.fullmatch(match["arg"][1:-1].strip()):
            add(match.start(), UNGUARDED_INPUT, match.group(0))
    for match in OTHER_FILE_READERS_RE.finditer(text):
        add(match.start(), UNGUARDED_INPUT, around(match.start(), match.end()))

    if final:
        for match in TODO_RE.finditer(blank_comments(text)):
            add(match.start(), TODO_LEFT, around(match.start(), match.end()))

    violations.sort(key=lambda v: (v.line, v.column))
    return violations


def default_paths() -> list[Path]:
    paths = [ROOT / name for name in DEFAULT_FILES if (ROOT / name).is_file()]
    return paths + sorted(ROOT.glob(DEFAULT_GLOB))


def check_files(paths: list[Path], *, final: bool = False) -> list[Violation]:
    violations: list[Violation] = []
    for path in paths:
        try:
            label = str(path.resolve().relative_to(ROOT))
        except ValueError:
            label = str(path)
        violations.extend(find_violations(path.read_text(encoding="utf-8"), label, final=final))
    return violations


def pdf_text_problems(text: str, *, final: bool = False) -> list[str]:
    """Problems in text extracted from the built PDF."""
    flat = " ".join(text.split())
    checks = PDF_ALWAYS + (PDF_FINAL if final else ())
    return [f"built PDF contains {what} ({needle!r})" for needle, what in checks if needle in flat]


def _main_pdf_text(source: str, final: bool) -> int:
    if source == "-":
        text = sys.stdin.read()
    else:
        text = Path(source).read_text(encoding="utf-8", errors="replace")
    problems = pdf_text_problems(text, final=final)
    for problem in problems:
        print(f"FAIL: {problem}")
    if problems:
        return 1
    print("OK: report PDF checks passed" + (" (final)" if final else ""))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in args):
        print(__doc__)
        return 0
    final = "--final" in args
    args = [a for a in args if a != "--final"]
    if args[:1] == ["--pdf-text"]:
        if len(args) != 2:
            print("FAIL: --pdf-text needs exactly one text file, or - for standard input")
            return 2
        return _main_pdf_text(args[1], final)
    paths = [Path(a) for a in args] if args else default_paths()
    if not paths:
        print(f"FAIL: no report source found ({', '.join(DEFAULT_FILES)}, {DEFAULT_GLOB})")
        return 1
    missing = [p for p in paths if not p.is_file()]
    if missing:
        for p in missing:
            print(f"FAIL: no such file: {p}")
        return 1
    violations = check_files(paths, final=final)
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
