"""One qualifying session as plain tables: the Q1/Q2/Q3 classification and every timed lap.

From F1's archive via FastF1, or from OpenF1 when the archive won't serve it (where deleted
laps come from race control's "TIME ... DELETED" messages).
"""

import hashlib
import json
from dataclasses import dataclass, field

import fastf1
import numpy as np
import pandas as pd

from gridpulse import snapshots
from gridpulse.session import TimingUnavailable, enable_cache, load_session, refused_recently, remember_refusal
from gridpulse.sources import openf1
from gridpulse.style import FALLBACK_TEAM_COLOR

SESSIONS = {"Q": "Qualifying", "SQ": "Sprint Qualifying"}
SHOOTOUT_YEARS = (2023,)  # sprint qualifying ran as the Sprint Shootout, FastF1 session "SS"
PARTS = ("Q1", "Q2", "Q3")


def session_name(year: int, kind: str) -> str:
    return "Sprint Shootout" if kind == "SQ" and year in SHOOTOUT_YEARS else SESSIONS[kind]


@dataclass
class QualiData:
    name: str  # "2026 Singapore Grand Prix"
    event_name: str
    session_name: str  # "Qualifying" or "Sprint Qualifying"
    year: int
    round_number: int
    location: str
    date: pd.Timestamp
    source: str
    results: pd.DataFrame  # Position, Driver, Team, Q1, Q2, Q3 (s), Out ("Q1", "Q2" or "")
    laps: pd.DataFrame  # Driver, LapNumber, LapTime, S1, S2, S3 (s), Minute (session time), Deleted, Compound
    team_colors: dict[str, str]
    phase_windows: list[dict] = field(default_factory=list)


def load_quali(year: int, round_number: int, kind: str = "Q") -> QualiData:
    """A qualifying (kind "Q") or sprint qualifying ("SQ") session, from a snapshot if there is one."""
    saved = snapshots.load_quali(year, round_number, kind)
    if saved is not None:
        return enrich_cached_phases(saved, kind)
    if snapshots.offline():
        raise TimingUnavailable(f"No saved copy of {year} round {round_number} {SESSIONS[kind]}, and GridPulse is "
                                "running offline.")
    return fetch_quali(year, round_number, kind)


def fetch_quali(year: int, round_number: int, kind: str = "Q") -> QualiData:
    """A qualifying session from the data sources (not a snapshot)."""
    key = f"{year}-{round_number}-{kind}"
    archive_error = TimingUnavailable(f"F1's live-timing archive refused {year} round {round_number} recently.")
    if not refused_recently(key):
        try:
            return _from_fastf1(year, round_number, kind)
        except TimingUnavailable as exc:
            archive_error = exc
            remember_refusal(key)
    try:
        return _from_openf1(year, round_number, kind)
    except openf1.OpenF1Error as exc:
        raise TimingUnavailable(f"{archive_error} OpenF1 couldn't provide it either: {exc}") from None



def phase_windows(events: pd.DataFrame) -> list[dict]:
    """Running intervals from status records; red-flag resumes stay in the same part."""
    if events.empty or not {"Minute", "Status"}.issubset(events):
        return []
    events = events.dropna(subset=["Minute"]).sort_values("Minute", kind="stable")
    windows, active, part, finished = [], None, 0, True
    for row in events.to_dict("records"):
        status = str(row["Status"]).upper().replace("SESSION ", "")
        minute = float(row["Minute"])
        explicit = row.get("Phase")
        if status == "STARTED":
            if active is not None:
                continue
            if pd.notna(explicit) and str(explicit) in {"1", "2", "3", "1.0", "2.0", "3.0"}:
                part = int(explicit)
            elif finished:
                part += 1
            if not 1 <= part <= 3:
                continue
            active, finished = minute, False
        elif status in {"ABORTED", "FINISHED", "ENDED"}:
            if active is not None and minute > active:
                windows.append({"part": f"Q{part}", "start": active, "end": minute})
            active = None
            finished = status in {"FINISHED", "ENDED"}
    return windows


