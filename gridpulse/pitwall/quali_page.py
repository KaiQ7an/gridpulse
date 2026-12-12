"""Qualifying page of the pit wall: the knockout classification, ideal laps and where the time went."""

import html

import pandas as pd
import streamlit as st

from gridpulse import engineering, snapshots
from gridpulse.drivers.profiles import profile as driver_profile
from gridpulse.onboard.charts import quali_duel_delta_chart, track_map
from gridpulse.onboard.compare import align, minisectors, sector_distances
from gridpulse.onboard.duel import sector_benchmarks_from_laps
from gridpulse.onboard.quality import comparison_issues
from gridpulse.pitwall import charts, duel_view, event_names, onboard_page, tables, ui
from gridpulse.pitwall.data import FIRST_SEASON, completed_races
from gridpulse.pitwall.navigation import driver_codes, integer, select_season, url
from gridpulse.quali.data import (
    SESSIONS,
    QualiData,
    ideal_laps,
    lap_part,
    load_quali,
    load_quali_minisectors,
    load_quali_weather,
    shared_stages,
    stage_lap_number,
    wet_quali_stages,
)
from gridpulse.session import TimingUnavailable


@st.cache_data(ttl=3600, show_spinner=False)
def cached_races(year: int) -> pd.DataFrame:
    return completed_races(year)


def cached_quali(year: int, round_number: int, kind: str) -> QualiData:
    return _cached_quali(year, round_number, kind, snapshots.revision(year))


@st.cache_resource(show_spinner=False, max_entries=6)
def _cached_quali(year: int, round_number: int, kind: str, revision: tuple) -> QualiData:
    return load_quali(year, round_number, kind)


@st.cache_data(show_spinner=False, max_entries=16)
def _cached_quali_weather(_q: QualiData, year: int, round_number: int, kind: str) -> pd.DataFrame:
    return load_quali_weather(_q, kind)


@st.cache_data(show_spinner=False, max_entries=32)
def _cached_quali_minisectors(_q: QualiData, year: int, round_number: int, kind: str,
                              stage: str | None) -> pd.DataFrame:
    return load_quali_minisectors(_q, kind, stage=stage)


def _cached_duel_weekend(year: int, round_number: int, kind: str):
    return onboard_page.cached_weekend(year, round_number, kind)


def _cached_duel_compare(_weekend, key: tuple, ref: str, other: str,
                         ref_lap: int | None = None, other_lap: int | None = None):
    return onboard_page.cached_compare(_weekend, key, ref, other, ref_lap, other_lap)


def _swap_quali_duel() -> None:
    ss = st.session_state
    a, b = ss.get("q_duel_a"), ss.get("q_duel_b")
    if a and b and a != b:
        ss.q_duel_a, ss.q_duel_b = b, a


def duel_selection(order: list[str], scope: tuple, state, requested: list[str]) -> tuple[str, str]:
    """Apply a row link once, then preserve direct widget changes across reruns."""
    if state.get("q_duel_scope") != scope:
        state["q_duel_scope"] = scope
        state["q_duel_a"], state["q_duel_b"] = order[:2]
    token = (scope, tuple(requested))
    if state.get("q_duel_request") != token:
        if len(requested) == 2 and requested[0] != requested[1] and all(d in order for d in requested):
            state["q_duel_a"], state["q_duel_b"] = requested
        state["q_duel_request"] = token
    if state.get("q_duel_a") not in order:
        state["q_duel_a"] = order[0]
    choices = [d for d in order if d != state["q_duel_a"]]
    if state.get("q_duel_b") not in choices:
        state["q_duel_b"] = choices[0]
    return state["q_duel_a"], state["q_duel_b"]


