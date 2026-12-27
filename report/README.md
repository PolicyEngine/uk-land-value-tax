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
a temporary copy with result macros and generated numerical metadata
(stamp, coverage count and disclosure settings) replaced by `TBD`.
Poppler extracts the printed text with `pdftotext -layout`. The guard
checks amounts and numerical assignments first, then flags every remaining
unexplained number, including bare table cells and numbers in maths.

The following numbers have a defined use in the report.

- TeX uses Roman numerals for section, subsection, figure, table, equation,
  footnote and page counters in this temporary build. This also covers
  automatic cross-references. Written references need a label such as
  “Figure 1”, “Equation (2)” or “page 3”.
- Calendar and citation years from 1900 to 2099 may have a citation
  suffix or a two-digit tax-year ending. Dates may use ISO order or a
  day followed by a month name and year. A three-part software version
  may include a release suffix.
- The references list allows volume, issue, page ranges and report numbers,
  the cited FOI identifier, project issue, pull request, draft and workstream numbers,
  and “21st century” in a cited title. The data sources use the specific
  series identifiers CTSOP1.1, CTSOP3.1, CTSOP4.1, TS054, MJF7, MJF8,
  E44N, E44R and E46Y.
- The geography has 650 seats and 12 regions. The three group definitions
  cover tenths 1 to 3, 4 to 7 and 8 to 10. The guard matches the wording
  around those numbers. It never exempts single digits in general.
- [design_values.json](design_values.json) records the exact phrase and
  reason for the annual gain or loss threshold, the land cap, the proposed
  deferral threshold, the Tax Policy Associates land total and two figures
  quoted from Microcosm's published build readings. A sourced figure needs its
  source in the reason and a citation in the text. Each entry covers one
  occurrence and an unused entry fails the check. A figure quoted from one
  Microcosm build is an object with a `reason` and the `microcosm_release` it
  came from. Its phrase also covers any comparison in words that rests on the
  same build, such as “over half”. A percentage set by a parameter file is an
  object with a `reason`, the file (`parameter`) and the dotted `key`. The
  guard compares the two once the file is on the branch, and the final check
  needs the file.
- Notes may cite a decision by its number, as in “D7 in issue 20”.

This build leaves out the constituency map, so amounts in its legend do not
count as hand-written figures. The release record below pins the map.

Poppler cannot read numbers in images. A count that looks exactly like
an allowed year can still pass. Review the rendered pages as well.
The source check covers the restricted words in `main.tex` and `sections/`,
including comments.

The guard also reads the last LaTeX pass for unresolved citations and
references. With `--pdf` it checks the supplied PDF and its log too.
Before release, run the stricter check.

```sh
bash scripts/check_report.sh --pdf report/build/main.pdf --final
```

This builds another clean copy using current sources and actual result
macros. The supplied PDF's extracted layout text must match that fresh
build exactly, including whitespace and page breaks. Use the same engine
and packages for both. This comparison leaves the supplied PDF untouched
and does not compare graphics or PDF metadata.

The final check compares each `microcosm_release` in `design_values.json` with
the one in the results stamp and fails unless they are identical. When a new
build is used, read the figures again and update the text and both fields.

The final check refuses second-swap shares of households, and the seat counts
that rest on them, unless `sdlt_method` is `annualised`.

The final check also requires non-illustrative results, readable text, the
report title and the full SHA256 of the current JSON in the printed stamp. It rejects
unfinished notes in the source, draft markers in any case, the illustrative
banner and missing figures. The checked-in draft intentionally fails this check.
CI runs the draft check and uploads the built PDF.

### The release record

A complete file with a well-formed stamp can still hold invented results. So
the final check also needs `report/release.json`, which pins the approved
results and figures. **No release has been approved, so this file does not
exist and every final check fails.** Do not add one for a test or a draft.
Without it, a report on real results says "Not approved for release" on every
page.

The person who approves a release adds the record in its own reviewed commit,
taking the hashes from the release they checked and not from the working copy.
It has exactly these fields.

| Field | Content |
| --- | --- |
| `format`, `format_version` | `uk-lvt-report-release` and 1 |
| `results` | Path of the results JSON from the repository root |
| `results_sha256` | SHA-256 of that file |
| `figures` | Object giving the SHA-256 of each figure the report includes, by its path from `report/` |

