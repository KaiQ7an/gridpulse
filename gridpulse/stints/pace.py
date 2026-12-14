"""Race pace and tyre degradation from lap-level timing data.

The idea: a lap time is mostly "car + driver pace", plus a penalty that grows
as the tyre wears, minus a bonus as the car gets lighter from burning fuel.
If we keep only representative green-flag laps and correct for fuel, the
slope of lap time against tyre age within a stint is the degradation rate.
"""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

# Rule of thumb: ~1.6-1.8 kg of fuel per lap at ~0.03-0.035 s/kg.
# It's an approximation, but without it a light car hides tyre wear.
DEFAULT_FUEL_EFFECT_S_PER_LAP = 0.06

MIN_LAPS_FOR_FIT = 5
DRY_COMPOUNDS = ("SOFT", "MEDIUM", "HARD")
MIN_AGE_LEVERAGE = 4.0  # minimum orthogonal tyre-age leverage (age-laps) to block collinear/single-stint fits
MAX_WEAR_SE = 0.030  # maximum OLS standard error (s/lap) for an identifiable compound wear rate
MIN_OVERLAPPING_LAPS = 5  # race laps with >=2 clean cars at >=3 laps tyre-age spread


def plausible(laps: pd.DataFrame, floor: float = 0.85) -> pd.DataFrame:
    """Drop lap times too quick to be real (data glitches, e.g. a 55 s lap where 1:18 is normal)."""
    times = laps["LapTime"]
    seconds = times.dt.total_seconds() if pd.api.types.is_timedelta64_dtype(times) else times
    return laps[~(seconds < floor * seconds.median())]


def clean_race_laps(laps, drivers: list[str] | None = None) -> pd.DataFrame:
    """Return representative race laps as a tidy DataFrame.

    `laps` is a FastF1 session, its laps, or any DataFrame with the same
    columns (so OpenF1 data works too). Drops lap 1, in/out laps, laps under
    yellow/SC/VSC/red flag, laps flagged as inaccurate, and slow outliers
    (>107% of each driver's best).
    """
    laps = pd.DataFrame(getattr(laps, "laps", laps))
    if drivers:
        laps = laps[laps["Driver"].isin(drivers)]

    laps = laps[
        laps["PitInTime"].isna()
        & laps["PitOutTime"].isna()
        & (laps["TrackStatus"].astype(str) == "1")  # green flag for the whole lap
        & (laps["IsAccurate"] == True)  # noqa: E712 (column may hold NaN)
        & (laps["LapNumber"] > 1)
    ].dropna(subset=["Stint"])
    laps = plausible(laps.dropna(subset=["LapTime"]))

    df = pd.DataFrame(
        {
            "Driver": laps["Driver"],
            "Team": laps["Team"],
            "LapNumber": laps["LapNumber"].astype(int),
            "Stint": laps["Stint"].astype(int),
            "Compound": laps["Compound"].fillna("UNKNOWN"),
            "TyreLife": laps["TyreLife"],
            "LapTime": laps["LapTime"].dt.total_seconds(),
        }
    ).dropna(subset=["LapTime", "TyreLife"])

    best = df.groupby("Driver")["LapTime"].transform("min")
    return df[df["LapTime"] <= best * 1.07].reset_index(drop=True)


def add_fuel_corrected_time(
    laps: pd.DataFrame,
    total_laps: int,
    fuel_effect: float = DEFAULT_FUEL_EFFECT_S_PER_LAP,
) -> pd.DataFrame:
    """Add LapTimeFuelCorr: lap time as if every lap carried end-of-race fuel."""
    laps = laps.copy()
    laps_remaining = total_laps - laps["LapNumber"]
    laps["LapTimeFuelCorr"] = laps["LapTime"] - laps_remaining * fuel_effect
    return laps


def add_trend_corrected_time(
    laps: pd.DataFrame,
    total_laps: int,
    trend: float,
) -> pd.DataFrame:
    """Adjust lap times by a field-fitted lap-number trend (negative = faster as fuel burns and track rubbers in)."""
    laps = laps.copy()
    laps_remaining = total_laps - laps["LapNumber"]
    laps["LapTimeTrendCorr"] = laps["LapTime"] + laps_remaining * trend
    return laps


