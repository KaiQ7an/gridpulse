"""Quality gates for spatial conclusions, without hiding usable control traces."""

import numpy as np
import pandas as pd


def comparison_issues(telemetry: pd.DataFrame) -> list[str]:
    if len(telemetry) < 2 or not {"Time", "Distance", "X", "Y"}.issubset(telemetry):
        return ["Too few samples or missing position channels"]
    time = telemetry.Time.dt.total_seconds().to_numpy() if pd.api.types.is_timedelta64_dtype(telemetry.Time) \
        else pd.to_numeric(telemetry.Time, errors="coerce").to_numpy()
    issues = []
    for channel in ("Speed", "Throttle", "Brake", "nGear"):
        if channel not in telemetry or telemetry[channel].isna().any():
            issues.append(f"Missing {channel} samples")
    differences = np.diff(time)
    if not np.isfinite(time).all() or (differences <= 0).any():
        issues.append("Invalid or repeated timestamps")
    if (differences > 1).any():
        issues.append(f"Sampling gap up to {differences.max():.2f} s")
    if not np.isfinite(telemetry[["X", "Y", "Distance"]].to_numpy(float)).all():
        issues.append("Missing or unsynchronised position samples")
    if "PositionOffsetS" in telemetry and (telemetry.PositionOffsetS.dropna() > 0.5).any():
        issues.append("Position/car timestamp offset exceeds 0.5 s")
    return issues
