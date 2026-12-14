"""Load two drivers' fastest laps (with telemetry) from one session."""

import re
from dataclasses import dataclass
from functools import cached_property

import fastf1
import pandas as pd
from fastf1.exceptions import DataNotLoadedError

from gridpulse import snapshots
from gridpulse.deploy import hosted
from gridpulse.onboard.compare import corner_distances
from gridpulse.onboard.quality import comparison_issues
from gridpulse.session import TimingUnavailable, enable_cache, load_session, refused_recently, remember_refusal
from gridpulse.sources import openf1
from gridpulse.style import FALLBACK_TEAM_COLOR, teammate_color

SESSION_NAMES = {
    "Q": "Qualifying",
    "R": "Race",
    "SQ": "Sprint Qualifying",
    "S": "Sprint",
    "FP1": "Practice 1",
    "FP2": "Practice 2",
    "FP3": "Practice 3",
}

# Distinct comparison colours when team identity cannot distinguish the two laps.
COMPARISON_COLORS = ("#0072B2", "#D55E00")

def team_color(value) -> str:
    """Use this session's team colour; missing metadata gets a neutral fallback."""
    color = str(value).strip().lstrip("#")
    return f"#{color.upper()}" if re.fullmatch(r"[0-9a-fA-F]{6}", color) else FALLBACK_TEAM_COLOR


@dataclass
class DriverLap:
    driver: str
    team: str
    lap_time: pd.Timedelta
    sectors: tuple[pd.Timedelta, pd.Timedelta, pd.Timedelta]
    compound: str
    tyre_life: float
    lap_number: int
    telemetry: pd.DataFrame
    team_color: str = FALLBACK_TEAM_COLOR
    timing_segments: tuple = ()
    racing_number: str | None = None
    lap_start_utc: str | None = None
    lap_start_ms: int | None = None


@dataclass
class OnboardData:
    name: str
    session_name: str
    ref: DriverLap
    other: DriverLap
    corners: pd.DataFrame
    rotation: float
    source: str = "F1 live timing"

    @property
    def colors(self) -> tuple[str, str]:
        base = team_color(self.ref.team_color)
        if self.comparison_colors:
            return base, teammate_color(base, self.ref.team)
        return base, team_color(self.other.team_color)

    @property
    def comparison_colors(self) -> bool:
        return (self.ref.team == self.other.team
                or team_color(self.ref.team_color) == team_color(self.other.team_color))

    @property
    def dashes(self) -> tuple[str, str]:
        return ("solid", "dash") if self.comparison_colors else ("solid", "solid")

    @property
    def labels(self) -> tuple[str, str]:
        return tuple(f"{lap.driver} · L{lap.lap_number}" for lap in (self.ref, self.other))


def session_drivers(session) -> pd.DataFrame:
    """Drivers in classification order with their team, for pickers."""
    res = session.results.sort_values("Position")
    return pd.DataFrame({"Driver": res["Abbreviation"], "Team": res["TeamName"],
                         "FullName": res.get("FullName", res["Abbreviation"])}).reset_index(drop=True)


def teammate_of(drivers: pd.DataFrame, driver: str) -> str | None:
    team = drivers.loc[drivers["Driver"] == driver, "Team"]
    if team.empty:
        return None
    mates = drivers[(drivers["Team"] == team.iloc[0]) & (drivers["Driver"] != driver)]
    return mates["Driver"].iloc[0] if not mates.empty else None


def fastest_lap(session, driver: str, lap_number: int | None = None) -> DriverLap:
    mine = session.laps.pick_drivers(driver)
    if lap_number is None:
        lap = mine.pick_fastest()
    else:
        selected = mine[(mine["LapNumber"] == lap_number) & mine["LapTime"].notna()]
        if "Deleted" in selected:
            selected = selected[~selected["Deleted"].eq(True)]
        if selected.empty:
            raise ValueError(f"{driver} lap {lap_number} has no valid lap time in this session")
        lap = selected.iloc[0]
    if lap is None or pd.isna(lap["LapTime"]):
        raise ValueError(f"{driver} has no timed lap in this session")
    tel = lap.get_telemetry()
    result = session.results[session.results["Abbreviation"] == driver]
    color = result["TeamColor"].iloc[0] if "TeamColor" in result and not result.empty else None
    return DriverLap(
        driver=driver,
        team=lap["Team"],
        lap_time=lap["LapTime"],
        sectors=(lap["Sector1Time"], lap["Sector2Time"], lap["Sector3Time"]),
        compound=lap["Compound"] if isinstance(lap["Compound"], str) else "UNKNOWN",
        tyre_life=lap["TyreLife"],
        lap_number=int(lap["LapNumber"]),
        telemetry=pd.DataFrame(tel[["Time", "Distance", "Speed", "Throttle", "Brake", "nGear", "DRS", "X", "Y",
                                    *(["Z"] if "Z" in tel else [])]]),
        team_color=team_color(color),
        racing_number=str(lap["DriverNumber"]) if pd.notna(lap.get("DriverNumber")) else None,
    )


