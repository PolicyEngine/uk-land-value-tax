"""Synthetic checks for the printed report, including real final-pass TeX logs."""

import hashlib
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
from test_make_macros import INVENTED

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


@pytest.mark.parametrize("header", ["", "   Illustrative data\n", " Not approved for release\n"])
def test_allowance_can_cross_a_page_break(header):
    allowed = {"it removed 3.4 per cent of the land": "design value"}
    text = "it removed 3.4 per\n\n      xiv\n\f" + header + "\ncent of the land"
    assert guard.amount_problems(text, allowed) == []
    assert guard.amount_problems("Average gain\n\n   7\n\f", {})


@pytest.mark.parametrize("text", [
    "31 March 2026, 2024–25, 2026-12-16 and 2026/27.",
    "Smith (1998), Li (2025a,b) and Jones (2026).",
    "Section 2.3, Table 11, Figure 1, Equation (5), page 19.",
    "Version 2.7.3rc1 and v3.1.0.",
    "The proposal in D13 in issue 20.",
    "Licensed under the Open Government Licence v3.0. Source: ONS.",
    "The lower group covers tenths 1 to 3, the middle group covers 4 to 7 "
    "and the upper group covers 8 to 10.",
    "References\nSmith (2025). Vol. 9, issue 4, pp. 32–50. Report No. 700.",
    "References\nSmith (2025). Journal, 12(3): 104–108.",
    "References\nJones 2025 pp. 31–32.",
    "References\nPolicyEngine (2026f). Microcosm pull request 2115.",
])
def test_explained_numbers(text):
    assert guard.amount_problems(text, {}) == []