The check compares the record with its committed copy, the results file and
each figure. It also refuses the words stub, synthetic, illustrative, example
and placeholder in the results path, the descriptions and the row labels. The
record shows that someone approved these exact files. It does not check the
analysis behind them. Nor does any check see a result written in words, such as
"two thirds of seats gain", so a reviewer must look for those.

## Fill the results from a published run

```sh
python report/from_release.py out/ .internal/report-results.json --route-b out-route-b/
```

`out/` holds what `uk-land-value-tax-build publish` wrote: `results.csv`,
`results.meta.json` and, with a deferral design, `transitions.csv`. The second
folder is the same run with `--home-land-factor 0.933`, and any other factor is
refused. So is a deferral rule other than the one the text describes, or a run
that leaves homes outside Scotland out of deferral. The script copies
published figures only, so a withheld figure stays withheld. It stops if a file
doesn't match its hash, or if the two runs differ in release, versions, year,
coverage, land measure, disclosure settings or stamp duty method.

`--mhclg out-mhclg/` adds the figures on MHCLG's land pattern. That folder is the
same run with `--land-pattern mhclg`. The script refuses it if anything else
differs, if its land ratio isn't per private home (`land_pattern_ratio`), if its tax rates aren't the main run's (the pattern keeps the total value
of land, so they must be), or if it used another land file than `--land`, which it
needs. The region table leaves out each figure that the main run withholds. If one
run withholds Wales or Scotland and the other doesn't, the table leaves out that
whole column, because those results are the same in both runs and would give the
hidden figure away. The rank
correlation and the mean absolute difference use only seats in England with a
published mean in both runs, because nothing moves in Wales and Scotland, and the number of seats with and without one is given beside them.
With fewer than ten such seats both are left empty. Only these figures and the
region table go in the report. Never release that run's `results.csv`:
subtracting it from the main run's gives figures that no disclosure check has
seen.

It fills the household tables, the tax rates and the seat counts. Add `--land`
with Microcosm's `la_land_shares.json` for nine figures on land under homes, and
`--land-provenance` with the `stock_cells.provenance.json` beside it for the
number of private homes. Take both from the release's `land_dataset_commit`,
because the script can't check which commit they came from.

With both, add `--comparisons report/comparison_sources.json` to compare that
land with public totals. It fills five figures: land under homes against UK
land, owner-occupied land against households' land, the gap to the ONS's land
under UK dwellings, and two for land per new home. The file pins each public
figure with its edition, date, address and checksum. Each filled figure's
description gives its edition and basis. The script stops if the ONS figures
in Microcosm's provenance differ from the pinned ones. To move to a new edition,
rebuild Microcosm's files on it first, then update the pins and the text.
Households' land as a percentage of `E44N` stays empty. It needs the part of
rented land that household landlords hold, which comes from the survey-based
build and is in none of Microcosm's public files.

The rest, such as the revenue totals and the sensitivities, comes from other
work. The script lists what is still empty. `--base` takes a results file that
already has those figures, and refuses one made for a different release.
It never takes from that file a figure the script itself can fill, so give every
input in one command.

A run on real households gives a file marked as not illustrative.
`make_macros.py` refuses it until every figure is there and the text describes
its policyengine-uk version. Don't mark it as illustrative to get round this.
Git ignores `.internal/`, so keep the file there until its release is approved.

The range of constituency means and the two tables of five cover only the
seats with a published mean, so a larger change could be among those withheld.
Each count of seats where most households gain covers only seats whose share is
published. The number whose share is withheld is given beside it.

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
It carries a boolean `illustrative`, a `stamp`, the release metadata fields
described below and the exact set of result macros the report uses in
`values`. `year` must be the year the text describes. `sdlt_method` is the
simulation's own field: `annualised` spreads the stamp duty on each main home
by the owner's yearly chance of buying, and `drawn` gives it to one year's
drawn buyers. The report prints a sentence for the method wherever it shows
second-swap shares.
A non-illustrative stamp needs these fields.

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

