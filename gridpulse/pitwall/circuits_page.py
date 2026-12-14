"""Circuit atlas: the world, its racing regions, circuit facts and saved race analysis."""

import base64
import html
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from gridpulse import plotstyle, snapshots
from gridpulse.onboard.compare import rotate
from gridpulse.pitwall import charts, styles, tables, ui
from gridpulse.pitwall.atlas_map import atlas_map
from gridpulse.pitwall.corner_guide import corner_guide
from gridpulse.pitwall.navigation import url
from gridpulse.season.atlas import REGIONS, browse_circuits, catalog, circuit_fact, in_region, record_holders
from gridpulse.season.circuits import circuit_years, circuits, saved_races, season_degradation
from gridpulse.season.comparison import comparison_slugs, comparison_table
from gridpulse.season.tours import corner_label, corner_tour

NEW_RULES = 2026  # the year the cars changed: lap times before it aren't comparable
COMPARE_METRICS = {"length": "Length (km)", "pit-loss": "Typical pit loss (s)",
                   "safety-cars": "SC races (%)", "stops": "Stops per finisher",
                   "tyre-wear": "Tyre wear (s/lap)"}


def cached_races() -> pd.DataFrame:
    return _cached_races(snapshots.revision())


@st.cache_data(show_spinner=False, max_entries=2)
def _cached_races(revision: tuple) -> pd.DataFrame:
    return saved_races()


def cached_years(circuit: int) -> pd.DataFrame:
    return _cached_years(circuit, snapshots.revision())


@st.cache_data(show_spinner=False, max_entries=8)
def _cached_years(circuit: int, revision: tuple) -> pd.DataFrame:
    return circuit_years(cached_races(), circuit)


def cached_track(year: int, round_number: int) -> dict | None:
    return _cached_track(year, round_number, snapshots.revision(year))


@st.cache_data(show_spinner=False, max_entries=8)
def _cached_track(year: int, round_number: int, revision: tuple) -> dict | None:
    parts = snapshots.load_race(year, round_number, "R")
    return parts["track"] if parts else None


def cached_season_degradation(year: int) -> pd.DataFrame:
    return _cached_season_degradation(year, snapshots.revision(year))


@st.cache_data(show_spinner=False, max_entries=8)
def _cached_season_degradation(year: int, revision: tuple) -> pd.DataFrame:
    return season_degradation(year)


def render() -> None:
    ui.sidebar_brand("The world of Formula 1 circuits")
    styles.inject("atlas.css")
    st.html(Path(__file__).with_name("atlas_map") / "bridge.html", unsafe_allow_javascript=True)
    if "compare" in st.query_params:
        ui.sidebar_footer()
        render_comparison()
        return
    requested = st.query_params.get("circuit")
    fact = circuit_fact(requested)
    region = fact["region"] if fact else st.query_params.get("region", "world")
    if region not in REGIONS:
        region = "world"
    if requested and not fact:
        st.warning("That circuit isn't in the atlas. Choose a circuit below.")
    canonical = {"region": region} if region != "world" else {}
    if fact:
        canonical["circuit"] = fact["slug"]
        if label := corner_label(corner_tour(fact["slug"]), st.query_params.get("corner")):
            canonical["corner"] = label
    if dict(st.query_params) != canonical:
        st.query_params.from_dict(canonical)

    ss = st.session_state
    ss.atlas_jump = fact["slug"] if fact else "world"
    choices = ["world"] + [c["slug"] for c in sorted(catalog(), key=lambda c: (c["country"], c["city"]))]
    st.sidebar.selectbox("Jump to a circuit", choices, key="atlas_jump", on_change=jump_to_circuit,
                         format_func=lambda s: f"{circuit_fact(s)['country']} · {circuit_fact(s)['city']}"
                         if s != "world" else "World atlas")
    ui.sidebar_footer()
    ss.atlas_region = region
    st.pills("Explore regions", list(REGIONS), key="atlas_region", on_change=change_region,
             format_func=lambda r: REGIONS[r]["name"], label_visibility="collapsed")
    st.button("Compare circuits", key="atlas-compare-open", on_click=open_comparison,
              icon=":material/compare_arrows:")
    if fact:
        render_fact(fact)
    else:
        render_atlas(region)


