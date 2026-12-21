#!/usr/bin/env bash
# Compile the report to report/build/main.pdf (gitignored). Missing figures
# are handled by \safefig; results come from results/macros.tex, which
# report/make_macros.py generates.
#
# REPORT_ENGINE picks the engine: latexmk, pdflatex or tectonic. By default the
# script uses latexmk if present, then pdflatex, then tectonic.
set -euo pipefail
cd "$(dirname "$0")"
outdir=build
mkdir -p "$outdir"

engine="${REPORT_ENGINE:-}"
if [ -z "$engine" ]; then
  for candidate in latexmk pdflatex tectonic; do
    if command -v "$candidate" >/dev/null 2>&1; then engine="$candidate"; break; fi
  done
fi

case "$engine" in
  latexmk)
    latexmk -pdf -interaction=nonstopmode -halt-on-error -outdir="$outdir" main.tex ;;
  pdflatex)
    pdflatex -interaction=nonstopmode -halt-on-error -output-directory="$outdir" main.tex
    pdflatex -interaction=nonstopmode -halt-on-error -output-directory="$outdir" main.tex ;;
  tectonic)
    tectonic --keep-logs --outdir "$outdir" main.tex ;;
  "")
    echo "No LaTeX engine found: install latexmk, pdflatex or tectonic." >&2; exit 1 ;;
  *)
    echo "Unknown REPORT_ENGINE '$engine' (expected latexmk, pdflatex or tectonic)." >&2; exit 1 ;;
esac

echo "Built $(pwd)/$outdir/main.pdf"
