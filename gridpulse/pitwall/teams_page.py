"""Teams page of the pit wall: one team's season, its drivers, the teammate battle and its pit crew."""

import html

import pandas as pd
import streamlit as st

from gridpulse import snapshots
from gridpulse.pitwall import charts, milestone_cards, tables, ui
from gridpulse.pitwall.navigation import select_season
from gridpulse.season.data import (
    Season,
    drivers_of,
    load_season,
    pit_crews,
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
    ui.header(f"{year} season · constructors' P{rank}", team, f"{names}" + (f" · {info['power']} power" if info
                                                                         and info.get("power") else ""),
              title_html=f'<span style="display:inline-block;width:10px;height:0.9em;background:{color};'
                         f'border-radius:2px;margin-right:12px;vertical-align:-2px"></span>{html.escape(team)}')
    strip(season, team, row, drivers)
    if info:
        with st.container(border=True, key="team-background"):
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

    left, right = st.columns([5, 7], gap="large")
    with left, st.container(border=True, key="card-team-drivers"):
        ui.label("Drivers")
        tables.team_drivers(drivers, teammate_battles(season, team), color, year=year)
    with right, st.container(border=True, key="card-team-results"):
        ui.label("Race by race")
        ui.note("Where each driver finished every Grand Prix; a cross for a retirement.")
        main = drivers.sort_values("Races", ascending=False)["Driver"].head(2).tolist()
        driver_names = dict(zip(drivers["Driver"], drivers["FullName"]))
        st.plotly_chart(charts.readable(charts.team_results_chart(season.results, season.rounds, main, color), driver_names),
                        width="stretch", key="chart_team_results")

    left, right = st.columns(2, gap="large")
    with left, st.container(border=True, key="card-team-standings"):
        ui.label("Constructors' championship")
        ui.note("Points from every Grand Prix and sprint so far.")
        st.plotly_chart(charts.constructors_chart(table, season.colors, team), width="stretch",
                        key="chart_constructors", config={"displayModeBar": False})
    with right, st.container(border=True, key="card-team-crew"):
        ui.label("Pit crew")
        crews = pit_crews(season)
        if team in set(crews["Team"]):
            crew = crews.set_index("Team").loc[team]
            fastest = season.stops[(season.stops["Team"] == team) & season.stops["Stationary"].notna()]
            fastest = fastest.loc[fastest["Stationary"].idxmin()]
            event = season.rounds.set_index("Round")["Location"].get(int(fastest["Round"]), "")
            ui.note(f"Median {crew['Median']:.2f} s stood still over {int(crew['Stops'])} stops, "
                    f"{_ordinal(list(crews['Team']).index(team) + 1)} of {len(crews)} teams. Quickest: "
                    f"{fastest['Stationary']:.1f} s for {fastest['Driver']} in {event}. Penalty stops and repairs "
                    "are left out.")
            st.plotly_chart(charts.pit_crews_chart(crews, season.colors, team), width="stretch", key="chart_crews",
                            config={"displayModeBar": False})
        else:
            ui.note("Not enough stationary times for this team this season (F1 doesn't publish them for "
                    "every race).")
    if season.missing:
        ui.note(f"Rounds not saved yet: {', '.join(map(str, season.missing))}.")


def strip(season: Season, team: str, row, drivers: pd.DataFrame) -> None:
    gp = season.results[(season.results["Team"] == team) & (season.results["Kind"] == "R")]
    pole = pole_sitters(season)
    poles = sum(pole.get(r) in set(w["Driver"]) for r, w in gp.groupby("Round"))
    best = int(gp["Position"].min()) if gp["Position"].notna().any() else None
    dnfs = int((~gp["Classified"] & ~gp["Dsq"]).sum())
    both = gp.groupby("Round").filter(lambda w: (w["Position"] <= 10).sum() == 2)["Round"].nunique()
    ui.strip([
        ui.stat("Points", f"{row['Points']:.0f}"),
        ui.stat("Wins", str(int(row["Wins"]))),
        ui.stat("Podiums", str(int(row["Podiums"]))),
        ui.stat("Poles", str(poles)),
        ui.stat("Best finish", f"P{best}" if best else "–"),
        ui.stat("Both in the points", str(both), small=f"of {gp['Round'].nunique()}"),
        ui.stat("Retirements", str(dnfs)),
    ])


def color_pills(teams: list[str], colors: dict[str, str]) -> None:
    """Team colours on the team pills: a bar before each name, and the chosen one outlined in its colour.

    Streamlit can't colour pills, so CSS picks them out by position (they're in the order of `teams`).
    """
    rules = []
    for i, team in enumerate(teams, start=1):
        c = colors.get(team, "#888888")
        pill = f'.st-key-team_pick [data-testid="stButtonGroup"] > div > button:nth-child({i})'
        rules.append(f'{pill}::before {{ content: ""; width: 4px; height: 14px; border-radius: 2px; '
                     f"background: {c}; margin-right: 8px; flex: none; }}")
        rules.append(f'{pill}[aria-checked="true"] {{ border-color: {c} !important; color: inherit !important; '
                     f"background: color-mix(in srgb, {c} 16%, transparent) !important; }}")
    st.html("<style>" + "".join(rules) + "</style>")


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