def load_session_with_telemetry(year: int, event, kind: str):
    return load_session(year, event, kind, telemetry=True)


def compare(session, ref_driver: str, other_driver: str, ref_lap: int | None = None,
            other_lap: int | None = None) -> OnboardData:
    info = session.get_circuit_info()
    return OnboardData(
        name=f"{session.event.year} {session.event['EventName']}",
        session_name=session.name,
        ref=fastest_lap(session, ref_driver, ref_lap),
        other=fastest_lap(session, other_driver, other_lap),
        corners=pd.DataFrame(info.corners),
        rotation=float(info.rotation),
    )


class FastF1Weekend:
    """A FastF1 session behind the small interface the onboard page and report use."""

    def __init__(self, session, year: int, round_number: int, kind: str):
        self.session = session
        self.name = f"{session.event.year} {session.event['EventName']}"
        self.session_name = session.name
        self.source = "F1 live timing"
        self._where = (year, round_number, kind)
        self._openf1 = None

    def drivers(self) -> pd.DataFrame:
        """Drivers with a timed lap, fastest first (in a race that isn't the classification order)."""
        drivers = session_drivers(self.session).set_index("Driver")
        team = drivers["Team"]
        laps = self.session.laps.dropna(subset=["LapTime"])
        if "IsPersonalBest" in laps and laps["IsPersonalBest"].eq(True).any():
            laps = laps[laps["IsPersonalBest"].eq(True)]  # the laps pick_fastest chooses from: no deleted laps
        best = laps.groupby("Driver")["LapTime"].min().sort_values()
        return pd.DataFrame({"Driver": best.index, "Team": best.index.map(team),
                             "FullName": best.index.map(drivers["FullName"])}).reset_index(drop=True)

    def lap_options(self, driver: str) -> pd.DataFrame:
        laps = self.session.laps.pick_drivers(driver).dropna(subset=["LapTime"])
        if "Deleted" in laps:
            laps = laps[~laps["Deleted"].eq(True)]
        if "PitOutTime" in laps:
            laps = laps[laps["PitOutTime"].isna()]
        return pd.DataFrame({"Lap": laps["LapNumber"].astype(int), "LapTime": laps["LapTime"],
                             "Compound": laps["Compound"], "TyreLife": laps["TyreLife"]}).sort_values("Lap")

    def compare(self, ref: str, other: str, ref_lap: int | None = None,
                other_lap: int | None = None) -> OnboardData:
        try:
            out = compare(self.session, ref, other, ref_lap, other_lap)
            self._enrich_timing_segments(out)
            return out
        except (KeyError, DataNotLoadedError):
            if ref_lap is not None or other_lap is not None:
                raise ValueError("The archive has no telemetry for one of the selected laps. Choose another lap.") from None
            # The archive sometimes has a session's laps but not every car's telemetry.
            year = self._where[0]
            if year < openf1.FIRST_SEASON:
                raise ValueError(f"F1's archive has no car telemetry for {ref} or {other} in this session") from None
            if self._openf1 is None:
                self._openf1 = OpenF1Weekend(*self._where)
            return self._openf1.compare(ref, other)

    def _enrich_timing_segments(self, out: OnboardData) -> None:
        year = self._where[0] if getattr(self, "_where", None) else 0
        if year < openf1.FIRST_SEASON or snapshots.offline():
            return
        if out.ref.timing_segments and out.other.timing_segments:
            return
        try:
            if self._openf1 is None:
                self._openf1 = OpenF1Weekend(*self._where)
            laps = self._openf1.laps
            for dl in (out.ref, out.other):
                if dl.timing_segments:
                    continue
                mine = laps[laps["name_acronym"] == dl.driver]
                hit = mine[mine["lap_number"] == dl.lap_number]
                if hit.empty:
                    dur = dl.lap_time.total_seconds()
                    hit = mine[(mine["lap_duration"] - dur).abs() < 0.005]
                if not hit.empty:
                    row = hit.iloc[0]
                    dl.lap_start_utc, dl.lap_start_ms = openf1.lap_start_utc(row.get("date_start"))
                    dl.timing_segments = tuple(
                        tuple(int(v) if pd.notna(v) else None for v in values)
                        if isinstance(values, (tuple, list)) else ()
                        for values in (row.get(f"segments_sector_{i}") for i in (1, 2, 3))
                    )
        except Exception:
            return

    def session_laps_df(self) -> pd.DataFrame | None:
        return getattr(self.session, "laps", None)

    def is_wet(self, data: OnboardData | None = None) -> bool:
        if data is not None and any(str(lap.compound).upper() in ("INTERMEDIATE", "WET")
                                    for lap in (data.ref, data.other)):
            return True
        wx = getattr(self.session, "weather_data", None)
        if wx is None or wx.empty or "Rainfall" not in wx:
            return False
        rain = wx["Rainfall"].fillna(False).astype(bool)
        if not rain.any():
            return False
        if data is not None and "Time" in wx and hasattr(self.session, "laps"):
            laps = self.session.laps
            windows = []
            for dl in (data.ref, data.other):
                hit = laps[(laps["Driver"] == dl.driver) & (laps["LapNumber"] == dl.lap_number)]
                if not hit.empty and "Time" in hit and pd.notna(hit.iloc[0]["Time"]):
                    end_t = hit.iloc[0]["Time"]
                    windows.append((end_t - dl.lap_time - pd.Timedelta(minutes=2), end_t + pd.Timedelta(minutes=1)))
            if windows:
                mask = pd.Series(False, index=wx.index)
                for t0, t1 in windows:
                    mask = mask | ((wx["Time"] >= t0) & (wx["Time"] <= t1))
                if mask.any():
                    return bool(rain[mask].any())
        return bool(rain.any())