def navigate(region: str = "world", circuit: str | None = None) -> None:
    params = {"region": region} if region != "world" else {}
    if circuit:
        params["circuit"] = circuit
    st.query_params.from_dict(params)


def jump_to_circuit() -> None:
    fact = circuit_fact(st.session_state.atlas_jump)
    navigate(fact["region"], fact["slug"]) if fact else navigate()


def change_region() -> None:
    navigate(st.session_state.atlas_region or "world")


def open_comparison(slug: str | None = None) -> None:
    selected = [slug] if slug else ["monza", "suzuka"]
    st.query_params.from_dict({"compare": ",".join(selected)})


def render_comparison() -> None:
    ss = st.session_state
    incoming = st.query_params.get("compare", "")
    if ss.get("atlas_compare_link") != incoming or "atlas_compared" not in ss:
        ss.atlas_compared = comparison_slugs(incoming)
        ss.atlas_compare_link = incoming
    metric_code = st.query_params.get("metric", "length")
    metric_code = metric_code if metric_code in COMPARE_METRICS else "length"
    if ss.get("atlas_metric_link") != (incoming, metric_code) or "atlas_compare_metric" not in ss:
        ss.atlas_compare_metric = COMPARE_METRICS[metric_code]
        ss.atlas_metric_link = (incoming, metric_code)
    st.button("World atlas", on_click=navigate, icon=":material/public:")
    ui.header("Circuit atlas · compare", "Different tracks. Different demands.",
              "Choose two or three venues. Hover the bars to inspect values and saved-race coverage.")
    selected = st.multiselect("Circuits to compare", [c["slug"] for c in catalog()], key="atlas_compared",
                             max_selections=3,
                             format_func=lambda s: f"{circuit_fact(s)['name']} · {circuit_fact(s)['city']} · {circuit_fact(s)['country']}")
    metric = st.segmented_control("Compare metric", list(COMPARE_METRICS.values()), required=True,
                                   key="atlas_compare_metric", width="stretch", wrap=True)
    metric_code = next(k for k, v in COMPARE_METRICS.items() if v == metric)
    current = ",".join(selected)
    params = {"compare": current}
    if metric_code != "length":
        params["metric"] = metric_code
    if dict(st.query_params) != params:
        st.query_params.from_dict(params)
    ss.atlas_compare_link = current
    ss.atlas_metric_link = (current, metric_code)
    if len(selected) < 2:
        st.info("Select at least two circuits to compare, up to three.")
        return
    facts = [circuit_fact(s) for s in selected]
    histories = {c["key"]: cached_years(c["key"]) for c in facts}
    data = comparison_table(facts, histories)
    table = circuits(cached_races())
    palette = ["#ff453e", "#55bfff", "#f5c34d"]
    for col, fact, color in zip(st.columns(len(facts)), facts, palette):
        with col, st.container(border=True, key=f"card-atlas-compare-{fact['slug']}"):
            summary = data.loc[data["Circuit"] == fact["city"]].iloc[0]
            st.html(f'<div class="atlas-card-country" style="color:{color}">{html.escape(fact["country"])}</div>'
                    f'<div class="atlas-card-city">{html.escape(fact["city"])}</div>'
                    + outline_svg(outline_for(fact["key"], table))
                    + f'<div class="atlas-card-meta">{summary["Saved races"]} saved races · '
                    f'{html.escape(summary["Coverage"])}</div>')
            st.button(f"Open {fact['city']}", key=f"compare-open-{fact['slug']}", on_click=navigate,
                      args=(fact["region"], fact["slug"]), width="stretch")
    valid = data[data[metric].notna()]
    if valid.empty:
        st.info("This metric isn't available for the selected saved races. Try circuit length or save more races.")
    else:
        colors = dict(zip(data["Circuit"], palette))
        coverage = valid["Coverage"] if metric != "Length (km)" else ["Circuit reference layout"] * len(valid)
        fmt = ".3f" if metric == "Tyre wear (s/lap)" else ".2f"
        fig = go.Figure(go.Bar(x=valid[metric], y=valid["Circuit"], orientation="h",
                               marker_color=[colors[c] for c in valid["Circuit"]], customdata=coverage,
                               text=valid[metric].map(lambda x: f"{x:{fmt}}"), textposition="auto",
                               hovertemplate="<b>%{y}</b><br>" + metric + f": %{{x:{fmt}}}<br>%{{customdata}}<extra></extra>"))
        zeros = valid[valid[metric].eq(0)]
        if not zeros.empty:
            fig.add_trace(go.Scatter(x=zeros[metric], y=zeros["Circuit"], mode="markers+text",
                                     marker=dict(size=8, color=[colors[c] for c in zeros["Circuit"]]),
                                     text=["0.00"] * len(zeros), textposition="middle right", cliponaxis=False,
                                     customdata=zeros["Coverage"], showlegend=False,
                                     hovertemplate="<b>%{y}</b><br>" + metric + ": 0.00<br>%{customdata}<extra></extra>"))
            fig.update_traces(showlegend=False)
        fig.update_layout(height=max(230, 85 * len(valid)), margin=dict(l=8, r=15, t=10, b=10))
        fig.update_xaxes(title=metric, rangemode="tozero")
        fig.update_yaxes(autorange="reversed")
        st.plotly_chart(plotstyle.apply(fig), width="stretch", key="atlas_comparison_chart")
    ui.note("Strategy metrics use only each venue's saved Grands Prix. Safety-car percentage means races with "
            "at least one full safety car; pit loss is the median reference; stops are weighted by finishers. "
            "Different years and sample sizes limit direct comparisons.")
    st.dataframe(data.set_index("Circuit").T.map(lambda v: "—" if pd.isna(v) else str(v)), width="stretch")
    st.download_button("Download comparison CSV", data.to_csv(index=False).encode("utf-8-sig"),
                       file_name="gridpulse-circuit-comparison.csv", mime="text/csv", on_click="ignore",
                       icon=":material/download:", key="atlas_compare_download")
    st.caption("The page link keeps your selected circuits and metric. The CSV includes every metric and its coverage.")
    ui.note("Race lap records belong to different layouts and cannot rank the circuits by car performance.")


