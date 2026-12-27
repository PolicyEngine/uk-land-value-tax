"""Check printed numbers in a placeholder build and compare release text to a fresh build."""

from __future__ import annotations

import argparse
import hashlib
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
TITLE = "Replacing council tax with a land value tax: who gains and who loses in each constituency"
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
    rf"(?:{CURRENCY}|=) *[+−-]? *\.? *{NUMBER}"
    rf"|{NUMBER} *(?:{CURRENCY}|%|{UNITS}|bps\b|pp?\b(?!\. *\d))", re.I
)
# Keep these exceptions contextual. In particular, neither single digits nor
# numbers at the start/end of a line are safe to ignore in tables.
YEAR = r"(?:19|20)\d{2}"
MONTH = r"January|February|March|April|May|June|July|August|September|October|November|December"
EXPLAINED = re.compile(
    r"\b(?:"
    rf"{YEAR}-\d{{2}}-\d{{2}}|(?:[12]?\d|3[01]) (?:{MONTH}) {YEAR}"
    rf"|{YEAR}(?:[-–/]\d{{2}}|[a-z])?"
    rf"|(?:version |v)?{make_macros.VERSION}"
    r"|section [1-9]\d?(?:\.[1-9]\d?){0,2}"
    r"|(?:figure|table|equation|page) [1-9]\d{0,2}"
    r"|equation \([1-9]\d{0,2}\)"
    r"|tenths 1 to 3|middle group covers 4 to 7|upper group covers 8 to 10"
    r"|D\d{1,2} in issue 20"
    r"|CTSOP[134]\.1|TS054|MJF[78]|E44[NR]|E46Y"
    r"|Open Government Licence v3\.0|Creative Commons Attribution 4\.0"
    r")(?!\w|[.,]\d)", re.I
)
BIBLIOGRAPHIC = re.compile(
    r"\b(?:21st century|FOI-\d{4}-\d{4}|(?:IFS )?Report (?:No\. )?R?\d+"
    r"|(?:Microcosm issue|Microcosm pull request|UK land value tax draft|workstream) \d+"
    r"|(?:vol(?:ume)?\.?|issue|no\.|pages?|pp?\.) \d+(?:[–-]\d+)?"
    r"|\d+\(\d+\)[,:] \d+[–-]\d+)\b", re.I
)
# Matched in any case, because a map can print its own marker in capitals.
FINAL_MARKERS = ("TBD", "TODO:", "OPEN:", "Illustrative", "Synthetic", "Figure pending",
                 "Not approved for release")

# The release record pins the approved results and figures. No record exists
# until there is a release, so --final fails without one.
RECORD = "report/release.json"
RECORD_FORMAT = "uk-lvt-report-release"
RECORD_VERSION = 1
RECORD_KEYS = {"format", "format_version", "results", "results_sha256", "figures"}
SHA256 = re.compile(r"[0-9a-f]{64}")
MAP = "figures/constituency_map.pdf"
FIGURE = re.compile(r"\\(?:safefig|includegraphics)\*?\s*(?:\[[^\]]*\])?\s*\{([^}#]+)\}")
# An underscore separates words in a file name. A place name such as Stubbington is fine.
PLACEHOLDER_WORD = re.compile(
    r"(?<![a-z])(?:stub|synthetic|illustrative|example|placeholder)s?(?![a-z])", re.I
)


# Pages are numbered in roman here, so an arabic number before a break is still checked.
PAGE_BREAK = re.compile(
    r"\n\s*[ivxlc]+\s*\f(?:\s*(?:Illustrative data|Not approved for release)[ \t]*\n)?"
)


def normalise(text: str) -> str:
    # Poppler can emit ligatures, superscript digits and hyphenated line endings.
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    return " ".join(re.sub(r"(?<=[a-z])-\s*\n\s*(?=[a-z])", "", text).split())


def allowance_reason(entry) -> str | None:
    """The reason for a design value: a string, or an object that also names a build or a parameter."""
    if isinstance(entry, dict):
        if set(entry) not in ({"reason", "microcosm_release"}, {"reason", "parameter", "key"}):
            return None
        if not all(isinstance(value, str) and value.strip() for value in entry.values()):
            return None
        entry = entry["reason"]
    return entry if isinstance(entry, str) and entry.strip() else None


def build_problems(allowed: dict, release: str) -> list[str]:
    """Figures quoted from one Microcosm build must match the build behind the results."""
    return [
        f"{phrase!r} comes from build {entry.get('microcosm_release')!r}, but the results use {release!r}: "
        "update the figure and report/design_values.json"
        for phrase, entry in allowed.items()
        if isinstance(entry, dict) and "parameter" not in entry and entry.get("microcosm_release") != release
    ]