@pytest.mark.parametrize("text", [
    "7", "650 homes", "650 constituencies", "12 UK regions", "632 seats",
    "12 households", "0.783", "10 to 1", "18 seats",
    "£2025", "2026 bps", "2026p", "2026 pp", "in pounds: 7315", "GBP: 7314",
    "Table 1: Change\nNorth  1  5  10", "Report 900", "References\nMicrocosm draft 2115.", "References\nSmith (2024). Gain 7314.",
    "Open Government Licence v3.05", "Government gain 3.0",
    "D13 gains in issue 21", "D7 in issue 200", "13 in issue 20",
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
        for case in (marker, marker.upper(), marker.lower()):
            assert guard.final_problems(clean + "\n" + case, digest, False)
    assert not guard.final_problems(clean + "\nWe may reopen: the choice", digest, False)
    assert guard.final_problems(clean, digest, True)


def copy_report(tmp_path):
    return shutil.copytree(ROOT / "report", tmp_path / "report", ignore=shutil.ignore_patterns("build"))


def test_the_bibliography_is_checked_like_any_section(tmp_path):
    report = copy_report(tmp_path)
    path = report / "bibliography.tex"
    path.write_text(path.read_text() + "\\includegraphics{figures/other.pdf}\n\\todo{Check.}\n")
    assert "figures/other.pdf" in guard.figure_paths(report)
    assert any("bibliography.tex" in problem for problem in guard.source_problems(report, True))


def test_quoted_build_figures_must_match_the_build_behind_the_results():
    allowed = {
        "more than £1 a year": "A threshold.",
        "removed 3 per cent": {"reason": "A reading.", "microcosm_release": "build-1"},
    }
    assert guard.build_problems(allowed, "build-1") == []
    for other in ("build-2", "BUILD-1", "build-10"):
        problem, = guard.build_problems(allowed, other)
        assert "removed 3 per cent" in problem and "build-1" in problem and other in problem
    assert guard.build_problems({"a": {"reason": "No build."}}, "build-1")


@pytest.mark.parametrize("entry", [
    {"reason": "A reading."}, {"microcosm_release": "build-1"},
    {"reason": "", "microcosm_release": "build-1"}, {"reason": "A reading.", "microcosm_release": " "},
    {"reason": "A reading.", "microcosm_release": "build-1", "extra": 1}, None, 3,
])
def test_a_malformed_design_value_is_refused(entry):
    good = {"reason": "A reading.", "microcosm_release": "build-1"}
    assert guard.amount_problems("It removed 3 per cent.", {"removed 3 per cent": good}) == []
    problems = guard.amount_problems("It removed 3 per cent.", {"removed 3 per cent": entry})
    assert any("invalid design allowance" in problem for problem in problems)


def test_figures_quoted_from_a_reading_name_their_build():
    allowed = guard.load_allowed(ROOT / "report")
    for phrase, entry in allowed.items():
        reason = guard.allowance_reason(entry)
        assert reason, phrase
        assert ("microcosm_release" in entry) == ("build" in reason.split("(")[0]), phrase


def test_a_quoted_parameter_must_match_its_file(tmp_path):
    allowed = {"above 10 per cent": {"reason": "A setting.", "parameter": "p.json", "key": "test.share"}}
    assert guard.allowance_reason(allowed["above 10 per cent"]) == "A setting."
    assert guard.build_problems(allowed, "build-1") == []
    # The file can arrive on another branch, so only the final check needs it.
    assert guard.parameter_problems(tmp_path, allowed, final=False) == []
    assert "no parameter file" in guard.parameter_problems(tmp_path, allowed, final=True)[0]
    for content, matches in (
        ({"test": {"share": 0.1}}, True), ({"test": {"share": 0.2}}, False), ({"test": {"share": None}}, False), ({}, False),
    ):
        (tmp_path / "p.json").write_text(json.dumps(content))
        assert (guard.parameter_problems(tmp_path, allowed, final=True) == []) == matches


def finished_report(tmp_path):
    """A copy of the report with no open notes and complete, invented results."""
    report = copy_report(tmp_path)
    shutil.copytree(ROOT / "scripts", tmp_path / "scripts")
    main = report / "main.tex"
    main.write_text(main.read_text().replace(r"\todo{Acknowledgements to write.}", "Control."))
    for section in (report / "sections").glob("*.tex"):
        section.write_text("".join(
            line for line in section.read_text().splitlines(keepends=True)
            if not line.strip().startswith(r"\todo{")
        ))
    data = json.loads((report / "results/synthetic_stub.json").read_text())
    data.update(illustrative=False, description="Control results", sdlt_method="annualised", stamp={
        "microcosm_release": quoted_build(),
        "engine": {"policyengine": "1.2.3", "policyengine_uk": guard.make_macros.TEXT_POLICYENGINE_UK},
        "land_dataset_commit": "abcdef0123" * 4, "built_at": "2026-01-01T00:00:00Z",
    })
    for name, spec in data["values"].items():
        if spec.get("kind") != "table":
            spec["value"] = INVENTED.get(name, 1)
            continue
        for row in spec["rows"]:
            row["label"] = row["label"] or "Control area"
            if not row["label"].startswith("Northern Ireland"):
                row["values"] = [{"tier": "reported", "value": 0.3, "lo": 0.2, "hi": 0.4}] * len(row["values"])
                if len(row["values"]) == 3:
                    row["values"][2] = {"tier": "reported", "value": 0.4, "lo": 0.3, "hi": 0.5}
    (tmp_path / "results.json").write_text(json.dumps(data))
    # The deferral settings arrive on another branch.
    settings = tmp_path / "params/transition/deferral.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"eligibility": {"tax_above_share_of_income": 0.1}}))
    return report


def quoted_build():
    """The build the report's sourced figures come from."""
    build, = {entry["microcosm_release"] for entry in guard.load_allowed(ROOT / "report").values()
              if "microcosm_release" in entry}
    return build


def test_final_refuses_results_from_another_build(tmp_path):
    report = finished_report(tmp_path)
    results = tmp_path / "results.json"
    (report / "figures").mkdir(exist_ok=True)
    (report / guard.MAP).write_bytes(b"map")
    data = json.loads(results.read_text())
    for release, refused in ((quoted_build(), False), ("another-build-1", True)):
        data["stamp"]["microcosm_release"] = release
        results.write_text(json.dumps(data))
        subprocess.run([sys.executable, "report/make_macros.py", "results.json"], cwd=tmp_path, check=True)
        commit_record(tmp_path, results)
        result = run_final(tmp_path, "absent.pdf")
        assert result.returncode
        assert ("but the results use 'another-build-1'" in result.stderr) == refused
        assert "annualised stamp duty method" not in result.stderr


def test_final_refuses_second_swap_shares_from_one_years_buyers(tmp_path):
    report = finished_report(tmp_path)
    results = tmp_path / "results.json"
    (report / "figures").mkdir(exist_ok=True)
    (report / guard.MAP).write_bytes(b"map")
    results.write_text(json.dumps(json.loads(results.read_text()) | {"sdlt_method": "drawn"}))
    subprocess.run([sys.executable, "report/make_macros.py", "results.json"], cwd=tmp_path, check=True)
    commit_record(tmp_path, results)
    result = run_final(tmp_path, "absent.pdf")
    assert result.returncode
    for name in ("resTabUK", "resTabUKRouteB", "resTabAgeSdlt", "resSeatsMostBetterSdlt"):
        assert f"{name}: second-swap shares need the annualised stamp duty method" in result.stderr


def run_final(root, pdf):
    return subprocess.run(
        [sys.executable, "scripts/report_guard.py", "--pdf", pdf, "--final"],
        cwd=root, capture_output=True, text=True,
    )


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(root, *args):
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@localhost", "-c", "commit.gpgsign=false", *args],
        cwd=root, check=True, stdout=subprocess.DEVNULL,
    )


def commit_record(root, results, /, **changes):
    """Commit a release record in a throwaway repository."""
    figure = root / "report" / guard.MAP
    record = {
        "format": guard.RECORD_FORMAT, "format_version": guard.RECORD_VERSION,
        "results": results.relative_to(root).as_posix(), "results_sha256": sha256(results),
        "figures": {guard.MAP: sha256(figure)},
    } | changes
    (root / guard.RECORD).write_text(json.dumps(record))
    git(root, "init", "-q")
    git(root, "add", guard.RECORD)
    git(root, "commit", "-q", "-m", "Record", "--allow-empty")


def small_release(root):
    """A tiny report with one map and complete, invented results."""
    (root / "report/sections").mkdir(parents=True)
    (root / "report/main.tex").write_text(r"\newcommand{\safefig}[2][]{\includegraphics[width=#1]{#2}}")
    (root / "report/sections/results.tex").write_text(
        rf"\safefig[0.8\linewidth]{{{guard.MAP}}} % \safefig{{figures/old.pdf}}"
    )
    (root / "report/figures").mkdir()
    (root / "report" / guard.MAP).write_bytes(b"map")
    results = root / "report/results.json"
    results.write_text(json.dumps({
        "illustrative": False, "description": "Results for the report",
        "values": {
            "resA": {"description": "A rate", "value": 1},
            "resTabRegion": {"kind": "table", "rows": [{"label": "Stubbington"}]},
        },
    }))
    return results


def check_release(root, results):
    return guard.release_problems(root, results, sha256(results), json.loads(results.read_text()))


def test_release_needs_a_committed_matching_record(tmp_path):
    results = small_release(tmp_path)
    assert "no release record" in "\n".join(check_release(tmp_path, results))
    commit_record(tmp_path, results)
    assert check_release(tmp_path, results) == []

    results.write_text(results.read_text().replace('"value": 1', '"value": 2'))
    assert "results file does not match" in "\n".join(check_release(tmp_path, results))
    # Editing the record without committing it does not help.
    record = tmp_path / guard.RECORD
    record.write_text(json.dumps(json.loads(record.read_text()) | {"results_sha256": sha256(results)}))
    assert check_release(tmp_path, results) == [f"{guard.RECORD} differs from the last commit or is not committed"]


@pytest.mark.parametrize(("changes", "message"), [
    ({"format": "other"}, "must have format"),
    ({"format_version": 2}, "must have format"),
    ({"results": "report/other.json"}, "pins 'report/other.json'"),
    ({"results_sha256": None}, "full lower-case"),
    ({"results_sha256": "abcd"}, "full lower-case"),
    ({"results_sha256": "0" * 64}, "results file does not match"),
    ({"figures": None}, "figures must map"),
    ({"figures": {}}, "does not pin the figure"),
    ({"figures": {guard.MAP: "0" * 64}}, "does not match"),
    ({"figures": {guard.MAP: "0" * 64, "figures/old.pdf": "0" * 64}}, "does not use: figures/old.pdf"),
    ({"approved": True}, "exactly these fields"),
])
def test_bad_release_records_are_refused(tmp_path, changes, message):
    results = small_release(tmp_path)
    commit_record(tmp_path, results, **changes)
    assert message in "\n".join(check_release(tmp_path, results))


def test_release_checks_the_map(tmp_path):
    results = small_release(tmp_path)
    commit_record(tmp_path, results)
    figure = tmp_path / "report" / guard.MAP
    figure.write_bytes(b"another map")
    assert f"the figure {guard.MAP} does not match" in "\n".join(check_release(tmp_path, results))
    figure.unlink()
    assert check_release(tmp_path, results) == [f"missing figure: {guard.MAP}"]


@pytest.mark.parametrize("word", ["stub", "Synthetic", "ILLUSTRATIVE", "example", "placeholders"])
def test_release_refuses_placeholder_words_even_with_a_matching_record(tmp_path, word):
    results = small_release(tmp_path)
    clean = json.loads(results.read_text())
    for change in (
        lambda d: d.update(description=f"The {word} file"),
        lambda d: d["values"]["resA"].update(description=f"A {word} rate"),
        lambda d: d["values"]["resTabRegion"]["rows"][0].update(label=f"{word} area"),
    ):
        data = json.loads(json.dumps(clean))
        change(data)
        results.write_text(json.dumps(data))
        commit_record(tmp_path, results)
        assert ["placeholder word" in problem for problem in check_release(tmp_path, results)] == [True]
    renamed = results.with_name(f"{word}_results.json")
    renamed.write_text(json.dumps(clean))
    commit_record(tmp_path, renamed)
    assert ["placeholder word" in problem for problem in check_release(tmp_path, renamed)] == [True]


def test_final_refuses_complete_invented_results(tmp_path):
    """Fill every value, invent a stamp and clear the flag. No record approves it."""
    report = finished_report(tmp_path)
    shutil.copy(tmp_path / "results.json", report / "results/synthetic_stub.json")
    for source in ("results.json", "report/results/synthetic_stub.json"):
        subprocess.run([sys.executable, "report/make_macros.py", source], cwd=tmp_path, check=True)
        (report / guard.RECORD.removeprefix("report/")).unlink(missing_ok=True)
        result = run_final(tmp_path, "absent.pdf")
        assert result.returncode == 1
        assert "no release record" in result.stderr
        assert ("placeholder word" in result.stderr) == ("stub" in source)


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


def draw_map(report, text):
    """Build a one-page map PDF whose legend prints the text."""
    folder = report.parent / "map"
    folder.mkdir(exist_ok=True)
    shutil.copy(report / "compile.sh", folder)
    (folder / "main.tex").write_text(
        r"\documentclass{article}\pagestyle{empty}\begin{document}" + text + r"\end{document}"
    )
    subprocess.run(["bash", folder / "compile.sh"], check=True)
    (report / guard.MAP).parent.mkdir(exist_ok=True)
    shutil.copy(folder / "build/main.pdf", report / guard.MAP)


def test_actual_tex_final_accepts_only_the_recorded_results_and_map(tmp_path, engine):
    report = finished_report(tmp_path)
    results = tmp_path / "results.json"
    draw_map(report, r"Loss of \pounds 7401 to gain of \pounds 7402")
    subprocess.run([sys.executable, "report/make_macros.py", "results.json"], cwd=tmp_path, check=True)
    commit_record(tmp_path, results)
    section = report / "sections/results.tex"
    clean = section.read_text()
    section.write_text(clean + "\n" + r"Mean gain \pounds 7399.")
    subprocess.run(["bash", "report/compile.sh"], cwd=tmp_path, check=True)
    section.write_text(clean)
    pdf = report / "build/main.pdf"
    assert "7399" in guard.read_build(pdf)[0]
    stale = run_final(tmp_path, pdf)
    assert stale.returncode == 1
    assert stale.stderr.splitlines() == ["FAIL: supplied PDF text differs from a fresh build of the current report"]
    subprocess.run(["bash", "report/compile.sh"], cwd=tmp_path, check=True)
    # The legend's amounts print in the report and do not fail the check.
    assert "7402" in guard.read_build(pdf)[0]
    accepted = run_final(tmp_path, pdf)
    assert accepted.returncode == 0, accepted.stderr

    # Without the record, every page says so.
    record = tmp_path / guard.RECORD
    approved = record.read_bytes()
    record.unlink()
    subprocess.run(["bash", "report/compile.sh"], cwd=tmp_path, check=True)
    assert "Not approved for release" in guard.normalise(guard.read_build(pdf)[0])
    record.write_bytes(approved)

    # A map that says it is illustrative fails even if its hash is recorded.
    draw_map(report, "ILLUSTRATIVE DATA")
    commit_record(tmp_path, results)
    subprocess.run(["bash", "report/compile.sh"], cwd=tmp_path, check=True)
    marked = run_final(tmp_path, pdf)
    assert marked.returncode == 1 and "unfinished PDF: Illustrative" in marked.stderr
