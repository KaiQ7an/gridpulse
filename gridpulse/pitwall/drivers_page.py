"""Drivers page of the pit wall: one driver's season, weekend by weekend, and against their teammate."""

import html

import pandas as pd
import streamlit as st

from gridpulse.drivers.profiles import profile as driver_profile
from gridpulse.pitwall import charts, driver_intro, tables, ui
from gridpulse.pitwall.navigation import select_season
from gridpulse.pitwall.teams_page import cached_season, season_quadrant
from gridpulse.season.data import (
    driver_highlights,
    driver_season,
    driver_standings,
    drivers_of,
    points_by_round,
    seasons_saved,
    teammate_battles,
)
from gridpulse.style import teammate_color


def render() -> None:
    ui.sidebar_brand("Drivers, a season at a time")
    years = seasons_saved()
    if not years:
        st.info("No saved seasons yet: run `gridpulse snapshot --year 2026` first.")
        st.stop()
    ss = st.session_state
    link = (st.query_params.get("year"), st.query_params.get("driver"))
    if link[0] and ss.get("driver_link") != link:  # a shared link: open that season and driver
        ss.driver_link = link
        if link[0].isdigit() and int(link[0]) in years:
            ss.driver_year = int(link[0])
        if link[1]:
            ss.driver_pick = link[1].upper()
    year = select_season(years, key="driver_year")
    ui.sidebar_footer()

    with st.spinner("Adding up the season..."):
        season = cached_season(year)
    table = driver_standings(season)
    if table.empty:
        st.info(f"No {year} races saved yet.")
        st.stop()
    drivers = table["Driver"].tolist()
    if ss.get("driver_pick") not in drivers:
        ss.driver_pick = drivers[0]
    label = {r.Driver: f"P{i} · {driver_profile('f1', r.Driver).get('name') or r.FullName} · {r.Team}"
             for i, r in enumerate(table.itertuples(), start=1)}
    driver = st.selectbox("Driver", drivers, key="driver_pick", format_func=label.get, label_visibility="collapsed")
    if dict(st.query_params) != {"year": str(year), "driver": driver}:  # keep the address shareable
        st.query_params.from_dict({"year": str(year), "driver": driver})
        ss.driver_link = (str(year), driver)

    rank = drivers.index(driver) + 1
    me = table.set_index("Driver").loc[driver]
    rows = driver_season(season, driver)
    team = me["Team"]
    color = season.colors.get(team, "#888888")
    mate_color = teammate_color(color, team)
    teams = list(dict.fromkeys(rows["Team"]))
    display_name = driver_profile("f1", driver).get("name") or str(me["FullName"])
    ui.header(f"{year} season · drivers' P{rank}", display_name,
              " then ".join(teams),
              title_html=f'<span style="display:inline-block;width:10px;height:0.88em;background:{color};'
                         f'border-radius:2px;margin-right:12px"></span><span>{html.escape(display_name)}</span>',
              right_html=ui.team_logo_plate(team, color, meta=f"{year} · {driver}"))
    strips(rows, me, season, driver, table, rank)
    mates = teammates(season, driver)[:1]
    with st.container(horizontal=True, gap="small"):
        ui.nav_link("season", "Season standings", params={"year": year}, icon=":material/leaderboard:")
        ui.nav_link("teams", f"{team} season", params={"year": year, "team": team}, icon=":material/groups:")
        if mates and not rows.empty:
            latest_round = int(rows["Round"].max())
            ui.nav_link("onboard", f"Quali onboard vs {mates[0]} (R{latest_round})",
                        params={"year": year, "round": latest_round, "session": "Q", "drivers": f"{driver},{mates[0]}"},
                        icon=":material/speed:")
            ui.nav_link("onboard", f"Race onboard vs {mates[0]} (R{latest_round})",
                        params={"year": year, "round": latest_round, "session": "R", "drivers": f"{driver},{mates[0]}"},
                        icon=":material/flag:")

    left, right = st.columns(2, gap="large")
    with left, st.container(border=True, key="card-driver-races"):
        with st.container(horizontal=True, vertical_alignment="center"):
            ui.label("Season form")
            drv_mode = st.segmented_control("View", ["Grid to flag", "Points per round"],
                                            key="driver_results_mode", default="Grid to flag",
                                            required=True, label_visibility="collapsed")
        if drv_mode == "Points per round":
            ui.note("Grand Prix and Sprint points stacked per weekend. Gold 'S' marks Sprint weekends; hover for GP + Sprint split.")
            st.plotly_chart(charts.driver_points_by_round_chart(rows, color, team=team), width="stretch",
                            key="chart_driver_pts_round", config={"displayModeBar": False})
        else:
            ui.note("Where they started (hollow) and finished (filled) every Grand Prix: green for places gained, "
                    "red for places lost.")
            st.plotly_chart(charts.driver_results_chart(rows, color), width="stretch",
                            key="chart_driver_races", config={"displayModeBar": False})
    with right, st.container(border=True, key="card-driver-points"):
        ui.label("Points & teammate battle")
        team_drvs = drivers_of(season, team)
        if len(team_drvs) >= 2 and driver in set(team_drvs["Driver"]):
            ordered = pd.concat([team_drvs[team_drvs["Driver"] == driver],
                                 team_drvs[team_drvs["Driver"] != driver]], ignore_index=True)
            tables.team_h2h_bars(ordered, teammate_battles(season, team), color, mate_color)
        progress = points_by_round(season)
        leader = drivers[0]
        lines = [(driver, driver, color)]
        lines += [(m, f"{m} (leader)" if m == leader else m, mate_color) for m in mates]
        if leader != driver and leader not in mates:
            lines.append((leader, f"{leader} (leader)", season.colors.get(table.iloc[0]["Team"], "#888888")))
        ui.note("Points after each round, races and sprints, against "
                + ("the teammate." if leader == driver or leader in mates else "the teammate and the leader."))
        st.plotly_chart(charts.points_progress_chart(progress, lines, season.rounds), width="stretch",
                        key="chart_driver_points", config={"displayModeBar": False})

    left, right = st.columns([7, 4], gap="large")
    with left, st.container(border=True, key="card-driver-table"):
        ui.label("Weekend by weekend")
        ui.note("Finishing positions: gold, silver and bronze for the podium, green in the points, red for a "
                "retirement; a purple ring for pole and a purple underline for the race's fastest lap. Sprint "
                "weekends show the Sprint result (clickable for Sprint replay) and GP+Sprint points split.")
        tables.driver_results_table(rows, year, driver=driver)
    with right, st.container(border=True, key="card-driver-highlights"):
        ui.label("Highlights")
        items = driver_highlights(rows)
        if items:
            ui.highlights(items)
        else:
            ui.note("Nothing stands out yet: no points finishes this season.")

    season_quadrant(season, [driver], "driver_quadrant")
    driver_intro.render("f1", driver, year, display_name, team=" then ".join(teams))
    if season.missing:
        ui.note(f"Rounds not saved yet: {', '.join(map(str, season.missing))}.")