@dataclass(frozen=True)
class TrackEvolutionFit:
    """Unregularized same-lap decomposition of track/fuel state vs pure tyre wear."""

    identifiable: bool
    lap_trend: float  # s/lap across race laps (negative = field gets quicker from fuel burn + track evolution)
    track_evolution: float  # s/lap beyond standard fuel burn (lap_trend + fuel_effect; negative = rubbering in)
    fuel_effect: float = DEFAULT_FUEL_EFFECT_S_PER_LAP
    compound_wear: dict[str, float] = field(default_factory=dict)  # identifiable compound -> s/lap of tyre age
    compound_se: dict[str, float] = field(default_factory=dict)  # compound -> OLS SE (s/lap)
    compound_leverage: dict[str, float] = field(default_factory=dict)  # compound -> orthogonal age-laps norm
    compound_samples: dict[str, int] = field(default_factory=dict)  # compound -> retained clean laps
    lap_effects: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))  # LapNumber -> field state (s)
    lap_car_counts: pd.Series = field(default_factory=lambda: pd.Series(dtype=int))  # LapNumber -> clean cars
    overlapping_laps: int = 0  # race laps with >=2 clean cars at >=3 laps tyre-age spread
    noise_sd: float = float("nan")
    cv_rmse_separated: float | None = None
    cv_rmse_fuel_only: float | None = None
    reason: str = ""


def _build_same_lap_design(
    dry: pd.DataFrame,
    laps_u: list[int],
    drivers: list[str],
    compounds: list[str],
) -> tuple[np.ndarray, int]:
    """Design matrix: exact per-lap fixed effects tau_L, driver pace offsets, compound offsets, wear slopes."""
    cols: list[np.ndarray] = []
    lap_arr = dry["LapNumber"].to_numpy(int)
    drv_arr = dry["Driver"].to_numpy()
    cmp_arr = dry["Compound"].to_numpy()
    age_arr = dry["TyreLife"].to_numpy(float)

    for lap_num in laps_u:
        cols.append((lap_arr == lap_num).astype(float))
    for drv in drivers[1:]:
        cols.append((drv_arr == drv).astype(float))
    for cmp_name in compounds[1:]:
        cols.append((cmp_arr == cmp_name).astype(float))
    n_nuisance = len(cols)
    for cmp_name in compounds:
        cols.append(age_arr * (cmp_arr == cmp_name))
    return np.column_stack(cols), n_nuisance