def _control_phases(records: list[dict], origin) -> list[dict]:
    rc = pd.DataFrame(records)
    if rc.empty or not {"date", "message"}.issubset(rc):
        return []
    t0 = pd.Timestamp(origin)
    t0 = t0.tz_localize("UTC") if t0.tzinfo is None else t0.tz_convert("UTC")
    return phase_windows(pd.DataFrame({
        "Minute": (pd.to_datetime(rc["date"], utc=True, format="ISO8601", errors="coerce") - t0).dt.total_seconds() / 60,
        "Status": rc["message"], "Phase": rc.get("qualifying_phase", pd.Series(index=rc.index, dtype=float)),
    }))


def _label_parts(laps: pd.DataFrame, windows: list[dict]) -> pd.DataFrame:
    out = laps.copy()
    if "Part" not in out:
        out["Part"] = None
    if not windows or not {"Minute", "LapTime"}.issubset(out):
        return out
    starts = out["Minute"] - out["LapTime"] / 60
    for window in windows:
        out.loc[(starts >= window["start"] - 1e-6) & (starts < window["end"]), "Part"] = window["part"]
    return out


def enrich_cached_phases(q: QualiData, kind: str) -> QualiData:
    """Upgrade older snapshots from local control records without making a network request."""
    # FastF1's elapsed clock can begin well before its nominal UTC session date.
    # Legacy FastF1 snapshots lack that offset, so UTC control records cannot label them safely.
    if not q.phase_windows and q.source == "OpenF1":
        day = pd.Timestamp(q.date).date()
        wanted = {session_name(q.year, kind), SESSIONS[kind]}
        for path in sorted((openf1.CACHE / "sessions").glob("*.json")):
            try:
                sessions = json.loads(path.read_text())
                match = next((r for r in sessions if r.get("session_name") in wanted
                              and pd.Timestamp(r["date_start"]).date() == day), None)
                if match is None:
                    continue
                params = {"session_key": match["session_key"]}
                key = hashlib.sha1(json.dumps(["race_control", params], sort_keys=True).encode()).hexdigest()[:16]
                control = openf1.CACHE / "race_control" / f"{key}.json"
                if control.exists():
                    q.phase_windows = _control_phases(json.loads(control.read_text()), q.date)
                if q.phase_windows:
                    break
            except (ValueError, KeyError, TypeError, OSError):
                continue
    q.laps = _label_parts(q.laps, q.phase_windows)
    return q


def lap_part(q: QualiData, driver: str, lap_number: int, duration: float) -> str | None:
    """Prefer the actual lap's part; equal best times in two parts are deliberately ambiguous."""
    laps = q.laps[q.laps.Driver == driver]
    exact = laps[(laps.LapNumber == lap_number) & ((laps.LapTime - duration).abs() < 0.00051)]
    if "Part" in exact:
        known = exact.Part.dropna().unique()
        if len(known) == 1:
            return str(known[0])
    rows = q.results[q.results.Driver == driver]
    if rows.empty:
        return None
    matches = [p for p in PARTS if pd.notna(rows.iloc[0][p]) and abs(float(rows.iloc[0][p]) - duration) < 0.00051]
    return matches[0] if len(matches) == 1 else None


def stage_lap_number(q: QualiData, driver: str, stage: str) -> int | None:
    """Resolve a driver's fastest valid lap number in a specific qualifying stage ('Q1', 'Q2', or 'Q3')."""
    if stage not in PARTS:
        return None
    valid = q.laps[(q.laps["Driver"] == driver) & (~q.laps["Deleted"])].dropna(subset=["LapTime", "LapNumber"])
    if valid.empty:
        return None
    rows = q.results[q.results["Driver"] == driver]
    official = float(rows.iloc[0][stage]) if not rows.empty and stage in rows and pd.notna(rows.iloc[0][stage]) else None
    if "Part" in valid and valid["Part"].eq(stage).any():
        in_stage = valid[valid["Part"] == stage]
        if official is not None:
            exact = in_stage[(in_stage["LapTime"] - official).abs() < 0.002]
            if not exact.empty:
                return int(exact.iloc[0]["LapNumber"])
        return int(in_stage.loc[in_stage["LapTime"].idxmin(), "LapNumber"])
    if official is not None:
        exact = valid[(valid["LapTime"] - official).abs() < 0.002]
        if not exact.empty:
            return int(exact.iloc[0]["LapNumber"])
    return None


def shared_stages(q: QualiData, a: str, b: str) -> list[str]:
    """Qualifying stages both drivers have a resolvable timed lap in, highest stage first (Q3 -> Q2 -> Q1)."""
    return [p for p in ("Q3", "Q2", "Q1")
            if stage_lap_number(q, a, p) is not None and stage_lap_number(q, b, p) is not None]