def teammates(season, driver: str) -> list[str]:
    """Everyone who shared a team with `driver` in a race this season, most races together first."""
    gp = season.results[season.results["Kind"] == "R"]
    mine = gp[gp["Driver"] == driver][["Round", "Team"]]
    shared = gp.merge(mine, on=["Round", "Team"])
    shared = shared[shared["Driver"] != driver]
    return shared["Driver"].value_counts().index.tolist()


def strips(rows: pd.DataFrame, me, season, driver: str, table: pd.DataFrame, rank: int) -> None:
    races = len(rows)
    classified = rows[rows["Classified"] & rows["Position"].notna()]
    started = classified[classified["Grid"].notna() & (classified["Grid"] > 0)]
    gained = (started["Grid"] - started["Position"]).mean() if len(started) else float("nan")
    dnfs = int((~rows["Classified"] & ~rows["Dsq"]).sum())
    pts_sub = None
    if len(table) > 1:
        if rank == 1:
            lead = float(me["Points"] - table.iloc[1]["Points"])
            pts_sub = f"+{lead:g} ahead of P2" if lead > 0 else "Level with P2"
        else:
            gap = float(table.iloc[0]["Points"] - me["Points"])
            pts_sub = f"-{gap:g} to P1" if gap > 0 else "Level with P1"
    started_at = rows.loc[rows["Grid"] > 0, "Grid"]
    avg_grid = f"P{started_at.mean():.1f}" if len(started_at) else "–"
    avg_fin = f"P{classified['Position'].mean():.1f}" if len(classified) else "–"
    sp = season.results[(season.results["Driver"] == driver) & (season.results["Kind"] == "S")]
    sp_pts = float(sp["Points"].sum()) if not sp.empty else 0.0
    gp_pts = float(me["Points"]) - sp_pts
    sp_wins = int((sp["Position"] == 1).sum()) if not sp.empty else 0
    sp_top8 = int((sp["Classified"] & (sp["Position"] <= 8)).sum()) if not sp.empty else 0
    primary = [
        ui.stat("Points", f"{me['Points']:g}", small=pts_sub,
                tip=f"GP {gp_pts:g} + Sprint {sp_pts:g}" if not sp.empty else ""),
        ui.stat("Pts / race", f"{me['Points'] / races:.1f}" if races else "–"),
        ui.stat("Wins", str(me["Wins"])),
        ui.stat("Podiums", str(me["Podiums"])),
        ui.stat("Poles", str(me["Poles"])),
    ]
    if not sp.empty:
        sp_sub = f"{sp_wins} win{'' if sp_wins == 1 else 's'} · {sp_top8} in pts" if sp_wins else f"{sp_top8} of {len(sp)} in pts"
        primary.append(ui.stat("Sprint pts", f"{sp_pts:g}", small=sp_sub))
    primary.extend([
        ui.stat("Avg grid → finish", f"{avg_grid} → {avg_fin}",
                small=f"{gained:+.1f} places / race" if pd.notna(gained) else None),
        ui.stat("Fastest laps", str(me["FastestLaps"]), small=f"{me['LapsLed']} laps led"),
        ui.stat("Retirements", str(dnfs), small=f"of {races}"),
    ])
    ui.strip(primary)