def separate_track_evolution(
    clean_laps: pd.DataFrame,
    *,
    fuel_effect: float = DEFAULT_FUEL_EFFECT_S_PER_LAP,
    validate: bool = False,
) -> TrackEvolutionFit:
    """Separate track evolution from tyre wear by comparing drivers on different tyre ages in the same laps.

    Fits an unregularized fixed-effects linear model on clean dry laps:
        LapTime(d, L) = tau_L + alpha_d + delta_c + beta_c * TyreLife(d, L) + eps
    where `tau_L` absorbs the exact per-lap fuel load and non-linear track grip state on lap `L`,
    so `beta_c` is identified strictly from cars running different tyre ages on overlapping laps.
    """
    empty_fit = TrackEvolutionFit(
        identifiable=False,
        lap_trend=-fuel_effect,
        track_evolution=0.0,
        fuel_effect=fuel_effect,
    )
    if clean_laps is None or clean_laps.empty:
        return TrackEvolutionFit(**{**empty_fit.__dict__, "reason": "No clean laps available"})

    required = {"Driver", "LapNumber", "Compound", "TyreLife", "LapTime"}
    if not required <= set(clean_laps.columns):
        return TrackEvolutionFit(**{**empty_fit.__dict__, "reason": "Missing required lap columns"})

    dry = clean_laps[clean_laps["Compound"].isin(DRY_COMPOUNDS)].dropna(
        subset=["Driver", "LapNumber", "Compound", "TyreLife", "LapTime"]
    ).copy()
    if len(dry) < 12 or dry["Driver"].nunique() < 2:
        return TrackEvolutionFit(**{**empty_fit.__dict__, "reason": "Need at least two dry-tyre drivers"})

    dry["LapNumber"] = dry["LapNumber"].astype(int)
    dry["TyreLife"] = dry["TyreLife"].astype(float)
    dry["LapTime"] = (
        dry["LapTime"].dt.total_seconds()
        if pd.api.types.is_timedelta64_dtype(dry["LapTime"])
        else dry["LapTime"].astype(float)
    )

    age_span_by_lap = dry.groupby("LapNumber")["TyreLife"].agg(lambda s: float(s.max() - s.min()) if len(s) >= 2 else 0.0)
    overlapping_laps = int((age_span_by_lap >= 3.0).sum())
    if overlapping_laps < MIN_OVERLAPPING_LAPS:
        return TrackEvolutionFit(
            **{
                **empty_fit.__dict__,
                "overlapping_laps": overlapping_laps,
                "reason": "Insufficient same-lap tyre-age spread across cars",
            }
        )

    laps_u = sorted(dry["LapNumber"].unique().tolist())
    drivers = sorted(dry["Driver"].unique().tolist())
    compounds = [c for c in DRY_COMPOUNDS if c in set(dry["Compound"])]
    design, n_nuis = _build_same_lap_design(dry, laps_u, drivers, compounds)
    y = dry["LapTime"].to_numpy(float)

    beta, *_ = np.linalg.lstsq(design, y, rcond=None)
    res = y - design @ beta
    mad = 1.4826 * float(np.median(np.abs(res - np.median(res))))
    spread = max(mad, 0.15)
    keep = np.abs(res) <= 3.0 * spread
    if int(keep.sum()) >= len(drivers) + len(laps_u) // 2 and not bool(keep.all()):
        dry = dry.loc[keep].reset_index(drop=True)
        laps_u = sorted(dry["LapNumber"].unique().tolist())
        drivers = sorted(dry["Driver"].unique().tolist())
        compounds = [c for c in DRY_COMPOUNDS if c in set(dry["Compound"])]
        design, n_nuis = _build_same_lap_design(dry, laps_u, drivers, compounds)
        y = dry["LapTime"].to_numpy(float)
        beta, *_ = np.linalg.lstsq(design, y, rcond=None)
        res = y - design @ beta

    dof = max(1, len(y) - np.linalg.matrix_rank(design))
    mad_sd = 1.4826 * float(np.median(np.abs(res - np.median(res))))
    dof_sd = float(np.sqrt(float(res @ res) / dof)) if dof >= 8 else mad_sd
    noise_sd = max(0.05, mad_sd, min(dof_sd, max(mad_sd * 1.5, 0.12)))

    age_span_after = dry.groupby("LapNumber")["TyreLife"].agg(lambda s: float(s.max() - s.min()) if len(s) >= 2 else 0.0)
    overlapping_laps = int((age_span_after >= 3.0).sum())
    counts_by_cmp = dry["Compound"].value_counts()

    wear: dict[str, float] = {}
    wear_se: dict[str, float] = {}
    leverage: dict[str, float] = {}
    samples: dict[str, int] = {c: int(counts_by_cmp.get(c, 0)) for c in compounds}

    for j, cmp_name in enumerate(compounds):
        col_idx = n_nuis + j
        other = np.delete(design, col_idx, axis=1)
        sig = design[:, col_idx]
        orth = sig - other @ np.linalg.lstsq(other, sig, rcond=None)[0]
        lev = float(np.linalg.norm(orth))
        se = noise_sd / lev if lev > 1e-6 else float("inf")
        leverage[cmp_name] = round(lev, 2)
        wear_se[cmp_name] = round(se, 4) if np.isfinite(se) else float("inf")
        slope_val = float(beta[col_idx])
        if (
            lev >= MIN_AGE_LEVERAGE
            and se <= MAX_WEAR_SE
            and samples[cmp_name] >= MIN_LAPS_FOR_FIT
            and -0.05 <= slope_val <= 0.45
        ):
            wear[cmp_name] = round(slope_val, 4)

    if not wear or overlapping_laps < MIN_OVERLAPPING_LAPS:
        return TrackEvolutionFit(
            identifiable=False,
            lap_trend=-fuel_effect,
            track_evolution=0.0,
            fuel_effect=fuel_effect,
            compound_se=wear_se,
            compound_leverage=leverage,
            compound_samples=samples,
            overlapping_laps=overlapping_laps,
            noise_sd=round(noise_sd, 4),
            reason="Same-lap tyre-age leverage too weak to separate wear from track evolution",
        )

    # Re-extract per-lap field state tau_L using identifiable compound wear slopes so minor unidentifiable
    # compounds (e.g. a single 2-lap glory stint) cannot distort the lap-state trajectory.
    car_counts = dry.groupby("LapNumber")["Driver"].nunique()
    tau_raw = pd.Series(beta[: len(laps_u)], index=laps_u, dtype=float)
    valid_laps = [lap_n for lap_n in laps_u if car_counts.get(lap_n, 0) >= 2]
    if len(valid_laps) < 4:
        valid_laps = laps_u

    lap_x = np.asarray(valid_laps, dtype=float)
    lap_y = tau_raw.loc[valid_laps].to_numpy(float)
    weights = np.sqrt(np.maximum(1.0, car_counts.reindex(valid_laps, fill_value=1).to_numpy(float)))
    lap_trend, trend_intercept = np.polyfit(lap_x, lap_y, 1, w=weights)
    lap_trend = float(lap_trend)
    ref_lap = float(max(laps_u))
    ref_val = float(trend_intercept + lap_trend * ref_lap)
    # Relative to the end of the observed window (0 s at ref_lap; positive earlier = heavier fuel / greener track).
    lap_effects = (tau_raw - ref_val).rename("TrackFuelState")

    cv_sep, cv_fuel = (None, None)
    if validate:
        cv_sep, cv_fuel = _cross_validate_track_evolution(dry, fuel_effect=fuel_effect)

    return TrackEvolutionFit(
        identifiable=True,
        lap_trend=round(lap_trend, 4),
        track_evolution=round(lap_trend + fuel_effect, 4),
        fuel_effect=fuel_effect,
        compound_wear=wear,
        compound_se=wear_se,
        compound_leverage=leverage,
        compound_samples=samples,
        lap_effects=lap_effects,
        lap_car_counts=car_counts,
        overlapping_laps=overlapping_laps,
        noise_sd=round(noise_sd, 4),
        cv_rmse_separated=cv_sep,
        cv_rmse_fuel_only=cv_fuel,
    )