def map_view(region: str, selected: str | None = None) -> None:
    key = f"atlas-map-{region}-{selected or 'overview'}"
    event = atlas_map(region, selected, key=key)
    if not isinstance(event, dict) or not event.get("id"):
        return
    consumed = dict(st.session_state.get("atlas_clicks", {}))
    if consumed.get(key) == event["id"]:
        return
    consumed[key] = event["id"]
    st.session_state.atlas_clicks = consumed
    if event.get("kind") == "region" and event.get("value") in REGIONS:
        navigate(event["value"])
        st.rerun()
    elif event.get("kind") == "circuit" and (fact := circuit_fact(event.get("value"))):
        navigate(fact["region"], fact["slug"])
        st.rerun()


def render_atlas(region: str) -> None:
    facts = in_region(region)
    ui.header(f"Circuit atlas · {REGIONS[region]['name']} · {len(facts)} venues", REGIONS[region]["title"],
              "Explore the map. Open a circuit for its story, records and every saved Grand Prix.")
    map_view(region)
    if region == "world":
        columns = st.columns(4, gap="small")
        for col, (key, info) in zip(columns, [(k, v) for k, v in REGIONS.items() if k != "world"]):
            with col, st.container(border=True, height="stretch", key=f"card-atlas-region-{key}"):
                st.html(f'<div class="atlas-region-name">{html.escape(info["name"])}</div>'
                        f'<div class="atlas-card-meta">{len(in_region(key))} circuits</div>')
                st.button(f"Explore {info['name']}", key=f"atlas-region-{key}", on_click=navigate, args=(key,),
                          icon=":material/arrow_outward:", width="stretch")
    render_season_degradation(region)
    ui.label("Find your next circuit")
    saved_filters = st.session_state.get("atlas_filters", {})
    for key, default in (("atlas_search", ""), ("atlas_sort", "Atlas order"), ("atlas_kind", "All")):
        if key not in st.session_state:
            st.session_state[key] = saved_filters.get(key, default)
    search_col, sort_col = st.columns([3, 2])
    with search_col:
        search = st.text_input("Find a circuit", placeholder="Search by circuit, city or country",
                               icon=":material/search:", key="atlas_search")
    with sort_col:
        sort = st.selectbox("Sort circuits", ["Atlas order", "Name", "Longest first", "Oldest first"], key="atlas_sort")
    kind = st.pills("Circuit type", ["All", "Permanent", "Street", "Hybrid"],
                    key="atlas_kind") or "All"
    st.session_state.atlas_filters = {"atlas_search": search, "atlas_sort": sort, "atlas_kind": kind}
    total = len(facts)
    facts = browse_circuits(region, search, kind, sort)
    st.caption(f"{len(facts)} of {total} circuits in {REGIONS[region]['name']}. Filters apply to the cards below.")
    if search.strip() or kind != "All" or sort != "Atlas order":
        st.button("Clear filters", key="atlas_reset", on_click=reset_filters, icon=":material/filter_alt_off:")
    if not facts:
        st.info("No matching circuits. Clear the filters or choose another region.")
        return
    table = circuits(cached_races())
    for start in range(0, len(facts), 3):
        columns = st.columns(3, gap="medium")
        for col, c in zip(columns, facts[start:start + 3]):
            with col, st.container(border=True, key=f"card-atlas-circuit-{c['slug']}"):
                outline = outline_for(c["key"], table)
                st.html(f'<div class="atlas-card-country">{html.escape(c["country"])}</div>'
                        f'<div class="atlas-card-city">{html.escape(c["city"])}</div>'
                        f'<div class="atlas-card-name">{html.escape(c["name"])}</div>'
                        f'{outline_svg(outline)}'
                        f'<div class="atlas-card-meta">{c["length_km"]:.3f} km <span>·</span> {c["kind"]}'
                        f' <span>·</span> Since {c["first_gp"]}</div>')
                st.button(f"Explore {c['city']}", key=f"atlas-open-{c['slug']}", on_click=navigate,
                          args=(c["region"], c["slug"]), icon=":material/arrow_forward:", width="stretch")