def render() -> None:
    ui.sidebar_brand("Qualifying, part by part")
    this_year = pd.Timestamp.now().year
    years = list(range(this_year, FIRST_SEASON - 1, -1))
    requested_year = integer(st.query_params.get("year"))
    requested_round = integer(st.query_params.get("round"))
    location = (requested_year, requested_round, st.query_params.get("session"))
    new_location = st.session_state.get("q_location_request") != location
    if new_location and requested_year in years:
        st.session_state.q_year = requested_year
    elif "q_year" not in st.session_state and st.session_state.get("selected_race"):
        sel_year = st.session_state.selected_race[0]
        if sel_year in years:
            st.session_state.q_year = sel_year
    year = select_season(years, key="q_year")
    races = cached_races(year)
    if races.empty:
        st.info(f"No {year} races have finished yet. Pick an earlier season.")
        st.stop()
    labels = [
        f"R{r.RoundNumber} · {event_names.title(year, r.EventName, getattr(r, 'Location', ''))}"
        + (" · Sprint" if "sprint" in str(getattr(r, "EventFormat", "")).lower() else "")
        for r in races.itertuples()
    ]
    if new_location and requested_round is not None and (requested_year is None or requested_year == year):
        matches = races.index[races.RoundNumber == requested_round].tolist()
        if matches:
            st.session_state.q_event = int(matches[0])
    elif "q_event" not in st.session_state and st.session_state.get("selected_race", (None,))[0] == year:
        sel_round = st.session_state.selected_race[1]
        matches = races.index[races.RoundNumber == sel_round].tolist()
        if matches:
            st.session_state.q_event = int(matches[0])
    if st.session_state.get("q_event") not in range(len(races)):
        st.session_state.q_event = len(races) - 1
    st.session_state.q_location_request = location
    i = st.sidebar.selectbox("Grand Prix", range(len(races)), index=len(races) - 1, format_func=lambda i: labels[i],
                             key="q_event")
    round_number = int(races.loc[i, "RoundNumber"])
    is_sprint_weekend = "sprint" in str(races.loc[i, "EventFormat"]).lower()
    kind = "Q"
    if is_sprint_weekend:
        if new_location and st.query_params.get("session") in ("Q", "SQ"):
            st.session_state.q_session = "Sprint Qualifying" if st.query_params["session"] == "SQ" else "Qualifying"
        elif "q_session" not in st.session_state and st.session_state.get("selected_race", (None, None))[:2] == (year, round_number):
            if st.session_state.selected_race[2] in ("Q", "SQ"):
                st.session_state.q_session = "Sprint Qualifying" if st.session_state.selected_race[2] == "SQ" else "Qualifying"
    ui.sidebar_footer()

    # Main-content Sprint Qualifying bar: session toggle on Sprint weekends + 1-click access to all SQ rounds.
    sprint_rows = races[races["EventFormat"].astype(str).str.lower().str.contains("sprint")]
    if is_sprint_weekend:
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            choice = st.segmented_control("Session", ["Qualifying", "Sprint Qualifying"], key="q_session",
                                          default="Qualifying", required=True, label_visibility="collapsed")
            kind = "SQ" if choice == "Sprint Qualifying" else "Q"
            ui.nav_link("replay", "Sprint replay" if kind == "SQ" else "Race replay",
                        params={"year": year, "round": round_number, **({"session": "sprint"} if kind == "SQ" else {})},
                        icon=":material/sports_score:")
    st.session_state.selected_race = (year, round_number, kind)
    if not sprint_rows.empty:
        sq_links = []
        for sr in sprint_rows.itertuples():
            sr_rnd = int(sr.RoundNumber)
            short = event_names.title(year, sr.EventName, getattr(sr, "Location", "")).replace(" Grand Prix", "")
            active = " active" if sr_rnd == round_number and kind == "SQ" else ""
            href = url("qualifying", year=year, round=sr_rnd, session="SQ")
            sq_links.append(f'<a class="pl-sq-chip{active}" href="{href}" target="_self">R{sr_rnd} {short}</a>')
        st.html('<div class="pl-sq-bar"><span class="k">Sprint Qualifying</span>' + "".join(sq_links) + "</div>")

    with st.spinner("Loading the session. The first load takes up to a minute; after that it's cached."):
        try:
            q = cached_quali(year, round_number, kind)
        except TimingUnavailable as exc:
            st.warning(str(exc), icon=":material/cloud_off:")
            st.stop()
        except Exception as exc:  # FastF1 and OpenF1 raise a variety of errors for missing data
            st.error(f"Couldn't load {SESSIONS[kind]} for this event: {exc}")
            st.stop()

    is_sq = kind == "SQ"
    ui.header(f"{q.year} · Round {q.round_number} · {q.location} · {q.session_name}", event_names.title(year, q.event_name, q.location),
              f"{q.date:%-d %B %Y} · data: {q.source}")
    ideal = ideal_laps(q.laps)
    results = q.results
    q_weather = _cached_quali_weather(q, q.year, q.round_number, kind)
    in_sess_wx = (q_weather[q_weather["Minute"] >= 0]
                  if not q_weather.empty and (q_weather["Minute"] >= 0).any() else q_weather)
    wet_tyres_in_quali = ("Compound" in q.laps
                          and q.laps["Compound"].dropna().astype(str).str.upper().isin(["INTERMEDIATE", "WET"]).any())
    is_session_wet = bool(
        wet_tyres_in_quali
        or (not in_sess_wx.empty and "Rainfall" in in_sess_wx and in_sess_wx["Rainfall"].fillna(False).astype(bool).any())
    )
    wet_stages = wet_quali_stages(in_sess_wx, q.phase_windows, sprint=is_sq, laps=q.laps) if is_session_wet else []
    evo_rate, _ = engineering.track_evolution(q.laps)
    strip(q, ideal, sprint=is_sq, weather=q_weather, wet_stages=wet_stages, evo_rate=evo_rate)
    wet_banner_note = ""
    if is_session_wet:
        parts_txt = f"Rain active in {', '.join(wet_stages)}" if wet_stages else "Track rain sensor active during session"
        wx_bits = [parts_txt]
        if not in_sess_wx.empty:
            tr = in_sess_wx["TrackTemp"].dropna()
            ar = in_sess_wx["AirTemp"].dropna()
            hu = in_sess_wx["Humidity"].dropna()
            if not tr.empty:
                wx_bits.append(f"Track {float(tr.iloc[0]):.1f}° → {float(tr.iloc[-1]):.1f}°C")
            if not ar.empty:
                wx_bits.append(f"Air {float(ar.mean()):.1f}°C")
            if not hu.empty:
                wx_bits.append(f"Humidity {float(hu.mean()):.0f}%")
        wet_banner_note = " · ".join(wx_bits)
        sm_clause = "Straight Mode (SM) disabled under wet conditions; " if q.year >= 2026 else ""
        st.html(f'<div class="pl-wet-banner"><span class="pl-wet-pill">🌧 Wet Session</span>'
                f'<span>{html.escape(wet_banner_note)} — {sm_clause}wet track reflections, rain streaks &amp; tyre spray enabled in 3D replay below.</span></div>')
    names = {d: driver_profile('f1', d).get('name') or d for d in results.Driver.dropna()}

    order = results["Driver"].dropna().tolist()
    current_a, current_b = (duel_selection(order, (q.year, q.round_number, kind), st.session_state,
                                          driver_codes(st.query_params.get("drivers", "")))
                            if len(order) >= 2 else (None, None))
    compare_urls = {d: url("qualifying", year=q.year, round=q.round_number, session=kind,
                           drivers=f"{current_b if d == current_a else current_a},{d}") + "#quali-duel"
                    for d in order} if current_a else {}
    left, right = st.columns([7, 6], gap="large")
    with left, st.container(border=True, key="card-quali"):
        ui.label("Sprint Qualifying classification" if is_sq else "Classification")
        ui.note("Fastest time of each part in purple. The ideal lap adds up each driver's best three sectors; "
                "the small figure is the time they left on the table. Click a driver to compare against the current reference.")
        tables.quali_table(results, ideal, q.team_colors, names=names, compare_urls=compare_urls,
                           selected=(current_a, current_b), sprint=is_sq)

    with right, st.container(border=True, key="card-sectors"):
        prefix = "SQ" if is_sq else "Q"
        available_parts = [p for p in ("Q3", "Q2", "Q1") if "Part" in q.laps and q.laps["Part"].eq(p).any()]
        with st.container(horizontal=True, vertical_alignment="center"):
            ui.label("Where the time went")
            everyone = st.toggle("All drivers", value=True, key="q_all")
        sector_stage = "All"
        if available_parts:
            stage_labels = ["All", *[f"{prefix}{p[1]}" for p in available_parts]]
            if st.session_state.get("q_sector_stage") not in stage_labels:
                st.session_state.q_sector_stage = "All"
            sector_stage = st.segmented_control("Stage", stage_labels, key="q_sector_stage",
                                                default="All", required=True, label_visibility="collapsed")
        base_part = ("Q" + sector_stage[-1]) if sector_stage != "All" else None
        if base_part:
            stage_ideal = ideal_laps(q.laps[q.laps["Part"] == base_part])
            stage_drivers = [d for d in (order if everyone else order[:10]) if d in set(stage_ideal["Driver"])]
        else:
            stage_ideal = ideal
            stage_drivers = order if everyone else order[:10]

        ms_df = _cached_quali_minisectors(q, q.year, q.round_number, kind, base_part)
        has_ms = not ms_df.empty
        sec_view = "Sector heatmap"
        if has_ms:
            if st.session_state.get("q_sector_view") not in ("Mini-sector board", "Sector heatmap"):
                st.session_state.q_sector_view = "Mini-sector board"
            sec_view = st.segmented_control(
                "View", ["Mini-sector board", "Sector heatmap"],
                key="q_sector_view", default="Mini-sector board",
                required=True, label_visibility="collapsed",
            )
        if sec_view == "Mini-sector board" and has_ms:
            scope_lbl = sector_stage if base_part else "fastest qualifying lap"
            ui.note(f"Official FIA live-timing mini-sector loops and sector splits on each driver's {scope_lbl}. Click any row to load into the 3D duel.")
            pos_map = {str(r.Driver): int(r.Position) for r in results.itertuples() if pd.notna(r.Position)}
            tables.quali_minisector_board(ms_df, stage_drivers, q.team_colors, names=names,
                                          compare_urls=compare_urls, selected=(current_a, current_b),
                                          sprint=is_sq, positions=pos_map)
        else:
            if base_part:
                ui.note(f"Each driver's best {sector_stage} sector against the fastest in {sector_stage}.")
            else:
                ui.note("Each driver's best sector across the session against the fastest overall.")
            dark = getattr(getattr(st.context, "theme", None), "type", "dark") != "light"
            st.plotly_chart(charts.readable(charts.sector_gaps_chart(stage_ideal, stage_drivers, dark), names),
                            width="stretch", key="chart_sectors", config={"displayModeBar": False})

    evo_col, prog_col = st.columns(2, gap="large")
    with evo_col, st.container(border=True, key="card-evolution"):
        with st.container(horizontal=True, vertical_alignment="center"):
            ui.label("Through the session")
            full_range = st.toggle("Full range", value=False, key="q_evolution_full")
        evo_txt = ""
        if evo_rate is not None:
            direction = "quicker" if evo_rate < 0 else "slower"
            evo_txt = f" Observed push-lap trend: {evo_rate:+.2f} s / 10 min ({direction})."
        ui.note("Fastest 90% of valid push laps. "
                + ("Stage shading excludes red-flag pauses." if q.phase_windows
                   else "Stage timing is unavailable for this archive.") + evo_txt)
        st.plotly_chart(charts.readable(charts.quali_evolution_chart(q.laps, q.team_colors, order[:3],
                                                                     full_range=full_range,
                                                                     phase_windows=q.phase_windows,
                                                                     sprint=is_sq,
                                                                     weather=q_weather), names),
                        width="stretch", key="chart_evolution", config={"displayModeBar": False})
    with prog_col, st.container(border=True, key="card-progression"):
        prog_title = "SQ1 → SQ2 → SQ3" if is_sq else "Q1 → Q2 → Q3"
        prog_mode = st.segmented_control(
            "Engineer view", [f"{prog_title} progression", "Execution efficiency"],
            key="q_prog_mode", default=f"{prog_title} progression",
            required=True, label_visibility="collapsed",
        )
        if prog_mode == "Execution efficiency":
            ui.label("Execution efficiency · Actual vs Ideal lap")
            stages = [stage for stage in ("Q1", "Q2", "Q3") if "Part" in q.laps and q.laps.Part.eq(stage).any()]
            scope = st.selectbox("Execution sample", ["Whole session", *stages], key="q_execution_sample",
                                 format_func=lambda v: "S" + v if is_sq and v in stages else v)
            execution = ideal if scope == "Whole session" else ideal_laps(q.laps[q.laps.Part == scope])
            ui.note("Each dot compares the best timed lap with the sum of the driver's best sectors in the selection. "
                    "On the diagonal, the two times match.")
            st.plotly_chart(charts.readable(charts.quali_execution_chart(execution, q.team_colors, order), names),
                            width="stretch", key="chart_progression", config={"displayModeBar": False})
        else:
            ui.label(f"{prog_title} progression")
            ui.note("Top five across stages, against the " + ("SQ1 and SQ2" if is_sq else "Q1 and Q2") + " knockout cuts.")
            st.plotly_chart(charts.readable(charts.quali_progression_chart(results, q.team_colors, order[:5], sprint=is_sq), names),
                            width="stretch", key="chart_progression", config={"displayModeBar": False})

    with st.container(border=True, key="card-quali-duel"):
        st.html('<div id="quali-duel" style="scroll-margin-top:64px"></div>')
        ui.label("Virtual track duel · Ghost-car replay")
        if len(order) < 2:
            st.info("Fewer than two classified drivers in this session.")
        else:
            ss = st.session_state
            c1, c2, c_swap, c3 = st.columns([3, 3, 1.1, 2], vertical_alignment="bottom")
            with c1:
                a = st.selectbox("Driver 1", order, key="q_duel_a", format_func=names.get)
            choices_b = [d for d in order if d != a]
            if ss.get("q_duel_b") not in choices_b:
                ss.q_duel_b = choices_b[0]
            with c2:
                b = st.selectbox("Driver 2", choices_b, key="q_duel_b", format_func=names.get)
            with c_swap:
                st.button("Swap", key="q_duel_swap", on_click=_swap_quali_duel,
                          icon=":material/compare_arrows:", width="stretch")

            prefix = "SQ" if is_sq else "Q"
            shared = shared_stages(q, a, b)
            stage_options = [f"{prefix}{p[1]}" for p in shared] + ["Fastest lap"]
            pair_scope = (q.year, q.round_number, kind, a, b)
            if ss.get("q_duel_stage_scope") != pair_scope or ss.get("q_duel_stage") not in stage_options:
                ss.q_duel_stage_scope = pair_scope
                ss.q_duel_stage = stage_options[0]
            chosen_stage = st.segmented_control(
                "Compare laps", stage_options, key="q_duel_stage", required=True,
                help="Defaults to the highest qualifying stage both drivers ran (e.g. Q3 vs Q3), "
                     "or switch to Fastest lap for each driver's overall session best.",
            )
            lap_a = lap_b = None
            if chosen_stage != "Fastest lap":
                base_stage = "Q" + chosen_stage[-1]
                lap_a = stage_lap_number(q, a, base_stage)
                lap_b = stage_lap_number(q, b, base_stage)

            duel_data = None
            duel_error = None
            if not snapshots.offline():
                with st.spinner(f"Building virtual track duel for {names.get(a, a)} vs {names.get(b, b)}..."):
                    try:
                        weekend = _cached_duel_weekend(q.year, q.round_number, kind)
                        if lap_a is not None or lap_b is not None:
                            try:
                                duel_data = _cached_duel_compare(weekend, (q.year, q.round_number, kind), a, b, lap_a, lap_b)
                            except TypeError:
                                duel_data = _cached_duel_compare(weekend, (q.year, q.round_number, kind), a, b)
                        else:
                            duel_data = _cached_duel_compare(weekend, (q.year, q.round_number, kind), a, b)
                    except (TimingUnavailable, ValueError, Exception) as exc:
                        duel_error = exc

            link_params = {"year": q.year, "round": q.round_number, "session": kind, "drivers": f"{a},{b}"}
            if duel_data is not None:
                link_params.update({"mode": "laps", "lap_a": duel_data.ref.lap_number, "lap_b": duel_data.other.lap_number})
            with c3:
                ui.nav_link("onboard", "Full telemetry", params=link_params,
                            icon=":material/speed:", width="stretch")

            if snapshots.offline():
                ui.note("Ghost-car track animation requires live or cached OpenF1 lap telemetry (unavailable offline).")
            elif duel_error is not None:
                st.info(f"Track duel telemetry unavailable for {names.get(a, a)} vs {names.get(b, b)}: {duel_error}")
            elif duel_data is not None:
                raw_parts = (lap_part(q, a, duel_data.ref.lap_number, duel_data.ref.lap_time.total_seconds()),
                             lap_part(q, b, duel_data.other.lap_number, duel_data.other.lap_time.total_seconds()))
                parts = tuple(f"{prefix}{p[1]}" if p and p.startswith("Q") else p for p in raw_parts)
                stage_notes = []
                for drv, lap_obj, raw_p, disp_p in ((a, duel_data.ref, raw_parts[0], parts[0]),
                                                    (b, duel_data.other, raw_parts[1], parts[1])):
                    row = results[results["Driver"] == drv]
                    if chosen_stage == "Fastest lap" and not row.empty and raw_p in ("Q1", "Q2") and pd.notna(row.iloc[0].get("Q3")):
                        stage_notes.append(f"{names.get(drv, drv)}'s overall fastest lap (L{lap_obj.lap_number}) was set in {disp_p}, while the grid ranks {prefix}3.")
                if stage_notes:
                    st.caption("Stage note · " + " ".join(stage_notes))
                duel_wet = is_session_wet
                if wet_stages and all(p in ("Q1", "Q2", "Q3", "SQ1", "SQ2", "SQ3") for p in parts if p):
                    active_parts = {p for p in parts if p}
                    if active_parts:
                        duel_wet = bool(active_parts & set(wet_stages)) or wet_tyres_in_quali
                shared_part = raw_parts[0] if raw_parts[0] and raw_parts[0] == raw_parts[1] else None
                sec_bench = sector_benchmarks_from_laps(q.laps, a, b, part=shared_part)
                duel_view.render(duel_data, (names.get(a, a), names.get(b, b)),
                                 key_prefix="q_duel", parts=parts, wet=duel_wet, weather_note=wet_banner_note,
                                 sector_benchmarks=sec_bench)

                if not (comparison_issues(duel_data.ref.telemetry) or comparison_issues(duel_data.other.telemetry)):
                    aligned = align(duel_data.ref.telemetry, duel_data.other.telemetry)
                    ms_25 = minisectors(aligned, n=25)
                    marks = sector_distances(duel_data.ref.telemetry, duel_data.ref.sectors)
                    won_a = int((ms_25["Faster"] == "ref").sum())
                    won_b = len(ms_25) - won_a
                    peak = ms_25.loc[ms_25["Gain"].abs().idxmax()]
                    peak_who = a if peak["Gain"] >= 0 else b
                    label_map = dict(zip(duel_data.labels, (names.get(a, a), names.get(b, b))))

                    st.divider()
                    ui.label("Spatial mini-sector dominance & cumulative delta trace")
                    ui.note(f"25 equal-distance GPS mini-sectors across the lap · "
                            f"{names.get(a, a)} won {won_a} vs {names.get(b, b)} {won_b} · "
                            f"Peak single segment: M{int(peak['Sector'])} ({int(peak['Start'])}–{int(peak['End'])} m, "
                            f"{peak_who} −{abs(float(peak['Gain'])):.3f} s).")
                    dom_l, dom_r = st.columns([5, 7], gap="large")
                    with dom_l:
                        st.plotly_chart(
                            charts.readable(track_map(duel_data, ms_25, sector_marks=marks, height=455), label_map),
                            width="stretch", key="q_duel_track_dom", config={"displayModeBar": False},
                        )
                    with dom_r:
                        st.plotly_chart(
                            charts.readable(quali_duel_delta_chart(duel_data, aligned, marks), label_map),
                            width="stretch", key="q_duel_delta_trace", config={"displayModeBar": False},
                        )


