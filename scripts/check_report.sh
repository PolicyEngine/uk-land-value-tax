#!/usr/bin/env bash
# Content checks for the report, in the manner of uk-lvt-paper's check_paper.sh.
#
# Usage: check_report.sh [--pdf <built.pdf> [--final]] [<file.tex> ...]
#
# 1. Source guard (always): report/main.tex and report/sections/*.tex, or the
#    files given, hold no digit outside the allowlist, none of the words
#    grant, funder, budget, and no \input of an unguarded file. Figures belong
#    in report/results/macros.tex. The rules are in scripts/report_guard.py.
# 2. With --pdf: the built PDF has no unresolved reference ("??").
# 3. With --pdf and --final: the PDF also has no "TBD" placeholder, no
#    "TODO:" or "OPEN:" note, no "Illustrative data" banner and no "Figure
#    pending" box, and the source has no \todo left. Use this before release.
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
      sed -n '2,13p' "$0"; exit 0 ;;
    *)
      files+=("$1"); shift ;;
  esac
done

if [ "$final" -eq 1 ] && [ -z "$pdf" ]; then
  echo "FAIL: --final checks the built PDF: give --pdf <built.pdf> as well"; exit 2
fi

final_flag=()
if [ "$final" -eq 1 ]; then final_flag=(--final); fi

fail=0

if ! "$python" "$root/scripts/report_guard.py" ${final_flag[@]+"${final_flag[@]}"} ${files[@]+"${files[@]}"}; then
  fail=1
fi

if [ -n "$pdf" ]; then
  if [ ! -f "$pdf" ]; then
    echo "FAIL: no PDF at $pdf"; exit 1
  fi
  if ! text=$(pdftotext "$pdf" -); then
    echo "FAIL: pdftotext could not read $pdf"; exit 1
  fi
  if ! printf '%s\n' "$text" | "$python" "$root/scripts/report_guard.py" --pdf-text - ${final_flag[@]+"${final_flag[@]}"}; then
    fail=1
  fi
fi

exit "$fail"
