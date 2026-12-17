"""GridPulse pit wall: replay any race lap by lap, the way a strategy desk sees it.

Run with `gridpulse pitwall` (or `streamlit run gridpulse/pitwall/app.py`).
"""

import html
import sys
import time
from pathlib import Path

import pandas as pd
import streamlit as st

# The streamlit console script adds the script directory, which is two levels below the package root.
_root = str(Path(__file__).resolve().parents[2])
if _root not in sys.path:
    sys.path.insert(0, _root)

from gridpulse.pitwall.freshness import forget_stale_modules

# Before anything else from gridpulse is imported: after an update on Streamlit Community Cloud, modules
# loaded by the previous commit would otherwise stay in memory (see freshness.py).
forget_stale_modules()

from gridpulse import snapshots
from gridpulse.branding import NAME
from gridpulse.pitwall import (
    about_page,
    browser_memory,
    charts,
    circuits_page,
    driver_picker,
    drivers_page,
    dtm_page,
    event_names,
    explain,
    home_page,
    learn_page,
    live,
    onboard_page,
    quali_page,
    replay_navigation,
    season_page,
    styles,
    teams_page,
    ui,
    views,
)
from gridpulse.pitwall.data import FIRST_SEASON, RaceData, lap_clock, load_race
from gridpulse.pitwall.events import fastest_lap_candidates, neutralised_banner, rank_sectors
from gridpulse.pitwall.events import fastest_sectors as fastest_sectors
from gridpulse.pitwall.navigation import (
    cached_races,
    default_round,
    driver_codes,
    integer,
    replay_params,
    select_season,
)
from gridpulse.pitwall.replay_navigation import VIEWS
from gridpulse.pitwall.timeline import event_timeline, known_events
from gridpulse.pitwall.timing import format_lap_time, neutralised_periods, timing_tower
from gridpulse.pitwall.tower import timing_tower as tower_component
from gridpulse.radio import transcribe, translate
from gridpulse.session import TimingUnavailable
from gridpulse.sources.weather import rain_at

SPEEDS = {"1×": 2.0, "2×": 1.0, "4×": 0.5}  # seconds per lap


def cached_race(year: int, round_number: int, kind: str = "R") -> RaceData:
    return compatible_race(_cached_race(year, round_number, kind, snapshots.revision(year)))


def compatible_race(race: RaceData) -> RaceData:
    """Migrate old in-memory cache objects during an app upgrade.

    Missing distance metadata is safe for completed replays, but cannot establish
    a live race's scheduled distance. Check instance state, not new class defaults.
    """
    if "distance_known" not in vars(race):
        race.distance_known = not getattr(race, "is_live", False)
    return race


@st.cache_resource(show_spinner=False, max_entries=6)
def _cached_race(year: int, round_number: int, kind: str, revision: tuple) -> RaceData:
    return load_race(year, round_number, kind)


def apply_link() -> None:
    """Open the race a link names (?year=2026&round=15, &session=sprint), once per link."""
    ss = st.session_state
    params = st.query_params
    wanted = tuple(sorted(dict(params).items()))
    if not params or ss.get("link_applied") == wanted:
        return
    ss.link_applied = wanted
    # Home opens the default race without naming a season or round.
    if "year" not in params and "round" not in params and params.get("mode") == "replay":
        ss.no_spoilers = True
        ss.playing = False
        ss.pop("race_key", None)
        if params.get("view") in VIEWS:
            ss.view = params["view"]
        return
    if not params.get("year"):
        return
    try:
        year = int(params["year"])
        round_number = int(params["round"]) if params.get("round") else None
    except ValueError:
        return
    if FIRST_SEASON <= year <= pd.Timestamp.now().year:
        ss.race_year = year
        if round_number:
            ss.race_pick = round_number
        ss.race_session = "Sprint" if params.get("session") == "sprint" else "Race"
        ss.no_spoilers = params.get("mode") == "replay"
        ss.pending_replay = dict(params)


