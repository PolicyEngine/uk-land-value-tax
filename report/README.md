# The constituency report

This draft compares two annual land value tax rates. One replaces net council
tax on main residences. The other also replaces residential stamp duty land
tax. The report follows the LaTeX style of the
[July paper](https://github.com/PolicyEngine/uk-lvt-paper).

## Build and check

Run these commands from the repository root with Python, Poppler and a LaTeX
engine on the path.

```sh
python report/make_macros.py --check
bash report/compile.sh
bash scripts/check_report.sh --pdf report/build/main.pdf
```

The build looks for latexmk, pdflatex and Tectonic in that order. Set
`REPORT_ENGINE` to select one for both the build and the guard. Keep
`main.log` beside `main.pdf`. Tectonic keeps the log with `--keep-logs`.

The guard checks the generated file against the recorded JSON. It builds
a temporary copy of the report with every result macro set to `TBD` and
uses `pdftotext -layout` to look for amounts that still print. It checks
currency amounts, percentages, numbers with magnitude words or units such
as pounds, and numerical assignments in equations. It checks the text
Poppler can extract. It cannot inspect numbers in images or distinguish
an unlabelled count from a date.

Each entry in [design_values.json](design_values.json) gives one exact
printed phrase and its reason. Each entry covers one occurrence and an
unused entry fails the check. The source check covers the restricted
words in `main.tex` and `sections/`, including comments.

The guard also reads the last LaTeX pass for unresolved citations and
references. With `--pdf` it checks the supplied PDF and its log too.
Before release, run the stricter check.

```sh
bash scripts/check_report.sh --pdf report/build/main.pdf --final
```

This requires non-illustrative results, readable text, the report title and
the full SHA256 of the current JSON in the printed stamp. It rejects
unfinished notes in the source, draft markers, the illustrative banner
and missing figures. The checked-in draft intentionally fails this check.
CI runs the draft check and uploads the built PDF.

## Update the results

[results/synthetic_stub.json](results/synthetic_stub.json) supplies the
current illustrative report. All result values are null. The report prints
`TBD` for these and marks each page as illustrative.

```sh
python report/make_macros.py path/to/results.json
python report/make_macros.py
```

The first command selects an input. The second refreshes the file named
in the header of `results/macros.tex`. A new output defaults to the stub.
Give an explicit path to repair a broken header or to switch from recorded
non-illustrative results to illustrative data. Keep the input in this
repository so `--check` can verify the path, digest and generated text.
Never edit the macros by hand.

The report's own JSON has format `uk-lvt-report-results`, version 2.
It carries a boolean `illustrative`, a `stamp` and the exact set of result
macros the report uses in `values`. A non-illustrative stamp needs these
fields.

| Field | Required format |
| --- | --- |
| `microcosm_release` | Alphanumeric identifier containing a digit, with optional hyphen, underscore or dot separators |
| `engine.policyengine`, `engine.policyengine_uk` | Three numeric version components, optionally with a pre-release, post-release or development suffix |
| `land_dataset_commit` | Full 40-character hexadecimal commit ID |
| `built_at` | ISO date and time including seconds and a UTC designator or offset |

The generator checks the format and rejects placeholder stamps. The pipeline
must verify the underlying release and versions. Scalar formats are
`number`, `count`, `gbp`, `gbp_bn`, `gbp_tn`, `percent` and `points`.
Scalar percentages use percentage units.

## Tables and disclosure

The report JSON is a presentation input. Published data will come from the
[shared disclosure layer](https://github.com/PolicyEngine/policyengine.py/blob/main/docs/disclosure.md).
The public v2 files are `results.csv` and `results.meta.json`. The upstream
release must pass the disclosure checks and public file validation. This
draft does not run those checks or convert the public files to report JSON.

In [make_macros.py](make_macros.py), `TABLES` fixes the outcomes and their
order for each table. `COLUMNS` gives each outcome's unit and printed
heading. The generator checks the input columns against these definitions
and writes the headings and rows together. Mean changes use pounds per
year. Table shares use fractions, which the generator converts to
percentages, including both interval bounds.

This illustrative excerpt shows a table entry in `values`.

```json
{
  "resTabRegion": {
    "kind": "table",
    "columns": [
      {"id": "average_change", "unit": "gbp_per_year"},
      {"id": "share_gaining", "unit": "fraction"},
      {"id": "share_losing", "unit": "fraction"}
    ],
    "rows": [
      {
        "label": "Example region",
        "values": [
          {"tier": "reported", "value": -40, "lo": -50, "hi": -30},
          {"tier": "approximate", "value": 0.12, "lo": 0.10, "hi": 0.14},
          {"tier": "withheld"}
        ]
      }
    ]
  }
}
```

Reported and approximate cells carry the released estimate and its 90%
interval. An asterisk marks approximate figures. A withheld cell prints
only “withheld”. For areas outside the analysis use the report-only cell
`{"tier": "not_modelled"}`, which prints “not modelled”. Neither state
can carry an estimate or interval. A plain null fails in non-illustrative
results.
