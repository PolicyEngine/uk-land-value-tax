# The constituency report

The written report on replacing council tax, and then stamp duty land tax as
well, with a land value tax, with results for every Westminster constituency.
It follows the LaTeX conventions of the July paper
([PolicyEngine/uk-lvt-paper](https://github.com/PolicyEngine/uk-lvt-paper)),
which stays that paper's record.

## Layout

| Path | Holds |
|---|---|
| `main.tex` | Preamble, title page and the order of the sections |
| `sections/*.tex` | The text, one file per section, the abstract included |
| `bibliography.tex` | The references |
| `results/macros.tex` | Every figure in the text, as a LaTeX macro. Generated; never edit it by hand |
| `results/synthetic_stub.json` | The synthetic results file the macros come from today: illustrative, every value null |
| `make_macros.py` | Writes `results/macros.tex` from a stamped results JSON |
| `compile.sh` | Builds `build/main.pdf` (gitignored) |

## No figures in the text

The sections hold no hard-coded figure. Each result is a macro such as
`\resCtRate`, defined in `results/macros.tex`, which `make_macros.py` writes
from a stamped results JSON. A null value becomes `\TBD`, which the PDF prints
as "TBD". An illustrative results file puts an "Illustrative data" banner on
every page; a file that is not illustrative must carry a complete stamp (the
Microcosm release, the PolicyEngine and PolicyEngine UK versions, the land
dataset commit and the build time) and a value for every macro, or the
script refuses it. The title page prints the stamp.

`scripts/check_report.sh` guards this. It fails when `main.tex` or a file
in `sections/` holds a digit outside its allowlist: years from 2019 to 2028
and fiscal years such as 2026--27; the arguments of `\ref`, `\label`,
`\cite`, `\url` and the like; `\seriesid{...}` codes such as
`\seriesid{E44N}`; lengths, but only where LaTeX reads a length (`\vspace`,
`\setlength`, `\\[...]`, column specs and the like); and counter, table
and preamble syntax. A year is a figure when it sits next to a currency sign
or before a unit, and the guard looks through LaTeX spacing, braces and font
commands to see it, so `\pounds\,2026` and `2026~per~cent` both fail. It
also rejects the words grant, funder and budget, including in proper names.
Put source titles containing these words in the bibliography, which sits
outside the guard because its entries carry volume and page numbers.
Use literal paths to sections, the generated macros or the bibliography
in `\input` and `\include`. Write small numbers in words, put series and
table codes in `\seriesid{}`, and refer to sections with `\ref`.

`\todo{...}` marks text still to write; `\todo{OPEN: ...}` marks a choice the
project has not settled, with both options. Both print with a "TODO:" marker.

## Building

```bash
python report/make_macros.py            # from the file macros.tex records
python report/make_macros.py path/to/results.json
bash report/compile.sh                  # latexmk, pdflatex or tectonic
bash scripts/check_report.sh --pdf report/build/main.pdf
```

With no input, `make_macros.py` regenerates from the results file named in
the header of `results/macros.tex` (today the synthetic stub), so rerunning
it never swaps real results back to placeholders. `python
report/make_macros.py --check` fails if `results/macros.tex` is out of date
or if that results file has changed since, so commit the results file
alongside `macros.tex` in the repository. If the header is missing or
damaged, pass the results path explicitly to regenerate the file.
The results file must define exactly the macros
`main.tex` and `sections/` use.

Before release, `bash scripts/check_report.sh --pdf report/build/main.pdf
--final` also fails on any "TBD", "TODO:" or "OPEN:" note, illustrative
banner or "Figure pending" box left in the PDF, and on any `\todo` left in
the source. `--final` needs `--pdf`. CI runs the guard, the macro check, the
tests and a tectonic build on every pull request, and uploads the PDF.

## The results JSON

This illustrative excerpt shows one scalar and one table. The synthetic
stub contains the complete set of macros and columns.

```json
{
  "format": "uk-lvt-report-results",
  "format_version": 1,
  "illustrative": true,
  "stamp": {
    "microcosm_release": "…",
    "engine": {"policyengine": "…", "policyengine_uk": "…"},
    "land_dataset_commit": "…",
    "built_at": "…"
  },
  "values": {
    "resCtRate": {"format": "percent", "decimals": 2, "value": null},
    "resTabIncomeDecile": {
      "kind": "table",
      "columns": [{"format": "number", "decimals": 0, "signed": true}],
      "rows": [{"label": "1", "values": [null]}]
    }
  }
}
```

Formats: `number`, `count`, `gbp` (£), `gbp_bn` (£ billion), `gbp_tn`
(£ trillion), `percent` (per cent) and `points` (percentage points), each with
optional `decimals` and `signed`. Numbers round half up and group thousands
as in the paper (`1{,}234`, `$-$\pounds 56`).