class OpenF1Weekend:
    """The same interface, fed from OpenF1 when F1's archive won't serve the session."""

    def __init__(self, year: int, round_number: int, kind: str):
        enable_cache()
        event = fastf1.get_event_schedule(year, include_testing=False).get_event_by_round(round_number)
        self.year = year
        self.session = openf1.weekend_session(year, event["Session5DateUtc"], kind)
        sk = self.session["session_key"]
        self.laps, stints = openf1.parallel(lambda: openf1.session_laps(sk), lambda: openf1.get("stints", session_key=sk))
        self.stints = pd.DataFrame(stints)
        self.name = f"{year} {event['EventName']}"
        self.session_name = openf1.ONBOARD_SESSION_NAMES[kind]
        self.source = "OpenF1"

    def drivers(self) -> pd.DataFrame:
        valid = self.laps[~self.laps["Deleted"]] if "Deleted" in self.laps else self.laps
        best = valid.sort_values("lap_duration").drop_duplicates("driver_number")
        return pd.DataFrame({"Driver": best["name_acronym"], "Team": best["team_name"],
                             "FullName": best.get("full_name", best["name_acronym"])}).reset_index(drop=True)

    def fastest_lap(self, driver: str) -> DriverLap:
        return self.lap(driver)

    def lap_options(self, driver: str) -> pd.DataFrame:
        mine = self.laps[self.laps["name_acronym"] == driver].copy()
        if "Deleted" in mine:
            mine = mine[~mine["Deleted"]]
        compounds, ages = [], []
        for row in mine.itertuples():
            compound, age = self.tyre_info(row.driver_number, row.lap_number)
            compounds.append(compound)
            ages.append(age)
        return pd.DataFrame({"Lap": mine["lap_number"].astype(int),
                             "LapTime": pd.to_timedelta(mine["lap_duration"], unit="s"),
                             "Compound": compounds, "TyreLife": ages}).sort_values("Lap")

    @cached_property
    def _stints_by_driver(self) -> dict[int, list[tuple[int, int, str, float]]]:
        """Index the weekend once, preserving the feed's order for overlapping stints."""
        by_driver = {}
        for stint in self.stints.itertuples():
            by_driver.setdefault(stint.driver_number, []).append(
                (stint.lap_start, stint.lap_end, stint.compound, stint.tyre_age_at_start)
            )
        return by_driver

    def tyre_info(self, driver_number: int, lap_number: int) -> tuple[str, float]:
        for start, end, compound, age in self._stints_by_driver.get(driver_number, ()):
            if start <= lap_number <= end:
                return compound, age + lap_number - start + 1 if pd.notna(age) else float("nan")
        return "UNKNOWN", float("nan")

    def lap(self, driver: str, lap_number: int | None = None) -> DriverLap:
        mine = self.laps[self.laps["name_acronym"] == driver]
        if "Deleted" in mine:
            mine = mine[~mine["Deleted"]]
        if lap_number is not None:
            mine = mine[mine["lap_number"] == lap_number]
        if mine.empty:
            label = f" lap {lap_number}" if lap_number is not None else ""
            raise ValueError(f"{driver}{label} has no valid timed lap in this session")
        lap = mine.loc[mine["lap_duration"].idxmin()]
        compound, age = self.tyre_info(lap["driver_number"], lap["lap_number"])
        start_utc, start_ms = openf1.lap_start_utc(lap.get("date_start"))
        sec = lambda k: pd.to_timedelta(lap[k], unit="s") if pd.notna(lap[k]) else pd.NaT  # noqa: E731
        return DriverLap(
            driver=driver,
            team=lap["team_name"],
            lap_time=pd.to_timedelta(lap["lap_duration"], unit="s"),
            sectors=(sec("duration_sector_1"), sec("duration_sector_2"), sec("duration_sector_3")),
            compound=compound,
            tyre_life=age,
            lap_number=int(lap["lap_number"]),
            telemetry=openf1.lap_telemetry(
                self.session["session_key"], int(lap["driver_number"]), lap["date_start"], float(lap["lap_duration"])
            ),
            team_color=team_color(lap.get("team_colour")),
            racing_number=str(int(lap["driver_number"])),
            lap_start_utc=start_utc,
            lap_start_ms=start_ms,
            timing_segments=tuple(
                tuple(int(v) if pd.notna(v) else None for v in values)
                if isinstance(values, (tuple, list)) else ()
                for values in (lap.get(f"segments_sector_{i}") for i in (1, 2, 3))
            ),
        )

    def compare(self, ref: str, other: str, ref_lap: int | None = None,
                other_lap: int | None = None) -> OnboardData:
        ref_lap, other_lap, (corners, rotation) = openf1.parallel(
            lambda: self.lap(ref, ref_lap), lambda: self.lap(other, other_lap),
            lambda: openf1.circuit_info(self.session["circuit_key"], self.year))
        if comparison_issues(ref_lap.telemetry) or comparison_issues(other_lap.telemetry):
            corners = corners.iloc[:0].assign(Distance=pd.Series(dtype=float))
        else:
            corners["Distance"] = corner_distances(corners, ref_lap.telemetry)
        return OnboardData(name=self.name, session_name=self.session_name, ref=ref_lap, other=other_lap,
                           corners=corners.sort_values("Distance").reset_index(drop=True), rotation=rotation,
                           source=self.source)

    def session_laps_df(self) -> pd.DataFrame | None:
        return getattr(self, "laps", None)

    def is_wet(self, data: OnboardData | None = None) -> bool:
        if data is not None and any(str(lap.compound).upper() in ("INTERMEDIATE", "WET")
                                    for lap in (data.ref, data.other)):
            return True
        try:
            if not hasattr(self, "_weather"):
                self._weather = pd.DataFrame(openf1.get("weather", session_key=self.session["session_key"]))
            wx = self._weather
        except Exception:
            return False
        if wx.empty or "rainfall" not in wx:
            return False
        rain = pd.to_numeric(wx["rainfall"], errors="coerce").fillna(0) > 0
        if not rain.any():
            return False
        if data is not None and "date" in wx and hasattr(self, "laps") and "date_start" in self.laps:
            wx_t = pd.to_datetime(wx["date"], utc=True, format="ISO8601", errors="coerce")
            windows = []
            for dl in (data.ref, data.other):
                hit = self.laps[(self.laps["name_acronym"] == dl.driver) & (self.laps["lap_number"] == dl.lap_number)]
                if not hit.empty and pd.notna(hit.iloc[0]["date_start"]):
                    t0 = pd.to_datetime(hit.iloc[0]["date_start"], utc=True, format="ISO8601", errors="coerce")
                    if pd.notna(t0):
                        windows.append((t0 - pd.Timedelta(minutes=2), t0 + dl.lap_time + pd.Timedelta(minutes=1)))
            if windows and wx_t.notna().any():
                mask = pd.Series(False, index=wx.index)
                for t0, t1 in windows:
                    mask = mask | ((wx_t >= t0) & (wx_t <= t1))
                if mask.any():
                    return bool(rain[mask].any())
        return bool(rain.any())


def load_weekend(year: int, round_number: int, kind: str):
    """F1's archive (with car telemetry) if it answers, otherwise OpenF1."""
    if snapshots.offline():
        raise TimingUnavailable("Onboard laps aren't saved with the snapshots, and GridPulse is running offline.")
    key = f"{year}-{round_number}-{kind}"
    archive_error = TimingUnavailable(f"F1's live-timing archive refused {year} round {round_number} recently.")
    # On a public server the archive's telemetry (about 100 MB a session) is too heavy when OpenF1
    # can serve just the two laps compared.
    light = hosted() and year >= openf1.FIRST_SEASON
    if not light and not refused_recently(key):
        try:
            return FastF1Weekend(load_session_with_telemetry(year, round_number, kind), year, round_number, kind)
        except TimingUnavailable as exc:
            archive_error = exc
            remember_refusal(key)
    try:
        return OpenF1Weekend(year, round_number, kind)
    except openf1.OpenF1Error as exc:
        raise TimingUnavailable(f"{archive_error} OpenF1 couldn't provide it either: {exc}") from None
