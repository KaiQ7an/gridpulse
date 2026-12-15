"""Onboard page of the pit wall: fastest or explicitly chosen telemetry laps."""

import html

import pandas as pd
import streamlit as st

from gridpulse import engineering, snapshots
from gridpulse.drivers.profiles import profile as driver_profile
from gridpulse.onboard.charts import (
    corner_gains,
    delta_breakdown_chart,
    gear_usage_chart,
    longitudinal_g_figure,
    raw_telemetry_figure,
    telemetry_figure,
    track_map,
)
from gridpulse.onboard.compare import align, corner_speeds, minisectors, sector_distances, summarise
from gridpulse.onboard.data import (
    SESSION_NAMES,
    OnboardData,
    load_weekend,
    teammate_of,
)
from gridpulse.onboard.duel import sector_benchmarks_from_laps
from gridpulse.onboard.energy import driving_phases
from gridpulse.onboard.quality import comparison_issues
from gridpulse.pitwall import charts, driver_picker, duel_view, energy_view, explain, ui
from gridpulse.pitwall.data import FIRST_SEASON
from gridpulse.pitwall.navigation import cached_races, integer, replay_params, select_event, select_season
from gridpulse.pitwall.timing import format_lap_time
from gridpulse.session import TimingUnavailable


@st.cache_resource(show_spinner=False, max_entries=4)
def cached_weekend(year: int, round_number: int, kind: str, validity_version: int = 3):
    return load_weekend(year, round_number, kind)


@st.cache_data(show_spinner=False, max_entries=16)
def cached_compare(_weekend, key: tuple, ref: str, other: str, ref_lap: int | None = None,
                   other_lap: int | None = None, validity_version: int = 7) -> OnboardData:
    return _weekend.compare(ref, other, ref_lap, other_lap)


def pick_drivers(drivers: pd.DataFrame, allow_same: bool = False, *, container=None) -> tuple[str, str]:
    """First driver defaults to the fastest; the second follows them to their teammate."""
    ss = st.session_state
    names = drivers["Driver"].tolist()
    full_names = {}
    for row in drivers.to_dict("records"):
        code, full = row["Driver"], row.get("FullName")
        full_names[code] = full if pd.notna(full) and full and full != code else driver_profile("f1", code).get("name") or code
    teams = dict(zip(drivers.Driver, drivers.Team))
    if ss.get("ob_a") not in names:
        ss.ob_a = names[0]
    c1, c2 = (container or st).columns(2)
    a = c1.selectbox("Driver", names, key="ob_a", format_func=full_names.get)
    driver_picker.decorate("Driver", names, teams, key="ob_a", selected=a)
    if ss.get("ob_prev_a") != a or ss.get("ob_b") not in names or (not allow_same and ss.get("ob_b") == a):
        mate = teammate_of(drivers, a)
        ss.ob_b = mate if mate in names else next(n for n in names if n != a)
        ss.ob_prev_a = a
    others = [n for n in names if allow_same or n != a]
    b = c2.selectbox("Compared with", others, key="ob_b", format_func=full_names.get)
    driver_picker.decorate("Compared with", others, teams, key="ob_b", selected=b)
    return a, b


def pick_laps(weekend, a: str, b: str, scope: tuple, requested: dict) -> tuple[int | None, int | None]:
    ss = st.session_state
    if ss.get("ob_lap_scope") != (*scope, a, b):
        ss.ob_lap_scope = (*scope, a, b)
        ss.ob_ref_lap = ss.ob_other_lap = None
    chosen = []
    columns = st.columns(2)
    for column, (driver, key, param, label) in zip(columns, (
            (a, "ob_ref_lap", "lap_a", "Reference lap"), (b, "ob_other_lap", "lap_b", "Comparison lap"))):
        options = weekend.lap_options(driver).set_index("Lap")
        numbers = [None, *options.index.astype(int).tolist()]
        if integer(requested.get(param)) in options.index:
            ss[key] = integer(requested[param])
        elif requested.get(param):
            column.warning(f"{driver} L{requested[param]} isn't a valid available lap. Choose another below.")
        if ss.get(key) not in numbers:
            ss[key] = None

        def name(number, options=options, driver=driver):
            if number is None:
                return f"{driver} · fastest valid lap"
            row = options.loc[number]
            tyre = str(row["Compound"]).title()
            age = f" · {row['TyreLife']:.0f} laps old" if pd.notna(row["TyreLife"]) else ""
            return f"L{number} · {format_lap_time(row['LapTime'])} · {tyre}{age}"

        chosen.append(column.selectbox(label, numbers, key=key, format_func=name))
    return tuple(chosen)


