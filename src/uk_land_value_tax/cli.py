from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .pipeline import (
    DEFAULT_DASHBOARD_OUTPUT_PATH,
    DEFAULT_OUTPUT_PATH,
    DEFAULT_YEAR,
    generate_results_file,
)
from .simulate import DEFAULT_NORTHERN_IRELAND, NORTHERN_IRELAND_OPTIONS
from .swap import DEFAULT_LAND_VARIABLE, LVT_RATE_PARAMETERS, SCENARIOS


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
            "Build the internal constituency, region and UK tables from a "
            "pinned Microcosm UK release (writes only to .internal/)."
        ),
        description=(
            "Verify the pinned release, run the baseline and revenue-neutral "
            "reform, and write the internal table to a "
            ".internal/ folder. Writes no published file."
        ),
    )
    publication = subparsers.add_parser(
        "publish", help="Check and publish both constituency swaps together."
    )
    for command in (constituencies, publication):
        command.add_argument("--manifest", type=Path, required=True)
        command.add_argument("--data-dir", type=Path, required=True)
        command.add_argument("--year", type=int, default=argparse.SUPPRESS)
        command.add_argument(
            "--northern-ireland", choices=NORTHERN_IRELAND_OPTIONS,
            default=DEFAULT_NORTHERN_IRELAND,
        )
        command.add_argument(
            "--land-variable", choices=sorted(LVT_RATE_PARAMETERS),
            default=DEFAULT_LAND_VARIABLE,
        )
    constituencies.add_argument(
        "--scenario", choices=sorted(SCENARIOS), default="A",
        help="A replaces council tax. B also replaces residential stamp duty land tax.",
    )
    constituencies.add_argument(
        "--output-dir", type=Path, default=Path(".internal/constituency"),
        help="Write the internal table inside .internal/.",
    )
    publication.add_argument("--output-dir", required=True, type=Path)
    publication.add_argument("--prior-public", type=Path, help="Earlier results.csv on these records.")
    publication.add_argument("--audit-dir", type=Path, help="Private directory outside git.")
    publication.add_argument(
        "--transition-params", type=Path, metavar="DIR",
        help="Include the transition designs from the JSON files in this directory.",
    )
    publication.add_argument("--confirm-public", action="store_true")
    return parser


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
        )
    except (ValueError, ReleaseVerificationError, NotImplementedError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(f"Internal table written to {paths['table']}")
    print("Use publish to create public results from both scenarios.")
    return 0


def run_publish(args: argparse.Namespace) -> int:
    from . import constituency_pipeline, release
    from .simulate import simulate_scenarios

    try:
        manifest = release.load_manifest(args.manifest)
        if not manifest.illustrative and not args.confirm_public:
            raise ValueError("Real results require --confirm-public")
        verified = release.verify(manifest, args.data_dir, version_lookup=release.installed_version)
        from .publish import publish
        from .transition_publish import load_transition_params

        designs = load_transition_params(args.transition_params) if args.transition_params else None
        names = constituency_pipeline.load_constituency_names(verified)
        results = simulate_scenarios(
            verified, tuple(SCENARIOS.values()), year=args.year,
            engine=constituency_pipeline.default_engine(), land_variable=args.land_variable,
            northern_ireland=args.northern_ireland,
        )
        paths = publish(
            results, manifest, year=args.year, constituency_names=names,
            output_dir=args.output_dir, prior_public=args.prior_public,
            audit_dir=args.audit_dir, confirm_public=args.confirm_public,
            transition_params=designs,
        )
    except (ValueError, RuntimeError, OSError, ImportError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(f"Validated {paths['results']} and wrote {paths['meta']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "publish":
        return run_publish(args)
    if args.command == "constituencies":
        return run_constituencies(args)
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