def choose_race() -> tuple[int, int, str]:
    ss = st.session_state
    apply_link()
    this_year = pd.Timestamp.now().year
    if "race_year" not in ss and "selected_year" not in ss:
        # A new visitor can start without a schedule request or timing download.
        ss.race_year = next((y for y in range(this_year, FIRST_SEASON - 1, -1)
                             if not snapshots.races(y).empty), this_year)
    archive = st.sidebar.expander("Season & archive", expanded=False)
    year = select_season(range(this_year, FIRST_SEASON - 1, -1), key="race_year", target=archive)
    if archive.button("Check latest races", key="refresh_calendar", icon=":material/refresh:",
                         disabled=snapshots.offline(), help="Fetch the full calendar, including races not saved locally."):
        cached_races.clear()
        ss.live_calendar_years = {*ss.get("live_calendar_years", set()), year}
    saved = snapshots.races(year)
    linked = ss.get("pending_replay", {})
    requested = integer(linked.get("round")) if integer(linked.get("year")) == year else None
    if requested is not None and requested not in set(saved.RoundNumber):
        # Keep an unsaved linked session in the full calendar after its URL is consumed.
        ss.live_calendar_years = {*ss.get("live_calendar_years", set()), year}
    use_saved = not saved.empty and year not in ss.get("live_calendar_years", set()) \
        and (requested is None or requested in set(saved.RoundNumber))
    races = saved if use_saved else cached_races(year)
    ss.replay_from_snapshot = use_saved
    if races.empty:
        st.info(f"No {year} races have finished yet. Pick an earlier season.")
        st.stop()
    rounds = races["RoundNumber"].astype(int).tolist()
    labels = {
        int(r.RoundNumber): f"R{r.RoundNumber} · {event_names.title(year, r.EventName, r.Location)}"
        + (" · Sprint" if "sprint" in str(getattr(r, "EventFormat", "")).lower() else "")
        for r in races.itertuples()
    }
    if ss.get("race_pick") not in rounds:
        ss.race_pick = default_round(year, rounds)
    round_number = st.sidebar.selectbox("Grand Prix", rounds, format_func=labels.get, key="race_pick")
    if use_saved:
        archive.caption("Saved races open without a download. Check latest races for the full calendar.")
    kind = "R"
    if "sprint" in str(races.set_index("RoundNumber").loc[round_number, "EventFormat"]):
        ss.setdefault("race_session", "Race")  # set here, not as a default, since a link may set it too
        session = st.sidebar.segmented_control("Session", ["Race", "Sprint"], key="race_session", required=True)
        kind = "S" if session == "Sprint" else "R"
    ss.selected_race = (year, round_number, kind)
    return year, round_number, kind


def restore_replay() -> None:
    """Keep a non-widget copy: Streamlit removes widgets when another page opens."""
    ss = st.session_state
    saved = ss.get("saved_replay", {})
    if not saved or "lap" in ss:
        return
    for key, value in saved.items():
        if key not in ss:
            ss[key] = value
    ss.playing = False
    if not st.query_params and 'race_key' not in ss:
        ss.pending_replay = replay_params(saved.get('race_year'), saved.get('race_pick'),
                                          'S' if saved.get('race_session') == 'Sprint' else 'R',
                                          lap=saved.get('lap'), focus=saved.get('focus', []),
                                          view=saved.get('view', 'Gaps'), no_spoilers=True)


def remember_replay() -> None:
    ss = st.session_state
    keys = ("race_year", "race_pick", "race_session", "no_spoilers", "lap", "focus", "view", "speed")
    ss.saved_replay = {key: ss[key] for key in keys if key in ss}


def reset_for_new_race(key, race: RaceData) -> None:
    """Start an analysis at the flag, or a spoiler-free replay at the start."""
    ss = st.session_state
    # Widget state is dropped while another page is open, so also reset if it's gone.
    mode = ss.get("no_spoilers", False)
    if ss.get("race_key") != key or ss.get("replay_mode") != mode or "lap" not in ss or "focus" not in ss:
        ss.race_key = key
        ss.replay_mode = mode
        ss.lap = 1 if mode else race.total_laps
        ss.playing = False
        ss.focus = starting_order(race)[:3] if mode else race.finish_order[:3]
        ss.pop("goto_lap", None)
        ss.pop("window_actual", None)
    pending = ss.pop("pending_replay", {})
    if integer(pending.get("year")) == race.year and integer(pending.get("round")) == race.round_number:
        if "lap" in pending:
            ss.lap = min(max(integer(pending["lap"], ss.lap), 1), race.total_laps)
        if "drivers" in pending:
            ss.focus = [d for d in driver_codes(pending["drivers"]) if d in set(race.entrants["Driver"])]
            if ss.focus:
                ss.window_driver = ss.focus[0]
        if pending.get("view") in VIEWS:
            ss.view = pending["view"]


def starting_order(race: RaceData) -> list[str]:
    results = race.results
    if "GridPosition" in results:
        grid = pd.to_numeric(results["GridPosition"], errors="coerce")
        results = results.assign(_grid=grid.where(grid > 0).fillna(999))
        results = results.sort_values(["_grid", "Abbreviation"], kind="stable")
        return [d for d in results["Abbreviation"] if d in set(race.entrants["Driver"])]
    return race.entrants["Driver"].sort_values().tolist()


def sync_replay_link(race: RaceData) -> None:
    ss = st.session_state
    params = replay_params(race.year, race.round_number, "S" if race.session_name == "Sprint" else "R",
                           lap=ss.lap, focus=ss.focus, view=ss.view, no_spoilers=ss.no_spoilers)
    if dict(st.query_params) != params:
        st.query_params.from_dict(params)
    ss.link_applied = tuple(sorted(params.items()))
    remember_replay()


def weather_at(race: RaceData, time) -> pd.Series | None:
    w = race.weather[race.weather["Time"] <= time]
    return w.iloc[-1] if not w.empty else None


