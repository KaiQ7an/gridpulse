"""Teams page of the pit wall: one team's season, its drivers, the teammate battle and its pit crew."""

import html

import pandas as pd
import streamlit as st

from gridpulse import engineering, snapshots
from gridpulse.pitwall import charts, milestone_cards, tables, ui
from gridpulse.pitwall.navigation import select_season
from gridpulse.season.data import (
    Season,
    drivers_of,
    load_season,
    pit_crews,
    points_by_round,
    pole_sitters,
    seasons_saved,
    standings,
    teammate_battles,
)
from gridpulse.season.facts import facts


def cached_season(year: int) -> Season:
    return _cached_season(year, snapshots.revision(year))


@st.cache_resource(show_spinner=False, max_entries=3)
def _cached_season(year: int, revision: tuple) -> Season:
    return load_season(year)


def season_quadrant(season, drivers, key):
    data = engineering.saturday_sunday(season)
    if data.empty:
        return
    with st.expander("Qualifying vs race outcomes"):
        ui.note("Qualifying gap to the weekend teammate versus places gained on classified finishes. Marker size shows classification rate.")
        st.plotly_chart(charts.saturday_sunday_quadrant_chart(data, season.colors), width="stretch", key=key)
        selection = data[data.Driver.isin(drivers)]
        if not selection.empty:
            st.dataframe(selection[["Driver", "QualiGap", "Gained", "FinishRate", "Races"]]
                         .rename(columns={"QualiGap": "Qualifying gap (s)", "Gained": "Places gained",
                                          "FinishRate": "Classified / starts", "Races": "GP starts"})
                         .style.format({"Classified / starts": "{:.0%}", "Qualifying gap (s)": "{:+.3f}",
                                        "Places gained": "{:+.2f}"}), hide_index=True)


