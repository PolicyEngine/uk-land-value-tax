"""Generate report/results/macros.tex from a stamped results JSON.

The report's text holds no hard-coded figure: every result is a LaTeX macro
defined in report/results/macros.tex, and this script is the only thing that
writes that file. Its input is a results JSON:

    {
      "format": "uk-lvt-report-results",
      "format_version": 1,
      "illustrative": true,
      "stamp": {
        "microcosm_release": "...",
        "engine": {"policyengine": "...", "policyengine_uk": "..."},
        "land_dataset_commit": "...",
        "built_at": "..."
      },
      "values": {
        "resCtRate": {"format": "percent", "decimals": 2, "description": "..."},
        "resTabIncomeDecile": {
          "kind": "table",
          "description": "...",
          "columns": [{"name": "...", "format": "gbp", "signed": true}, ...],
          "rows": [{"label": "1", "values": [null, ...]}, ...]
        }
      }
    }

A scalar's "value" (or a table cell) that is null or absent becomes \\TBD,
which the PDF prints as "TBD". Macro names are letters only and start with
"res" and a capital letter.

An illustrative file (``"illustrative": true``) may hold nulls and synthetic
numbers, and the report then prints an "Illustrative data" banner on every
page. A file that is not illustrative must carry a complete stamp and a value
for every macro and cell, or the script refuses it.

Usage:
    python report/make_macros.py [RESULTS_JSON] [--output PATH] [--check]

With no input it reads report/results/synthetic_stub.json. --check
regenerates in memory and fails if the output file differs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

REPORT_DIR = Path(__file__).resolve().parent
ROOT = REPORT_DIR.parent
DEFAULT_INPUT = REPORT_DIR / "results" / "synthetic_stub.json"
DEFAULT_OUTPUT = REPORT_DIR / "results" / "macros.tex"

FORMAT_ID = "uk-lvt-report-results"
FORMAT_VERSION = 1
NAME_RE = re.compile(r"^res[A-Z][A-Za-z]*$")

# Each format: (default decimals, text before the number, text after it).
FORMATS: dict[str, tuple[int, str, str]] = {
    "number": (2, "", ""),
    "count": (0, "", ""),
    "gbp": (0, "\\pounds ", ""),
    "gbp_bn": (1, "\\pounds ", " billion"),
    "gbp_tn": (2, "\\pounds ", " trillion"),
    "percent": (1, "", " per cent"),
    "points": (2, "", " percentage points"),
}
MAX_DECIMALS = 6

STAMP_FIELDS = ("microcosm_release", "land_dataset_commit", "built_at")
ENGINE_FIELDS = ("policyengine", "policyengine_uk")

_LATEX_ESCAPES = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


class ResultsError(ValueError):
    """The results JSON cannot be turned into macros."""


def latex_escape(text: str) -> str:
    return "".join(_LATEX_ESCAPES.get(ch, ch) for ch in text)


def _reject_constant(name: str) -> None:
    raise ResultsError(f"non-finite number {name} in results JSON")


def load_results(path: Path) -> tuple[dict, bytes]:
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise ResultsError(f"{path}: not valid JSON ({exc})") from exc
    return data, raw


def _group_thousands(digits: str) -> str:
    groups = []
    while len(digits) > 3:
        groups.append(digits[-3:])
        digits = digits[:-3]
    groups.append(digits)
    return "{,}".join(reversed(groups))


def format_number(value: float | int, decimals: int, *, signed: bool = False) -> str:
    """Render a number for LaTeX: rounded half up, thousands as {,}, math-mode signs."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ResultsError(f"not a number: {value!r}")
    if isinstance(value, float) and not math.isfinite(value):
        raise ResultsError(f"non-finite number: {value!r}")
    if not isinstance(decimals, int) or isinstance(decimals, bool) or not 0 <= decimals <= MAX_DECIMALS:
        raise ResultsError(f"decimals must be an integer from 0 to {MAX_DECIMALS}, got {decimals!r}")
    quantum = Decimal(1).scaleb(-decimals)
    rounded = Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP)
    if rounded == 0:
        rounded = abs(rounded)
    text = f"{abs(rounded):f}"
    integer, _, fraction = text.partition(".")
    body = _group_thousands(integer) + (f".{fraction}" if decimals else "")
    if rounded < 0:
        return "$-$" + body
    if signed and rounded > 0:
        return "$+$" + body
    return body


def render_value(value, spec: dict, where: str) -> str:
    fmt = spec.get("format")
    if fmt not in FORMATS:
        raise ResultsError(f"{where}: unknown format {fmt!r} (expected one of {sorted(FORMATS)})")
    if value is None:
        return "\\TBD"
    default_decimals, before, after = FORMATS[fmt]
    decimals = spec.get("decimals", default_decimals)
    signed = spec.get("signed", False)
    if not isinstance(signed, bool):
        raise ResultsError(f"{where}: signed must be true or false")
    try:
        number = format_number(value, decimals, signed=signed)
    except ResultsError as exc:
        raise ResultsError(f"{where}: {exc}") from None
    if number.startswith("$"):
        sign, rest = number[:3], number[3:]
        return f"{sign}{before}{rest}{after}"
    return f"{before}{number}{after}"


def _check_stamp(stamp, illustrative: bool) -> list[str]:
    problems = []
    if not isinstance(stamp, dict):
        return ["stamp must be an object"]
    fields = {name: stamp.get(name) for name in STAMP_FIELDS}
    engine = stamp.get("engine")
    if not isinstance(engine, dict):
        problems.append("stamp.engine must be an object")
        engine = {}
    for name in ENGINE_FIELDS:
        fields[f"engine.{name}"] = engine.get(name)
    for name, value in fields.items():
        if not isinstance(value, str) or not value.strip():
            problems.append(f"stamp.{name} must be a non-empty string")
        elif not illustrative and re.search(r"synthetic|illustrative|stub|tbd", value, re.IGNORECASE):
            problems.append(f"stamp.{name} is a placeholder ({value!r}) in a non-illustrative file")
    return problems


