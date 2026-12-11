"""Qualifying page of the pit wall: the knockout classification, ideal laps and where the time went."""

import pandas as pd
import streamlit as st

from gridpulse import snapshots
from gridpulse.drivers.profiles import profile as driver_profile
from gridpulse.pitwall import charts, duel_view, event_names, onboard_page, tables, ui
from gridpulse.pitwall.data import FIRST_SEASON, completed_races
from gridpulse.pitwall.navigation import driver_codes, integer, select_season, url
from gridpulse.quali.data import SESSIONS, QualiData, ideal_laps, lap_part, load_quali
from gridpulse.session import TimingUnavailable


@st.cache_data(ttl=3600, show_spinner=False)
def cached_races(year: int) -> pd.DataFrame:
    return completed_races(year)


def cached_quali(year: int, round_number: int, kind: str) -> QualiData:
    return _cached_quali(year, round_number, kind, snapshots.revision(year))


@st.cache_resource(show_spinner=False, max_entries=6)
def _cached_quali(year: int, round_number: int, kind: str, revision: tuple) -> QualiData:
    return load_quali(year, round_number, kind)


def _cached_duel_weekend(year: int, round_number: int, kind: str):
    return onboard_page.cached_weekend(year, round_number, kind)


def _cached_duel_compare(_weekend, key: tuple, ref: str, other: str):
    return onboard_page.cached_compare(_weekend, key, ref, other)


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
    labels = [f"R{r.RoundNumber} · {event_names.title(year, r.EventName, getattr(r, 'Location', ''))}" for r in races.itertuples()]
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
    kind = "Q"
    if "sprint" in str(races.loc[i, "EventFormat"]):
        if new_location and st.query_params.get("session") in ("Q", "SQ"):
            st.session_state.q_session = "Sprint Qualifying" if st.query_params["session"] == "SQ" else "Qualifying"
        elif "q_session" not in st.session_state and st.session_state.get("selected_race", (None, None))[:2] == (year, round_number):
            if st.session_state.selected_race[2] in ("Q", "SQ"):
                st.session_state.q_session = "Sprint Qualifying" if st.session_state.selected_race[2] == "SQ" else "Qualifying"
        choice = st.sidebar.segmented_control("Session", ["Qualifying", "Sprint Qualifying"], key="q_session",
                                              default="Qualifying", required=True)
        kind = "SQ" if choice == "Sprint Qualifying" else "Q"
    st.session_state.selected_race = (year, round_number, kind)
    ui.sidebar_footer()

    with st.spinner("Loading the session. The first load takes up to a minute; after that it's cached."):
        try:
            q = cached_quali(year, round_number, kind)
        except TimingUnavailable as exc:
            st.warning(str(exc), icon=":material/cloud_off:")
            st.stop()
        except Exception as exc:  # FastF1 and OpenF1 raise a variety of errors for missing data
            st.error(f"Couldn't load {SESSIONS[kind]} for this event: {exc}")
            st.stop()

    ui.header(f"{q.year} · Round {q.round_number} · {q.location} · {q.session_name}", event_names.title(year, q.event_name, q.location),
              f"{q.date:%-d %B %Y} · data: {q.source}")
    ideal = ideal_laps(q.laps)
    results = q.results
    strip(q, ideal)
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
        ui.label("Classification")
        ui.note("Fastest time of each part in purple. The ideal lap adds up each driver's best three sectors; "
                "the small figure is the time they left on the table. Click a driver to compare against the current reference.")
        tables.quali_table(results, ideal, q.team_colors, names=names, compare_urls=compare_urls, selected=(current_a, current_b))

    with right, st.container(border=True, key="card-sectors"):
        with st.container(horizontal=True, vertical_alignment="center"):
            ui.label("Where the time went")
            everyone = st.toggle("All drivers", value=True, key="q_all")
        ui.note("Each driver's best sector against the fastest of the session.")
        shown = order if everyone else order[:10]
        dark = getattr(getattr(st.context, "theme", None), "type", "dark") != "light"
        st.plotly_chart(charts.readable(charts.sector_gaps_chart(ideal, shown, dark), names), width="stretch", key="chart_sectors",
                        config={"displayModeBar": False})

    evo_col, prog_col = st.columns(2, gap="large")
    with evo_col, st.container(border=True, key="card-evolution"):
        with st.container(horizontal=True, vertical_alignment="center"):
            ui.label("Through the session")
            full_range = st.toggle("Full range", value=False, key="q_evolution_full")
        ui.note("Fastest 90% of valid push laps. "
                + ("Stage shading excludes red-flag pauses." if q.phase_windows
                   else "Stage timing is unavailable for this archive."))
        st.plotly_chart(charts.readable(charts.quali_evolution_chart(q.laps, q.team_colors, order[:3], full_range=full_range, phase_windows=q.phase_windows), names),
                        width="stretch", key="chart_evolution", config={"displayModeBar": False})
    with prog_col, st.container(border=True, key="card-progression"):
        ui.label("Q1 → Q2 → Q3 progression")
        ui.note("Top five across stages, against the Q1 and Q2 knockout cuts.")
        st.plotly_chart(charts.readable(charts.quali_progression_chart(results, q.team_colors, order[:5]), names),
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

            duel_data = None
            duel_error = None
            if not snapshots.offline():
                with st.spinner(f"Building virtual track duel for {names.get(a, a)} vs {names.get(b, b)}..."):
                    try:
                        weekend = _cached_duel_weekend(q.year, q.round_number, kind)
                        duel_data = _cached_duel_compare(weekend, (q.year, q.round_number, kind), a, b)
                    except (TimingUnavailable, ValueError, Exception) as exc:
                        duel_error = exc

            link_params = {"year": q.year, "round": q.round_number, "session": kind, "drivers": f"{a},{b}"}
            if duel_data is not None:
                link_params.update({"mode": "laps", "lap_a": duel_data.ref.lap_number, "lap_b": duel_data.other.lap_number})
            with c3:
                st.link_button("Full telemetry", url("onboard", **link_params),
                               icon=":material/speed:", width="stretch")

            if snapshots.offline():
                ui.note("Ghost-car track animation requires live or cached OpenF1 lap telemetry (unavailable offline).")
            elif duel_error is not None:
                st.info(f"Track duel telemetry unavailable for {names.get(a, a)} vs {names.get(b, b)}: {duel_error}")
            elif duel_data is not None:
                parts = (lap_part(q, a, duel_data.ref.lap_number, duel_data.ref.lap_time.total_seconds()),
                         lap_part(q, b, duel_data.other.lap_number, duel_data.other.lap_time.total_seconds()))
                stage_notes = []
                for drv, lap_obj, part in ((a, duel_data.ref, parts[0]), (b, duel_data.other, parts[1])):
                    row = results[results["Driver"] == drv]
                    if not row.empty and part and part in ("Q1", "Q2") and pd.notna(row.iloc[0].get("Q3")):
                        stage_notes.append(f"{names.get(drv, drv)}'s overall fastest lap (L{lap_obj.lap_number}) was set in {part}, while the grid ranks Q3.")
                if stage_notes:
                    st.caption("Stage note · " + " ".join(stage_notes))
                duel_view.render(duel_data, (names.get(a, a), names.get(b, b)), key_prefix="q_duel", parts=parts)


def strip(q: QualiData, ideal: pd.DataFrame) -> None:
    results = q.results
    finals = results[results["Out"] == ""]
    pole = finals.iloc[0] if not finals.empty else results.iloc[0]
    pole_time = pole["Q3"] if pd.notna(pole["Q3"]) else results[["Q1", "Q2", "Q3"]].min().min()
    second = finals.iloc[1] if len(finals) > 1 else None
    stats = [
        ui.stat("Pole", "", value_html=ui.driver_dot(q.team_colors.get(pole["Driver"], "#999")) + str(pole["Driver"])
                + f' <span style="color:#A855F7">{ui.lap_time(pole_time)}</span>'),
    ]
    if second is not None and pd.notna(second["Q3"]) and pd.notna(pole_time):
        stats.append(ui.stat("Gap to P2", f"{second['Q3'] - pole_time:.3f} s", small=str(second["Driver"])))
    # The cut: the slowest time in a part that still went through to the next.
    for part, went_through in (("Q1", results["Out"].isin(["Q2", ""])), ("Q2", results["Out"] == "")):
        cut = results.loc[went_through, part].max()
        if pd.notna(cut):
            stats.append(ui.stat(f"{part} cut", ui.lap_time(cut), tip=f"Slowest {part} time that went through"))
    if len(ideal):
        best = ideal.sort_values("Ideal").iloc[0]
        stats.append(ui.stat("Best ideal lap", "", small=f"{best['Driver']}",
                             value_html=f'<span style="color:#A855F7">{ui.lap_time(best["Ideal"])}</span>',
                             tip="Best three sectors of any driver, added up"))
    ui.strip(stats)