def _openf1_cached_or_live(endpoint: str, **params) -> list[dict]:
    key = hashlib.sha1(json.dumps([endpoint, params], sort_keys=True).encode()).hexdigest()[:16]
    cached = openf1.CACHE / endpoint / f"{key}.json"
    if cached.exists():
        try:
            return json.loads(cached.read_text())
        except (ValueError, OSError):
            pass
    if snapshots.offline():
        return []
    return openf1.get(endpoint, **params)


def load_quali_minisectors(q: QualiData, kind: str, *, stage: str | None = None) -> pd.DataFrame:
    """Official FIA live-timing mini-sector segments (2048=yellow, 2049=green, 2051=purple, 2064=pit)
    for each driver's fastest valid lap in `stage` ('Q1'/'Q2'/'Q3') or overall session (`stage=None`)."""
    cols = ["Driver", "LapNumber", "Part", "LapTime", "S1", "S2", "S3",
            "Seg1", "Seg2", "Seg3", "PurpleCount", "GreenCount", "YellowCount"]
    if q.year < openf1.FIRST_SEASON or q.laps.empty:
        return pd.DataFrame(columns=cols)
    try:
        day = pd.Timestamp(q.date).date()
        wanted = {session_name(q.year, kind), SESSIONS[kind]}
        sessions = _openf1_cached_or_live("sessions", year=q.year)
        if not sessions and snapshots.offline():
            for path in sorted((openf1.CACHE / "sessions").glob("*.json")):
                try:
                    sessions = json.loads(path.read_text())
                    if any(r.get("session_name") in wanted and pd.Timestamp(r["date_start"]).date() == day
                           for r in sessions):
                        break
                except (ValueError, KeyError, TypeError, OSError):
                    sessions = []
        match = next(
            (r for r in sessions if r.get("session_name") in wanted
             and pd.Timestamp(r["date_start"]).date() == day and not r.get("is_cancelled")),
            None,
        )
        if match is None:
            return pd.DataFrame(columns=cols)
        sk = match["session_key"]
        drv_rows = _openf1_cached_or_live("drivers", session_key=sk)
        lap_rows = _openf1_cached_or_live("laps", session_key=sk)
        if not drv_rows or not lap_rows:
            return pd.DataFrame(columns=cols)
        drivers_df = pd.DataFrame(drv_rows).drop_duplicates("driver_number")
        code_map = dict(zip(drivers_df["driver_number"], drivers_df["name_acronym"]))

        by_num: dict[tuple[str, int], dict] = {}
        by_drv: dict[str, list[dict]] = {}
        for item in lap_rows:
            c = code_map.get(item.get("driver_number"))
            ln = item.get("lap_number")
            if not c or ln is None:
                continue
            by_num[(str(c), int(ln))] = item
            by_drv.setdefault(str(c), []).append(item)

        def clean_seg(vals) -> tuple:
            if not isinstance(vals, (list, tuple)):
                return ()
            return tuple(int(v) if v is not None and pd.notna(v) else None for v in vals)

        valid_all = q.laps[~q.laps["Deleted"]].dropna(subset=["LapTime", "LapNumber"])
        records = []
        for drv in q.results["Driver"].dropna().tolist():
            d_valid = valid_all[valid_all["Driver"] == drv]
            if d_valid.empty:
                continue
            if stage in PARTS:
                target_ln = stage_lap_number(q, drv, stage)
                if target_ln is None:
                    continue
                cand = d_valid[d_valid["LapNumber"] == target_ln]
                best_row = cand.loc[cand["LapTime"].idxmin()] if not cand.empty else d_valid.loc[d_valid["LapTime"].idxmin()]
            else:
                best_row = d_valid.loc[d_valid["LapTime"].idxmin()]
                target_ln = int(best_row["LapNumber"])

            lap_dur = float(best_row["LapTime"])
            raw_hit = by_num.get((drv, int(target_ln)))
            if raw_hit is None or not any(raw_hit.get(f"segments_sector_{i}") for i in (1, 2, 3)):
                # Fallback match by lap duration within 5 ms if archive & OpenF1 lap numbers differ
                candidates = [r for r in by_drv.get(drv, [])
                              if r.get("lap_duration") is not None and abs(float(r["lap_duration"]) - lap_dur) < 0.005]
                if candidates:
                    raw_hit = candidates[0]
            if raw_hit is None:
                continue

            s1 = clean_seg(raw_hit.get("segments_sector_1"))
            s2 = clean_seg(raw_hit.get("segments_sector_2"))
            s3 = clean_seg(raw_hit.get("segments_sector_3"))
            if not (s1 or s2 or s3):
                continue
            flat = [v for seg in (s1, s2, s3) for v in seg if v is not None]
            part_val = best_row.get("Part") if "Part" in best_row and pd.notna(best_row.get("Part")) else (
                lap_part(q, drv, int(target_ln), lap_dur)
            )
            records.append({
                "Driver": drv,
                "LapNumber": int(target_ln),
                "Part": part_val,
                "LapTime": lap_dur,
                "S1": float(best_row["S1"]) if pd.notna(best_row.get("S1")) else (
                    float(raw_hit["duration_sector_1"]) if raw_hit.get("duration_sector_1") is not None else np.nan
                ),
                "S2": float(best_row["S2"]) if pd.notna(best_row.get("S2")) else (
                    float(raw_hit["duration_sector_2"]) if raw_hit.get("duration_sector_2") is not None else np.nan
                ),
                "S3": float(best_row["S3"]) if pd.notna(best_row.get("S3")) else (
                    float(raw_hit["duration_sector_3"]) if raw_hit.get("duration_sector_3") is not None else np.nan
                ),
                "Seg1": s1,
                "Seg2": s2,
                "Seg3": s3,
                "PurpleCount": sum(1 for v in flat if v == 2051),
                "GreenCount": sum(1 for v in flat if v == 2049),
                "YellowCount": sum(1 for v in flat if v == 2048),
            })
        return pd.DataFrame(records, columns=cols)
    except Exception:
        return pd.DataFrame(columns=cols)