def _scalar_line(name: str, spec: dict) -> str:
    body = render_value(spec.get("value"), spec, name)
    return f"\\newcommand{{\\{name}}}{{{body}\\xspace}}"


def _table_lines(name: str, spec: dict) -> list[str]:
    columns = spec.get("columns")
    rows = spec.get("rows")
    if not isinstance(columns, list) or not columns:
        raise ResultsError(f"{name}: a table needs a non-empty list of columns")
    if not isinstance(rows, list) or not rows:
        raise ResultsError(f"{name}: a table needs a non-empty list of rows")
    lines = [f"\\newcommand{{\\{name}}}{{%"]
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ResultsError(f"{name}: row {i} must be an object")
        label = row.get("label")
        values = row.get("values")
        if label is not None and not isinstance(label, str):
            raise ResultsError(f"{name}: row {i} label must be a string or null")
        if not isinstance(values, list) or len(values) != len(columns):
            raise ResultsError(f"{name}: row {i} needs {len(columns)} values")
        cells = ["\\TBD" if label is None else latex_escape(label)]
        for j, (value, column) in enumerate(zip(values, columns)):
            if not isinstance(column, dict):
                raise ResultsError(f"{name}: column {j} must be an object")
            cells.append(render_value(value, column, f"{name} row {i} column {j}"))
        lines.append(" & ".join(cells) + " \\\\")
    lines.append("}")
    return lines


def _missing_values(values: dict) -> list[str]:
    missing = []
    for name, spec in values.items():
        if spec.get("kind", "scalar") == "table":
            for i, row in enumerate(spec.get("rows") or []):
                if not isinstance(row, dict):
                    continue
                if row.get("label") is None:
                    missing.append(f"{name} row {i} label")
                for j, value in enumerate(row.get("values") or []):
                    if value is None:
                        missing.append(f"{name} row {i} column {j}")
        elif spec.get("value") is None:
            missing.append(name)
    return missing


def _source_label(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def _stamp_text(data: dict, digest: str) -> str:
    stamp = data["stamp"]
    if data["illustrative"]:
        return f"illustrative results file, not a results build (source sha256 {digest[:12]})"
    engine = stamp["engine"]
    parts = [
        f"Microcosm release {stamp['microcosm_release']}",
        f"policyengine {engine['policyengine']}",
        f"policyengine-uk {engine['policyengine_uk']}",
        f"land dataset {stamp['land_dataset_commit']}",
        f"built {stamp['built_at']}",
        f"source sha256 {digest[:12]}",
    ]
    return latex_escape("; ".join(parts))


def build_macros(data: dict, raw: bytes, source_label: str) -> str:
    """Return the text of macros.tex for a parsed results file."""
    if not isinstance(data, dict):
        raise ResultsError("results JSON must be an object")
    problems = []
    if data.get("format") != FORMAT_ID:
        problems.append(f"format must be {FORMAT_ID!r}")
    if data.get("format_version") != FORMAT_VERSION:
        problems.append(f"format_version must be {FORMAT_VERSION}")
    illustrative = data.get("illustrative")
    if not isinstance(illustrative, bool):
        problems.append("illustrative must be true or false")
        illustrative = True
    problems += _check_stamp(data.get("stamp"), illustrative)
    values = data.get("values")
    if not isinstance(values, dict) or not values:
        problems.append("values must be a non-empty object")
        values = {}
    for name, spec in values.items():
        if not NAME_RE.match(name):
            problems.append(f"macro name {name!r} must be letters only and start with 'res' and a capital")
        if not isinstance(spec, dict):
            problems.append(f"{name}: each value must be an object")
        elif spec.get("kind", "scalar") not in ("scalar", "table"):
            problems.append(f"{name}: kind must be 'scalar' or 'table'")
    if not illustrative and not problems:
        missing = _missing_values(values)
        if missing:
            problems.append(
                "a non-illustrative file needs every value; missing: " + ", ".join(missing)
            )
    if problems:
        raise ResultsError("; ".join(problems))

    digest = hashlib.sha256(raw).hexdigest()
    lines = [
        f"% Generated by report/make_macros.py from {source_label}. Do not edit by hand.",
        f"% Source sha256: {digest}",
        f"% Illustrative: {'true' if illustrative else 'false'}",
        "\\newif\\ifresultsillustrative",
        "\\resultsillustrativetrue" if illustrative else "\\resultsillustrativefalse",
        f"\\newcommand{{\\resultsStamp}}{{{_stamp_text(data, digest)}}}",
    ]
    for name in sorted(values):
        spec = values[name]
        if spec.get("kind", "scalar") == "table":
            lines += _table_lines(name, spec)
        else:
            lines.append(_scalar_line(name, spec))
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("results", nargs="?", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true", help="fail if the output file is out of date")
    args = parser.parse_args(argv)

    try:
        data, raw = load_results(args.results)
        text = build_macros(data, raw, _source_label(args.results))
    except (OSError, ResultsError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    if args.check:
        current = args.output.read_text(encoding="utf-8") if args.output.exists() else None
        if current != text:
            print(
                f"FAIL: {args.output} is out of date; run python report/make_macros.py "
                f"{_source_label(args.results)}",
                file=sys.stderr,
            )
            return 1
        print(f"OK: {_source_label(args.output)} matches {_source_label(args.results)}")
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8")
    print(f"Wrote {_source_label(args.output)} from {_source_label(args.results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