def render() -> None:
    ui.sidebar_brand("Teams, a season at a time")
    years = seasons_saved()
    if not years:
        st.info("No saved seasons yet: run `gridpulse snapshot --year 2026` first.")
        st.stop()
    link = (st.query_params.get("year"), st.query_params.get("team"))
    if link[0] and st.session_state.get("team_link") != link:  # a shared link: open that season and team
        st.session_state.team_link = link
        if link[0].isdigit() and int(link[0]) in years:
            st.session_state.team_year = int(link[0])
        if link[1]:
            st.session_state.team_pick = link[1]
    year = select_season(years, key="team_year")
    ui.sidebar_footer()

    with st.spinner("Adding up the season..."):
        season = cached_season(year)
    table = standings(season)
    if table.empty:
        st.info(f"No {year} races saved yet.")
        st.stop()
    teams = table["Team"].tolist()
    if st.session_state.get("team_pick") not in teams:
        st.session_state.team_pick = teams[0]
    team = st.pills("Team", teams, key="team_pick", label_visibility="collapsed", width="stretch")
    team = team or teams[0]
    color_pills(teams, season.colors)
    if dict(st.query_params) != {"year": str(year), "team": team}:  # keep the address shareable
        st.query_params.from_dict({"year": str(year), "team": team})
        st.session_state.team_link = (str(year), team)
    color = season.colors.get(team, "#888888")
    rank = teams.index(team) + 1
    row = table.set_index("Team").loc[team]
    drivers = drivers_of(season, team)
    info = facts(team, year)

    names = " · ".join(drivers["FullName"].head(3))
    plate_meta = f"{info['power']} PU" if info and info.get("power") else f"{year} Constructor"
    ui.header(f"{year} season · constructors' P{rank}", team, f"{names}" + (f" · {info['power']} power" if info
                                                                         and info.get("power") else ""),
              title_html=f'<span style="display:inline-block;width:10px;height:0.88em;background:{color};'
                         f'border-radius:2px;margin-right:12px"></span><span>{html.escape(team)}</span>',
              right_html=ui.team_logo_plate(team, color, meta=plate_meta))
    strip(season, team, row, drivers, table, rank)

    left, right = st.columns([5, 7], gap="large")
    main = drivers.sort_values("Races", ascending=False)["Driver"].head(2).tolist()
    battles = teammate_battles(season, team)
    alt_color = charts._teammate_color(color, team)
    with left, st.container(border=True, key="card-team-drivers"):
        ui.label("Teammate battle & drivers")
        tables.team_h2h_bars(drivers, battles, color, alt_color)
        tables.team_drivers(drivers, battles, color, year=year, alt_color=alt_color, show_h2h=len(drivers) < 2)
        if len(main) == 2 and not season.rounds.empty:
            latest_round = int(season.rounds["Round"].max())
            with st.container(horizontal=True, gap="small"):
                ui.nav_link(
                    "onboard",
                    f"Quali onboard (R{latest_round})",
                    params={"year": year, "round": latest_round, "session": "Q", "drivers": f"{main[0]},{main[1]}"},
                    icon=":material/speed:",
                )
                ui.nav_link(
                    "onboard",
                    f"Race onboard (R{latest_round})",
                    params={"year": year, "round": latest_round, "session": "R", "drivers": f"{main[0]},{main[1]}"},
                    icon=":material/flag:",
                )
    with right, st.container(border=True, key="card-team-results"):
        ui.label("Season form")
        form_mode = st.segmented_control(
            "View", ["Finish positions", "Points per round", "Cumulative vs rivals"],
            key="team_results_mode", default="Finish positions",
            required=True, label_visibility="collapsed",
        )
        driver_names = dict(zip(drivers["Driver"], drivers["FullName"]))
        if form_mode == "Points per round":
            ui.note("Grand Prix and Sprint points scored each weekend, stacked by driver. Gold 'S' marks Sprint weekends; hover for exact GP + Sprint breakdown.")
            st.plotly_chart(charts.readable(charts.team_points_by_round_chart(season.results, season.rounds, main, color, team=team), driver_names),
                            width="stretch", key="chart_team_points", config={"displayModeBar": False})
        elif form_mode == "Cumulative vs rivals":
            progress = points_by_round(season, by="Team")
            rivals = [team]
            for idx in (0, rank - 2, rank):
                if 0 <= idx < len(teams) and teams[idx] not in rivals:
                    rivals.append(teams[idx])
            lines = [(t, f"{t} (P{teams.index(t) + 1})", season.colors.get(t, "#888888")) for t in rivals]
            ui.note("Cumulative constructors' points through the season against immediate championship rivals.")
            st.plotly_chart(charts.points_progress_chart(progress, lines, season.rounds),
                            width="stretch", key="chart_team_cumulative", config={"displayModeBar": False})
        else:
            ui.note("Vertical stems connect teammates each round (tinted by who finished ahead). Solid circle vs hollow diamond; gold ring for wins, 'S' for Sprint weekends.")
            st.plotly_chart(charts.readable(charts.team_results_chart(season.results, season.rounds, main, color, team=team), driver_names),
                            width="stretch", key="chart_team_results", config={"displayModeBar": False})

    left, right = st.columns(2, gap="large")
    with left, st.container(border=True, key="card-team-standings"):
        with st.container(horizontal=True, vertical_alignment="center"):
            ui.label("Constructors' championship")
            ui.nav_link("season", "Full standings", params={"year": year}, icon=":material/leaderboard:")
        ui.note("Points from every Grand Prix and sprint so far.")
        st.plotly_chart(charts.constructors_chart(table, season.colors, team), width="stretch",
                        key="chart_constructors", config={"displayModeBar": False})
    with right, st.container(border=True, key="card-team-crew"):
        ui.label("Pit crew")
        crews = pit_crews(season)
        if team in set(crews["Team"]):
            crew = crews.set_index("Team").loc[team]
            crew_rank = list(crews["Team"]).index(team) + 1
            fastest = season.stops[(season.stops["Team"] == team) & season.stops["Stationary"].notna()]
            fastest = fastest.loc[fastest["Stationary"].idxmin()]
            event = season.rounds.set_index("Round")["Location"].get(int(fastest["Round"]), "")
            ui.strip([
                ui.stat("Crew rank", f"{_ordinal(crew_rank)}", small=f"of {len(crews)} teams"),
                ui.stat("Median stop", f"{crew['Median']:.2f} s", small=f"{int(crew['Stops'])} stops"),
                ui.stat("Quickest", f"{fastest['Stationary']:.2f} s", small=f"{fastest['Driver']} · {event}"),
            ])
            st.plotly_chart(charts.pit_crews_chart(crews, season.colors, team), width="stretch", key="chart_crews",
                            config={"displayModeBar": False})
        else:
            ui.note("Not enough stationary times for this team this season (F1 doesn't publish them for "
                    "every race).")

    season_quadrant(season, main, "team_quadrant")
    with st.container(border=True, key="card-team-log"):
        ui.label("Weekend-by-weekend scorecard")
        ui.note("Qualifying to race finish, Sprint badges (S1–S8 in gold), and GP + Sprint points split each round; jump straight into Race, Sprint, Qualifying or Onboard.")
        tables.team_weekend_log(season, team, main, year)

    if info:
        with st.expander(f"Team history & headquarters · {info['base']}", expanded=False):
            ui.label("Team history & headquarters")
            ui.strip([ui.stat("Headquarters", info["base"]), ui.stat("Founded / identity", info["founded"]),
                      ui.stat("Power unit", info.get("power") or "–")])
            st.write(info["history"])
            milestone_cards.render("f1", "teams", team, year)
            ui.label(f"Historical honours · through {info['honours_through']}")
            st.write(f"{info['titles']} constructors’ championships" +
                     (" · " + ", ".join(map(str, info["title_years"])) if info["title_years"] else " under this constructor identity."))
            st.markdown(f"[Official F1 team history and profile]({info['source']})")
            st.caption("Background describes the team’s lineage. Championship years are filtered to the selected season, "
                       "with verified honours through 2025; predecessor constructors retain their own titles.")
    if season.missing:
        ui.note(f"Rounds not saved yet: {', '.join(map(str, season.missing))}.")