def load_quali_weather(q: QualiData, kind: str) -> pd.DataFrame:
    """Session weather timeline (Minute, TrackTemp, AirTemp, Humidity, Pressure, WindSpeed, WindDirection, Rainfall)
    from OpenF1's cached weather endpoint, aligned to the qualifying session clock."""
    cols = ["Minute", "TrackTemp", "AirTemp", "Humidity", "Pressure", "WindSpeed", "WindDirection", "Rainfall"]
    if snapshots.offline() or q.year < openf1.FIRST_SEASON:
        return pd.DataFrame(columns=cols)
    try:
        day = pd.Timestamp(q.date).date()
        wanted = {session_name(q.year, kind), SESSIONS[kind]}
        sessions = openf1.get("sessions", year=q.year)
        match = next(
            (r for r in sessions if r.get("session_name") in wanted
             and pd.Timestamp(r["date_start"]).date() == day and not r.get("is_cancelled")),
            None,
        )
        if match is None:
            return pd.DataFrame(columns=cols)
        rows = openf1.get("weather", session_key=match["session_key"])
        if not rows:
            return pd.DataFrame(columns=cols)
        w = pd.DataFrame(rows)
        t0 = pd.Timestamp(match["date_start"]).tz_convert(None) if pd.Timestamp(match["date_start"]).tzinfo else pd.Timestamp(match["date_start"])
        ts = pd.to_datetime(w["date"], utc=True, format="ISO8601").dt.tz_convert(None)
        out = pd.DataFrame({
            "Minute": (ts - t0).dt.total_seconds() / 60.0,
            "TrackTemp": pd.to_numeric(w.get("track_temperature"), errors="coerce"),
            "AirTemp": pd.to_numeric(w.get("air_temperature"), errors="coerce"),
            "Humidity": pd.to_numeric(w.get("humidity"), errors="coerce"),
            "Pressure": pd.to_numeric(w.get("pressure"), errors="coerce"),
            "WindSpeed": pd.to_numeric(w.get("wind_speed"), errors="coerce"),
            "WindDirection": pd.to_numeric(w.get("wind_direction"), errors="coerce"),
            "Rainfall": w.get("rainfall", 0).fillna(0).astype(float).gt(0),
        })
        return out[out["Minute"] >= -10.0].sort_values("Minute").reset_index(drop=True)
    except Exception:
        return pd.DataFrame(columns=cols)


