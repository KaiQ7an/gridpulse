"""Observable driving phases; no battery charge, ERS power or recovered energy is inferred."""

import numpy as np
import pandas as pd

PHASES = ["Full throttle", "Braking", "Lifted, no brake", "Partial / transition"]
COLUMNS = ["StartM", "EndM", "StartS", "EndS", "Seconds", "Phase", "StartSpeed", "EndSpeed"]


def driving_phases(telemetry: pd.DataFrame, max_gap: float = 1.0) -> pd.DataFrame:
    """Classify adjacent valid samples without bridging gaps or guessing missing controls.

    Both endpoints must agree for full throttle (>=98%), braking, or lifted/no
    brake (<=5%, >=100 km/h). Other valid intervals are transitions/partial throttle.
    Input order is retained so time resets and duplicate samples are rejected.
    """
    required = {"Time", "Distance", "Speed", "Throttle", "Brake"}
    if not required.issubset(telemetry.columns) or len(telemetry) < 2:
        return pd.DataFrame(columns=COLUMNS)
    if not np.isfinite(max_gap) or max_gap <= 0:
        raise ValueError("max_gap must be positive and finite")
    frame = telemetry.reset_index(drop=True).copy()
    frame["Time"] = pd.to_timedelta(frame["Time"], errors="coerce").dt.total_seconds()
    for col in ("Distance", "Speed", "Throttle"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    brake_ok = frame["Brake"].isin([True, False, 0, 1]) & frame["Brake"].notna()
    valid = (np.isfinite(frame[["Time", "Distance", "Speed", "Throttle"]]).all(axis=1)
             & frame["Distance"].ge(0) & frame["Throttle"].between(0, 100)
             & frame["Speed"].between(0, 400) & brake_ok)
    valid &= frame[["Time", "Distance", "Speed", "Throttle"]].notna().all(axis=1)
    valid = valid.fillna(False)
    rows = []
    for i in range(1, len(frame)):
        a, b = frame.iloc[i - 1], frame.iloc[i]
        dt = b.Time - a.Time
        if not (valid.iloc[i - 1] and valid.iloc[i]) or not 0 < dt <= max_gap or b.Distance <= a.Distance:
            continue
        if bool(a.Brake) and bool(b.Brake):
            phase = "Braking"
        elif not bool(a.Brake) and not bool(b.Brake) and min(a.Throttle, b.Throttle) >= 98:
            phase = "Full throttle"
        elif (not bool(a.Brake) and not bool(b.Brake) and max(a.Throttle, b.Throttle) <= 5
              and min(a.Speed, b.Speed) >= 100):
            phase = "Lifted, no brake"
        else:
            phase = "Partial / transition"
        rows.append({"StartM": a.Distance, "EndM": b.Distance, "StartS": a.Time, "EndS": b.Time,
                     "Seconds": dt, "Phase": phase, "StartSpeed": a.Speed, "EndSpeed": b.Speed})
    return pd.DataFrame(rows, columns=COLUMNS)


def speed_loss_windows(phases: pd.DataFrame, min_seconds: float = 1.0,
                       min_loss_kmh: float = 5.0) -> pd.DataFrame:
    """Report peak-to-end speed loss in full-throttle runs, without attributing a cause.

    A run may fluctuate between samples. Only its net loss is reported, rather
    than labelling each noisy speed change as ERS clipping.
    """
    columns = ["StartM", "EndM", "Seconds", "SpeedLossKmh"]
    runs, run = [], []

    def finish():
        if not run:
            return
        speeds = [run[0].StartSpeed, *(r.EndSpeed for r in run)]
        tail = run[int(np.argmax(speeds)):]
        if not tail:
            return
        seconds = sum(r.Seconds for r in tail)
        loss = tail[0].StartSpeed - tail[-1].EndSpeed
        if seconds >= min_seconds and loss >= min_loss_kmh:
            runs.append({"StartM": tail[0].StartM, "EndM": tail[-1].EndM,
                         "Seconds": seconds, "SpeedLossKmh": loss})

    for row in phases.itertuples():
        if row.Phase != "Full throttle":
            finish()
            run = []
            continue
        # Split a full-throttle run at an omitted/invalid sample interval.
        if run and (row.StartS != run[-1].EndS or row.StartM != run[-1].EndM):
            finish()
            run = []
        run.append(row)
    finish()
    return pd.DataFrame(runs, columns=columns)
