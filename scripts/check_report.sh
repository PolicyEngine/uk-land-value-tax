#!/usr/bin/env bash
# Content checks for the report, in the manner of uk-lvt-paper's check_paper.sh.
#
# Usage: check_report.sh [--pdf <built.pdf>] [--final] [<section.tex> ...]
#
# 1. Source guard (always): report/sections/*.tex, or the files given, hold no
#    digit outside the allowlist and none of the words grant, funder, budget.
#    Figures belong in report/results/macros.tex. The rules are in
#    scripts/report_guard.py.
# 2. With --pdf: the built PDF has no unresolved reference ("??").
# 3. With --pdf and --final: the PDF also has no "TBD" placeholder, no open
#    "OPEN:" note and no "Illustrative data" banner. Use this before release.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python="${PYTHON:-python3}"

pdf=""
final=0
files=()
while [ "$#" -gt 0 ]; do
  case "$1" in
    --pdf)
      [ "$#" -ge 2 ] || { echo "FAIL: --pdf needs a path"; exit 2; }
      pdf="$2"; shift 2 ;;
    --final)
      final=1; shift ;;
    -h|--help)
      sed -n '2,15p' "$0"; exit 0 ;;
    *)
      files+=("$1"); shift ;;
  esac
done

fail=0

if ! "$python" "$root/scripts/report_guard.py" ${files[@]+"${files[@]}"}; then
  fail=1
fi

if [ -n "$pdf" ]; then
  if [ ! -f "$pdf" ]; then
    echo "FAIL: no PDF at $pdf"; exit 1
  fi
  text=$(pdftotext "$pdf" -)
  if grep -q "??" <<<"$text"; then
    echo "FAIL: built PDF contains '??' (unresolved reference)"; fail=1
  fi
  if [ "$final" -eq 1 ]; then
    for pat in "TBD" "OPEN:" "Illustrative data"; do
      if grep -q "$pat" <<<"$text"; then
        echo "FAIL: built PDF still contains '$pat'"; fail=1
      fi
    done
  fi
  if [ "$fail" -eq 0 ]; then
    echo "OK: report PDF checks passed ($pdf)"
  fi
fi

exit "$fail"
