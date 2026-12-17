"""Replay-safe team diagnostics and one-variable stop counterfactuals."""

from gridpulse.undercut.analysis import ordinary_stationary_times, plausible_lane_times


def crew_report(stops, entrants, lap):
    done = stops[stops.Lap < lap].copy()
    done["Team"] = done.Driver.map(entrants.set_index("Driver").Team)
    done = done.dropna(subset=["Team"])
    done["Stack"] = done.duplicated(["Team", "Lap"], keep=False)
    done["Places gained"] = done.PosBefore - done.PosAfter
    valid = done.Stationary.gt(0) & ordinary_stationary_times(done)
    done["Service"] = done.Stationary.where(valid)
    done["Slow"] = (done.Service > done.Service.median() + 1.0).astype(float).where(valid)
    solo = ~done.Stack & plausible_lane_times(done) & ~done.Neutralised
    reference = done.LaneTime.where(solo).groupby(done.Team).transform("median")
    done["Lane excess (s)"] = (done.LaneTime - reference).where(
        done.Stack & ~done.Neutralised & plausible_lane_times(done)
    )
    table = done.groupby("Team").agg(
        Timed=("Service", "count"),
        Median=("Service", "median"),
        P90=("Service", lambda x: x.quantile(0.9)),
        Spread=("Service", lambda x: x.quantile(0.75) - x.quantile(0.25)),
        Slow=("Slow", "mean"),
        StackStops=("Stack", "sum"),
    )
    return table.sort_values("Median").reset_index(), done


def faster_stops(done, battles, lap, saving):
    """Hold every other clock fixed, including the second car's strategy."""
    eligible = battles[(battles.RivalStopLap < lap) & (battles.GapBefore > 0)]
    result = eligible.merge(
        done[["Driver", "Lap", "Service"]], left_on=["FirstStop", "Lap"], right_on=["Driver", "Lap"]
    )
    result = result[result.Service > saving].copy()
    result["Revised gap (s)"] = result.GapAfter - saving
    result["Flips result"] = (result.GapAfter >= 0) & (result["Revised gap (s)"] < 0)
    return result[["Lap", "FirstStop", "Rival", "Service", "GapAfter", "Revised gap (s)", "Flips result"]]