def reset_filters() -> None:
    st.session_state.update(atlas_search="", atlas_kind="All", atlas_sort="Atlas order")
    st.session_state.atlas_filters = {}


def render_season_degradation(region: str) -> None:
    """Whole-season tyre degradation and track-evolution comparison across saved circuits."""
    all_saved = cached_races()
    if all_saved.empty:
        return
    years_avail = sorted(all_saved["Year"].astype(int).unique().tolist(), reverse=True)
    with st.container(border=True, key="card-atlas-season-deg"):
        head_l, head_m, head_r = st.columns([5, 2, 4], vertical_alignment="center")
        with head_l:
            ui.label("Season tyre degradation across circuits")
        with head_m:
            year_sel = st.selectbox(
                "Degradation season",
                years_avail,
                index=0,
                key="atlas_deg_year",
                label_visibility="collapsed",
                format_func=lambda y: f"{y} season",
            )
        with head_r:
            deg_mode = st.segmented_control(
                "Degradation view",
                ["Overall wear", "By compound", "Track evolution"],
                default="Overall wear",
                required=True,
                key="atlas_deg_mode",
                label_visibility="collapsed",
            )
        season_df = cached_season_degradation(int(year_sel))
        if region != "world" and not season_df.empty:
            region_keys = {c["key"] for c in in_region(region)}
            season_df = season_df[season_df["Circuit"].isin(region_keys)].reset_index(drop=True)
        measured = season_df[season_df["Identifiable"] & season_df["OverallWear"].notna()]
        if measured.empty:
            ui.note(f"No dry Grand Prix with staggered mixed-age pit stops saved in this view for {year_sel}.")
            return

        hi_row = measured.loc[measured["OverallWear"].idxmax()]
        lo_row = measured.loc[measured["OverallWear"].idxmin()]
        evo_valid = measured.dropna(subset=["TrackEvolution"])
        rubber_row = evo_valid.loc[evo_valid["TrackEvolution"].idxmin()] if not evo_valid.empty else None
        skipped = len(season_df) - len(measured)
        skip_note = f"{skipped} wet / lockstep omitted" if skipped > 0 else "all saved GPs"

        stats = [
            ui.stat("Highest tyre wear", f"{hi_row['OverallWear']:+.3f} s/lap", small=str(hi_row["Location"])),
            ui.stat("Lowest tyre wear", f"{lo_row['OverallWear']:+.3f} s/lap", small=str(lo_row["Location"])),
            ui.stat("Season median", f"{measured['OverallWear'].median():+.3f} s/lap", small="track-trend separated"),
        ]
        if rubber_row is not None:
            stats.append(
                ui.stat(
                    "Strongest rubber-in",
                    f"{rubber_row['TrackEvolution']:+.3f} s/lap",
                    small=str(rubber_row["Location"]),
                    tip="Isolated track grip improvement beyond 0.060 s/lap fuel burn",
                )
            )
        stats.append(ui.stat("Measured GPs", f"{len(measured)} of {len(season_df)}", small=skip_note))
        ui.strip(stats)
        ui.note(
            "Estimated across the full season by comparing drivers on different tyre ages on the same clean green-flag laps, "
            "removing per-lap fuel burn and non-linear track evolution. Wet races or lockstep safety-car pit windows without "
            "overlapping tyre ages are left unestimated rather than guessed."
        )
        st.plotly_chart(
            charts.season_degradation_chart(season_df, mode=deg_mode),
            width="stretch",
            key="chart_atlas_season_deg",
            config={"displayModeBar": False},
        )
        with st.expander(f"Full {year_sel} circuit degradation table & CSV"):
            display_cols = [
                "Round",
                "Location",
                "OverallWear",
                "SoftWear",
                "MediumWear",
                "HardWear",
                "TrackEvolution",
                "StopsPerFinisher",
                "PitLoss",
                "OverlappingLaps",
                "Wet",
            ]
            shown = season_df[display_cols].rename(
                columns={
                    "Round": "Rd",
                    "OverallWear": "Wear (s/lap)",
                    "SoftWear": "Soft",
                    "MediumWear": "Medium",
                    "HardWear": "Hard",
                    "TrackEvolution": "Track evo (s/lap)",
                    "StopsPerFinisher": "Stops / car",
                    "PitLoss": "Pit loss (s)",
                    "OverlappingLaps": "Mixed-age laps",
                }
            )
            st.dataframe(shown, hide_index=True, width="stretch")
            st.download_button(
                f"Download {year_sel} season degradation CSV",
                season_df.to_csv(index=False).encode("utf-8-sig"),
                file_name=f"gridpulse-{year_sel}-season-degradation.csv",
                mime="text/csv",
                on_click="ignore",
                icon=":material/download:",
                key="atlas_season_deg_csv",
            )