def strip(q: QualiData, ideal: pd.DataFrame, *, sprint: bool = False,
          weather: pd.DataFrame | None = None, wet_stages: list[str] | None = None,
          evo_rate: float | None = None) -> None:
    results = q.results
    finals = results[results["Out"] == ""]
    pole = finals.iloc[0] if not finals.empty else results.iloc[0]
    pole_time = pole["Q3"] if pd.notna(pole["Q3"]) else results[["Q1", "Q2", "Q3"]].min().min()
    second = finals.iloc[1] if len(finals) > 1 else None
    prefix = "SQ" if sprint else "Q"
    stats = [
        ui.stat("Sprint Pole" if sprint else "Pole", "", value_html=ui.driver_dot(q.team_colors.get(pole["Driver"], "#999")) + str(pole["Driver"])
                + f' <span style="color:#A855F7">{ui.lap_time(pole_time)}</span>'),
    ]
    if second is not None and pd.notna(second["Q3"]) and pd.notna(pole_time):
        stats.append(ui.stat("Gap to P2", f"{second['Q3'] - pole_time:.3f} s", small=str(second["Driver"])))
    # The cut: the slowest time in a part that still went through to the next.
    for part, went_through in (("Q1", results["Out"].isin(["Q2", ""])), ("Q2", results["Out"] == "")):
        cut = results.loc[went_through, part].max()
        if pd.notna(cut):
            label_part = f"{prefix}{part[1]}"
            stats.append(ui.stat(f"{label_part} cut", ui.lap_time(cut), tip=f"Slowest {label_part} time that went through"))
    if len(ideal):
        best = ideal.sort_values("Ideal").iloc[0]
        stats.append(ui.stat("Best ideal lap", "", small=f"{best['Driver']}",
                             value_html=f'<span style="color:#A855F7">{ui.lap_time(best["Ideal"])}</span>',
                             tip="Best three sectors of any driver, added up"))
    if evo_rate is not None:
        stats.append(ui.stat("Track evolution", f"{evo_rate:+.2f} s",
                             small="per 10 min (" + ("faster" if evo_rate < 0 else "slower") + ")",
                             tip="Within-driver push-lap pace trend, grouped by stage and compound when available. Traffic, fuel and weather also affect it."))
    if weather is not None and not weather.empty:
        in_sess = weather[weather["Minute"] >= 0] if (weather["Minute"] >= 0).any() else weather
        tr_vals = in_sess["TrackTemp"].dropna()
        if not tr_vals.empty:
            t0, t1 = float(tr_vals.iloc[0]), float(tr_vals.iloc[-1])
            tr_txt = f"{t0:.0f}° → {t1:.0f}°" if abs(t1 - t0) >= 1.5 else f"{tr_vals.mean():.1f}°"
            air_vals = in_sess["AirTemp"].dropna()
            air_sub = f"Air {air_vals.mean():.1f}°" if not air_vals.empty else ""
            stats.append(ui.stat("Track temp", tr_txt, small=air_sub))
        is_wet = bool(in_sess["Rainfall"].fillna(False).astype(bool).any()) if "Rainfall" in in_sess else False
        if is_wet:
            wet_st = wet_stages if wet_stages is not None else wet_quali_stages(in_sess, q.phase_windows, sprint=sprint)
            sub = "Rain in " + ", ".join(wet_st) if wet_st else "Rain detected"
            stats.append(ui.stat("Conditions", "", value_html='<span class="pl-wet-pill">Wet</span>', small=sub))
        else:
            w_vals = in_sess["WindSpeed"].dropna() if "WindSpeed" in in_sess else pd.Series(dtype=float)
            sub = f"Wind {float(w_vals.mean()) * 3.6:.0f} km/h" if not w_vals.empty else "dry track"
            stats.append(ui.stat("Conditions", "", value_html='<span class="pl-dry-pill">Dry</span>', small=sub))
    ui.strip(stats)