def _cross_validate_track_evolution(
    dry: pd.DataFrame,
    *,
    fuel_effect: float = DEFAULT_FUEL_EFFECT_S_PER_LAP,
) -> tuple[float | None, float | None]:
    """Leave-one-driver-out within-stint pace evolution error: separated model vs fuel-only baseline."""
    sq_sep: list[float] = []
    sq_fuel: list[float] = []
    for held_out in sorted(dry["Driver"].unique()):
        train = dry[dry["Driver"] != held_out]
        test = dry[dry["Driver"] == held_out]
        if len(test) < MIN_LAPS_FOR_FIT or train["Driver"].nunique() < 2:
            continue
        fit = separate_track_evolution(train, fuel_effect=fuel_effect, validate=False)
        if not fit.identifiable:
            continue
        # Fuel-only baseline estimates average compound wear on `train` after fixed fuel correction.
        max_lap = int(dry["LapNumber"].max())
        train_fuel = add_fuel_corrected_time(train, max_lap, fuel_effect)
        fuel_deg = stint_degradation(train_fuel, time_col="LapTimeFuelCorr")
        fuel_wear_by_cmp = (
            fuel_deg.groupby("Compound")["DegPerLap"].median().to_dict() if not fuel_deg.empty else {}
        )
        for _, stint_df in test.groupby("Stint"):
            if len(stint_df) < 4:
                continue
            cmp_name = str(stint_df["Compound"].mode().iloc[0])
            if cmp_name not in fit.compound_wear or cmp_name not in fuel_wear_by_cmp:
                continue
            laps_s = stint_df["LapNumber"].to_numpy(int)
            ages_s = stint_df["TyreLife"].to_numpy(float)
            y_s = stint_df["LapTime"].to_numpy(float)
            y_centered = y_s - y_s.mean()

            # Out-of-sample separated prediction (per-lap field state where >=2 training cars ran, else linear trend).
            tau_pred = np.array(
                [
                    float(fit.lap_effects.loc[ln])
                    if (ln in fit.lap_effects.index and fit.lap_car_counts.get(ln, 0) >= 2)
                    else float((ln - max(fit.lap_effects.index)) * fit.lap_trend)
                    for ln in laps_s
                ]
            )
            pred_sep = tau_pred + fit.compound_wear[cmp_name] * ages_s
            pred_sep -= pred_sep.mean()

            pred_fuel = -fuel_effect * laps_s + float(fuel_wear_by_cmp[cmp_name]) * ages_s
            pred_fuel -= pred_fuel.mean()

            sq_sep.extend((y_centered - pred_sep) ** 2)
            sq_fuel.extend((y_centered - pred_fuel) ** 2)
    if len(sq_sep) < 8:
        return None, None
    return round(float(np.sqrt(np.mean(sq_sep))), 4), round(float(np.sqrt(np.mean(sq_fuel))), 4)