def outline_for(key: int, table: pd.DataFrame) -> dict | None:
    rows = table[table["Circuit"] == key]
    if rows.empty:
        return None
    here = rows.iloc[0]
    parts = snapshots.race_metadata(int(here["Year"]), int(here["Round"]))
    return parts.get("track") if parts else None


def outline_svg(track: dict | None) -> str:
    if not track or len(track.get("x", [])) < 2:
        return '<div class="atlas-outline-empty">CIRCUIT FILE</div>'
    x, y = rotate(track["x"], track["y"], track["rotation"])
    scale = min(190 / max(np.ptp(x), 1), 100 / max(np.ptp(y), 1))
    x, y = (x - np.mean([x.min(), x.max()])) * scale + 110, -(y - np.mean([y.min(), y.max()])) * scale + 60
    step = max(1, len(x) // 240)
    points = " ".join(f"{a:.1f},{b:.1f}" for a, b in zip(x[::step], y[::step]))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 220 120">'
           f'<polyline points="{points}" fill="none" stroke="#a3b0c1" stroke-width="2.3" '
           f'stroke-linecap="round" stroke-linejoin="round"/>'
           f'<circle cx="{x[0]:.1f}" cy="{y[0]:.1f}" r="3" fill="#ff302b"/></svg>')
    encoded = base64.b64encode(svg.encode()).decode()
    return f'<img class="atlas-outline" src="data:image/svg+xml;base64,{encoded}" alt="Circuit outline">'