def _choose_laps() -> None:
    st.session_state.ob_mode = "Choose laps"


def _swap_drivers() -> None:
    ss = st.session_state
    a, b = ss.get("ob_a"), ss.get("ob_b")
    if a and b and a != b:
        ss.ob_a, ss.ob_b = b, a
        ss.ob_prev_a = b
        ss.ob_ref_lap, ss.ob_other_lap = ss.get("ob_other_lap"), ss.get("ob_ref_lap")
        if ss.get("ob_lap_scope") and len(ss.ob_lap_scope) >= 2:
            ss.ob_lap_scope = (*ss.ob_lap_scope[:-2], b, a)


def telemetry_export(data: OnboardData) -> str:
    """Observed samples on each lap's own clock; never export interpolated controls as raw data."""
    frames = []
    channels = ["Distance", "Speed", "Throttle", "Brake", "nGear", "DRS", "X", "Y"]
    has_drs = any("DRS" in lap.telemetry and lap.telemetry["DRS"].notna().any() for lap in (data.ref, data.other))
    if not has_drs:
        channels.remove("DRS")
    for role, lap in (("Reference", data.ref), ("Comparison", data.other)):
        frame = lap.telemetry.reindex(columns=channels).copy()
        time = lap.telemetry["Time"]
        frame.insert(0, "ElapsedSeconds", time.dt.total_seconds() if pd.api.types.is_timedelta64_dtype(time)
                     else pd.to_numeric(time, errors="coerce"))
        frame.insert(0, "Lap", lap.lap_number)
        frame.insert(0, "Driver", lap.driver)
        frame.insert(0, "Role", role)
        frame.insert(0, "Source", data.source)
        frames.append(frame)
    return pd.concat(frames, ignore_index=True).to_csv(index=False)


def comparison_overview(data: OnboardData, names: tuple[str, str]) -> None:
    stats = []
    for lap, name, color in zip((data.ref, data.other), names, data.colors):
        compound = lap.compound.title() if pd.notna(lap.compound) else "Unknown tyre"
        age = f"{lap.tyre_life:.0f} laps old" if pd.notna(lap.tyre_life) else "tyre age unavailable"
        speed = pd.to_numeric(lap.telemetry.get("Speed", pd.Series(dtype=float)), errors="coerce").max()
        top_speed = f"{speed:.0f} km/h sampled peak" if pd.notna(speed) else "speed unavailable"
        stats.append(ui.stat(name, format_lap_time(lap.lap_time),
                             small=f"{compound} · {age} · {top_speed}",
                             value_html=ui.driver_dot(color) + html.escape(format_lap_time(lap.lap_time))))
    gap = (data.other.lap_time - data.ref.lap_time).total_seconds()
    if pd.isna(gap):
        stats.append(ui.stat("Lap time difference", "Unavailable"))
    elif abs(gap) < 0.0005:
        stats.append(ui.stat("Lap time difference", "Level", small="To the nearest millisecond"))
    else:
        stats.append(ui.stat("Lap time difference", f"{abs(gap):.3f} s",
                             small=f"{names[0] if gap > 0 else names[1]} faster"))
    with st.container(key="ob-overview"):
        ui.strip(stats)