def parameter_problems(root: Path, allowed: dict, final: bool) -> list[str]:
    """A percentage that states a parameter must match its file, once the file is on the branch."""
    problems = []
    for phrase, entry in allowed.items():
        if not isinstance(entry, dict) or "parameter" not in entry:
            continue
        path = root / entry["parameter"]
        if not path.is_file():
            if final:
                problems.append(f"{phrase!r}: no parameter file {entry['parameter']}")
            continue
        value = json.loads(path.read_text(encoding="utf-8"))
        for part in entry["key"].split("."):
            value = value.get(part) if isinstance(value, dict) else None
        printed = re.search(NUMBER, phrase)
        if type(value) not in (int, float) or not printed or abs(value * 100 - float(printed.group())) > 1e-9:
            problems.append(f"{phrase!r} does not match {entry['key']} = {value!r} in {entry['parameter']}")
    return problems


def load_allowed(report: Path) -> dict:
    allowed = json.loads((report / "design_values.json").read_text(encoding="utf-8"))
    if not isinstance(allowed, dict):
        raise ValueError("design values must map phrases to reasons")
    return allowed


def amount_problems(text: str, allowed: dict) -> list[str]:
    # A page break can fall inside an allowed phrase.
    text = normalise(PAGE_BREAK.sub("\n", text))
    problems = []
    if not isinstance(allowed, dict):
        return ["design values must map phrases to reasons"]
    for phrase, reason in allowed.items():
        if not phrase or allowance_reason(reason) is None or not AMOUNT.search(phrase):
            problems.append(f"invalid design allowance: {phrase!r}")
            continue
        pattern = rf"(?<![\w.,]){re.escape(phrase)}(?!\w)"
        text, used = re.subn(pattern, " ", text, count=1)
        if not used:
            problems.append(f"unused design allowance: {phrase!r}")

    # Check explicit units first, even on numbers that look like years.
    def flag(match: re.Match) -> str:
        problems.append(f"hand-written figure: {match.group()}")
        return " "

    text = AMOUNT.sub(flag, text)
    before, heading, after = text.partition("References ")
    if heading:
        references, _, appendix = after.partition("A Sources ")
        text = before + " " + BIBLIOGRAPHIC.sub(" ", references) + " " + appendix
    unexplained = EXPLAINED.sub(" ", text)
    for match in re.finditer(NUMBER, unexplained):
        context = unexplained[max(0, match.start() - 30):match.end() + 30]
        problems.append(f"unexplained number: {match.group()} in ...{context}...")
    return problems


def source_problems(report: Path, final: bool) -> list[str]:
    problems = []
    for path in [report / "main.tex", report / "bibliography.tex", *(report / "sections").rglob("*")]:
        if not path.is_file():
            continue
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if match := BANNED.search(line):
                problems.append(f"{path}:{i}: forbidden word {match.group()}")
            if final and not line.startswith(r"\newcommand{\todo}") and re.search(r"\\todo\b|\bTODO\b", line):
                problems.append(f"{path}:{i}: unfinished TODO")
    return problems


def figure_paths(report: Path) -> set[str]:
    """The figure files the report's source includes, ignoring comments."""
    paths = set()
    for path in [report / "main.tex", report / "bibliography.tex", *(report / "sections").rglob("*")]:
        if path.is_file():
            source = re.sub(r"(?<!\\)%.*", "", path.read_text(encoding="utf-8"))
            paths.update(name.strip() for name in FIGURE.findall(source))
    return paths


def placeholder_words(data: dict, source_label: str) -> list[str]:
    """Placeholder words in the results path, the descriptions and the row labels."""
    texts = {"results path": source_label, "description": data.get("description")}
    for name, spec in data["values"].items():
        texts[f"{name} description"] = spec.get("description")
        for i, row in enumerate(spec.get("rows", [])):
            texts[f"{name} row {i} label"] = row.get("label")
    return [
        f"placeholder word {match.group()!r} in the {where}: {text!r}"
        for where, text in texts.items()
        if text and (match := PLACEHOLDER_WORD.search(str(text)))
    ]


def release_problems(root: Path, source: Path, digest: str, data: dict) -> list[str]:
    """Compare the results and figures with the committed release record."""
    problems = ["results are illustrative"] if data["illustrative"] else []
    label = source.resolve().relative_to(root.resolve()).as_posix()
    problems += placeholder_words(data, label)

    path = root / RECORD
    if not path.is_file():
        return problems + [
            f"no release record: --final needs a committed {RECORD} that pins the SHA-256 "
            "of the approved results and figures (see report/README.md)"
        ]
    raw = path.read_bytes()
    committed = subprocess.run(["git", "-C", root, "show", f"HEAD:./{RECORD}"], capture_output=True)
    if committed.returncode or committed.stdout != raw:
        problems.append(f"{RECORD} differs from the last commit or is not committed")
    try:
        record = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        return problems + [f"{RECORD}: not valid JSON ({exc})"]
    if not isinstance(record, dict) or record.keys() != RECORD_KEYS:
        return problems + [f"{RECORD} must hold exactly these fields: {', '.join(sorted(RECORD_KEYS))}"]
    if record["format"] != RECORD_FORMAT or record["format_version"] != RECORD_VERSION:
        problems.append(f"{RECORD} must have format {RECORD_FORMAT!r}, version {RECORD_VERSION}")
    if record["results"] != label:
        problems.append(f"{RECORD} pins {record['results']!r}, but the report uses {label!r}")
    pinned = record["results_sha256"]
    if not isinstance(pinned, str) or not SHA256.fullmatch(pinned):
        problems.append(f"{RECORD}: results_sha256 must be a full lower-case SHA-256")
    elif pinned != digest:
        problems.append(f"the results file does not match the SHA-256 in {RECORD}")

    figures = record["figures"]
    if not isinstance(figures, dict):
        return problems + [f"{RECORD}: figures must map each file to its SHA-256"]
    used = figure_paths(root / "report")
    for name in sorted(used | figures.keys()):
        file = root / "report" / name
        if name not in used:
            problems.append(f"{RECORD} pins a figure the report does not use: {name}")
        elif name not in figures:
            problems.append(f"{RECORD} does not pin the figure {name}")
        elif not file.is_file():
            problems.append(f"missing figure: {name}")
        elif hashlib.sha256(file.read_bytes()).hexdigest() != figures[name]:
            problems.append(f"the figure {name} does not match the SHA-256 in {RECORD}")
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


