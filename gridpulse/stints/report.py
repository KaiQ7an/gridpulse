"""Race pace & tyre degradation report for one race."""

import argparse
import platform
import subprocess

import fastf1

from gridpulse.pitwall.data import load_race
from gridpulse.season.circuits import season_degradation
from gridpulse.session import OUTPUT_DIR
from gridpulse.stints.pace import (
    DEFAULT_FUEL_EFFECT_S_PER_LAP,
    add_fuel_corrected_time,
    add_track_corrected_time,
    clean_race_laps,
    separate_track_evolution,
    stint_degradation,
)
from gridpulse.stints.plots import plot_degradation, plot_pace_by_driver, plot_season_degradation


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--year", type=int, default=2025)
    parser.add_argument("--event", default="Hungary", help="Event name, location or round number")
    parser.add_argument("--season", action="store_true", help="Compare tyre degradation across all saved races in --year")
    parser.add_argument("--top", type=int, default=10, help="Analyse the top N finishers")
    parser.add_argument(
        "--fuel-effect",
        type=float,
        default=DEFAULT_FUEL_EFFECT_S_PER_LAP,
        help="Seconds gained per lap from fuel burn (0 to disable)",
    )
    parser.add_argument("--no-track-evolution", action="store_true", help="Use fixed fuel correction only")
    parser.add_argument("--open", action="store_true", help="Open the charts when done (macOS)")


def run(args: argparse.Namespace) -> None:
    if getattr(args, "season", False):
        df = season_degradation(args.year)
        out_dir = OUTPUT_DIR / f"{args.year}_season_degradation"
        out_dir.mkdir(parents=True, exist_ok=True)
        csv_path = out_dir / "season_degradation.csv"
        png_path = out_dir / "season_degradation.png"
        df.to_csv(csv_path, index=False)
        measured = df[df["Identifiable"] & df["OverallWear"].notna()].sort_values("OverallWear", ascending=False)
        if not measured.empty:
            plot_season_degradation(measured, f"{args.year} Formula 1 season: tyre degradation by circuit", png_path)
        print(f"\n{args.year} season degradation: {len(measured)} of {len(df)} saved Grands Prix identifiable")
        if not measured.empty:
            cols = ["Round", "Location", "OverallWear", "SoftWear", "MediumWear", "HardWear", "TrackEvolution", "StopsPerFinisher"]
            print(measured[cols].round(3).to_string(index=False))
        print(f"\nSaved to {out_dir}")
        if args.open and platform.system() == "Darwin" and png_path.exists():
            subprocess.run(["open", str(png_path)], check=False)
        return

    event = int(args.event) if str(args.event).isdigit() else args.event

    print(f"Loading {args.year} {args.event} race (first run downloads data, later runs use the cache)...")
    round_number = event if isinstance(event, int) else int(fastf1.get_event(args.year, event)["RoundNumber"])
    race = load_race(args.year, round_number)  # F1's archive, or OpenF1 if the archive won't serve it
    name = race.name
    slug = name.lower().replace(" ", "_")

    all_clean = clean_race_laps(race.laps)
    evo_fit = separate_track_evolution(all_clean, fuel_effect=args.fuel_effect)

    finishers = race.finish_order[: args.top]
    laps = clean_race_laps(race.laps, finishers)
    laps = add_fuel_corrected_time(laps, race.total_laps, args.fuel_effect)
    if evo_fit.identifiable and not getattr(args, "no_track_evolution", False):
        laps = add_track_corrected_time(laps, evo_fit, race.total_laps)
        deg = stint_degradation(laps, time_col="LapTimeTrackCorr")
    else:
        deg = stint_degradation(laps)

    out_dir = OUTPUT_DIR / slug
    out_dir.mkdir(parents=True, exist_ok=True)
    charts = [out_dir / "pace_by_driver.png", out_dir / "stint_degradation.png"]
    laps.to_csv(out_dir / "clean_laps.csv", index=False)
    deg.to_csv(out_dir / "stint_degradation.csv", index=False)
    plot_pace_by_driver(laps, finishers, f"{name}: race pace of the top {len(finishers)}", charts[0])
    plot_degradation(deg, f"{name}: tyre degradation per stint", charts[1])

    print(f"\n{name}: {len(laps)} clean laps, {len(deg)} stints fitted")
    if evo_fit.identifiable:
        wear_summary = ", ".join(
            f"{c}: {evo_fit.compound_wear[c]:+.3f}±{evo_fit.compound_se[c]:.3f} s/lap"
            for c in ("SOFT", "MEDIUM", "HARD")
            if c in evo_fit.compound_wear
        )
        print(
            f"Same-lap decomposition ({evo_fit.overlapping_laps} mixed-age laps): "
            f"net trend {evo_fit.lap_trend:+.3f} s/lap (track evolution {evo_fit.track_evolution:+.3f}) | {wear_summary}"
        )
    print(deg.groupby("Compound")["DegPerLap"].describe()[["count", "mean", "min", "max"]].round(3))
    print(f"\nSaved to {out_dir}")

    if args.open and platform.system() == "Darwin":
        subprocess.run(["open", *map(str, charts)], check=False)