def wet_quali_stages(weather: pd.DataFrame, phase_windows: list[dict], *,
                     sprint: bool = False, laps: pd.DataFrame | None = None) -> list[str]:
    """Qualifying stages (Q1/Q2/Q3 or SQ1/SQ2/SQ3) during which the track rain sensor was active."""
    if weather is None or weather.empty or "Rainfall" not in weather or not weather["Rainfall"].any():
        return []
    wet_mins = weather.loc[weather["Rainfall"].astype(bool), "Minute"]
    found: list[str] = []
    prefix = "SQ" if sprint else "Q"
    windows = list(phase_windows or [])
    if not windows and laps is not None and not laps.empty and {"Minute", "Part"} <= set(laps.columns):
        for p in ("Q1", "Q2", "Q3"):
            sub = laps.loc[laps["Part"] == p, "Minute"].dropna()
            if not sub.empty:
                windows.append({"part": p, "start": float(sub.min()) - 2.0, "end": float(sub.max()) + 1.0})
    for win in windows:
        part = str(win.get("part", ""))
        if not part:
            continue
        lbl = f"{prefix}{part[1:]}" if part.startswith("Q") else part
        if lbl not in found and ((wet_mins >= win["start"] - 1.0) & (wet_mins <= win["end"] + 1.0)).any():
            found.append(lbl)
    return found


def eliminated_in(results: pd.DataFrame) -> pd.Series:
    """Which part each driver went out in: "Q1", "Q2", or "" for those who made Q3.

    Ten go through to Q3, and Q1 and Q2 knock out the rest in equal numbers (five each from 20
    cars, six each from 22). A car that made a part without setting a time in it is still
    classified in that part's group, so the cut-offs come from the number of cars as well as from
    who has times. A car with no time at all went out in Q1.
    """
    if results["Q2"].isna().all():  # a session that never got past one part
        return pd.Series("", index=results.index)
    position = results["Position"]
    cars = int(position.notna().sum())
    q2_cut = max(10 + int(np.ceil((cars - 10) / 2)), position[results["Q2"].notna()].max())
    q3_cut = max(10, position[results["Q3"].notna()].max()) if results["Q3"].notna().any() else 0
    out = pd.Series("Q1", index=results.index)
    out[position <= q2_cut] = "Q2"
    out[position <= q3_cut] = ""
    return out


def ideal_laps(laps: pd.DataFrame) -> pd.DataFrame:
    """Per driver: best lap, best S1/S2/S3 and the ideal lap (their best sectors added up), from valid laps."""
    valid = laps[~laps["Deleted"]].dropna(subset=["LapTime"])
    valid = valid[valid["LapTime"] < 1.07 * valid["LapTime"].min()] if not valid.empty else valid  # push laps
    rows = []
    for driver, d in valid.groupby("Driver"):
        sectors = {}
        for s in ("S1", "S2", "S3"):
            times = d[s].dropna()
            sectors[s] = float(times.min()) if not times.empty else np.nan
        ideal = sum(sectors.values())
        rows.append({"Driver": driver, "Best": float(d["LapTime"].min()), **sectors, "Ideal": ideal})
    out = pd.DataFrame(rows, columns=["Driver", "Best", "S1", "S2", "S3", "Ideal"])
    out["LeftOnTable"] = out["Best"] - out["Ideal"]
    return out


def _seconds(values) -> pd.Series:
    return pd.to_timedelta(values).dt.total_seconds()