def render_fact(fact: dict) -> None:
    region = fact["region"]
    with st.container(horizontal=True, gap="small"):
        st.button("World atlas", on_click=navigate, icon=":material/public:")
        st.button(REGIONS[region]["name"], on_click=navigate, args=(region,), icon=":material/arrow_back:")
        st.button("Compare this circuit", on_click=open_comparison, args=(fact["slug"],),
                  icon=":material/compare_arrows:")
    ui.header(f"Circuit file · {fact['country']}", fact["city"], fact["name"])
    ui.strip([ui.stat("Circuit length", f"{fact['length_km']:.3f} km"),
              ui.stat("Grand Prix laps", str(fact["laps"])),
              ui.stat("First Grand Prix", str(fact["first_gp"]), small=f"{fact['history']['races']} races at this venue"),
              ui.stat("Circuit type", fact["kind"])])
    table = circuits(cached_races())
    left, right = st.columns([6, 5], gap="large")
    with left, st.container(border=True, key="card-atlas-profile"):
        ui.label("Explore every corner")
        tour = corner_tour(fact["slug"])
        if tour:
            render_corner_guide(fact, tour)
            ref = tour["reference"]
            if tour["telemetry"]:
                lap_time = f"{int(ref['time'] // 60)}:{ref['time'] % 60:06.3f}"
                st.caption(f"Reference: {ref['year']} {ref['event']} · {ref['driver']} L{ref['lap']} · {lap_time}. "
                           "Corner geometry: MultiViewer; sampled telemetry: OpenF1. A reference lap, not the lap record.")
            else:
                st.caption(f"Geometry reference: {ref['year']} {ref['event']} · MultiViewer. Telemetry unavailable.")
            if tour.get("name_source"):
                st.markdown(f"[Corner names · venue course guide]({tour['name_source']})")
        else:
            st.html('<div class="atlas-profile-outline">' + outline_svg(outline_for(fact["key"], table)) + '</div>')
        st.write(fact["description"])
    with right:
        map_view(region, fact["slug"])
    history = fact["history"]
    ui.label("Circuit history")
    cutoff = pd.Timestamp(history["as_of"]).strftime("%-d %B %Y")
    ui.note(f"World Championship Grands Prix at this venue, through {cutoff}. Wins and pole starts cover all "
            "recorded layouts at the venue; the published race lap record belongs to the referenced layout.")
    record = fact["record"]
    columns = st.columns(3, gap="medium")
    with columns[0], st.container(border=True, key="card-atlas-record"):
        ui.label("Race lap record")
        st.html(f'<div class="atlas-record-time">{html.escape(record.get("time") or "Not published")}</div>')
        st.write(record.get("driver") or "No record holder published")
        if record.get("year"):
            st.caption(str(record["year"]))
        st.markdown(f"[F1 circuit reference]({fact['facts_source']})")
    for col, field, label in zip(columns[1:], ("wins", "poles"), ("Most wins", "Most pole starts")):
        with col, st.container(border=True, key=f"card-atlas-{field}"):
            ui.label(label)
            leaders = history[field]
            st.html(f'<div class="atlas-record-count">{leaders[0]["count"] if leaders else "–"}</div>')
            st.write(record_holders(leaders))
            with st.expander("Winning years" if field == "wins" else "Pole years"):
                for leader in leaders:
                    years = ", ".join(map(str, leader["years"]))
                    st.caption((leader["driver"] + ": " if len(leaders) > 1 else "") + years)
    with st.expander("Sources and record definitions"):
        st.markdown(f"Layout facts and race lap record: [Formula 1]({fact['facts_source']}). "
                    f"Historical wins and starting grids: [Jolpica results]({history['wins_source']}) · "
                    f"[pole starts]({history['poles_source']}). Reference updated {cutoff}.")
        st.write("Pole starts count the driver recorded in grid position one for the Grand Prix, including "
                 "grid penalties. Sprints are excluded. Tied record holders are all shown. Venue history can "
                 "include earlier layouts; race lap records are separate from qualifying and outright fastest laps.")
        st.write("Geography: Natural Earth (public domain). The globe's connecting lines are a visual guide, "
                 "not a season calendar. Europe & Caucasus groups Baku with the European venues for browsing.")
    rows = table[table["Circuit"] == fact["key"]]
    if rows.empty:
        ui.note("No saved race data here yet. Circuit facts and historical records are available above.")
        return
    here = rows.iloc[0]
    render_saved_history(fact["key"], here)


def render_corner_guide(fact: dict, tour: dict) -> None:
    key = f"corner-guide-{fact['slug']}"
    event = corner_guide(tour, fact["name"], key=key,
                         selected=corner_label(tour, st.query_params.get("corner")),
                         share_path=url("circuits", region=fact["region"], circuit=fact["slug"]))
    if not isinstance(event, dict) or not event.get("id"):
        return
    consumed = dict(st.session_state.get("atlas_corner_clicks", {}))
    if consumed.get(key) == event["id"]:
        return
    consumed[key] = event["id"]
    st.session_state.atlas_corner_clicks = consumed
    if label := corner_label(tour, event.get("corner")):
        st.query_params["corner"] = label
        st.rerun()


