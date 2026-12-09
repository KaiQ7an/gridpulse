"""Command-line entry point: `gridpulse <module> [options]`."""

import argparse

from gridpulse import checks, collector, snapshots
from gridpulse.onboard import report as onboard_report
from gridpulse.pitwall import serve as pitwall_serve
from gridpulse.radio import report as radio_report
from gridpulse.session import TimingUnavailable, enable_cache
from gridpulse.stints import report as stints_report
from gridpulse.undercut import backtest as pitwindow_backtest
from gridpulse.undercut import report as undercut_report


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="gridpulse", description="Race-engineering analysis of public F1 data.")
    modules = parser.add_subparsers(dest="module", required=True, metavar="module")

    stints = modules.add_parser("stints", help="Race pace and tyre degradation for one race")
    stints_report.add_arguments(stints)
    stints.set_defaults(run=stints_report.run)

    onboard = modules.add_parser("onboard", help="Compare two drivers' fastest laps (telemetry)")
    onboard_report.add_arguments(onboard)
    onboard.set_defaults(run=onboard_report.run)

    undercut = modules.add_parser("undercut", help="Pit stops, pit loss and undercut battles for one race")
    undercut_report.add_arguments(undercut)
    undercut.set_defaults(run=undercut_report.run)

    radio = modules.add_parser("radio", help="Team radio clips for a session, matched to laps")
    radio_report.add_arguments(radio)
    radio.set_defaults(run=radio_report.run)

    pitwall = modules.add_parser("pitwall", help="Race-day dashboard in the browser (replay any race)")
    pitwall_serve.add_arguments(pitwall)
    pitwall.set_defaults(run=pitwall_serve.run)

    collect = modules.add_parser("collect-live", help="Collect live timing into shared SQLite snapshots")
    collector.add_arguments(collect)
    collect.set_defaults(run=collector.run)

    pitwindow = modules.add_parser("pitwindow", help="Backtest the pit window model against the stops teams made")
    pitwindow_backtest.add_arguments(pitwindow)
    pitwindow.set_defaults(run=pitwindow_backtest.run)

    snapshot = modules.add_parser("snapshot", help="Save races and qualifying so the pit wall opens them offline")
    snapshots.add_arguments(snapshot)
    snapshot.set_defaults(run=snapshots.run)

    check = modules.add_parser("check", help="Check each replayed race's finish against the official result")
    checks.add_arguments(check)
    check.set_defaults(run=checks.run)

    args = parser.parse_args(argv)
    enable_cache()  # before any FastF1 call, or FastF1 starts a second cache of its own
    try:
        args.run(args)
    except TimingUnavailable as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
