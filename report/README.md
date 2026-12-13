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

`scripts/check_report.sh` guards this. It fails when a file in `sections/`
holds a digit outside its allowlist (years from 2019 to 2028, fiscal years
such as 2026--27, the arguments of `\ref`, `\label`, `\cite`, `\input`,
`\url` and the like, `\seriesid{...}` codes such as `\seriesid{E44N}`,
lengths, and counter and table syntax) or the words grant, funder or budget.
Write small numbers in words, put series and table codes in `\seriesid{}`,
and refer to sections with `\ref`. The bibliography sits outside `sections/`
because its entries carry volume and page numbers.

`\todo{...}` marks text still to write; `\todo{OPEN: ...}` marks a choice the
project has not settled, with both options.

## Building

```bash
python report/make_macros.py            # from results/synthetic_stub.json
python report/make_macros.py path/to/results.json
bash report/compile.sh                  # latexmk, pdflatex or tectonic
bash scripts/check_report.sh --pdf report/build/main.pdf
```

`python report/make_macros.py --check` fails if `results/macros.tex` is out
of date. Before release, `bash scripts/check_report.sh --pdf
report/build/main.pdf --final` also fails on any remaining "TBD", "OPEN:"
note or illustrative banner. CI runs the guard, the macro check, the tests
and a tectonic build on every pull request, and uploads the PDF.

## The results JSON

```json
{
  "format": "uk-lvt-report-results",
  "format_version": 1,
  "illustrative": false,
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
as in the paper (`1{,}234`, `$-$\pounds 87`).