def replay_controls(total_laps: int, *, live_feed: bool = False) -> None:
    """Media-player style bar: restart, play/pause, speed, lap slider."""
    ss = st.session_state

    def toggle_play():
        if not ss.playing and ss.lap >= total_laps:
            ss.lap = 1
        ss.playing = not ss.playing

    def restart():
        ss.lap, ss.playing = 1, False

    def jump():
        if ss.get("goto_lap"):
            ss.lap = int(min(max(ss.goto_lap, 1), total_laps))
            ss.goto_lap = None  # clear the box so the slider stays the source of truth

    if not live_feed:
        state = "Playing" if ss.playing else "Finish" if ss.lap == total_laps else "Paused"
        st.html(f'<div class="pl-playhead"><b>{state}</b> Lap {ss.lap} / {total_laps}</div>')
    with st.container(horizontal=True, vertical_alignment="center", key="controls", gap="small"):
        st.button("Lap 1", icon=":material/skip_previous:", on_click=restart, help="Back to the start",
                  disabled=live_feed)
        st.button(
            "Pause" if ss.playing else "Replay" if ss.lap == total_laps else "Play",
            icon=":material/pause:" if ss.playing else ":material/play_arrow:",
            on_click=toggle_play,
            type="primary",
            width=104,
            disabled=live_feed,
        )
        st.segmented_control("Speed", list(SPEEDS), key="speed", required=True, label_visibility="collapsed",
                             disabled=live_feed, help="Replay speed: 1× is two seconds per lap")
        st.number_input("Go to lap", 1, total_laps, value=None, step=1, key="goto_lap", on_change=jump,
                        placeholder="Lap…", label_visibility="collapsed", width=96,
                        disabled=ss.playing or live_feed, help="Type a lap number and press Enter")
        st.slider("Lap", 1, total_laps, key="lap", disabled=ss.playing or live_feed,
                  label_visibility="collapsed", width="stretch")


