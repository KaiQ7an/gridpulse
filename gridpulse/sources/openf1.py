"""OpenF1 (api.openf1.org) as a second source for a race.

Used when F1's live-timing archive won't serve a session. Everything is
reshaped into the columns FastF1 uses (laps with Time, LapTime, PitInTime,
Stint, Compound, TyreLife, TrackStatus, ...), so the analysis code doesn't
know which source the data came from. Responses are cached on disk; a
finished race doesn't change.
"""

import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from gridpulse.session import CACHE_DIR

API = "https://api.openf1.org/v1/"
FIRST_SEASON = 2023  # OpenF1 has data from the 2023 season on
# Identify ourselves honestly; some APIs refuse the anonymous python-requests default.
HEADERS = {"User-Agent": "GridPulse/0.1 (+https://github.com/KaiQ7an/gridpulse)"}
CACHE = CACHE_DIR / "openf1"
_last_call = 0.0
_retry_at = 0.0
_RATE_LOCK = threading.Lock()
_PENDING_LOCK = threading.Lock()
_PENDING: dict[Path, Future[str]] = {}
MIN_INTERVAL = 0.35  # seconds between request starts: OpenF1's public limit is 3 requests a second
_DEFAULT_GET = requests.get
_HTTP = requests.Session()


def _reserve_slot() -> None:
    """Wait for this thread's turn, so concurrent requests still *start* at most 3 a second."""
    global _last_call
    while True:
        with _RATE_LOCK:
            now = time.monotonic()
            wait = max(_last_call + MIN_INTERVAL, _retry_at) - now
            if wait <= 0:
                _last_call = now
                return
        # Another request may receive a 429 while this worker is waiting.
        time.sleep(wait)


def parallel[T](*calls: Callable[[], T]) -> list[T]:
    """Run independent fetches concurrently (results in call order; the first error is raised).

    Requests overlap in flight while `get` keeps their start times spaced, so a page that needs
    four OpenF1 answers waits for roughly one round trip instead of four.
    """
    if len(calls) <= 1:
        return [call() for call in calls]
    with ThreadPoolExecutor(max_workers=min(len(calls), 4)) as pool:
        futures = [pool.submit(call) for call in calls]
        return [future.result() for future in futures]


def _http_get(url: str, **kwargs):
    """Reuse TCP/TLS connections via Session unless a test monkeypatched requests.get."""
    getter = _HTTP.get if requests.get is _DEFAULT_GET else requests.get
    return getter(url, **kwargs)


class OpenF1Error(RuntimeError):
    pass


def request_headers(api_key: str | None = None) -> dict[str, str]:
    token = (api_key if api_key is not None else os.environ.get("OPENF1_API_KEY", "")).strip()
    return {**HEADERS, "Authorization": f"Bearer {token}"} if token else HEADERS


def _cache_path(endpoint: str, params: dict) -> Path:
    key = hashlib.sha1(json.dumps([endpoint, params], sort_keys=True).encode()).hexdigest()[:16]
    return CACHE / endpoint / f"{key}.json"


def _read_cache(path: Path) -> tuple[list[dict], str] | None:
    try:
        payload = path.read_text()
        return json.loads(payload), payload
    except (OSError, ValueError):
        return None


def cached_rows(endpoint: str, **params) -> list[dict] | None:
    """Read an existing response without a network call, including legacy cache keys."""
    cached = _read_cache(_cache_path(endpoint, params))
    return cached[0] if cached else None


def _download(endpoint: str, params: dict, api_key: str | None) -> list[dict]:
    global _retry_at
    headers = request_headers(api_key)
    for attempt in range(6):
        _reserve_slot()
        try:
            resp = _http_get(API + endpoint, params=params, headers=headers, timeout=30)
        except requests.RequestException as exc:
            raise OpenF1Error(f"couldn't reach OpenF1 ({exc.__class__.__name__})") from None
        if resp.status_code == 429:
            delay = resp.headers.get("Retry-After", "")
            seconds = int(delay) if delay.isdecimal() else 2 * (attempt + 1)
            with _RATE_LOCK:
                _retry_at = max(_retry_at, time.monotonic() + seconds)
            continue
        if resp.status_code == 404:
            return []
        if not resp.ok:
            raise OpenF1Error(f"OpenF1 {endpoint} returned HTTP {resp.status_code}")
        return resp.json()
    raise OpenF1Error(f"OpenF1 {endpoint} kept rate-limiting us; try again in a minute")


def get(endpoint: str, cache: bool = True, refresh: bool = False, api_key: str | None = None, **params) -> list[dict]:
    """Coalesce simultaneous archive misses. Live polling and explicit refreshes always fetch."""
    if not cache:
        return _download(endpoint, params, api_key)
    path = _cache_path(endpoint, params)
    pending = Future()
    if not refresh:
        with _PENDING_LOCK:
            active = _PENDING.setdefault(path, pending)
        if active is not pending:
            # Each caller gets independent rows, even when a page mutates nested segments.
            return json.loads(active.result())
    try:
        if not refresh and (cached := _read_cache(path)) is not None:
            rows, payload = cached
            pending.set_result(payload)
            return rows
        rows = _download(endpoint, params, api_key)
        payload = json.dumps(rows)
        if rows:  # An empty response may mean the data is still being published.
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                tmp.write_text(payload)
                tmp.replace(path)
            except OSError:
                tmp.unlink(missing_ok=True)
                raise
        pending.set_result(payload)
        return rows
    except BaseException as exc:
        pending.set_exception(exc)
        raise
    finally:
        if not refresh:
            with _PENDING_LOCK:
                del _PENDING[path]


def _session_on_day(sessions: list[dict], day, name: str) -> dict | None:
    for session in sessions:
        if session.get("is_cancelled") or session.get("session_name", name) != name:
            continue
        start = pd.Timestamp(session["date_start"])
        if (start.tz_convert("UTC") if start.tzinfo else start).date() == day:
            return session
    return None