def comparison_actions(data: OnboardData, year: int, round_number: int, kind: str) -> bool:
    show_energy = False
    with st.container(horizontal=True, vertical_alignment="center"):
        st.button("Swap drivers", key="ob_swap", on_click=_swap_drivers,
                  disabled=data.ref.driver == data.other.driver,
                  icon=":material/compare_arrows:")
        if st.session_state.get("ob_mode") != "Choose laps":
            st.button("Choose other laps", key="ob_choose_laps", on_click=_choose_laps,
                      icon=":material/swap_horiz:")
        if kind in ("Q", "SQ"):
            ui.nav_link("qualifying", "Qualifying board",
                        params={"year": year, "round": round_number, "session": kind,
                                "drivers": f"{data.ref.driver},{data.other.driver}"},
                        icon=":material/format_list_numbered:")
        elif kind in ("R", "S"):
            ui.nav_link("replay", "Race replay",
                        params=replay_params(year, round_number, kind, focus=[data.ref.driver, data.other.driver]),
                        icon=":material/flag:")
        st.download_button("Download raw telemetry", telemetry_export(data), mime="text/csv",
                           file_name=f"gridpulse-{year}-r{round_number}-{kind}-"
                                     f"{data.ref.driver}-L{data.ref.lap_number}-"
                                     f"{data.other.driver}-L{data.other.lap_number}.csv",
                           icon=":material/download:", on_click="ignore", key="ob_export",
                           help="CSV: original samples on each lap's elapsed clock; blanks mean unavailable. "
                                "Speed in km/h, distance in m, elapsed time in s; brake is on/off; gear is discrete.")
        if year == 2026:
            show_energy = st.toggle("2026 coasting & speed-loss zones", value=True, key="ob_energy_overlay")
    return show_energy


def _driving_profile_strip(data: OnboardData, names: tuple[str, str]) -> None:
    """Compact measured telemetry engineering strip: peak speed, full throttle, braking, lift & coast."""
    r_p, o_p = driving_phases(data.ref.telemetry), driving_phases(data.other.telemetry)
    r_obs, o_obs = float(r_p["Seconds"].sum()), float(o_p["Seconds"].sum())
    r_spd = pd.to_numeric(data.ref.telemetry.get("Speed", pd.Series(dtype=float)), errors="coerce").max()
    o_spd = pd.to_numeric(data.other.telemetry.get("Speed", pd.Series(dtype=float)), errors="coerce").max()
    items = []
    if pd.notna(r_spd) and pd.notna(o_spd):
        diff = float(r_spd - o_spd)
        who = names[0] if diff > 0 else names[1]
        detail = "Level peak speed" if abs(diff) < 0.5 else f"{who} +{abs(diff):.0f} km/h"
        items.append(ui.stat("Peak speed", f"{r_spd:.0f} vs {o_spd:.0f} km/h", small=detail))
    if r_obs > 0 and o_obs > 0:
        r_sec = r_p.groupby("Phase")["Seconds"].sum()
        o_sec = o_p.groupby("Phase")["Seconds"].sum()
        for phase, title in (("Full throttle", "Full throttle"), ("Braking", "Braking"), ("Lifted, no brake", "Lift & coast")):
            rv, ov = float(r_sec.get(phase, 0.0)), float(o_sec.get(phase, 0.0))
            rp, op = 100.0 * rv / r_obs, 100.0 * ov / o_obs
            d_s = rv - ov
            who = names[0] if d_s > 0 else names[1]
            sub = "Level" if abs(d_s) < 0.05 else f"{who} +{abs(d_s):.2f} s ({rv:.1f}s vs {ov:.1f}s)"
            items.append(ui.stat(title, f"{rp:.0f}% vs {op:.0f}%", small=sub))
    if items:
        with st.container(key="ob-profile"):
            ui.strip(items)


def _sector_summary(data: OnboardData, a: str, b: str, *, corners: pd.DataFrame | None = None,
                    mini_wins: tuple[int, int] | None = None) -> None:
    gap = (data.other.lap_time - data.ref.lap_time).total_seconds()
    sector_gaps = [
        (o - r).total_seconds() if pd.notna(o) and pd.notna(r) else float("nan")
        for r, o in zip(data.ref.sectors, data.other.sectors)
    ]
    if pd.notna(gap):
        ui.insight(summarise(a, b, gap, sector_gaps, corners if corners is not None else pd.DataFrame()))
    sector_stats = []
    for n in range(3):
        r_sec, o_sec = data.ref.sectors[n], data.other.sectors[n]
        if pd.notna(r_sec) and pd.notna(o_sec):
            r_val, o_val = r_sec.total_seconds(), o_sec.total_seconds()
            winner = a if r_val <= o_val else b
            detail = f"by {abs(o_val - r_val):.3f} s ({r_val:.3f} vs {o_val:.3f})"
            sector_stats.append(ui.stat(f"Sector {n + 1}", "", value_html=f"{html.escape(winner)}<small>{detail}</small>"))
    if mini_wins is not None:
        sector_stats.append(ui.stat("Mini-sectors", f"{a} {mini_wins[0]} · {b} {mini_wins[1]}"))
    if sector_stats:
        with st.container(key="ob-sectors"):
            ui.strip(sector_stats)