def _wind_compass(deg) -> tuple[str, str]:
    """Meteorological wind direction (degrees FROM) -> (compass label, blow-direction arrow)."""
    if pd.isna(deg):
        return "", ""
    idx = int((float(deg) % 360 + 22.5) // 45) % 8
    labels = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    arrows = ("↓", "↙", "←", "↖", "↑", "↗", "→", "↘")
    return labels[idx], arrows[idx]


def status_strip(race: RaceData, laps: pd.DataFrame, tower: pd.DataFrame, lap: int,
                 names: dict[str, str] | None = None) -> list[list[tuple[str, float, int]]]:
    leader = tower.loc[0, "Driver"]
    status = race.lap_status.get(lap, "Unknown")
    lead_time = race.lead_times.get(lap)
    weather = weather_at(race, lead_time) if lead_time is not None else None
    start_time = race.lead_times.get(1)
    start_weather = weather_at(race, start_time) if start_time is not None and lap > 1 else None
    names = names if names is not None else explain.names(race)

    timed = fastest_lap_candidates(laps)
    fastest = timed.loc[timed["LapTime"].idxmin()] if not timed.empty else None

    stats = [
        ui.stat("Lap", f"{lap}", small=f"/ {race.total_laps}" if race.distance_known else "/ ?"),
        ui.stat("Leader", "", value_html=ui.driver_dot(race.team_colors.get(leader, "#999")) + html.escape(names.get(leader, leader))),
        ui.stat("Track", "", value_html=ui.status_pill(status)),
        ui.stat(
            "Fastest lap", "–" if fastest is None else "",
            value_html=None if fastest is None else
            ui.driver_dot(race.team_colors.get(fastest["Driver"], "#999")) + html.escape(names.get(fastest["Driver"], fastest["Driver"]))
            + f' <span style="color:#A855F7">{format_lap_time(fastest["LapTime"])}</span>',
            small=f"L{int(fastest['LapNumber'])}" if fastest is not None else "",
        ),
    ]
    sectors = rank_sectors(timed, top=3)
    details = ui.sector_stats(sectors, race.team_colors, include_empty=True, names=names)
    if weather is not None:
        t_val = weather.get("TrackTemp")
        t_sub = ""
        if pd.notna(t_val) and start_weather is not None and pd.notna(start_weather.get("TrackTemp")):
            delta = float(t_val) - float(start_weather.get("TrackTemp"))
            if abs(delta) >= 0.3:
                t_sub = f"{'↑' if delta > 0 else '↓'}{abs(delta):.1f}° vs L1"
        details.append(ui.stat("Track temp", f"{t_val:.1f}°" if pd.notna(t_val) else "—", small=t_sub))

        a_val = weather.get("AirTemp")
        hum = weather.get("Humidity")
        a_sub = f"{float(hum):.0f}% RH" if pd.notna(hum) else ""
        details.append(ui.stat("Air temp", f"{a_val:.1f}°" if pd.notna(a_val) else "—", small=a_sub))

        w_spd = weather.get("WindSpeed")
        if pd.notna(w_spd):
            w_dir, w_arr = _wind_compass(weather.get("WindDirection"))
            details.append(ui.stat("Wind", f"{w_arr} {float(w_spd) * 3.6:.1f} km/h".strip(), small=w_dir))

        wet = weather.get("Rainfall")
        details.append(rain_stat(race, lap, bool(wet) if pd.notna(wet) else None))
    else:
        details.append(ui.stat("Weather", "Unavailable"))
    ui.replay_status(stats, details)
    return sectors


def rain_stat(race: RaceData, lap: int, track_wet: bool | None) -> str:
    """Rainfall in mm/h this hour (a weather-model estimate), with the track's own wet/dry sensor below."""
    mm = rain_at(race.rain_mm, lap_clock(race, lap))
    if track_wet is True:
        badge = '<span class="pl-wet-pill">Wet</span>'
        sub = f"{mm:.1f} mm/h" if mm is not None and mm > 0 else "track sensor"
        return ui.stat("Rain", "", value_html=badge, small=sub,
                       tip="F1 track rain sensor active at this lap"
                           + (f"; Open-Meteo area estimate {mm:.1f} mm/h." if mm is not None else "."))
    sensor = "sensor unavailable" if track_wet is None else "track dry"
    if mm is None:
        return ui.stat("Rain", "Unknown" if track_wet is None else "Dry")
    return ui.stat("Rain", f"{mm:.1f} mm/h", small=sensor,
                   tip="Rainfall this hour around the circuit, estimated by a weather model (Open-Meteo). "
                       "F1's own feed only reports whether the track sensor detects rain.")


NOTE_SECONDS = 3.9


def notify(race: RaceData, lap: int) -> None:
    """Pop up fastest laps, retirements, race control and the winner as the replay moves forward a lap at a time."""
    ss = st.session_state
    now = time.monotonic()
    notes = [n for n in ss.get("notes", []) if n["until"] > now and n["race"] == ss.race_key]
    if ss.get("shown_lap") == lap - 1:
        team_of = dict(zip(race.entrants["Driver"], race.entrants["Team"]))
        for e in race.events[(race.events["Lap"] == lap) & race.events["Kind"].isin(["FL", "OUT", "SC", "GREEN"])].itertuples():
            if e.Kind in ("SC", "GREEN"):  # race control: safety car, VSC, red flag, back to green
                kind = "RED" if e.Text == "Red flag" else e.Kind
                name = "Green flag" if e.Kind == "GREEN" else e.Text
                note = {"kind": kind, "name": name, "team": "Racing resumes" if e.Kind == "GREEN" else "Deployed",
                        "color": {"SC": "#F5B700", "RED": "#E10600", "GREEN": "#16A34A"}[kind]}
            else:
                note = {"kind": e.Kind, "name": race.last_names.get(e.Driver) or e.Driver,
                        "team": team_of.get(e.Driver, ""), "color": race.team_colors.get(e.Driver, "#888")}
            note["right"] = e.Text.partition(", ")[2] if e.Kind == "FL" else f"LAP {lap}"
            notes.insert(0, {**note, "until": now + NOTE_SECONDS, "race": ss.race_key})
        if lap == race.total_laps:  # the chequered flag: who won
            won = race.events[(race.events["Lap"] == lap) & race.events["Text"].str.contains(r" wins( by |$)")]
            if not won.empty:
                d = won.iloc[0]["Driver"]
                notes.insert(0, {"kind": "WIN", "name": race.last_names.get(d) or d, "team": team_of.get(d, ""),
                                 "color": race.team_colors.get(d, "#888"), "right": "P1",
                                 "until": now + NOTE_SECONDS, "race": ss.race_key})
    ss.notes = notes[:3]
    ss.shown_lap = lap
    if ss.notes:
        ui.notifications(ss.notes)


def _tower_for(race: RaceData, lap: int) -> pd.DataFrame:
    cache = st.session_state.setdefault("tower_cache", {})
    key = (id(race.laps), st.session_state.get("race_key"), lap, race.is_live)
    if key not in cache:
        if len(cache) >= 4:
            cache.pop(next(iter(cache)))
        cache[key] = timing_tower(race.laps, lap, race.retired, race.entrants, official=not race.is_live, stops=race.stops)
    return cache[key]


@st.cache_data(show_spinner=False, max_entries=8)
def render_circuit(track: dict) -> None:
    """Replay the static Plotly element until the track geometry changes."""
    st.plotly_chart(charts.circuit_map(track), width="stretch", key="chart_circuit",
                    config={"displayModeBar": False, "staticPlot": True})


def race_view(race: RaceData) -> None:
    ss = st.session_state
    pending = ss.pop("timeline_jump", None)
    if pending and pending[0] == ss.race_key:
        ss.lap = pending[1]
        ss.notes = []
        ss.shown_lap = None
    interval = SPEEDS[ss.speed]
    if ss.get("timer") != (ss.playing, interval, ss.get("feed_mode", "Replay")):
        st.rerun()  # play/pause or speed changed: rebuild the fragment with the right timer
    if ss.playing:
        ss.lap = min(ss.lap + 1, race.total_laps)
        if ss.lap >= race.total_laps:
            ss.playing = False
            st.rerun()

    live_feed = ss.get("feed_mode") == "Live"
    if live_feed:
        active = live.active_live_session()
        if not active:
            st.warning("Live feed unavailable. Choose Replay or Live sim to continue.")
            return
        expected = (race.year, race.round_number, "S" if race.session_name == "Sprint" else "R")
        if (active["year"], active["round"], active["kind"]) != expected:
            st.info("The active session changed. Refresh the page to open its live feed.")
            return
        try:
            fresh = compatible_race(live.latest_live_race(
                active["year"], active["round"], active["kind"],
                active["race_utc_iso"], active["scheduled_laps"],
            ))
        except Exception:
            st.warning("Could not refresh the live feed. Waiting for the next poll.")
            return
        delay = ss.get("live_delay", 0)
        race = live.delayed_live_race(fresh, delay)
        if race is None:
            st.info(f"Buffering {delay} s of display delay. Timing, messages, radio and strategy are hidden "
                    "until a sufficiently old snapshot is available; this view retries every 10 s.")
            return
        if not race.live_lap:
            st.info("Waiting for the first completed lap in the delayed feed.")
            return
        ss.lap = race.live_lap
        age = max(0, (live.utc_now() - race.live_observed_at).total_seconds())
        if age > max(30, delay + 20):
            st.warning(f"Live data is stale: this snapshot was received {age:.0f} s ago. "
                       "The collector may be delayed or disconnected; the display delay does not imply freshness.")
        st.caption(f"Display delay: {delay} s · snapshot age: {age:.0f} s, plus upstream latency. "
                   "All race panels use this snapshot. Adjust the delay to match your broadcast.")
    replay_controls(race.total_laps, live_feed=live_feed)
    lap = ss.lap
    if ss.get("feed_mode") == "Live sim":
        kind = "S" if race.session_name == "Sprint" else "R"
        race = live.simulated_live_race(race.year, race.round_number, kind, lap)
    focus = ss.focus
    notify(race, lap)

    laps = race.laps[race.laps["LapNumber"] <= lap]
    periods = neutralised_periods(laps)
    tower = _tower_for(race, lap)
    before_tower = _tower_for(race, lap - 1) if lap > 1 else None
    display_names = explain.names(race)
    context = explain.prepare(race, tower, lap) if ss.view == 'Strategy' and race.distance_known else None
    if race.is_live:
        ui.live_banner(race, lap, clock=lap_clock(race, lap), simulated=not live_feed)
        if not race.distance_known:
            st.caption("Race distance unconfirmed · showing completed laps only; finish-dependent projections are disabled.")
    # Answer the visitor's question before the detailed status and two-column workbench.
    styles.inject('learn.css')
    summary = explain.situation(race, tower, lap)
    running = tower.loc[~tower.Out & (tower.LapsDown == 0), 'Driver'].tolist()
    selected = ss.get('window_driver')
    if selected not in running:
        selected = next((d for d in focus if d in running), running[0] if running else None)
    if context and selected:
        summary += ' ' + explain.takeaway(race, tower, lap, selected, context)
    st.html('<div class="race-story"><strong>What is happening?</strong><p>' + html.escape(summary) + '</p>'
            + ('<small>Traffic, rival reactions, future safety cars and available tyre sets can change the decision.</small>'
               if context else '')
            + '<details class="race-help"><summary>Timing &amp; tyre terms</summary>'
            '<p><b>Gap</b>: seconds behind the leader. <b>Interval</b>: seconds behind the car immediately ahead. '
            '<b>Stops</b>: completed tyre-change visits. <b>Tyre age</b>: laps on this set.</p>'
            '<p><b>S / M / H</b>: soft, medium and hard dry-weather tyres, balancing grip and durability. '
            '<b>SC / VSC</b>: safety car / virtual safety car. Cars on track slow down, '
            'so a pit stop usually costs less time relative to them.</p>'
            '<p>Play advances timing and data lap by lap; this replay does not contain race video.</p></details></div>')
    sectors = status_strip(race, laps, tower, lap, names=display_names)
    with st.expander("Race event timeline", expanded=False):
        events = known_events(race.events, lap, ss.no_spoilers)
        action = event_timeline(events, lap, race.total_laps, ss.no_spoilers, key=f"timeline-{ss.race_key}")
        allowed = {(e["event"], e["lap"]) for e in events}
        if isinstance(action, dict) and action.get("id") and action["id"] != ss.get("timeline_click") \
                and (action.get("event"), action.get("lap")) in allowed:
            ss.timeline_click = action["id"]
            ss.timeline_jump = (ss.race_key, action["lap"])
            ss.playing = False
            st.rerun()

    with st.container(key="replay-workspace"):
        left, right = st.columns([6, 7], gap="large")
    with left, st.container(border=True, key="card-tower"):
        ui.label("Timing")
        # Rows slide and gaps count over most of the tick, so motion is continuous while playing.
        move_ms = int(interval * 1000 * 0.85) if ss.playing else 450
        on_radio = set(race.radio.loc[race.radio["Lap"] == lap, "Driver"])
        banner = neutralised_banner(race.lap_status, lap)
        clicked = tower_component(tower, race.team_colors, lap, move_ms, on_radio, focus, banner,
                                  places_gained(race, tower, lap, before_tower=before_tower),
                                  year=race.year, names=display_names)
        if isinstance(clicked, dict) and clicked.get("driver") in set(race.entrants["Driver"]) \
                and clicked.get("id") != ss.get("tower_click"):
            ss.tower_click = clicked.get("id")
            ss.playing = False
            remember_replay()
            st.switch_page(about_page.pages["Drivers"],
                           query_params={"year": str(race.year), "driver": clicked["driver"]})

    if race.track:
        with left, st.container(border=True, key="card-map"):
            ui.label(f"Circuit · {race.location}")
            map_col, list_col = st.columns([3, 2], gap="small")
            with map_col:
                render_circuit(race.track)
            with list_col:
                ui.sector_list([ranking[:2] for ranking in sectors], race.team_colors, names=display_names)

    with left, st.expander('Read the timing tower · names, tyres & gaps'):
        st.caption('Gap: seconds behind the leader. Interval: seconds behind the next car. '
                   'Soft / medium / hard are dry tyre types; tyre age counts laps on that set. '
                   'PIT means the car is in the pit lane. Stops counts completed tyre changes.')
        shown = tower[['Driver', 'Gap', 'Compound', 'TyreAge', 'Stops']].copy()
        shown['Driver'] = shown.Driver.map(explain.names(race))
        shown['Compound'] = shown.Compound.str.title()
        st.dataframe(shown.rename(columns={'Compound': 'Tyre', 'TyreAge': 'Tyre age (laps)'}),
                     hide_index=True, width='stretch')

    with right, st.container(border=True, key="card-views"):
        # Only the chosen view is drawn each tick (tabs would redraw all of them).
        view = replay_navigation.render()
        if view == "Gaps":
            ui.note("Seconds behind the leader at the end of each lap. Flat lines hold the gap, dips are pit "
                    "stops, shaded laps ran under safety car or VSC.")
            gaps = race.gaps[race.gaps["LapNumber"] <= lap]
            fig = charts.gap_chart(gaps, focus, race.team_colors, race.total_laps)
            st.plotly_chart(charts.readable(charts.shade_periods(fig, periods, lap), race.full_names), width="stretch", key="chart_trace")
            views.closing_view(race, tower, lap, focus)
        elif view == "Positions":
            ui.note("Running order at the end of each lap.")
            fig = charts.position_chart(laps, focus, race.team_colors, race.total_laps)
            st.plotly_chart(charts.readable(charts.shade_periods(fig, periods, lap), race.full_names), width="stretch", key="chart_positions")
        elif view == "Tyres":
            views.tyres_view(race, laps, tower, lap, focus)
        elif view == "Pit stops":
            views.pits_view(race, lap, focus)
        elif view == "Strategy":
            views.strategy_view(race, tower, lap, focus, context=context)
        elif view == "Pace":
            ui.note("Representative laps only: no pit laps, safety cars or yellow flags.")
            if focus:
                clean = race.clean_through(lap)
                st.plotly_chart(charts.readable(charts.pace_chart(clean, focus, race.total_laps), race.full_names), width="stretch", key="chart_pace")
        elif view == "Weather":
            views.weather_view(race, lap)
        elif view == "Radio":
            views.radio_view(race, lap, focus)
        else:
            views.messages_view(race, lap)

    with right, st.container(border=True, key="card-feed"):
        ui.label("Race feed")
        feed = with_radio(race.events, race.radio, lap).iloc[::-1]
        shown_feed = feed.head(9).copy()
        shown_feed['Text'] = shown_feed.Text.map(lambda value: explain.expand_codes(value, display_names))
        ui.race_feed(explain.situation(race, tower, lap), shown_feed, lap)
    sync_replay_link(race)
    browser_memory.write()


def places_gained(race: RaceData, tower: pd.DataFrame, lap: int, *,
                  before_tower: pd.DataFrame | None = None) -> dict[str, int]:
    """Places each running car gained (+) or lost (-) on this lap; on lap 1, against the grid."""
    if lap > 1:
        before = before_tower if before_tower is not None else timing_tower(
            race.laps, lap - 1, race.retired, race.entrants, stops=race.stops)
        before = dict(zip(before.loc[~before["Out"], "Driver"], before.loc[~before["Out"], "Pos"]))
    elif "GridPosition" in race.results:  # F1's archive has the grid; OpenF1's results don't
        grid = race.results.set_index("Abbreviation")["GridPosition"]
        before = {d: int(g) for d, g in grid.items() if pd.notna(g) and g > 0}  # 0: started from the pit lane
    else:
        return {}
    return {r.Driver: int(before[r.Driver] - r.Pos) for r in tower.itertuples() if not r.Out and r.Driver in before}


def with_radio(events: pd.DataFrame, radio: pd.DataFrame, lap: int) -> pd.DataFrame:
    """Race events up to `lap`, plus any team radio that has been transcribed, in lap order."""
    rows = []
    for c in radio[radio["Lap"].notna() & (radio["Lap"] <= lap)].itertuples():
        text = (transcribe.cached(c.Url) or {}).get("text")
        if text and st.session_state.get("radio_zh"):
            text = translate.cached(c.Url) or text
        if text:
            short = text if len(text) <= 90 else text[:87].rsplit(" ", 1)[0] + "..."
            rows.append({"Lap": int(c.Lap), "Kind": "RADIO", "Driver": c.Driver, "Text": f"{c.Driver}: “{short}”"})
    feed = pd.concat([events[events["Lap"] <= lap], pd.DataFrame(rows)], ignore_index=True)
    return feed.sort_values("Lap", kind="stable")


def race_page() -> None:
    ss = st.session_state
    restore_replay()
    ss.setdefault("playing", False)
    ss.setdefault("speed", "2×")
    ss.setdefault("view", "Gaps")  # keep the familiar overview; strategy tools are first in the switcher

    ui.sidebar_brand("Race replay, lap by lap")
    active_live = live.active_live_session()
    feed_options = ["Replay", "Live sim", "Live"] if active_live else ["Replay", "Live sim"]
    if ss.get("feed_mode") not in feed_options:
        ss.feed_mode = "Replay"
    year, round_number, kind = choose_race()
    feed_mode = st.sidebar.segmented_control(
        "Feed mode",
        feed_options,
        key="feed_mode",
        required=True,
        help="Replay opens the saved race; Live sim rebuilds each lap through the unfinished live-stream pipeline with zero future laps.",
    )
    if feed_mode in ("Live sim", "Live"):
        ss.no_spoilers = True
    if feed_mode == "Live":
        def reset_live_notifications():
            ss.notes = []
            ss.shown_lap = None
            ss.pop("timeline_jump", None)

        st.sidebar.slider("Broadcast display delay (s)", 0, 60, value=0, step=5, key="live_delay",
                          on_change=reset_live_notifications,
                          help="Minimum added delay after the server receives a snapshot. Upstream latency "
                               "and the 10 s poll interval also apply. All race panels share the delay.")
    st.sidebar.toggle("No spoilers", key="no_spoilers", disabled=feed_mode in ("Live sim", "Live"),
                      help="Start on lap 1, focus on the starting grid and hide future pit-stop overlays")
    message = "Opening saved race…" if ss.replay_from_snapshot else "Loading race data. New sessions can take up to a minute."
    event = snapshots.race_metadata(year, round_number, kind) or {}
    name = event_names.title(year, event.get('event_name', f'Round {round_number}'), event.get('location', ''))
    with ui.loading(f"Opening {year} {name}", "Preparing timing, tyres and strategy. " + message), st.spinner(message):
        try:
            if feed_mode == "Live" and active_live:
                race = live.latest_live_race(
                    active_live["year"], active_live["round"], active_live["kind"],
                    active_live["race_utc_iso"], active_live["scheduled_laps"],
                )
            else:
                race = cached_race(year, round_number, kind)
        except live.LiveFeedPending as exc:
            st.fragment(wait_for_collector, run_every=10.0)(active_live, str(exc))
            return
        except TimingUnavailable as exc:
            st.warning(str(exc), icon=":material/cloud_off:")
            st.stop()
        except Exception as exc:  # FastF1 raises a variety of errors for missing data
            st.error(f"Couldn't load this race: {exc}")
            st.stop()

    race = compatible_race(race)
    if feed_mode == "Live":
        year, round_number = race.year, race.round_number
        kind = "S" if race.session_name == "Sprint" else "R"
    reset_for_new_race((year, round_number, kind), race)
    if feed_mode == "Live" and race.live_lap:
        ss.lap = race.live_lap
        ss.playing = False
    options = sorted(race.entrants["Driver"].tolist()) if feed_mode == "Live" else (
        starting_order(race) if ss.no_spoilers else ui.driver_order(race.entrants, race.finish_order))
    display_names = explain.names(race)
    st.sidebar.multiselect("Focus drivers", options, key="focus", max_selections=6, format_func=display_names.get,
                           help="Highlighted in the tower and drawn in team colours on the charts")
    driver_picker.team_colored_picker("Focus drivers", options, race.team_colors,
                                     dict(zip(race.entrants["Driver"], race.entrants["Team"])), names=display_names)
    if len(ss.focus) == 2:
        ui.nav_link("onboard", "Compare these drivers",
                    params={"year": year, "round": round_number, "session": kind, "drivers": ",".join(ss.focus)},
                    icon=":material/compare_arrows:", target=st.sidebar)
        if ss.get("lap", 1) >= 2:
            ui.nav_link("onboard", f"Compare Lap {ss.lap} onboard",
                        params={"year": year, "round": round_number, "session": kind,
                                "drivers": ",".join(ss.focus), "mode": "laps", "lap_a": ss.lap, "lap_b": ss.lap},
                        icon=":material/speed:", target=st.sidebar)
    ui.nav_link("qualifying", "Qualifying results",
                params={"year": year, "round": round_number, "session": "SQ" if kind == "S" else "Q"},
                icon=":material/timer:", target=st.sidebar)
    ui.sidebar_footer()

    sprint = race.session_name == "Sprint"
    day = race.start_utc if race.start_utc is not None else race.date
    ui.header(
        f"{race.year} · Round {race.round_number} · {race.location}" + (" · Sprint" if sprint else ""),
        event_names.title(year, race.event_name, race.location) + (" Sprint" if sprint else ""),
        f"{day:%-d %B %Y} · " + (f"{race.total_laps} laps" if race.distance_known else "race distance unconfirmed")
        + f" · data: {race.source} · " + ("updating from the delayed live feed" if feed_mode == "Live"
                                         else "lap-by-lap replay"),
    )
    if event_names.in_malaysia(year, race.event_name, race.location):
        st.caption(f"Hosted at Sepang International Circuit, Malaysia · [Official announcement]({event_names.MALAYSIA_SOURCE})")
    if race.coverage is not None and race.coverage < 0.95:
        st.warning(f"{race.source} is missing about {1 - race.coverage:.0%} of this race's laps, so the replay has "
                   "gaps: on those laps cars can look out of order or a lap down.", icon=":material/warning:")
    interval = SPEEDS[ss.speed]
    run_every = 10.0 if feed_mode == "Live" else (interval if ss.playing else None)
    ss.timer = (ss.playing, interval, feed_mode)  # what the fragment's timer is built with
    st.fragment(race_view, run_every=run_every)(race)


def wait_for_collector(active: dict, message: str) -> None:
    try:
        live.latest_live_race(active["year"], active["round"], active["kind"],
                              active["race_utc_iso"], active["scheduled_laps"])
    except live.LiveFeedPending:
        st.info(message + " Waiting for the collector; checking again every 10 s.")
        return
    st.rerun(scope="app")


def main() -> None:
    st.set_page_config(page_title=f"{NAME} · Motorsport", page_icon="🏁", layout="wide")
    ui.inject_css()
    browser_memory.read()
    ss = st.session_state
    ss.setdefault("racing_series", "Formula 1")
    f1_visibility = "visible" if ss.racing_series == "Formula 1" else "hidden"
    dtm_visibility = "visible" if ss.racing_series == "DTM" else "hidden"
    pages = [
        st.Page(home_or_legacy_replay, title="Home", icon=":material/home:", default=True),
        st.Page(learn_page.render, title="Race guide", icon=":material/school:", url_path="learn", visibility='hidden'),
        st.Page(race_page, title="Race replay", icon=":material/sports_score:", url_path="replay", visibility=f1_visibility),
        st.Page(quali_page.render, title="Qualifying", icon=":material/timer:", url_path="qualifying", visibility=f1_visibility),
        st.Page(onboard_page.render, title="Onboard", icon=":material/speed:", url_path="onboard", visibility=f1_visibility),
        st.Page(season_page.render, title="Season", icon=":material/emoji_events:", url_path="season", visibility=f1_visibility),
        st.Page(teams_page.render, title="Teams", icon=":material/groups:", url_path="teams", visibility=f1_visibility),
        st.Page(drivers_page.render, title="Drivers", icon=":material/sports_motorsports:", url_path="drivers", visibility=f1_visibility),
        st.Page(circuits_page.render, title="Circuits", icon=":material/route:", url_path="circuits", visibility=f1_visibility),
        st.Page(dtm_page.render, title="DTM", icon=":material/directions_car:", url_path="dtm", visibility=dtm_visibility),
        st.Page(about_page.render, title="About", icon=":material/info:", url_path="about"),
    ]
    about_page.pages = {page.title: page for page in pages}
    current = st.navigation(pages, position="hidden")
    if ss.pop("switch_racing_series", False):
        target = "dtm" if ss.racing_series == "DTM" else ss.get("last_f1_page", "replay")
        st.switch_page(next(page for page in pages if page.url_path == target))
    legacy_replay = current.url_path == "" and bool(st.query_params.get("year") or st.query_params.get("round"))
    if current.url_path not in ("about", "") or legacy_replay:
        actual_series = "DTM" if current.url_path == "dtm" else "Formula 1"
        if ss.racing_series != actual_series:
            # A direct or cross-series page link also updates the switcher and visible menu.
            ss.racing_series = actual_series
            st.rerun()
        if actual_series == "Formula 1":
            ss.last_f1_page = current.url_path or "replay"

    def switch_series():
        ss.switch_racing_series = True
        ss.playing = False

    ss.sidebar_brand_slot = st.sidebar.empty()
    if current.url_path == "" and not legacy_replay:
        def enter_series():
            if ss.home_series_picker != "All series":
                ss.racing_series = ss.home_series_picker
                switch_series()

        st.sidebar.selectbox("Racing series", ["All series", "Formula 1", "DTM"], key="home_series_picker",
                             on_change=enter_series, help="Open a championship. Each series keeps its own selections.")
    else:
        st.sidebar.selectbox("Racing series", ["Formula 1", "DTM"], key="racing_series",
                             on_change=switch_series, help="Switch championships. Each series keeps its own selections.")
    ss.sidebar_pages = pages
    ss.sidebar_current_page = "replay" if legacy_replay else current.url_path
    ss.sidebar_navigation_rendered = False
    # Navigation stays above the page's filters, including while data loads or fails.
    ss.sidebar_navigation_fallback = st.sidebar.empty()
    if ss.racing_series != "DTM" or ss.sidebar_current_page != "dtm":
        ui.sidebar_navigation(fallback=True)
    current.run()
    if current.url_path != "replay":
        browser_memory.write()


def home_or_legacy_replay() -> None:
    """Existing /?year=…&round=… links still replay; a clean / is the series hub."""
    if st.query_params.get("year") or st.query_params.get("round"):
        st.switch_page(about_page.pages["Race replay"], query_params=dict(st.query_params))
    else:
        st.session_state.playing = False
        home_page.render(about_page.pages)


if __name__ == "__main__":
    main()