def add_track_corrected_time(
    laps: pd.DataFrame,
    fit: TrackEvolutionFit,
    total_laps: int,
) -> pd.DataFrame:
    """Add `LapTimeTrackCorr`: lap time adjusted to `total_laps` using the same-lap track + fuel fit.

    Uses exact multi-car per-lap state `tau_L` where >=3 clean dry cars observed that lap (capturing
    non-linear early-race green-track rubbering-in), and smoothly falls back to `fit.lap_trend` elsewhere.
    """
    out = laps.copy()
    if not fit.identifiable or fit.lap_effects.empty:
        return add_trend_corrected_time(out, total_laps, fit.lap_trend).rename(
            columns={"LapTimeTrendCorr": "LapTimeTrackCorr"}
        )

    ref_observed_lap = float(max(fit.lap_effects.index))
    end_shift = (float(total_laps) - ref_observed_lap) * fit.lap_trend
    offsets = []
    for ln in out["LapNumber"].astype(int):
        if ln in fit.lap_effects.index and int(fit.lap_car_counts.get(ln, 0)) >= 2:
            state_vs_end = float(fit.lap_effects.loc[ln]) - end_shift
        else:
            state_vs_end = (float(ln) - float(total_laps)) * fit.lap_trend
        offsets.append(state_vs_end)
    sec = (
        out["LapTime"].dt.total_seconds()
        if pd.api.types.is_timedelta64_dtype(out["LapTime"])
        else out["LapTime"].astype(float)
    )
    out["LapTimeTrackCorr"] = sec - np.asarray(offsets, dtype=float)
    return out


def stint_degradation(laps: pd.DataFrame, time_col: str = "LapTimeFuelCorr") -> pd.DataFrame:
    """Fit a straight line of lap time vs tyre age for every stint.

    DegPerLap is the slope (seconds lost per lap of tyre age). Stints with
    fewer than MIN_LAPS_FOR_FIT clean laps are skipped as too noisy.
    """
    rows = []
    for (driver, stint), g in laps.groupby(["Driver", "Stint"]):
        if len(g) < MIN_LAPS_FOR_FIT:
            continue
        slope, intercept = np.polyfit(g["TyreLife"], g[time_col], 1)
        rows.append(
            {
                "Driver": driver,
                "Team": g["Team"].iloc[0],
                "Stint": stint,
                "Compound": g["Compound"].mode().iloc[0],
                "StartLap": int(g["LapNumber"].min()),
                "EndLap": int(g["LapNumber"].max()),
                "CleanLaps": len(g),
                "MedianLapTime": round(g["LapTime"].median(), 3),
                "DegPerLap": round(slope, 3),
            }
        )
    return pd.DataFrame(rows, columns=["Driver", "Team", "Stint", "Compound", "StartLap", "EndLap", "CleanLaps",
                                       "MedianLapTime", "DegPerLap"])
