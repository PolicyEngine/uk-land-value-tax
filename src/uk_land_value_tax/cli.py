from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .land_pattern import DEFAULT_LAND_PATTERN, LAND_PATTERNS
from .pipeline import (
    DEFAULT_DASHBOARD_OUTPUT_PATH,
    DEFAULT_OUTPUT_PATH,
    DEFAULT_YEAR,
    generate_results_file,
)
from .sdlt import DEFAULT_SDLT_METHOD, SDLT_METHODS
from .simulate import DEFAULT_NORTHERN_IRELAND, NORTHERN_IRELAND_OPTIONS
from .swap import DEFAULT_LAND_VARIABLE, LVT_RATE_PARAMETERS, SCENARIOS


def _add_sdlt_method(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--sdlt-method", choices=SDLT_METHODS, default=DEFAULT_SDLT_METHOD,
        help=(
            "How scenario B measures stamp duty on main homes. annualised charges each "
            "owner the tax on their home times their yearly chance of buying it. drawn "
            "charges the households marked as this year's buyers the whole tax."
        ),
    )
    parser.add_argument(
        "--allow-sdlt-gap", action="store_true",
        help="Accept annualised stamp duty far above or below the drawn total.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate dashboard-ready land value tax results."
    )
    parser.add_argument("--year", type=int, default=DEFAULT_YEAR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument(
        "--sync-dashboard",
        action="store_true",
        help="Copy the generated JSON into dashboard/public/data/lvt_results.json as well.",
    )
    parser.add_argument(
        "--dashboard-output",
        type=Path,
        default=DEFAULT_DASHBOARD_OUTPUT_PATH,
    )
    parser.add_argument(
        "--uk-data-root",
        type=Path,
        help="Optional path to a local policyengine-uk-data checkout.",
    )
    subparsers = parser.add_subparsers(dest="command")
    constituencies = subparsers.add_parser(
        "constituencies",
        help=(
            "Build the internal constituency, region and national tables from a "
            "pinned Microcosm UK release (writes only to .internal/)."
        ),
        description=(
            "Verify the pinned release, run the baseline and revenue-neutral "
            "reform, and write the internal table to a "
            ".internal/ folder. Writes no published file."
        ),
    )
    constituencies.add_argument("--manifest", type=Path, required=True)
    constituencies.add_argument("--data-dir", type=Path, required=True)
    constituencies.add_argument("--year", type=int, default=argparse.SUPPRESS)
    constituencies.add_argument(
        "--northern-ireland", choices=NORTHERN_IRELAND_OPTIONS,
        default=DEFAULT_NORTHERN_IRELAND,
    )
    constituencies.add_argument(
        "--land-variable", choices=sorted(LVT_RATE_PARAMETERS),
        default=DEFAULT_LAND_VARIABLE,
    )
    constituencies.add_argument(
        "--home-land-factor", type=float, default=1.0,
        help=(
            "Scale land under property, not separately owned or company land. "
            "0.933 approximates route (b) of the national land level."
        ),
    )
    constituencies.add_argument(
        "--scenario", choices=sorted(SCENARIOS), default="A",
        help="A replaces council tax. B also replaces residential stamp duty land tax.",
    )
    _add_sdlt_method(constituencies)
    constituencies.add_argument(
        "--output-dir", type=Path, default=Path(".internal/constituency"),
        help="Write the internal table inside .internal/.",
    )

    _add_publish_options(subparsers.add_parser(
        "publish",
        help="Run both swaps and write the public table through policyengine's disclosure checks.",
    ))
    _add_publish_options(subparsers.add_parser(
        "preflight",
        help="List everything that would stop publish, without running the model.",
        description=(
            "Takes publish's options. Writes nothing, and exits with 2 if it finds a problem."
        ),
    ))
    return parser


def _add_publish_options(publish: argparse.ArgumentParser) -> None:
    publish.add_argument("--manifest", type=Path, required=True)
    publish.add_argument("--data-dir", type=Path, required=True)
    publish.add_argument("--year", type=int, default=argparse.SUPPRESS)
    publish.add_argument(
        "--home-land-factor", type=float, default=1.0,
        help="Scale land under property. 0.933 gives route (b) of the national land level.",
    )
    publish.add_argument(
        "--land-pattern", choices=LAND_PATTERNS, default=DEFAULT_LAND_PATTERN,
        help=(
            "mhclg divides the land under main homes in England among local authorities as "
            "MHCLG's appraisal estimates would, and keeps its total. For the report's "
            "comparison only."
        ),
    )
    publish.add_argument(
        "--land-file", type=Path,
        help="Microcosm's la_land_shares.json, for --land-pattern mhclg.",
    )
    _add_sdlt_method(publish)
    publish.add_argument(
        "--output-dir", type=Path, required=True,
        help="Where to write results.csv and results.meta.json.",
    )
    publish.add_argument(
        "--transition-params", type=Path,
        help=(
            "Folder with the tax share deferral design: also writes the average cash saving in "
            "year one to transitions.csv, for the council tax swap."
        ),
    )
    publish.add_argument(
        "--internal-dir", type=Path, default=Path(".internal/constituency"),
        help="Where to write the private support counts, inside .internal/.",
    )
    publish.add_argument(
        "--confirm-public", action="store_true",
        help="Required for real data: confirms the table may be published.",
    )


def _publish_arguments(args: argparse.Namespace) -> dict:
    return {
        "year": args.year,
        "public_dir": args.output_dir,
        "internal_dir": args.internal_dir,
        "home_land_factor": args.home_land_factor,
        "land_pattern": args.land_pattern,
        "land_file": args.land_file,
        "sdlt_method": args.sdlt_method,
        "allow_sdlt_gap": args.allow_sdlt_gap,
        "confirm_public": args.confirm_public,
        "transition_params": args.transition_params,
    }


def run_preflight(args: argparse.Namespace) -> int:
    from .preflight import preflight

    report = preflight(args.manifest, args.data_dir, **_publish_arguments(args))
    for title, lines in (("Problems", report.problems), ("Warnings", report.warnings)):
        if lines:
            print(f"{title} ({len(lines)}):")
            print("\n".join(f"  - {line}" for line in lines))
    if report.problems:
        return 2
    print("Nothing found that would stop publish. Only a run can check the model's results.")
    return 0


def run_publish(args: argparse.Namespace) -> int:
    from .constituency_pipeline import publish
    from .release import ReleaseVerificationError

    try:
        paths = publish(args.manifest, args.data_dir, **_publish_arguments(args))
    except (ValueError, RuntimeError, ReleaseVerificationError, NotImplementedError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.land_pattern == DEFAULT_LAND_PATTERN:
        print(f"Public table written to {paths['results']}")
    else:
        print(f"Comparison table written to {paths['results']}")
        print(
            "Don't release this table. Subtracting it from the main run's gives the average land "
            "under main homes in an area, which no check has seen. Use it only to fill the report."
        )
    if "transitions" in paths:
        print(f"Deferral table written to {paths['transitions']}")
    print(f"Private support counts written to {paths['support']}")
    return 0


def run_constituencies(args: argparse.Namespace) -> int:
    from .constituency_pipeline import run
    from .release import ReleaseVerificationError

    try:
        paths = run(
            args.manifest,
            args.data_dir,
            scenario=args.scenario,
            year=args.year,
            output_dir=args.output_dir,
            land_variable=args.land_variable,
            northern_ireland=args.northern_ireland,
            home_land_factor=args.home_land_factor,
            sdlt_method=args.sdlt_method,
            allow_sdlt_gap=args.allow_sdlt_gap,
        )
    except (ValueError, ReleaseVerificationError, NotImplementedError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(f"Internal table written to {paths['table']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "constituencies":
        return run_constituencies(args)
    if args.command == "preflight":
        return run_preflight(args)
    if args.command == "publish":
        return run_publish(args)
    results = generate_results_file(
        year=args.year,
        output_path=args.output,
        sync_dashboard=args.sync_dashboard,
        dashboard_output_path=args.dashboard_output,
        uk_data_root=args.uk_data_root,
    )
    print(f"Results saved to {args.output}")
    if args.sync_dashboard:
        print(f"Dashboard data synced to {args.dashboard_output}")
    print(
        "Summary: "
        f"total land £{results['baseline']['total_land_tn']}tn, "
        f"budget-neutral LVT rate {results['council_tax_replacement']['required_lvt_rate_pct']}%"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