A scalar takes only these fields: `format`, `value`, `description`, `decimals`,
`signed`, `kind`, `tier` and `reason`. The generator refuses any other field
here, in tables and at the top level. A figure based on the survey can take the
same `tier` as a table cell. Use `{"format": "count", "tier": "withheld"}` to
withhold one. It prints “withheld”, and giving it a value as well is an error.
`not_modelled` works the same way. `approximate` adds an asterisk. Leave
`tier` out for figures that do not come from the survey. The generator cannot
tell which figures do, so the pipeline must set it.

`LIMITS` in [make_macros.py](make_macros.py) gives the allowed range of each
percentage, ratio and correlation in the text. It refuses an annual rate below
0.1, which is most likely a fraction, and any percentage that would print as
zero. A small share typed as a fraction can still pass where small shares are
possible, as for households that switch between gain and loss.

The generator also refuses figures that disagree, in drafts and final files.
It skips a check if one of its figures is missing.

- `TOTALS`: rate times land base gives the revenue, the parts of a total add up
  to it, and land divided by home value gives the ratio, all within printed
  rounding.
- `ORDER`: comparisons the text makes in words, such as route (b) giving less
  land than route (a). If one fails, check the results, then the text.
- Published and withheld seats add up to the seats modelled. Shares gaining,
  losing and unchanged add up to 100 per cent within rounding.
- `TEXT_YEAR` and `TEXT_POLICYENGINE_UK`: the year and the policyengine-uk
  version the text describes. A non-illustrative file must use that version.
  Check the text against a new version before changing the constant.

Names ending in `RouteB` hold the headline results at the lower national level
of land. The matching names without the ending use route (a), the central level
for now. `resLandHomesEWRouteB` is route (a)'s land in the stock table times
the route (b) factor. The other `RouteB` results come from the simulation's
`--home-land-factor` and are approximate.

Names ending in `Sdlt` replace residential SDLT as well as council tax, and
names ending in `Mhclg` use MHCLG's land pattern in England. The `resDeferral`
names follow a proposed design that is not agreed. The pipeline doesn't publish
the number of households deferring or the totals paid and deferred. They need
the same disclosure checks as the tables first. Three means are zero
whatever the data: the national change under each swap, the change after
capitalisation (apart from tax on land outside the household figures) and the change in each phasing year. The report says so in
words and has no slot for them.

## Tables and disclosure

The report JSON is a presentation input. Published data will come from the
[shared disclosure layer](https://github.com/PolicyEngine/policyengine.py/blob/main/docs/disclosure.md).
The public v2 files are `results.csv` and `results.meta.json`. The upstream
release must pass the disclosure checks and public file validation. This
draft does not run those checks or convert the public files to report JSON.

Carry these top-level fields from the release metadata into the report JSON.

- `northern_ireland` selects the national area. `exclude` gives Great Britain
  (K03000001). The report shows the 18 Northern Ireland seats together
  below each ranking and marks them, the region and its groups “not modelled”.
  `replace_domestic_rates` gives the United Kingdom (K02000001). In both
  cases the ranking thresholds use UK-wide tenths including Northern Ireland.
  The historical macro name `resTabUK` denotes the national table.
- `disclosure` supplies `min_sources`, `max_top_share`, `min_rest_share`
  and `interval`. The last three are fractions. The illustrative JSON
  records the shared defaults. If the layer supplies its separate matrix
  threshold `min_n_eff`, the report prints it. Otherwise it describes the
  effective-sample requirement without assuming it equals the source count.

Keep the public `area_code` on constituency rows. When the run excludes Northern
Ireland, the generator recognises seat codes starting N05, region N92000002
and the stub's Northern Ireland region and group labels. Those rows take
nulls or explicit `not_modelled` cells. An estimate in them fails generation.

In [make_macros.py](make_macros.py), `TABLES` fixes the outcomes and their
order for each table. `COLUMNS` gives each outcome's unit and printed
heading. The deferral tables use the same column names and signs as the others, but
count cash in year one: `average_change` is the cash saving, so above zero means
the household pays less than before the swap, and `share_losing` is the share paying more.
The generator checks the input columns against these definitions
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

Reported and approximate cells carry the released estimate and its published
interval. An asterisk marks approximate figures. A withheld cell prints
only “withheld”. For areas outside the analysis use the report-only cell
`{"tier": "not_modelled"}`, which prints “not modelled”. Neither state
can carry an estimate or interval. A plain null within the modelled area
fails in non-illustrative results.