def _powertrain_traces(data, a, b):
    traces, gears = [], []
    for lap in (data.ref, data.other):
        tel = lap.telemetry
        traces.append(engineering.acceleration_trace(tel.Time, tel.Speed) if {"Time", "Speed"} <= set(tel)
                      else pd.DataFrame(columns=["Time", "G"]))
        gears.append(engineering.gear_usage(tel))
    ui.label("Longitudinal acceleration")
    ui.note("Average change in measured speed between samples, in g. Intervals over one second are omitted.")
    if any(trace.G.notna().any() for trace in traces):
        st.plotly_chart(longitudinal_g_figure(traces, data), width="stretch", key="ob_long_g")
    else:
        st.caption("Insufficient speed samples.")
    ui.label("Time in gear")
    mode = st.segmented_control("Throttle filter", ["All inputs", "Full throttle"], default="All inputs",
                                required=True, key="ob_gear_filter")
    if mode == "Full throttle":
        gears = [g[["Gear", "FullThrottle"]].rename(columns={"FullThrottle": "Seconds"}) for g in gears]
    if any(g.Seconds.notna().any() for g in gears):
        st.plotly_chart(gear_usage_chart(*gears, a, b, ref_color=data.colors[0], other_color=data.colors[1]),
                        width="stretch", key="ob_gear_usage")
    else:
        st.caption("No measured intervals for this selection.")


def saved_best_laps(laps: pd.DataFrame) -> pd.DataFrame:
    """Keep the actual sectors of each driver's quickest valid qualifying lap."""
    timed = laps.loc[laps["Deleted"].eq(False) & laps["LapTime"].gt(0)].dropna(subset=["Driver"])
    return timed.sort_values("LapTime", kind="stable").drop_duplicates("Driver").set_index("Driver")


def offline_comparison(year: int, round_number: int, event: str, kind: str) -> None:
    sprint = kind in ("SQ", "S")
    session = "SQ" if sprint and snapshots.race_metadata(year, round_number, "SQ") else "Q"
    ui.header(f"{year} · Round {round_number} · Onboard", event, "Saved session data")
    st.warning("GridPulse is offline. The 3D duel and speed, throttle and brake traces need online telemetry.")
    race_kind = "S" if sprint and snapshots.race_metadata(year, round_number, "S") else "R"
    if snapshots.race_metadata(year, round_number, race_kind):
        label = "Replay sprint from lap 1" if race_kind == "S" else "Replay race from lap 1"
        ui.nav_link("replay", label, params=replay_params(year, round_number, race_kind, no_spoilers=True),
                    icon=":material/play_arrow:")
    if not snapshots.race_metadata(year, round_number, session):
        st.info("No qualifying splits are saved for this weekend. Choose another event in the sidebar.")
        return
    with st.container(border=True):
        ui.label(f"{SESSION_NAMES[session]} · fastest laps")
        st.caption("Compare two drivers using the three recorded sectors from each driver's fastest valid lap.")
        if not st.toggle("Show qualifying times", key=f"show_splits_{year}_{round_number}_{session}"):
            return
        q = snapshots.load_quali(year, round_number, session)
        if q is None or len(best := saved_best_laps(q.laps)) < 2:
            st.info("Two timed drivers are needed for a comparison.")
            return
        left, right = st.columns(2)
        a = left.selectbox("Driver A", best.index.tolist())
        b = right.selectbox("Driver B", [d for d in best.index if d != a])
        delta = round(best.at[a, "LapTime"] - best.at[b, "LapTime"], 3)
        if delta:
            st.write(f"{a if delta < 0 else b} was faster by {abs(delta):.3f} s over the lap.")
        else:
            st.write("Both drivers set the same lap time.")
        rows = []
        for col, label in [("S1", "Sector 1"), ("S2", "Sector 2"), ("S3", "Sector 3"), ("LapTime", "Lap")]:
            x, y = best.at[a, col], best.at[b, col]
            rows.append([label, f"{x:.3f}" if pd.notna(x) else "—", f"{y:.3f}" if pd.notna(y) else "—",
                         f"{x-y:+.3f}" if pd.notna(x) and pd.notna(y) else "—"])
        st.table(pd.DataFrame(rows, columns=["Seconds", a, b, f"{a} − {b}"]).set_index("Seconds"))
        st.caption(f"Negative means {a} was faster. A dash means a split is missing.")
        ui.nav_link("qualifying", "Full qualifying results",
                    params={"year": year, "round": round_number, "session": session})


