"""Qualifying page of the pit wall: the knockout classification, ideal laps and where the time went."""

import pandas as pd
import streamlit as st

from gridpulse import snapshots
from gridpulse.drivers.profiles import profile as driver_profile
from gridpulse.onboard.data import load_weekend
from gridpulse.pitwall import charts, duel_view, event_names, tables, ui
from gridpulse.pitwall.data import FIRST_SEASON, completed_races
from gridpulse.pitwall.navigation import select_season, url
from gridpulse.quali.data import SESSIONS, QualiData, ideal_laps, load_quali
from gridpulse.session import TimingUnavailable


@st.cache_data(ttl=3600, show_spinner=False)
def cached_races(year: int) -> pd.DataFrame:
    return completed_races(year)


def cached_quali(year: int, round_number: int, kind: str) -> QualiData:
    return _cached_quali(year, round_number, kind, snapshots.revision(year))


@st.cache_resource(show_spinner=False, max_entries=6)
def _cached_quali(year: int, round_number: int, kind: str, revision: tuple) -> QualiData:
    return load_quali(year, round_number, kind)


@st.cache_resource(show_spinner=False, max_entries=4)
def _cached_duel_weekend(year: int, round_number: int, kind: str):
    return load_weekend(year, round_number, kind)


@st.cache_data(show_spinner=False, max_entries=16)
def _cached_duel_compare(_weekend, key: tuple, ref: str, other: str):
    return _weekend.compare(ref, other)


def render() -> None:
    ui.sidebar_brand("Qualifying, part by part")
    this_year = pd.Timestamp.now().year
    year = select_season(range(this_year, FIRST_SEASON - 1, -1), key="q_year")
    races = cached_races(year)
    if races.empty:
        st.info(f"No {year} races have finished yet. Pick an earlier season.")
        st.stop()
    labels = [f"R{r.RoundNumber} · {event_names.title(year, r.EventName, getattr(r, 'Location', ''))}" for r in races.itertuples()]
    i = st.sidebar.selectbox("Grand Prix", range(len(races)), index=len(races) - 1, format_func=lambda i: labels[i],
                             key="q_event")
    kind = "Q"
    if "sprint" in str(races.loc[i, "EventFormat"]):
        choice = st.sidebar.segmented_control("Session", ["Qualifying", "Sprint Qualifying"], key="q_session",
                                              default="Qualifying", required=True)
        kind = "SQ" if choice == "Sprint Qualifying" else "Q"
    ui.sidebar_footer()

    with st.spinner("Loading the session. The first load takes up to a minute; after that it's cached."):
        try:
            q = cached_quali(year, int(races.loc[i, "RoundNumber"]), kind)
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

    left, right = st.columns([7, 6], gap="large")
    with left, st.container(border=True, key="card-quali"):
        ui.label("Classification")
        ui.note("Fastest time of each part in purple. The ideal lap adds up each driver's best three sectors; "
                "the small figure is the time they left on the table.")
        tables.quali_table(results, ideal, q.team_colors, names=names)

    order = results["Driver"].dropna().tolist()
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
        ui.note("Valid push laps, with the top three highlighted. Focus shows the fastest 90% of laps; Full range includes slower push laps.")
        st.plotly_chart(charts.readable(charts.quali_evolution_chart(q.laps, q.team_colors, order[:3], full_range=full_range), names),
                        width="stretch", key="chart_evolution", config={"displayModeBar": False})
    with prog_col, st.container(border=True, key="card-progression"):
        ui.label("Q1 → Q2 → Q3 progression")
        ui.note("How drivers improved across parts against the Q1 and Q2 knockout cuts. Top five highlighted.")
        st.plotly_chart(charts.readable(charts.quali_progression_chart(results, q.team_colors, order[:5]), names),
                        width="stretch", key="chart_progression", config={"displayModeBar": False})

    with st.container(border=True, key="card-quali-duel"):
        ui.label("Virtual track duel · Ghost-car replay")
        if len(order) < 2:
            st.info("Fewer than two classified drivers in this session.")
        else:
            ss = st.session_state
            duel_scope = (q.year, q.round_number, kind)
            if ss.get("q_duel_scope") != duel_scope:
                ss.q_duel_scope = duel_scope
                ss.q_duel_a = order[0]
                ss.q_duel_b = order[1]
            if ss.get("q_duel_a") not in order:
                ss.q_duel_a = order[0]
            choices_b = [d for d in order if d != ss.q_duel_a]
            if ss.get("q_duel_b") not in choices_b:
                ss.q_duel_b = choices_b[0]

            c1, c2, c3 = st.columns([3, 3, 2], vertical_alignment="bottom")
            with c1:
                a = st.selectbox("Driver 1", order, key="q_duel_a", format_func=names.get)
            choices_b = [d for d in order if d != a]
            if ss.get("q_duel_b") not in choices_b:
                ss.q_duel_b = choices_b[0]
            with c2:
                b = st.selectbox("Driver 2", choices_b, key="q_duel_b", format_func=names.get)
            with c3:
                st.link_button("Full telemetry", url("onboard", year=q.year, round=q.round_number,
                                                     session=kind, drivers=f"{a},{b}"),
                               icon=":material/speed:", width="stretch")

            if snapshots.offline():
                ui.note("Ghost-car track animation requires live or cached OpenF1 lap telemetry (unavailable offline).")
            else:
                with st.spinner(f"Building virtual track duel for {names.get(a, a)} vs {names.get(b, b)}..."):
                    try:
                        weekend = _cached_duel_weekend(q.year, q.round_number, kind)
                        duel_data = _cached_duel_compare(weekend, (q.year, q.round_number, kind), a, b)
                        duel_view.render(duel_data, (names.get(a, a), names.get(b, b)), key_prefix="q_duel")
                    except (TimingUnavailable, ValueError, Exception) as exc:
                        st.info(f"Track duel telemetry unavailable for {names.get(a, a)} vs {names.get(b, b)}: {exc}")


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