def render_saved_history(circuit: int, here) -> None:
    years = cached_years(circuit)
    if years.empty:
        st.info("No saved Grand Prix here yet.")
        st.stop()
    saved = years["Year"].astype(str).tolist()
    ui.label("From your saved races")
    ui.note(f"Grands Prix saved here: {', '.join(saved)}. The analysis below uses those races only.")
    strip(years)

    left, right = st.columns([5, 7], gap="large")
    with left, st.container(border=True, key="card-circuit-map"):
        ui.label("The track")
        track = cached_track(int(here["Year"]), int(here["Round"]))
        if track:
            st.plotly_chart(charts.circuit_map(track), width="stretch", key="chart_circuit_map",
                            config={"displayModeBar": False})
            traced = (f"Traced from the fastest lap of the {here['Year']} race" if track.get("source") == "fastest lap"
                      else "The circuit outline")
            ui.note(f"{traced}; the red bar is the start and finish line.")
        else:
            ui.note("No circuit outline saved for this track.")
    with right, st.container(border=True, key="card-circuit-years"):
        ui.label("Year by year")
        ui.note("Each year opens its replay. Pole is the qualifying time; the fastest lap is the race's.")
        tables.circuit_years_table(years)

    left, right = st.columns(2, gap="large")
    with left, st.container(border=True, key="card-circuit-laps"):
        ui.label("Pole and the fastest race lap")
        note = "How quick it was here each year."
        if years["Year"].min() < NEW_RULES <= years["Year"].max():
            note += f" The cars changed for {NEW_RULES}, so expect a step between the years either side."
        ui.note(note)
        st.plotly_chart(charts.circuit_laps_chart(years), width="stretch", key="chart_circuit_laps")
    with right, st.container(border=True, key="card-circuit-stops"):
        ui.label("Pit stops")
        ui.note(strategy_note(years))
        st.plotly_chart(charts.circuit_stops_chart(years), width="stretch", key="chart_circuit_stops",
                        config={"displayModeBar": False})


def strip(years: pd.DataFrame) -> None:
    latest = years.iloc[-1]
    n = len(years)
    known_grid = years["WinnerGrid"].notna() & (years["WinnerGrid"] > 0)
    stats = [ui.stat("Laps", str(latest["Scheduled"]))]
    if pd.notna(latest["PitLoss"]):
        vsc = f"{latest['PitLossVsc']:.0f} s under VSC" if pd.notna(latest["PitLossVsc"]) else ""
        stats.append(ui.stat("Pit stop costs", f"{latest['PitLoss']:.0f} s", small=vsc,
                             tip="Time lost to a stop against staying out, from MultiViewer"))
    if "StintDeg" in years and (wear := years["StintDeg"].dropna()).any():
        stats.append(ui.stat("Measured tyre wear", f"{wear.median():.3f} s/lap", small="track-trend separated",
                             tip="Mixed-age clean-lap fit across dry compounds where wear exceeded the prior"))
    stats += [
        ui.stat("Won from pole", f"{int((years['WinnerGrid'] == 1).sum())} of {int(known_grid.sum())}",
                small=f"grid unknown in {int((~known_grid).sum())}" if not known_grid.all() else "",
                tip="Only races with a known winner's starting grid count in this comparison"),
        ui.stat("Safety cars", str(int(years["SafetyCars"].sum())), small=f"in {n} race{'s' if n > 1 else ''}"),
        ui.stat("Virtual safety cars", str(int(years["VSCs"].sum()))),
        ui.stat("Red flags", str(int(years["RedFlags"].sum()))),
        ui.stat("Wet races", str(int(years["Wet"].sum()))),
    ]
    ui.strip(stats)


def strategy_note(years: pd.DataFrame) -> str:
    """Finishers by number of stops, and the most used tyre run each year."""
    parts = []
    names = {"S": "soft", "M": "medium", "H": "hard", "I": "intermediate", "W": "wet"}
    for y in years.itertuples():
        if y.CommonTyres and y.CommonShare:
            run = " to ".join(names.get(c, "?") for c in y.CommonTyres.split("-"))
            parts.append(f"{y.Year}: {run} for {y.CommonShare} of {y.Finishers}")
    head = "Finishers by how many times they stopped."
    return head + (" Most used tyre run, " + "; ".join(parts) + "." if parts else "")