def render() -> None:
    ui.sidebar_brand("Onboard, compare two laps")
    ss = st.session_state
    params = dict(st.query_params)
    link = tuple(sorted(params.items()))
    incoming = bool(params.get("year")) and ss.get("ob_link") != link
    if incoming:
        ss.ob_link = link  # consume before loading: a failed request must not trap the pickers
        ss.ob_mode = "Choose laps" if params.get("mode") == "laps" or params.get("lap_a") or params.get("lap_b") \
            else "Fastest laps"
    this_year = pd.Timestamp.now().year
    if incoming and FIRST_SEASON <= integer(params.get("year"), 0) <= this_year:
        ss.ob_year = int(params["year"])
    elif "ob_year" not in ss and ss.get("selected_race"):
        ss.ob_year = ss.selected_race[0]
    year = select_season(range(this_year, FIRST_SEASON - 1, -1), key="ob_year")
    races = cached_races(year)
    if races.empty:
        st.info(f"No {year} races have finished yet. Pick an earlier season.")
        st.stop()
    requested_round = integer(params.get("round")) if incoming else None
    i = select_event(year, races, requested_round, label="Event", key="ob_event")
    round_number = int(races.iloc[i]["RoundNumber"])
    if incoming and params.get("session") in SESSION_NAMES:
        ss.ob_session = params["session"]
    elif "ob_session" not in ss and ss.get("selected_race", (None, None))[:2] == (year, round_number):
        ss.ob_session = ss.selected_race[2]
    ss.setdefault("ob_session", "R")
    ss.setdefault("ob_mode", "Fastest laps")
    if ss["ob_mode"] not in ("Fastest laps", "Choose laps"):
        ss.ob_mode = "Fastest laps"

    controls_box = st.container(border=True, key="card-ob-controls")
    with controls_box:
        top_l, top_r = (st, None) if snapshots.offline() else st.columns(2)
        kind = top_l.selectbox("Session", list(SESSION_NAMES), format_func=SESSION_NAMES.get, key="ob_session")
        mode = ss.ob_mode
        if top_r is not None:
            mode = top_r.segmented_control("Comparison", ["Fastest laps", "Choose laps"],
                                           key="ob_mode", required=True)
    ss.selected_race = (year, round_number, kind)
    if incoming:
        requested = [d.strip().upper() for d in params.get("drivers", "").split(",") if d.strip()][:2]
        ss.ob_requested_drivers = ((year, round_number, kind), requested)
        ss.ob_requested_laps = ((year, round_number, kind), params)

    with st.spinner("Loading the session with car telemetry (the first time takes up to a minute)..."):
        try:
            weekend = cached_weekend(year, round_number, kind)
        except TimingUnavailable as exc:
            if snapshots.offline():
                offline_comparison(year, round_number, str(races.iloc[i]["EventName"]), kind)
                return
            st.warning(str(exc), icon=":material/cloud_off:")
            st.stop()
        except Exception as exc:  # e.g. no sprint at this event
            st.error(f"Couldn't load {SESSION_NAMES[kind]} for this event: {exc}")
            st.stop()

    drivers = weekend.drivers()
    if len(drivers) < 2:
        st.warning("Fewer than two drivers set a lap time in this session.")
        st.stop()
    requested_key, requested_drivers = ss.pop("ob_requested_drivers", (None, []))
    invalid_drivers: list[str] = []
    if requested_key == (year, round_number, kind):
        valid_set = set(drivers["Driver"])
        invalid_drivers = [d for d in requested_drivers if d not in valid_set]
        requested = [d for d in requested_drivers if d in valid_set]
        if requested:
            ss.ob_a = requested[0]
            ss.ob_prev_a = requested[0]
            if len(requested) > 1:
                ss.ob_b = requested[1]
    if invalid_drivers:
        st.caption(f"Driver code not in this session: {', '.join(invalid_drivers)}.")
    with controls_box:
        a, b = pick_drivers(drivers, allow_same=mode == "Choose laps", container=controls_box)
        request_key, lap_request = ss.pop("ob_requested_laps", (None, {}))
        lap_a = lap_b = None
        if mode == "Choose laps":
            lap_a, lap_b = pick_laps(weekend, a, b, (year, round_number, kind),
                                     lap_request if request_key == (year, round_number, kind) else {})
    current = {"year": str(year), "round": str(round_number), "session": kind, "drivers": f"{a},{b}"}
    if mode == "Choose laps":
        current["mode"] = "laps"
        current.update({key: str(value) for key, value in (("lap_a", lap_a), ("lap_b", lap_b)) if value is not None})
    if dict(st.query_params) != current:
        st.query_params.from_dict(current)
    ss.ob_link = tuple(sorted(current.items()))
    ui.sidebar_footer()

    if a == b and lap_a == lap_b:
        st.info("Choose two different laps to compare this driver's tyre age or race phases.")
        st.stop()

    try:
        with st.spinner("Loading both laps' telemetry..."):
            data = cached_compare(weekend, (year, round_number, kind), a, b, lap_a, lap_b)
    except (ValueError, TimingUnavailable) as exc:
        st.warning(str(exc))
        st.button("Choose other laps", key="ob_choose_laps", on_click=_choose_laps)
        st.button("Try again", key="ob_retry")
        st.stop()
    except Exception as exc:
        st.warning(f"Couldn't load telemetry for the selected laps: {exc}. Choose another lap or session.")
        st.button("Choose other laps", key="ob_choose_laps", on_click=_choose_laps)
        st.button("Try again", key="ob_retry")
        st.stop()

    if a == b and data.ref.lap_number == data.other.lap_number:
        st.info("Both selections resolve to the same lap. Choose a different comparison lap.")
        st.stop()
    display_names = {row.Driver: (row.FullName if pd.notna(row.get('FullName')) and row.FullName
                                  else driver_profile('f1', row.Driver).get('name') or row.Driver)
                     for _, row in drivers.iterrows()}
    a, b = (explain.expand_codes(label, display_names) for label in data.labels)

    ref_color, other_color = data.colors
    ui.header(
        f"{year} · Round {round_number} · {data.session_name}",
        f"{a} vs {b}",
        f"{data.name} · {'selected laps' if mode == 'Choose laps' else 'fastest laps'} · data: {data.source}",
        title_html=f'<span style="color:{ref_color}">{html.escape(a)}</span> <span style="opacity:.45">vs</span> '
        f'<span style="color:{other_color}">{html.escape(b)}</span>',
    )
    comparison_overview(data, (a, b))
    is_wet_laps = bool(
        any(str(getattr(lap, "compound", "")).upper() in ("INTERMEDIATE", "WET") for lap in (data.ref, data.other))
        or (hasattr(weekend, "is_wet") and weekend.is_wet(data))
    )
    sec_bench = sector_benchmarks_from_laps(
        weekend.session_laps_df() if hasattr(weekend, "session_laps_df") else None,
        data.ref.driver,
        data.other.driver,
    )
    if is_wet_laps:
        sm_clause = "Straight Mode (SM) disabled under wet conditions; " if year >= 2026 else ""
        st.html(f'<div class="pl-wet-banner"><span class="pl-wet-pill">🌧 Wet Conditions</span>'
                f'<span>{sm_clause}wet track reflections, rain streaks &amp; tyre spray enabled in 3D Ghost-Car Replay.</span></div>')
    _driving_profile_strip(data, (a, b))
    issues = [f"{label}: {issue}" for label, lap in zip((a, b), (data.ref, data.other))
              for issue in comparison_issues(lap.telemetry)]
    if issues:
        _sector_summary(data, a, b)
        show_energy = comparison_actions(data, year, round_number, kind)
        st.warning("Telemetry has gaps or uncertain positions. Showing official sectors and available controls "
                   "by elapsed lap time; GPS delta, mini-sector winners and corner-point comparisons are unavailable.")
        tab_labels = ["Telemetry · elapsed time", "Engineer Analysis"]
        if year == 2026:
            tab_labels.append("2026 Energy & Driving Phases")
        tab_labels.append("3D Ghost-Car Replay")
        tabs = st.tabs(tab_labels, on_change="rerun")
        with tabs[0], st.container(border=True, key="card-telemetry"):
            ui.label("Telemetry · elapsed lap time")
            ui.note("Plotted against each lap's own elapsed clock; sampling gaps over 1 s stay broken.")
            st.plotly_chart(charts.readable(raw_telemetry_figure(data, energy_overlays=show_energy), display_names),
                            width="stretch", key="ob_tel_raw", config={"displayModeBar": False})
            with st.expander("Data quality details"):
                for issue in issues:
                    st.caption(issue)
        with tabs[1]:
            _powertrain_traces(data, a, b)
        idx = 2
        if year == 2026:
            with tabs[idx]:
                energy_view.render(data, (a, b), expanded=True)
            idx += 1
        with tabs[idx], st.container(border=True, key="card-ob-duel"):
            if tabs[idx].open is False:
                ui.note("Select this tab to load the 3D Ghost-Car Replay.")
            else:
                ui.label("Virtual track duel · Ghost-car replay")
                duel_view.render(data, (a, b), key_prefix="ob_duel", wet=is_wet_laps, sector_benchmarks=sec_bench)
        return

    aligned = align(data.ref.telemetry, data.other.telemetry)
    sectors = minisectors(aligned)
    corners = corner_speeds(data.ref.telemetry, data.other.telemetry, data.corners)
    won = int((sectors["Faster"] == "ref").sum())
    _sector_summary(data, a, b, corners=corners, mini_wins=(won, len(sectors) - won))
    show_energy = comparison_actions(data, year, round_number, kind)

    marks = sector_distances(data.ref.telemetry, data.ref.sectors)
    lap_len = float(aligned["Distance"].max())
    bounds = [0.0, *marks, lap_len]
    ranges = {"Full lap": None}
    if len(marks) == 2:
        ranges.update({f"Sector {n}": (bounds[n - 1] - 30, bounds[n] + 30) for n in (1, 2, 3)})

    tab_labels = ["Telemetry & Controls", "Track Map & Corners", "Engineer Analysis"]
    if year == 2026:
        tab_labels.append("2026 Energy & Driving Phases")
    tab_labels.append("3D Ghost-Car Replay")
    tabs = st.tabs(tab_labels, on_change="rerun")

    with tabs[0], st.container(border=True, key="card-telemetry"):
        corner_ranges: dict[str, tuple[float, float]] = {}
        if not data.corners.empty and "Distance" in data.corners:
            for _, crow in data.corners.iterrows():
                cname = f"T{int(crow['Number'])}{crow.get('Letter') or ''}"
                cd = float(crow["Distance"])
                corner_ranges[cname] = (max(0.0, cd - 280.0), min(lap_len, cd + 240.0))
        with st.container(horizontal=True, vertical_alignment="center"):
            ui.label("Telemetry · distance aligned")
            zoom = st.segmented_control("Zoom", list(ranges), key="ob_zoom", required=True, default="Full lap",
                                        label_visibility="collapsed")
            corner_pick = None
            if corner_ranges:
                corner_opts = ["All corners", *corner_ranges]
                if ss.get("ob_corner_zoom") not in corner_opts:
                    ss.ob_corner_zoom = "All corners"
                corner_pick = st.selectbox("Focus corner", corner_opts, key="ob_corner_zoom",
                                           label_visibility="collapsed", width=135)
        active_range = corner_ranges.get(corner_pick) if corner_pick and corner_pick != "All corners" else ranges.get(zoom)
        note = "Gap shaded by leader; dotted lines mark corners, dashed lines sector boundaries."
        if show_energy:
            note += " Red bands mark full-throttle speed loss; amber bands mark coasting."
        ui.note(note)
        if data.comparison_colors:
            ui.note(f"Same-team comparison: {a} uses the team primary colour (solid); {b} uses the lighter team companion tone (dashed). "
                    f"The gap is above zero for {a}, below for {b}.")
        st.plotly_chart(
            charts.readable(telemetry_figure(data, aligned, marks, active_range, energy_overlays=show_energy),
                            display_names),
            width="stretch", key="ob_tel", config={"displayModeBar": False},
        )

    with tabs[1]:
        left, right = st.columns([6, 5], gap="large")
        with left, st.container(border=True, key="card-map"):
            ui.label("Who was faster where")
            ui.note("The lap split into 25 equal mini-sectors, each in the colour of the quicker driver.")
            st.plotly_chart(charts.readable(track_map(data, sectors), display_names),
                            width="stretch", key="ob_map", config={"displayModeBar": False})
        with right, st.container(border=True, key="card-corners"):
            ui.label("Corner by corner")
            ui.note("Time gained through each corner; hover for minimum speeds.")
            st.plotly_chart(corner_gains(corners, a, b, ref_color=ref_color, other_color=other_color,
                                        distinguish=data.comparison_colors),
                            width="stretch", key="ob_corners", config={"displayModeBar": False})
        with st.container(border=True, key="card-corner-table"):
            ui.label("Corner-by-corner breakdown · speed, braking & throttle")
            table = corners.rename(
                columns={
                    "RefMinSpeed": f"{a} km/h",
                    "OtherMinSpeed": f"{b} km/h",
                    "SpeedDiff": "Speed diff",
                    "RefBrakeM": f"{a} brake (m)",
                    "OtherBrakeM": f"{b} brake (m)",
                    "RefThrottleM": f"{a} full throttle (+m)",
                    "OtherThrottleM": f"{b} full throttle (+m)",
                    "Gain": f"{a} gain (s)",
                }
            )[["Corner", f"{a} km/h", f"{b} km/h", "Speed diff", f"{a} brake (m)", f"{b} brake (m)",
               f"{a} full throttle (+m)", f"{b} full throttle (+m)", f"{a} gain (s)"]]
            st.caption("Brake (m) = metres before apex where braking begins. Full throttle (+m) = metres after minimum speed to reach 98%+ throttle.")
            st.dataframe(table, hide_index=True, width="stretch")

    with tabs[2]:
        ui.label("Time gained by driving phase")
        ui.note("Positive values favour the first driver. Phases describe measured controls and speed over the aligned distance.")
        breakdown = engineering.delta_breakdown(aligned)
        st.plotly_chart(delta_breakdown_chart(breakdown, a, b, ref_color=ref_color, other_color=other_color),
                        width="stretch", key="ob_delta_phases", config={"displayModeBar": False})
        _powertrain_traces(data, a, b)
        cg = engineering.corner_min_gear(aligned, data.corners)
        if not cg.empty:
            ui.label("Lowest observed gear within 60 m of each apex")
            st.dataframe(cg.rename(columns={"RefGear": a, "OtherGear": b}), hide_index=True)

    idx = 3
    if year == 2026:
        with tabs[idx]:
            energy_view.render(data, (a, b), expanded=True)
        idx += 1

    with tabs[idx], st.container(border=True, key="card-ob-duel"):
        if tabs[idx].open is False:
            ui.note("Select this tab to load the 3D Ghost-Car Replay.")
        else:
            ui.label("Virtual track duel · Ghost-car replay")
            duel_view.render(data, (a, b), key_prefix="ob_duel", wet=is_wet_laps, sector_benchmarks=sec_bench)