def _from_fastf1(year: int, round_number: int, kind: str) -> QualiData:
    session = load_session(year, round_number, "SS" if kind == "SQ" and year in SHOOTOUT_YEARS else kind)
    res = session.results.sort_values("Position")
    results = pd.DataFrame({
        "Position": res["Position"].to_numpy(),
        "Driver": res["Abbreviation"].to_numpy(),
        "Team": res["TeamName"].to_numpy(),
        **{q: _seconds(res[q]).to_numpy() for q in PARTS},
    })
    results["Out"] = eliminated_in(results)
    laps = pd.DataFrame(session.laps)
    laps = pd.DataFrame({
        "Driver": laps["Driver"],
        "LapNumber": laps["LapNumber"],
        "LapTime": _seconds(laps["LapTime"]),
        "S1": _seconds(laps["Sector1Time"]),
        "S2": _seconds(laps["Sector2Time"]),
        "S3": _seconds(laps["Sector3Time"]),
        "Minute": _seconds(laps["Time"]) / 60,
        "Deleted": laps["Deleted"].eq(True),
        "Compound": laps["Compound"],
        **{c: laps[c] for c in ("IsAccurate", "PitInTime", "PitOutTime", "TrackStatus") if c in laps},
    }).reset_index(drop=True)
    try:
        status = session.session_status
        windows = phase_windows(pd.DataFrame({"Minute": _seconds(status.Time) / 60, "Status": status.Status}))
    except (AttributeError, ValueError, fastf1.exceptions.DataNotLoadedError):
        windows = []
    laps = _label_parts(laps, windows)
    colors = {r.Abbreviation: f"#{r.TeamColor}" if isinstance(r.TeamColor, str) and len(r.TeamColor) == 6
              else FALLBACK_TEAM_COLOR for r in res.itertuples()}
    event = session.event
    return QualiData(name=f"{year} {event['EventName']}", event_name=event["EventName"],
                     session_name=session_name(year, kind), year=year, round_number=round_number,
                     location=event["Location"], date=session.date,
                     source="F1 live timing", results=results, laps=laps, team_colors=colors, phase_windows=windows)


def _from_openf1(year: int, round_number: int, kind: str) -> QualiData:
    enable_cache()
    event = fastf1.get_event_schedule(year, include_testing=False).get_event_by_round(round_number)
    session = openf1.weekend_session(year, event["Session5DateUtc"], kind)
    sk = session["session_key"]
    drivers = pd.DataFrame(openf1.get("drivers", session_key=sk)).drop_duplicates("driver_number")
    code = dict(zip(drivers["driver_number"], drivers["name_acronym"]))
    team = dict(zip(drivers["driver_number"], drivers["team_name"]))
    colors = {code[n]: f"#{c}" if isinstance(c, str) and len(c) == 6 else FALLBACK_TEAM_COLOR
              for n, c in zip(drivers["driver_number"], drivers["team_colour"])}

    result = pd.DataFrame(openf1.get("session_result", session_key=sk))
    if result.empty:
        raise openf1.OpenF1Error("OpenF1 has no result for this session")

    def part(durations, i):
        return durations[i] if isinstance(durations, list) and len(durations) > i else np.nan

    results = pd.DataFrame({
        "Position": pd.to_numeric(result["position"], errors="coerce"),
        "Driver": result["driver_number"].map(code),
        "Team": result["driver_number"].map(team),
        **{q: pd.to_numeric(result["duration"].map(lambda d, i=i: part(d, i)), errors="coerce")
           for i, q in enumerate(PARTS)},
    }).sort_values("Position", na_position="last").reset_index(drop=True)
    results["Out"] = eliminated_in(results)

    raw = pd.DataFrame(openf1.get("laps", session_key=sk))
    if raw.empty or "lap_duration" not in raw:
        raise openf1.OpenF1Error("OpenF1 has no laps for this session")
    raw = raw[raw["lap_duration"].notna()]
    t0 = pd.Timestamp(session["date_start"])
    rc = pd.DataFrame(openf1.get("race_control", session_key=sk))
    deleted = openf1.deleted_lap_mask(raw, rc)
    laps = pd.DataFrame({
        "Driver": raw["driver_number"].map(code),
        "LapNumber": raw["lap_number"],
        "LapTime": raw["lap_duration"].astype(float),
        "S1": pd.to_numeric(raw["duration_sector_1"], errors="coerce"),
        "S2": pd.to_numeric(raw["duration_sector_2"], errors="coerce"),
        "S3": pd.to_numeric(raw["duration_sector_3"], errors="coerce"),
        "Minute": (pd.to_datetime(raw["date_start"], utc=True, format="ISO8601") - t0).dt.total_seconds() / 60
                  + raw["lap_duration"].astype(float) / 60,
        "Deleted": deleted,
        "Compound": None,
    }).reset_index(drop=True)
    windows = _control_phases(rc.to_dict("records"), t0)
    laps = _label_parts(laps, windows)
    return QualiData(name=f"{year} {event['EventName']}", event_name=event["EventName"],
                     session_name=session_name(year, kind), year=year, round_number=round_number,
                     location=event["Location"], date=pd.Timestamp(session["date_start"]), source="OpenF1",
                     results=results, laps=laps, team_colors=colors, phase_windows=windows)