def strip(season: Season, team: str, row, drivers: pd.DataFrame, table: pd.DataFrame, rank: int) -> None:
    gp = season.results[(season.results["Team"] == team) & (season.results["Kind"] == "R")]
    sp = season.results[(season.results["Team"] == team) & (season.results["Kind"] == "S")]
    pole = pole_sitters(season)
    poles = sum(pole.get(r) in set(w["Driver"]) for r, w in gp.groupby("Round"))
    best = int(gp["Position"].min()) if gp["Position"].notna().any() else None
    dnfs = int((~gp["Classified"] & ~gp["Dsq"]).sum())
    n_rounds = max(1, gp["Round"].nunique())
    both = gp.groupby("Round").filter(lambda w: (w["Position"] <= 10).sum() == 2)["Round"].nunique()
    sp_pts = float(sp["Points"].sum()) if not sp.empty else 0.0
    gp_pts = float(gp["Points"].sum()) if not gp.empty else float(row["Points"])
    sp_wins = int((sp["Position"] == 1).sum()) if not sp.empty else 0
    sp_rounds = int(sp["Round"].nunique()) if not sp.empty else 0
    pts_sub = None
    if len(table) > 1:
        if rank == 1:
            lead = float(row["Points"] - table.iloc[1]["Points"])
            pts_sub = f"+{lead:.0f} ahead of P2" if lead > 0 else "Level with P2"
        else:
            gap = float(table.iloc[0]["Points"] - row["Points"])
            pts_sub = f"-{gap:.0f} to P1" if gap > 0 else "Level with P1"
    stats = [
        ui.stat("Points", f"{row['Points']:.0f}", small=pts_sub,
                tip=f"GP {gp_pts:g} + Sprint {sp_pts:g}" if sp_rounds else ""),
        ui.stat("Pts / weekend", f"{float(row['Points']) / n_rounds:.1f}"),
        ui.stat("Wins", str(int(row["Wins"]))),
        ui.stat("Podiums", str(int(row["Podiums"]))),
        ui.stat("Poles", str(poles)),
    ]
    if sp_rounds:
        sp_sub = f"{sp_wins} win{'' if sp_wins == 1 else 's'} · {sp_rounds} sprints" if sp_wins else f"{sp_rounds} sprints"
        stats.append(ui.stat("Sprint pts", f"{sp_pts:g}", small=sp_sub))
    stats.extend([
        ui.stat("Best finish", f"P{best}" if best else "–"),
        ui.stat("Both in points", str(both), small=f"of {gp['Round'].nunique()}"),
        ui.stat("Retirements", str(dnfs)),
    ])
    ui.strip(stats)


def color_pills(teams: list[str], colors: dict[str, str]) -> None:
    """Team logos & colours on the team pills: official logo emblem when available, else team colour bar."""
    rules = []
    for i, team in enumerate(teams, start=1):
        c = colors.get(team, "#888888")
        pill = f'.st-key-team_pick [data-testid="stButtonGroup"] > div > button:nth-child({i})'
        uri = ui.team_logo_uri(team)
        if uri:
            rules.append(
                f'{pill}::before {{ content: ""; width: 18px; height: 18px; border-radius: 3px; '
                f'background: light-dark(#151921, transparent) url("{uri}") center / 85% no-repeat; '
                f'margin-right: 7px; flex: none; opacity: 0.92; }}'
            )
        else:
            rules.append(f'{pill}::before {{ content: ""; width: 4px; height: 14px; border-radius: 2px; '
                         f"background: {c}; margin-right: 8px; flex: none; }}")
        rules.append(f'{pill}[aria-checked="true"] {{ border-color: {c} !important; color: inherit !important; '
                     f"background: color-mix(in srgb, {c} 10%, transparent) !important; }}")
    st.html("<style>" + "".join(rules) + "</style>")


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