def rebuild(report: Path, placeholders: set[str] | None = None) -> tuple[str, list[str]]:
    """Compile from scratch without reading or overwriting the supplied build."""
    with tempfile.TemporaryDirectory() as temp:
        copy = Path(temp) / "report"
        shutil.copytree(report, copy, ignore=shutil.ignore_patterns("build"))
        if placeholders is not None:
            # The map's legend holds results. Without the file, \safefig prints
            # a box in its place. The release record pins the map itself.
            (copy / MAP).unlink(missing_ok=True)
            with (copy / "results/macros.tex").open("a", encoding="utf-8") as stream:
                # Let TeX identify its own counters, including unlabelled
                # references and footnotes. Leave hand-written digits visible.
                print(r"\AtBeginDocument{\pagenumbering{roman}%", file=stream)
                for counter in ("section", "subsection", "subsubsection", "table",
                                "figure", "equation", "footnote"):
                    print(rf"\renewcommand{{\the{counter}}}{{\roman{{{counter}}}}}%", file=stream)
                print("}", file=stream)
                for name in sorted(placeholders | make_macros.METADATA_NUMBERS):
                    print(rf"\def\{name}{{\TBD\xspace}}", file=stream)
        subprocess.run(
            ["bash", copy / "compile.sh"], check=True, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
        )
        return read_build(copy / "build/main.pdf")


def placeholder_problems(report: Path, names: set[str]) -> list[str]:
    text, problems = rebuild(report, names)
    return problems + amount_problems(text, load_allowed(report))


def final_problems(text: str, digest: str, illustrative: bool) -> list[str]:
    flat = normalise(text)
    problems = [
        f"unfinished PDF: {marker}" for marker in FINAL_MARKERS
        if re.search(rf"(?<![a-z]){re.escape(marker)}", flat, re.I)
    ]
    if illustrative:
        problems.append("results are illustrative")
    if TITLE not in flat:
        problems.append("missing report title")
    if f"Source SHA256 {digest}" not in flat:
        problems.append("missing or stale results stamp")
    return problems


def report_problems(problems: list[str]) -> int:
    for problem in problems:
        print(f"FAIL: {problem}", file=sys.stderr)
    if not problems:
        print("OK: report checks passed")
    return int(bool(problems))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, help="built PDF with its final-pass .log alongside")
    parser.add_argument(
        "--final", action="store_true",
        help="also require the release record, complete text and matching results",
    )
    args = parser.parse_args()
    if args.final and not args.pdf:
        parser.error("--final requires --pdf")
    if make_macros.main(["--check"]):
        return 1
    source, digest = make_macros.header_source(make_macros.DEFAULT_OUTPUT)
    data, _ = make_macros.load_results(source)
    problems = source_problems(REPORT, args.final)
    problems += parameter_problems(ROOT, load_allowed(REPORT), args.final)
    if args.final:
        # Refuse unapproved results before building anything.
        problems += release_problems(ROOT, source, digest, data)
        problems += build_problems(load_allowed(REPORT), data["stamp"]["microcosm_release"])
        problems += [
            f"{name}: second-swap shares need the annualised stamp duty method" for name in
            make_macros.drawn_buyer_shares(data)
        ]
        if problems:
            return report_problems(problems)
    problems += placeholder_problems(REPORT, set(data["values"]))
    if args.pdf:
        text, warnings = read_build(args.pdf)
        problems += warnings
        if args.final:
            problems += final_problems(text, digest, data["illustrative"])
            current, warnings = rebuild(REPORT)
            problems += warnings
            if text != current:
                problems.append("supplied PDF text differs from a fresh build of the current report")
    return report_problems(problems)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        sys.exit(f"{exc}\n{exc.stdout or ''}")
    except (OSError, ValueError) as exc:
        sys.exit(f"FAIL: {exc}")
