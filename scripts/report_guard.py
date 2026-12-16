"""Check a placeholder build for hand-written amounts and a supplied PDF for release."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from report import make_macros

REPORT = ROOT / "report"
TITLE = "Replacing council tax with a land value tax: who pays and who gains in each constituency"
BANNED = re.compile(
    r"\b(?:co-?)?(grant|funder|budget)(s|ed|ing|ary|ee|ees|or|ors|mak(?:er|ers|ing))?\b", re.I
)
UNRESOLVED = re.compile(
    r"undefined (?:citations?|references?)|(?:Citation|Reference) .{0,200}? undefined"
    r"|has been referenced but does not exist", re.I
)
CURRENCY = r"(?:[£€$¥]|GBP|EUR|USD)"
NUMBER = r"\d+(?:[.,]\d+)*"
# A change of font can split a unit even when the word has no hyphen.
UNITS = "|".join(" *".join(word) for word in (
    "percent", "basispoint", "million", "billion", "trillion", "pound", "pence"
))
AMOUNT = re.compile(
    rf"(?:{CURRENCY}|=) *[+−-]? *\.? *{NUMBER}|{NUMBER} *(?:{CURRENCY}|%|{UNITS})", re.I
)
FINAL_MARKERS = ("TBD", "TODO:", "OPEN:", "Illustrative data", "Figure pending")


def normalise(text: str) -> str:
    # Poppler can emit ligatures, superscript digits and hyphenated line endings.
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    return " ".join(re.sub(r"(?<=[a-z])-\s*\n\s*(?=[a-z])", "", text).split())


def amount_problems(text: str, allowed: dict[str, str]) -> list[str]:
    text = normalise(text)
    problems = []
    if not isinstance(allowed, dict):
        return ["design values must map phrases to reasons"]
    for phrase, reason in allowed.items():
        if not phrase or not isinstance(reason, str) or not reason.strip() or not AMOUNT.search(phrase):
            problems.append(f"invalid design allowance: {phrase!r}")
            continue
        pattern = rf"(?<![\w.,]){re.escape(phrase)}(?!\w)"
        text, used = re.subn(pattern, " ", text, count=1)
        if not used:
            problems.append(f"unused design allowance: {phrase!r}")
    problems.extend(f"hand-written figure: {m.group()}" for m in AMOUNT.finditer(text))
    return problems


def source_problems(report: Path, final: bool) -> list[str]:
    problems = []
    for path in [report / "main.tex", *(report / "sections").rglob("*")]:
        if not path.is_file():
            continue
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if match := BANNED.search(line):
                problems.append(f"{path}:{i}: forbidden word {match.group()}")
            if final and not line.startswith(r"\newcommand{\todo}") and re.search(r"\\todo\b|\bTODO\b", line):
                problems.append(f"{path}:{i}: unfinished TODO")
    return problems


def read_build(pdf: Path) -> tuple[str, list[str]]:
    text = subprocess.check_output(["pdftotext", "-layout", pdf, "-"], encoding="utf-8")
    log = pdf.with_suffix(".log").read_text(encoding="utf-8", errors="replace")
    problems = [f"{pdf}: {m.group()}" for m in UNRESOLVED.finditer(" ".join(log.split()))]
    if "??" in text:
        problems.append(f"{pdf}: unresolved reference")
    if not text.strip():
        problems.append(f"{pdf}: no readable text")
    return text, problems


def placeholder_problems(report: Path, names: set[str]) -> list[str]:
    with tempfile.TemporaryDirectory() as temp:
        copy = Path(temp) / "report"
        shutil.copytree(report, copy, ignore=shutil.ignore_patterns("build"))
        with (copy / "results/macros.tex").open("a", encoding="utf-8") as stream:
            for name in sorted(names):
                print(rf"\renewcommand{{\{name}}}{{\TBD\xspace}}", file=stream)
        subprocess.run(
            ["bash", copy / "compile.sh"], check=True, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
        )
        text, problems = read_build(copy / "build/main.pdf")
    allowed = json.loads((report / "design_values.json").read_text(encoding="utf-8"))
    return problems + amount_problems(text, allowed)


def final_problems(text: str, digest: str, illustrative: bool) -> list[str]:
    flat = normalise(text)
    problems = [f"unfinished PDF: {marker}" for marker in FINAL_MARKERS if marker in flat]
    if illustrative:
        problems.append("results are illustrative")
    if TITLE not in flat:
        problems.append("missing report title")
    if f"Source SHA256 {digest}" not in flat:
        problems.append("missing or stale results stamp")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, help="built PDF with its final-pass .log alongside")
    parser.add_argument("--final", action="store_true", help="require complete text and matching results")
    args = parser.parse_args()
    if args.final and not args.pdf:
        parser.error("--final requires --pdf")
    if make_macros.main(["--check"]):
        return 1
    source, digest = make_macros.header_source(make_macros.DEFAULT_OUTPUT)
    data, _ = make_macros.load_results(source)
    problems = source_problems(REPORT, args.final)
    problems += placeholder_problems(REPORT, set(data["values"]))
    if args.pdf:
        text, warnings = read_build(args.pdf)
        problems += warnings
        if args.final:
            problems += final_problems(text, digest, data["illustrative"])
    for problem in problems:
        print(f"FAIL: {problem}", file=sys.stderr)
    if not problems:
        print("OK: report checks passed")
    return int(bool(problems))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        sys.exit(f"{exc}\n{exc.stdout or ''}")
    except (OSError, ValueError) as exc:
        sys.exit(f"FAIL: {exc}")