def find_session(year: int, race_date_utc: pd.Timestamp, session_name: str = "Race", *,
                 api_key: str | None = None) -> dict:
    """The OpenF1 session that starts on the same UTC day as the race in FastF1's schedule."""
    if year < FIRST_SEASON:
        raise OpenF1Error(f"OpenF1 starts in {FIRST_SEASON}")
    day = pd.to_datetime(race_date_utc, utc=True).date()
    # The season's session list only grows, so the cached copy does until it lacks this day.
    for refresh in (False, True):
        sessions = get("sessions", refresh=refresh, api_key=api_key, year=year, session_name=session_name)
        if match := _session_on_day(sessions, day, session_name):
            return match
    raise OpenF1Error(f"OpenF1 has no {session_name} on {day:%Y-%m-%d}")


def _utc(series) -> pd.Series:
    return pd.to_datetime(series, utc=True, format="ISO8601").dt.tz_convert(None)


def lap_start_utc(date_start) -> tuple[str | None, int | None]:
    """Approximate UTC lap start for display alongside historical loop colours."""
    start = pd.to_datetime(date_start, utc=True, format="ISO8601", errors="coerce")
    return (start.strftime("%H:%M:%S"), start.value // 1_000_000) if pd.notna(start) else (None, None)


def _in_force(sc: bool, vsc: bool, red: bool, yellow: set) -> set[str]:
    """Track status codes in force right now (yellows only count while the race isn't neutralised)."""
    codes = {"5" if red else "4" if sc else "6" if vsc else "1"}
    if yellow and not (sc or vsc or red):
        codes.add("2")
    return codes


def track_status_by_lap(race_control: pd.DataFrame, total_laps: int) -> dict[int, str]:
    """Rebuild FastF1-style track status codes per lap from race control messages.

    1 green, 2 yellow (any sector), 4 safety car, 5 red flag, 6 VSC, 7 VSC ending.
    A lap gets every code that was in force at some point during it.
    """
    msgs = race_control.sort_values("date")
    by_lap = {lap: g for lap, g in msgs.groupby("lap_number")}
    sc = vsc = red = False
    yellow: set = set()
    out = {}
    for lap in range(1, total_laps + 1):
        codes = _in_force(sc, vsc, red, yellow)
        for m in (by_lap[lap].itertuples() if lap in by_lap else []):
            text = (m.message or "").upper()
            if m.category == "SafetyCar":
                if "VSC DEPLOYED" in text or "VIRTUAL SAFETY CAR DEPLOYED" in text:
                    vsc = True
                elif "VSC ENDING" in text or "VIRTUAL SAFETY CAR ENDING" in text:
                    vsc = False
                    codes.add("7")
                elif "SAFETY CAR DEPLOYED" in text:
                    sc = True
                elif "IN THIS LAP" in text:
                    codes.add("4")
                    sc = False
            elif m.category == "Other" and "BEHIND THE SAFETY CAR" in text:
                sc, red = True, False  # rolling (re)start: ends with "SAFETY CAR IN THIS LAP"
            elif m.flag == "RED" or text.startswith("RED FLAG"):
                red, sc, vsc = True, False, False  # a red flag supersedes any safety car
            elif text.startswith(("STANDING START", "ROLLING START")):
                red = False
            elif m.flag in ("YELLOW", "DOUBLE YELLOW") and m.scope == "Sector":
                yellow.add(m.sector)
            elif m.flag == "CLEAR" and m.scope == "Sector":
                yellow.discard(m.sector)
            elif m.flag in ("CLEAR", "GREEN") and m.scope == "Track":
                yellow.clear()
                red = False
            codes |= _in_force(sc, vsc, red, yellow)
        out[lap] = "".join(sorted(codes)) if codes != {"1"} else "1"
    return out


def pits_from_stints(stints: pd.DataFrame, laps: pd.DataFrame) -> pd.DataFrame:
    """Pit stops implied by tyre stints, for races OpenF1 has no pit records for (early 2023): one at the
    end of the lap before each new stint, timed at the start of the stint's first lap. Pit lane and
    stationary times stay unknown. `stints` merged, `laps` OpenF1's laps."""
    starts = laps.set_index(["driver_number", "lap_number"])["date_start"]
    rows = []
    for st in stints.itertuples():
        if st.stint_number == 1 or st.lap_start <= 1:
            continue
        when = starts.get((st.driver_number, st.lap_start))
        if when is None or pd.isna(when):
            continue
        rows.append({"driver_number": st.driver_number, "lap_number": st.lap_start - 1, "date": when,
                     "lane_duration": np.nan, "pit_duration": np.nan, "stop_duration": np.nan})
    return pd.DataFrame(rows, columns=["driver_number", "lap_number", "date", "lane_duration", "pit_duration",
                                       "stop_duration"])


def in_laps(pits: pd.DataFrame, stints: pd.DataFrame, out_laps: set | None = None) -> pd.Series:
    """The in-lap of each pit stop.

    OpenF1's `lap_number` is the lap the stop was made on. Where the pit boxes
    come before the timing line (Baku, Singapore) that's the in-lap; where
    the pit lane crosses the line (Montreal, Melbourne) the stop falls on the
    next lap, the out-lap, and the new tyre stint starts on that same lap.
    `stints` should already have drive-throughs merged away
    (`merge_continuing_stints`). 0 means the car started from the pit lane,
    unless `out_laps` ((car, lap) pairs flagged as pit-out laps) shows it left
    the pits at the start of lap 2: then it stopped at the end of lap 1 (see
    `first_lap_stops`).
    """
    starts = stints.groupby("driver_number")["lap_start"].apply(set).to_dict() if not stints.empty else {}
    out_laps = out_laps or set()

    def in_lap(d, n) -> int:
        lap = int(n) - 1 if n in starts.get(d, set()) else int(n)
        if lap == 0 and (d, 2) in out_laps and (d, 1) not in out_laps:
            return 1
        return lap

    return pd.Series([in_lap(d, n) for d, n in zip(pits["driver_number"], pits["lap_number"])], index=pits.index)


def pit_out_laps(laps: pd.DataFrame) -> set:
    """(car number, lap) for every lap OpenF1 flags as starting in the pit lane."""
    if laps.empty or "is_pit_out_lap" not in laps:
        return set()
    flagged = laps[laps["is_pit_out_lap"].eq(True)]
    return set(zip(flagged["driver_number"], flagged["lap_number"].astype(int)))


def first_lap_stops(stints: pd.DataFrame, out_laps: set) -> pd.DataFrame:
    """Put a stop made at the end of lap 1 back on lap 1.

    For a car that pits at the end of the first lap (often under a lap-1 safety
    car), OpenF1 can start the next stint on lap 1 too, ending the first at lap
    0 (or at lap 1, in early 2023), as if the car had started from the pit lane.
    The pit-out flags tell the two apart: a pit-lane start leaves the pits on
    lap 1, this car only on lap 2.
    """
    if stints.empty or not out_laps:
        return stints
    stints = stints.sort_values(["driver_number", "stint_number"]).reset_index(drop=True)
    for i in range(len(stints) - 1):
        s, nxt = stints.loc[i], stints.loc[i + 1]
        d = s["driver_number"]
        if nxt["driver_number"] == d and s["lap_start"] == 1 and s["lap_end"] in (0, 1) and nxt["lap_start"] == 1 \
                and (d, 2) in out_laps and (d, 1) not in out_laps:
            stints.loc[i, "lap_end"] = 1
            stints.loc[i + 1, "lap_start"] = 2
    return stints


def starting_grid(session: dict, session_name: str = "Race", *, api_key: str | None = None) -> dict[int, int]:
    """Car number -> grid slot for a race or sprint, from the qualifying session that set it.

    OpenF1 keeps the grid per meeting; a sprint weekend has two (Qualifying for the race, Sprint
    Qualifying or the older Sprint Shootout for the sprint). Empty if OpenF1 has none.
    """
    try:
        rows = pd.DataFrame(get("starting_grid", api_key=api_key, meeting_key=session["meeting_key"]))
        names = {s.get("session_key"): s.get("session_name")
                 for s in get("sessions", api_key=api_key, meeting_key=session["meeting_key"])}
    except OpenF1Error:
        return {}
    if rows.empty or "session_key" not in rows:
        return {}
    wanted = ("Qualifying",) if session_name == "Race" else ("Sprint Qualifying", "Sprint Shootout")
    rows = rows[rows["session_key"].map(names).isin(wanted)]
    return {int(r.driver_number): int(r.position) for r in rows.itertuples() if pd.notna(r.position)}


def _classification(result: pd.DataFrame) -> pd.DataFrame:
    """OpenF1 session_result rows as FastF1-style result columns: DriverNumber, Position, GapToLeader
    (seconds, lead-lap finishers), Laps and Status."""
    winner_laps = result["number_of_laps"].max() if "number_of_laps" in result else np.nan

    def status_of(r):
        if r.get("dsq"):
            return "Disqualified"
        if r.get("dns"):
            return "Did not start"
        if r.get("dnf"):
            return "Retired"
        return "Finished" if r.get("number_of_laps", 0) >= winner_laps else "Lapped"

    return pd.DataFrame(
        {
            "DriverNumber": result["driver_number"].astype(str),
            "Position": pd.to_numeric(result["position"], errors="coerce").astype(float),
            # Seconds behind the winner for lead-lap finishers ("+1 LAP" and the like become NaN).
            "GapToLeader": pd.to_numeric(result["gap_to_leader"], errors="coerce") if "gap_to_leader" in result else np.nan,
            "Laps": pd.to_numeric(result["number_of_laps"], errors="coerce") if "number_of_laps" in result else np.nan,
            "Status": [status_of(r) for r in result.to_dict("records")],
        },
        index=result.index,
    )


def classification(year: int, race_date_utc, session_name: str = "Race") -> pd.DataFrame:
    """A race's official classification from OpenF1 (DriverNumber, Position, GapToLeader, Laps, Status)."""
    session = find_session(year, race_date_utc, session_name)
    result = pd.DataFrame(get("session_result", session_key=session["session_key"]))
    if result.empty:
        raise OpenF1Error("OpenF1 has no result for this session")
    return _classification(result)


def merge_continuing_stints(stints: pd.DataFrame) -> pd.DataFrame:
    """Fold a "stint" that carries on with the same set of tyres into the one before it.

    OpenF1 starts a new stint at every pass through the pit lane, so a
    drive-through penalty, or the whole field being sent through the pit lane
    behind the safety car, looks like a tyre change. Same compound with the
    tyre age carrying straight on means the same tyres. Stints are then
    renumbered 1, 2, 3... A stop-and-go penalty (no tyre change allowed) goes
    the same way.
    """
    if stints.empty or "tyre_age_at_start" not in stints:
        return stints
    rows = []
    for _, d in stints.sort_values(["driver_number", "stint_number"]).groupby("driver_number"):
        kept: list[dict] = []
        for s in d.to_dict("records"):
            prev = kept[-1] if kept else None
            # Within a lap: where the pit lane crosses the timing line the age can read one higher.
            if prev is not None and s["compound"] == prev["compound"] and pd.notna(s["tyre_age_at_start"]) \
                    and pd.notna(prev["tyre_age_at_start"]) and pd.notna(prev["lap_end"]) \
                    and abs(s["tyre_age_at_start"] - (prev["tyre_age_at_start"] + prev["lap_end"] - prev["lap_start"] + 1)) <= 1:
                prev["lap_end"] = s["lap_end"]
                continue
            kept.append(dict(s))
        for n, s in enumerate(kept, start=1):
            s["stint_number"] = n
        rows += kept
    return pd.DataFrame(rows)


def _live_results_frame(drivers: pd.DataFrame, position: pd.DataFrame, laps: pd.DataFrame,
                        abbr: dict, team: dict, colour: dict, first: dict, last: dict) -> pd.DataFrame:
    """Synthesize an in-progress driver classification when `session_result` is not yet published."""
    nums = drivers["driver_number"].tolist()
    latest_pos: dict = {}
    if not position.empty and {"driver_number", "position"}.issubset(position.columns):
        latest_pos = position.sort_values("date").groupby("driver_number")["position"].last().to_dict()
    lap_counts = laps.groupby("driver_number")["lap_number"].max().to_dict() if not laps.empty else {}
    return pd.DataFrame(
        {
            "Abbreviation": [abbr.get(n, str(n)) for n in nums],
            "TeamName": [team.get(n, "") for n in nums],
            "TeamColor": [colour.get(n) for n in nums],
            "FirstName": [first.get(n, "") for n in nums],
            "FullName": [f"{first.get(n, '')} {str(last.get(n, '')).title()}".strip() for n in nums],
            "LastName": [str(last.get(n, "")).title() for n in nums],
            "DriverNumber": [str(n) for n in nums],
            "Position": [float(latest_pos[n]) if n in latest_pos and pd.notna(latest_pos[n]) else np.nan for n in nums],
            "Status": ["" for _ in nums],
            "Laps": [float(lap_counts.get(n, 0)) for n in nums],
            "GapToLeader": [np.nan for _ in nums],
            "Points": [np.nan for _ in nums],
        }
    )


_CURSOR_KEYS = {
    "pit": ("driver_number", "date", "lap_number"),
    "race_control": ("date", "category", "message"),
    "weather": ("date",),
    "team_radio": ("date", "driver_number", "recording_url"),
    "position": ("driver_number", "date"),
}


def _row_key(row: dict, fields: tuple[str, ...]):
    key = tuple(row.get(f) for f in fields)
    return key if any(v is not None for v in key) else json.dumps(row, sort_keys=True)


def _max_iso_utc(rows: list[dict]) -> pd.Timestamp | None:
    dates = [r.get("date") for r in rows if r.get("date")]
    if not dates:
        return None
    parsed = pd.to_datetime(dates, utc=True, format="ISO8601", errors="coerce").dropna()
    return parsed.max() if not parsed.empty else None


def _cursor_get_laps(sk: int, bucket: dict, *, api_key: str | None) -> tuple[list[dict], int, bool]:
    by_key = bucket.setdefault("laps", {})
    by_driver = bucket.setdefault("laps_by_driver", {})
    retired = bucket.get("retired_drivers", set())
    params = {"session_key": sk}
    incremental = bool(by_key)
    if incremental:
        if not by_driver:
            for (dnum, lap_no), row in by_key.items():
                info = by_driver.setdefault(int(dnum), {"max": 0, "open": set()})
                info["max"] = max(info["max"], int(lap_no))
                if pd.isna(row.get("lap_duration")):
                    info["open"].add(int(lap_no))
        driver_resumes = []
        for dnum, info in by_driver.items():
            if dnum in retired and not info["open"]:
                continue
            driver_resumes.append(min(info["open"]) if info["open"] else info["max"] + 1)
        if driver_resumes:
            params["lap_number>"] = max(0, min(driver_resumes) - 1)
    fresh = get("laps", cache=False, refresh=True, api_key=api_key, **params)
    for row in fresh:
        dnum, lap_no = row.get("driver_number"), row.get("lap_number")
        if dnum is not None and lap_no is not None:
            dnum, lap_no = int(dnum), int(lap_no)
            by_key[(dnum, lap_no)] = dict(row)
            info = by_driver.setdefault(dnum, {"max": 0, "open": set()})
            info["max"] = max(info["max"], lap_no)
            if pd.isna(row.get("lap_duration")):
                info["open"].add(lap_no)
            else:
                info["open"].discard(lap_no)
    return list(by_key.values()), len(fresh), incremental


def _cursor_get_date(endpoint: str, sk: int, bucket: dict, *, api_key: str | None) -> tuple[list[dict], int, bool]:
    state = bucket.setdefault(endpoint, {"by_key": {}, "last_ts": None})
    params = {"session_key": sk}
    incremental = state["last_ts"] is not None
    if incremental:
        params["date>"] = (state["last_ts"] - pd.Timedelta(seconds=1)).isoformat()
    fresh = get(endpoint, cache=False, refresh=True, api_key=api_key, **params)
    fields = _CURSOR_KEYS[endpoint]
    for row in fresh:
        state["by_key"][_row_key(row, fields)] = dict(row)
    if newest := _max_iso_utc(fresh):
        state["last_ts"] = newest if state["last_ts"] is None else max(state["last_ts"], newest)
    return list(state["by_key"].values()), len(fresh), incremental


def race_parts(year: int, race_date_utc, session_name: str = "Race", *,
               refresh: bool = False, live: bool = False, api_key: str | None = None,
               cursor: dict | None = None) -> dict:
    """Everything `pitwall.data` needs for one race (or sprint), from OpenF1."""
    use_cursor = cursor is not None and live
    if use_cursor:
        skey = ("session", int(year), str(race_date_utc), session_name)
        session = cursor.get(skey) or find_session(year, race_date_utc, session_name, api_key=api_key)
        cursor[skey] = session
    else:
        session = find_session(year, race_date_utc, session_name, api_key=api_key)
    sk = session["session_key"]
    t0 = pd.Timestamp(session["date_start"]).tz_convert(None)
    cache_dynamic = not (refresh or live)

    if use_cursor:
        bucket = cursor.setdefault(sk, {})
        meeting = bucket.get("meeting")
        if meeting is None:
            meeting = (get("meetings", api_key=api_key, meeting_key=session["meeting_key"]) or [{}])[0]
            bucket["meeting"] = meeting
        driver_rows = bucket.get("drivers")
        if not driver_rows:
            driver_rows = get("drivers", api_key=api_key, session_key=sk)
            if driver_rows:
                bucket["drivers"] = driver_rows
        drivers = pd.DataFrame(driver_rows).drop_duplicates("driver_number")
        lap_rows, lap_fetched, lap_inc = _cursor_get_laps(sk, bucket, api_key=api_key)
        laps = pd.DataFrame(lap_rows)
        if laps.empty:
            raise OpenF1Error("OpenF1 has no lap data for this race yet")
        stint_rows = get("stints", cache=False, refresh=True, api_key=api_key, session_key=sk)
        result_rows = get("session_result", cache=False, refresh=True, api_key=api_key, session_key=sk)
        bucket["retired_drivers"] = {
            int(r["driver_number"])
            for r in result_rows
            if r.get("driver_number") is not None and (r.get("dnf") or r.get("dns") or r.get("dsq"))
        }
        pit_rows, pit_fetched, pit_inc = _cursor_get_date("pit", sk, bucket, api_key=api_key)
        rc_rows, rc_fetched, rc_inc = _cursor_get_date("race_control", sk, bucket, api_key=api_key)
        wx_rows, wx_fetched, wx_inc = _cursor_get_date("weather", sk, bucket, api_key=api_key)
        radio_rows, radio_fetched, radio_inc = _cursor_get_date("team_radio", sk, bucket, api_key=api_key)
        pos_rows, pos_fetched, pos_inc = _cursor_get_date("position", sk, bucket, api_key=api_key)
        stints, pits, result = pd.DataFrame(stint_rows), pd.DataFrame(pit_rows), pd.DataFrame(result_rows)
        rc, weather, radio, position = pd.DataFrame(rc_rows), pd.DataFrame(wx_rows), pd.DataFrame(radio_rows), pd.DataFrame(pos_rows)
        cursor["last_stats"] = {
            "incremental": any((lap_inc, pit_inc, rc_inc, wx_inc, radio_inc, pos_inc)),
            "fetched_rows": (lap_fetched + len(stint_rows) + len(result_rows)
                             + pit_fetched + rc_fetched + wx_fetched + radio_fetched + pos_fetched),
        }
    else:
        def fetch(endpoint: str, dynamic: bool = True):
            kw = {"cache": cache_dynamic, "refresh": refresh} if dynamic else {}
            return lambda: get(endpoint, api_key=api_key, session_key=sk, **kw)

        meetings, driver_rows, grid, *rows = parallel(
            lambda: get("meetings", api_key=api_key, meeting_key=session["meeting_key"]),
            fetch("drivers", dynamic=False),
            lambda: starting_grid(session, session_name, api_key=api_key),
            fetch("laps"), fetch("stints"), fetch("pit"),
            fetch("session_result"), fetch("race_control"), fetch("weather"), fetch("team_radio"), fetch("position"))
        meeting = (meetings or [{}])[0]
        drivers = pd.DataFrame(driver_rows).drop_duplicates("driver_number")
        laps, stints, pits, result, rc, weather, radio, position = map(pd.DataFrame, rows)
        if laps.empty:
            raise OpenF1Error("OpenF1 has no lap data for this race yet")

    abbr = dict(zip(drivers["driver_number"], drivers["name_acronym"]))
    team = dict(zip(drivers["driver_number"], drivers["team_name"]))
    colour = dict(zip(drivers["driver_number"], drivers["team_colour"]))
    first = dict(zip(drivers["driver_number"], drivers.get("first_name", pd.Series(dtype=str))))
    last = dict(zip(drivers["driver_number"], drivers.get("last_name", pd.Series(dtype=str))))

    # ---- laps -> FastF1 columns
    laps = laps.sort_values(["driver_number", "lap_number"]).copy()
    laps["start"] = _utc(laps["date_start"])
    laps["next_start"] = laps.groupby("driver_number")["start"].shift(-1)
    dur = pd.to_timedelta(laps["lap_duration"], unit="s")
    end = laps["next_start"].where(laps["next_start"].notna(), laps["start"] + dur)
    out = pd.DataFrame(
        {
            "Driver": laps["driver_number"].map(abbr),
            "DriverNumber": laps["driver_number"].astype(str),
            "Team": laps["driver_number"].map(team),
            "LapNumber": laps["lap_number"].astype(float),
            "LapStartTime": laps["start"] - t0,
            "Time": end - t0,
            "LapTime": dur.where(dur.notna(), end - laps["start"]),
            "Sector1Time": pd.to_timedelta(laps["duration_sector_1"], unit="s"),
            "Sector2Time": pd.to_timedelta(laps["duration_sector_2"], unit="s"),
            "Sector3Time": pd.to_timedelta(laps["duration_sector_3"], unit="s"),
            "IsPitOutLap": laps["is_pit_out_lap"].fillna(False).astype(bool),
        }
    ).reset_index(drop=True)

    # Pit stops: the in-lap carries PitInTime, the out-lap after it PitOutTime.
    out_laps = pit_out_laps(laps)
    stints = merge_continuing_stints(first_lap_stops(stints, out_laps))
    out["PitInTime"] = pd.Series(pd.NaT, index=out.index, dtype="timedelta64[ns]")
    out["PitOutTime"] = pd.Series(pd.NaT, index=out.index, dtype="timedelta64[ns]")
    if pits.empty and not stints.empty:
        pits = pits_from_stints(stints, laps)  # OpenF1 has no pit data for some races (early 2023)
    if not pits.empty:
        pits["in_lap"] = in_laps(pits, stints, out_laps)
    for p in pits.itertuples() if not pits.empty else []:
        if p.in_lap < 1:
            continue  # started from the pit lane: handled with the pit-out laps below
        d = abbr.get(p.driver_number)
        lane = p.lane_duration if "lane_duration" in pits and pd.notna(getattr(p, "lane_duration", np.nan)) else p.pit_duration
        pin = pd.Timestamp(p.date).tz_convert(None) - t0
        inl = (out["Driver"] == d) & (out["LapNumber"] == p.in_lap)
        outl = (out["Driver"] == d) & (out["LapNumber"] == p.in_lap + 1)
        out.loc[inl, "PitInTime"] = pin
        out.loc[outl, "PitOutTime"] = pin + pd.to_timedelta(lane if pd.notna(lane) else 0, unit="s")
    pit_lane_start = out["IsPitOutLap"] & out["PitOutTime"].isna()
    out.loc[pit_lane_start, "PitOutTime"] = out.loc[pit_lane_start, "LapStartTime"]

    # Tyres
    out["Stint"] = np.nan
    out["Compound"] = None
    out["TyreLife"] = np.nan
    for s in stints.itertuples() if not stints.empty else []:
        d = abbr.get(s.driver_number)
        m = (out["Driver"] == d) & out["LapNumber"].between(s.lap_start, s.lap_end)
        out.loc[m, "Stint"] = float(s.stint_number)
        out.loc[m, "Compound"] = s.compound
        out.loc[m, "TyreLife"] = (s.tyre_age_at_start or 0) + out.loc[m, "LapNumber"] - s.lap_start + 1

    total_laps = int(result["number_of_laps"].max()) if not result.empty else int(out["LapNumber"].max())
    status = track_status_by_lap(rc, total_laps) if not rc.empty else {}
    out["TrackStatus"] = out["LapNumber"].astype(int).map(status).astype(object).fillna("Unknown" if live else "1")
    out["IsAccurate"] = out["LapTime"].notna() & out["PitInTime"].isna() & out["PitOutTime"].isna() & (out["LapNumber"] > 1)
    out["Deleted"] = False

    # Running position at the end of each lap, from the position stream.
    out["Position"] = np.nan
    if not position.empty:
        position["t"] = _utc(position["date"]) - t0
        position["Driver"] = position["driver_number"].map(abbr)
        pos = position.sort_values("t")
        merged = pd.merge_asof(
            out.dropna(subset=["Time"]).sort_values("Time").reset_index(),
            pos[["t", "Driver", "position"]].rename(columns={"t": "Time"}),
            on="Time", by="Driver", direction="backward",
        ).set_index("index")
        out.loc[merged.index, "Position"] = merged["position"].astype(float)

    # ---- results
    if result.empty:
        results = _live_results_frame(drivers, position, laps, abbr, team, colour, first, last)
    else:
        results = pd.DataFrame(
            {
                "Abbreviation": result["driver_number"].map(abbr),
                "TeamName": result["driver_number"].map(team),
                "TeamColor": result["driver_number"].map(colour),
                "FirstName": result["driver_number"].map(first),
                "FullName": [f"{first.get(n, '')} {str(last.get(n, '')).title()}".strip() for n in result["driver_number"]],
                "LastName": [str(last.get(n, "")).title() for n in result["driver_number"]],
            }
        ).join(_classification(result))
    if use_cursor:
        if "grid" not in bucket:
            bucket["grid"] = starting_grid(session, session_name, api_key=api_key)
        grid = bucket["grid"]
    results["GridPosition"] = pd.to_numeric(results["DriverNumber"], errors="coerce").map(grid)
    results = results.sort_values("Position", na_position="last").reset_index(drop=True)

    messages = pd.DataFrame(
        {
            "Time": _utc(rc["date"]) if not rc.empty else [],
            "Category": rc.get("category"),
            "Message": rc.get("message"),
            "Flag": rc.get("flag"),
            "Scope": rc.get("scope"),
            "Sector": rc.get("sector"),
            "Lap": rc.get("lap_number"),
        }
    )
    wx = pd.DataFrame(
        {
            "Time": _utc(weather["date"]) - t0,
            "AirTemp": weather["air_temperature"],
            "TrackTemp": weather["track_temperature"],
            "Rainfall": weather["rainfall"].astype(bool),
            "Humidity": weather["humidity"],
            "Pressure": weather["pressure"],
            "WindSpeed": weather["wind_speed"],
            "WindDirection": weather["wind_direction"],
        }
    ) if not weather.empty else pd.DataFrame(columns=["Time", "AirTemp", "TrackTemp", "Rainfall"])

    clips = pd.DataFrame(columns=["Driver", "DriverNumber", "SessionTime", "Utc", "Url"])
    if not radio.empty:
        clips = pd.DataFrame(
            {
                "Driver": radio["driver_number"].map(abbr),
                "DriverNumber": radio["driver_number"].astype(str),
                "SessionTime": _utc(radio["date"]) - t0,
                "Utc": pd.to_datetime(radio["date"], utc=True, format="ISO8601"),
                "Url": radio["recording_url"],
            }
        )

    return {
        "laps": out,
        "stationary": stationary_from(pits, abbr, stints, out_laps),
        "results": results,
        "messages": messages,
        "weather": wx,
        "radio": clips,
        "total_laps": total_laps,
        "event_name": meeting.get("meeting_name", session.get("location", "")),
        "location": session.get("location", ""),
        "date": t0,
        "source": "OpenF1",
        "circuit_key": session.get("circuit_key"),
    }


def stationary_from(pits: pd.DataFrame, abbr: dict, stints: pd.DataFrame | None = None,
                    out_laps: set | None = None) -> pd.DataFrame:
    """How long each car stood still in its pit box (s), by driver and in-lap, where the feed has it.

    F1's timing only started publishing this in 2024 and it's patchy since:
    some races have every stop, some none. `stints` (merged) places each stop
    on its in-lap; see `in_laps`.
    """
    if pits.empty or "stop_duration" not in pits:
        return pd.DataFrame(columns=["Driver", "Lap", "Stationary"])
    laps = in_laps(pits, merge_continuing_stints(stints), out_laps) if stints is not None else pits["lap_number"]
    out = pd.DataFrame(
        {
            "Driver": pits["driver_number"].map(abbr),
            "Lap": pd.to_numeric(laps, errors="coerce"),
            "Stationary": pd.to_numeric(pits["stop_duration"], errors="coerce"),
        }
    ).dropna()
    out["Lap"] = out["Lap"].astype(int)
    return out.drop_duplicates(["Driver", "Lap"]).reset_index(drop=True)


def team_radio(year: int, race_date_utc, numbers: dict[int, str], session_name: str = "Race") -> pd.DataFrame:
    """A race's team radio clips (Driver, DriverNumber, Utc, Url), for races whose laps came from F1's
    archive when the archive won't serve the radio stream. `numbers` maps car number to driver code."""
    session = find_session(year, race_date_utc, session_name)
    radio = pd.DataFrame(get("team_radio", session_key=session["session_key"]))
    if radio.empty:
        return pd.DataFrame(columns=["Driver", "DriverNumber", "Utc", "Url"])
    return pd.DataFrame(
        {
            "Driver": radio["driver_number"].map(numbers),
            "DriverNumber": radio["driver_number"].astype(str),
            "Utc": pd.to_datetime(radio["date"], utc=True, format="ISO8601"),
            "Url": radio["recording_url"],
        }
    ).dropna(subset=["Driver", "Url"])


def lap_starts(year: int, race_date_utc, session_name: str = "Race") -> pd.DataFrame:
    """When each lap of the race started, in UTC: DriverNumber (str), LapNumber (float), Utc (naive)."""
    session = find_session(year, race_date_utc, session_name)
    laps = pd.DataFrame(get("laps", session_key=session["session_key"]))
    if laps.empty:
        return pd.DataFrame(columns=["DriverNumber", "LapNumber", "Utc"])
    return pd.DataFrame(
        {
            "DriverNumber": laps["driver_number"].astype(str),
            "LapNumber": laps["lap_number"].astype(float),
            "Utc": _utc(laps["date_start"]),
        }
    ).dropna()


def stationary_times(year: int, race_date_utc, numbers: dict[int, str], session_name: str = "Race") -> pd.DataFrame:
    """Stationary times for a race whose laps came from F1's archive (which doesn't carry them).

    `numbers` maps car number to driver code.
    """
    session = find_session(year, race_date_utc, session_name)
    pits = pd.DataFrame(get("pit", session_key=session["session_key"]))
    stints = pd.DataFrame(get("stints", session_key=session["session_key"]))
    out_laps = pit_out_laps(pd.DataFrame(get("laps", session_key=session["session_key"])))
    return stationary_from(pits, numbers, first_lap_stops(stints, out_laps), out_laps)


# ---------------------------------------------------------------- onboard (single laps)

_LAP_ACTION = re.compile(r"CAR (\d+) \((\w+)\).*?TIME (\d+:\d{2}\.\d{3}).*?(DELETED|REINSTATED)")


def deleted_lap_mask(laps: pd.DataFrame, messages: pd.DataFrame) -> pd.Series:
    """Match stewards' lap actions by driver, time and completion, not their offset lap numbers.

    Repeated identical times are resolved to the most recent completed lap before the message.
    Reinstatements undo a deletion. Unknown/ambiguous messages never delete an arbitrary lap.
    """
    deleted = pd.Series(False, index=laps.index)
    if laps.empty or messages.empty:
        return deleted
    durations = pd.to_numeric(laps["lap_duration"], errors="coerce")
    ended = pd.to_datetime(laps["date_start"], utc=True, format="mixed") + pd.to_timedelta(durations, unit="s")
    ordered = messages.sort_values("date") if "date" in messages else messages
    for row in ordered.to_dict("records"):
        action = _LAP_ACTION.search(str(row.get("message", "")).upper())
        if not action:
            continue
        number, code, clock, verb = action.groups()
        minutes, seconds = clock.split(":")
        duration = int(minutes) * 60 + float(seconds)
        driver = (laps["driver_number"].eq(int(number)) if "driver_number" in laps
                  else laps["name_acronym"].eq(code))
        candidates = driver & durations.sub(duration).abs().lt(0.0011)
        issued = pd.to_datetime(row.get("date"), utc=True, errors="coerce")
        if pd.notna(issued):
            candidates &= ended <= issued + pd.Timedelta(2, unit="s")
        indexes = laps.index[candidates]
        if not len(indexes):
            continue
        if len(indexes) > 1:
            if pd.isna(issued) or ended.loc[indexes].isna().all():
                continue
            index = ended.loc[indexes].idxmax()
        else:
            index = indexes[0]
        deleted.loc[index] = verb == "DELETED"
    return deleted

ONBOARD_SESSION_NAMES = {
    "Q": "Qualifying",
    "R": "Race",
    "SQ": "Sprint Qualifying",
    "S": "Sprint",
    "FP1": "Practice 1",
    "FP2": "Practice 2",
    "FP3": "Practice 3",
}


def _weekend_match(sessions: list[dict], day, names: list[str]) -> dict | None:
    race = _session_on_day(sessions, day, "Race")
    if race is None:
        return None
    meeting = {s["session_name"]: s for s in sessions
               if s["meeting_key"] == race["meeting_key"] and not s.get("is_cancelled")}
    return next((meeting[name] for name in names if name in meeting), None)


def _cached_weekend_session(year: int, day, names: list[str]) -> dict | None:
    """Older caches stored the races by year and the remaining sessions by meeting."""
    races = cached_rows("sessions", year=year, session_name="Race")
    race = _session_on_day(races or [], day, "Race")
    if race is None or "Race" in names:
        return race
    for name in names:
        rows = cached_rows("sessions", meeting_key=race["meeting_key"], session_name=name)
        for row in rows or []:
            if not row.get("is_cancelled"):
                return row
    return None


def weekend_session(year: int, race_date_utc, kind: str) -> dict:
    """Resolve a weekend in one season lookup shared with qualifying weather and mini-sectors."""
    if year < FIRST_SEASON:
        raise OpenF1Error(f"OpenF1 starts in {FIRST_SEASON}")
    day = pd.to_datetime(race_date_utc, utc=True).date()
    name = ONBOARD_SESSION_NAMES[kind]
    names = [name, "Sprint Shootout"] if kind == "SQ" else [name]
    season = cached_rows("sessions", year=year)
    if season is not None:
        match = _weekend_match(season, day, names)
    else:
        match = _cached_weekend_session(year, day, names)
    if match:
        return match

    # A cached schedule may predate a meeting. Check the server once on a miss.
    sessions = get("sessions", year=year, refresh=season is not None)
    match = _weekend_match(sessions, day, names)
    if match is None:
        raise OpenF1Error(f"OpenF1 has no {name} for the race on {day:%Y-%m-%d}")
    return match


def session_laps(session_key: int) -> pd.DataFrame:
    """Timed laps of a session with driver code and team."""
    drivers, laps, messages = parallel(lambda: get("drivers", session_key=session_key),
                                       lambda: get("laps", session_key=session_key),
                                       lambda: get("race_control", session_key=session_key))
    drivers = pd.DataFrame(drivers).drop_duplicates("driver_number")
    laps = pd.DataFrame(laps)
    if laps.empty:
        raise OpenF1Error("OpenF1 has no laps for this session")
    if "team_colour" not in drivers:
        drivers["team_colour"] = None
    laps = laps.merge(drivers[[c for c in ["driver_number", "name_acronym", "team_name", "team_colour", "full_name"] if c in drivers]],
                      on="driver_number", how="left")
    laps["Deleted"] = deleted_lap_mask(laps, pd.DataFrame(messages))
    return laps[laps["lap_duration"].notna() & ~laps["is_pit_out_lap"].fillna(False).astype(bool) & ~laps["Deleted"]]


def lap_telemetry(session_key: int, driver_number: int, start, duration_s: float) -> pd.DataFrame:
    """Car data and position for one lap, merged on time, with distance integrated from speed."""
    t0 = pd.Timestamp(start).tz_convert(None) if pd.Timestamp(start).tzinfo else pd.Timestamp(start)
    window = {
        "session_key": session_key,
        "driver_number": driver_number,
        "date>": (t0 - pd.Timedelta(seconds=1)).isoformat(),
        "date<": (t0 + pd.Timedelta(seconds=duration_s + 1)).isoformat(),
    }
    car, loc = parallel(lambda: get("car_data", **window), lambda: get("location", **window))
    car, loc = pd.DataFrame(car), pd.DataFrame(loc)
    if car.empty or loc.empty:
        raise OpenF1Error("OpenF1 has no car telemetry for this lap")
    car["t"] = _utc(car["date"])
    loc["t"] = _utc(loc["date"])
    car = car.drop_duplicates("t", keep="last")
    loc = loc.drop_duplicates("t", keep="last")
    loc = loc.rename(columns={"t": "position_time"})
    loc_cols = ["position_time", "x", "y", *(["z"] if "z" in loc else [])]
    tel = pd.merge_asof(car.sort_values("t"), loc[loc_cols].sort_values("position_time"),
                        left_on="t", right_on="position_time", direction="nearest",
                        tolerance=pd.Timedelta(seconds=0.5))
    tel = tel[(tel["t"] >= t0) & (tel["t"] <= t0 + pd.Timedelta(seconds=duration_s))]
    if len(tel) < 2:
        raise OpenF1Error("OpenF1 has fewer than two telemetry samples inside this lap")
    secs = (tel["t"] - t0).dt.total_seconds().to_numpy()
    speed_ms = tel["speed"].to_numpy(dtype=float) / 3.6
    dist = np.concatenate([[0.0], np.cumsum(np.diff(secs) * (speed_ms[1:] + speed_ms[:-1]) / 2)])
    frame = {
        "Time": pd.to_timedelta(secs, unit="s"),
        "Distance": dist,
        "Speed": tel["speed"].astype(float).to_numpy(),
        "Throttle": tel["throttle"].astype(float).to_numpy(),
        "Brake": pd.array([bool(value > 0) if pd.notna(value) else pd.NA for value in tel["brake"]], dtype="boolean"),
        "nGear": tel["n_gear"].astype(float).to_numpy(),
        "DRS": tel["drs"].to_numpy(),
        "X": tel["x"].astype(float).to_numpy(),
        "Y": tel["y"].astype(float).to_numpy(),
        "PositionOffsetS": (tel["t"] - tel["position_time"]).dt.total_seconds().abs().to_numpy(),
        "PositionTime": pd.to_timedelta((tel["position_time"] - t0).dt.total_seconds().to_numpy(), unit="s"),
    }
    if "z" in tel:
        frame["Z"] = tel["z"].astype(float).to_numpy()
    return pd.DataFrame(frame)


def _circuit(circuit_key: int, year: int) -> dict:
    path = CACHE / "circuits" / f"{circuit_key}_{year}.json"
    if path.exists():
        return json.loads(path.read_text())
    resp = _http_get(f"https://api.multiviewer.app/api/v1/circuits/{circuit_key}/{year}", headers=HEADERS,
                     timeout=20)
    resp.raise_for_status()
    data = resp.json()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return data


def circuit_pit_loss(circuit_key: int, year: int) -> dict[str, float] | None:
    """Reference time lost to a pit stop at this circuit: green flag, under VSC and under SC (seconds)."""
    try:
        loss = _circuit(circuit_key, year).get("pitLoss") or {}
        out = {k: float(loss[k]) for k in ("normal", "vsc", "sc") if loss.get(k) not in (None, "")}
        return out if "normal" in out else None
    except (requests.RequestException, ValueError):
        return None


def circuit_info(circuit_key: int, year: int) -> tuple[pd.DataFrame, float]:
    """Corners (X, Y, Number, Letter, Angle) and map rotation from the MultiViewer circuit API."""
    data = _circuit(circuit_key, year)
    corners = pd.DataFrame(
        {
            "X": [c["trackPosition"]["x"] for c in data["corners"]],
            "Y": [c["trackPosition"]["y"] for c in data["corners"]],
            "Number": [c["number"] for c in data["corners"]],
            "Letter": [c.get("letter") or "" for c in data["corners"]],
            "Angle": [c["angle"] for c in data["corners"]],
        }
    )
    return corners, float(data.get("rotation", 0))


def track_outline(year: int, race_date_utc, circuit_key: int | None, session_name: str = "Race") -> dict | None:
    """The circuit as a line split into the three timing sectors.

    From 2023 (OpenF1's coverage) it's the race's fastest lap as actually
    driven, cut where that lap's official sector times end. Before that it
    falls back to the MultiViewer outline, split by the same time shares
    (approximate). Returns x, y, the sector boundary indices and rotation.
    """
    rotation = 0.0
    try:
        circuit = _circuit(circuit_key, year) if circuit_key else {}
        rotation = float(circuit.get("rotation", 0))
    except (requests.RequestException, ValueError):
        circuit = {}

    try:
        session = find_session(year, race_date_utc, session_name)
        laps = session_laps(session["session_key"])
        laps = laps.dropna(subset=["duration_sector_1", "duration_sector_2", "duration_sector_3"])
        median = laps["lap_duration"].median()
        laps = laps[(laps["lap_duration"] > 0.85 * median) & (laps["lap_number"] > 1)]
        lap = laps.loc[laps["lap_duration"].idxmin()]
        tel = lap_telemetry(session["session_key"], int(lap["driver_number"]), lap["date_start"],
                            float(lap["lap_duration"]))
        secs = tel["Time"].dt.total_seconds().to_numpy()
        s1 = float(lap["duration_sector_1"])
        s2 = s1 + float(lap["duration_sector_2"])
        return {"x": tel["X"].to_numpy(), "y": tel["Y"].to_numpy(),
                "splits": [int(np.searchsorted(secs, s1)), int(np.searchsorted(secs, s2))],
                "rotation": rotation, "source": "fastest lap"}
    except (OpenF1Error, requests.RequestException, KeyError, ValueError):
        pass

    if circuit.get("x"):
        x, y = np.asarray(circuit["x"], float), np.asarray(circuit["y"], float)
        t = np.asarray(circuit.get("trackPositionTime") or np.linspace(0, 1, len(x)), float)
        frac = t / t[-1]
        return {"x": x, "y": y, "splits": [int(np.searchsorted(frac, 1 / 3)), int(np.searchsorted(frac, 2 / 3))],
                "rotation": rotation, "source": "circuit outline (approximate sectors)"}
    return None
