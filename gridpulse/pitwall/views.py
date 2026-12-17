"""The pit wall's views beside the timing tower: tyres, pit stops, strategy, radio and race control.

Each takes the loaded race and the lap being shown, and draws only what
happened up to that lap.
"""

import html

import pandas as pd
import streamlit as st

from gridpulse import engineering
from gridpulse.pitwall import charts, conditions_view, driver_picker, explain, field_view, lab, radar_view, tables, ui
from gridpulse.pitwall.closing import closing_trends
from gridpulse.pitwall.data import RaceData
from gridpulse.pitwall.timing import stint_timeline
from gridpulse.radio import transcribe, translate
from gridpulse.stints.pace import (
    add_track_corrected_time,
    separate_track_evolution,
    stint_degradation,
)
from gridpulse.undercut.analysis import (
    ordinary_stationary_times,
    pair_gap,
    pit_loss_now,
    plausible_lane_times,
    rejoin_projection,
)
from gridpulse.undercut.charts import battle_chart, pit_loss_chart
from gridpulse.undercut.window import (
    DRY,
    MODEL_Z,
    lap_coefficients,
    laps_to_catch,
    stay_out_time,
)


def closing_view(race: RaceData, tower: pd.DataFrame, lap: int, focus: list[str]) -> None:
    """Lap-end evidence, deliberately separate from live intervals and DRS status."""
    with st.expander("Closing trends · selected drivers"):
        ui.note("Measured at the timing line, not live car positions. Positive closing means gaining on "
                "the car ahead, averaged over the last 3 lap transitions. The 1-second estimate assumes "
                "that rate continues; it does not predict DRS eligibility or an overtake.")
        trends = closing_trends(race.laps, tower, lap, focus)
        if trends.empty:
            ui.note("No clean trend yet for the selected drivers. Both cars need 4 consecutive timed green laps "
                    "in the same order, with no pit entry or exit. Missing or inaccurate timing is excluded.")
            return
        shown = trends.copy()
        names = explain.names(race)
        for column in ("Driver", "Ahead"):
            shown[column] = shown[column].map(lambda driver: names.get(driver, driver))
        shown["LapsToOneSecond"] = [
            "<1 s" if pd.notna(n) and n == 0 else
            f"~{int(n)} laps" if pd.notna(n) and (not race.distance_known or n <= race.total_laps - lap) else
            "After finish" if pd.notna(n) else "No gain"
            for n in shown["LapsToOneSecond"]
        ]
        shown["Gap"] = shown["Gap"].round(2)
        shown["ClosingPerLap"] = shown["ClosingPerLap"].round(2)
        st.dataframe(
            shown.rename(columns={"Ahead": "Ahead", "Gap": "Gap (s)",
                                  "ClosingPerLap": "Rate (s/lap)",
                                  "LapsToOneSecond": "To 1 s"}),
            hide_index=True, width="stretch",
            column_config={"Gap (s)": st.column_config.NumberColumn(format="%.2f"),
                           "Rate (s/lap)": st.column_config.NumberColumn(format="%+.2f")},
        )


def tyres_view(race: RaceData, laps: pd.DataFrame, tower: pd.DataFrame, lap: int, focus: list[str]) -> None:
    ui.label("Stints")
    ui.note("Tyre stints in the current running order.")
    st.plotly_chart(
        charts.readable(charts.strategy_chart(stint_timeline(laps), tower["Driver"].tolist(), race.total_laps), race.full_names),
        width="stretch",
        key="chart_stints",
    )
    ui.label("Stint pace trend")
    race_clean = race.clean_through(lap)
    clean = race_clean[race_clean["Driver"].isin(focus)]
    evo_fit = separate_track_evolution(race_clean)
    use_track_sep = False
    if evo_fit.identifiable:
        evo_dir = "rubbering in" if evo_fit.track_evolution < -0.003 else (
            "track slowing" if evo_fit.track_evolution > 0.003 else "near fuel-only"
        )
        wear_pills = [
            ui.stat(
                f"{cmp_name.title()} wear",
                f"{evo_fit.compound_wear[cmp_name]:+.3f} s/lap",
                small=f"±{evo_fit.compound_se[cmp_name]:.3f} · {evo_fit.compound_samples.get(cmp_name, 0)} laps",
                tip="Unregularized same-lap mixed-age tyre wear after removing per-lap track state",
            )
            for cmp_name in ("SOFT", "MEDIUM", "HARD")
            if cmp_name in evo_fit.compound_wear
        ]
        ui.strip(
            [
                ui.stat(
                    "Track evolution",
                    f"{evo_fit.track_evolution:+.3f} s/lap",
                    small=f"{evo_dir} (net {evo_fit.lap_trend:+.3f})",
                    tip=f"Isolated track-grip trend beyond −{evo_fit.fuel_effect:.3f} s/lap fuel burn",
                ),
                *wear_pills,
                ui.stat(
                    "Mixed-age laps",
                    str(evo_fit.overlapping_laps),
                    small="age spread ≥ 3 laps",
                    tip="Clean green-flag laps where drivers ran simultaneously on different tyre ages",
                ),
            ]
        )
        use_track_sep = st.toggle(
            "Separate track evolution (same-lap mixed-age fit)",
            value=True,
            key="tyres_sep_trend",
            help="Subtracts the measured per-lap field state (fuel burn + track evolution) estimated across drivers on different tyre ages in the same laps.",
        )
    if use_track_sep and evo_fit.identifiable:
        clean_adj = add_track_corrected_time(clean, evo_fit, race.total_laps)
        deg = stint_degradation(clean_adj, time_col="LapTimeTrackCorr")
    else:
        clean_adj = clean
        deg = stint_degradation(clean)
    if deg.empty:
        if tower.loc[tower['Driver'].isin(focus), 'Compound'].isin(DRY).any():
            ui.label("Typical wear reference · not measured")
            ui.note("A measured stint needs five clean green-flag laps. Until then, these typical dry-tyre rates "
                    "are a reference only; they do not describe this race's measured degradation.")
            st.plotly_chart(charts.tyre_prior_chart(), width="stretch", key="chart_deg_prior")
        else:
            ui.note("No measured dry-tyre stint yet. The typical slick-tyre reference does not model wet tyres.")
    else:
        if use_track_sep and evo_fit.identifiable:
            ui.note(f"Stint wear slopes after removing per-lap track + fuel evolution (net {evo_fit.lap_trend:+.3f} s/lap: "
                    f"−{evo_fit.fuel_effect:.3f} fuel and {evo_fit.track_evolution:+.3f} track evolution across "
                    f"{evo_fit.overlapping_laps} mixed-age laps). Traffic and energy management can still affect individual stints.")
        else:
            ui.note("Fuel-corrected pace slope for the focus drivers (fixed 0.060 s/lap fuel burn). Track evolution, "
                    "traffic and energy strategy can affect this trend; staggered stops are needed to isolate tyre wear.")
        st.plotly_chart(charts.readable(charts.degradation_chart(deg), race.full_names), width="stretch", key="chart_deg")
    if evo_fit.identifiable:
        with st.expander("Track evolution & fuel curve · same-lap decomposition"):
            ui.note("Each dot is the field's clean-lap pace offset on that lap after removing driver pace, compound offsets "
                    "and same-lap tyre wear. Departure from the dotted fuel-only line shows track rubbering-in or thermal shifts.")
            st.plotly_chart(charts.track_evolution_chart(evo_fit, race.total_laps), width="stretch",
                            key="chart_track_evo", config={"displayModeBar": False})
    if focus and not clean.empty and "TyreLife" in clean:
        time_col = "LapTimeTrackCorr" if (use_track_sep and evo_fit.identifiable) else "LapTimeFuelCorr"
        clean_fit_src = clean_adj if (use_track_sep and evo_fit.identifiable) else clean
        fits = engineering.stint_fits(clean_fit_src, focus, time_col=time_col)
        ui.label("Tyre age vs fuel-corrected pace · crossover & slope")
        ui.note("Each clean lap plotted against tyre age with least-squares stint slopes (s/lap) to spot compound crossover points.")
        st.plotly_chart(charts.readable(charts.tyre_age_pace_chart(clean_fit_src, fits, focus, race.team_colors, time_col=time_col), race.full_names),
                        width="stretch", key="chart_tyre_age_pace", config={"displayModeBar": False})
        latest = race.laps[(race.laps.LapNumber <= lap) & race.laps.Driver.isin(focus)].sort_values("LapNumber")
        if not fits.empty and {"Stint", "TyreLife"} <= set(latest):
            crossing = engineering.tyre_crossovers(fits, latest.groupby("Driver").tail(1))
            if not crossing.empty:
                st.caption("Estimated pace crossover in the next 10 laps, comparing the current set to an age-one alternative.")
                st.dataframe(crossing, hide_index=True)
            else:
                st.caption("Available same-driver compound fits give no crossover in the next 10 laps.")



def radio_view(race: RaceData, lap: int, focus: list[str]) -> None:
    clips = race.radio[race.radio["Lap"].notna() & (race.radio["Lap"] <= lap)]
    with st.container(horizontal=True, vertical_alignment="center"):
        only_focus = st.toggle("Focus drivers only", value=False, key="radio_focus")
        chinese = st.toggle("中文", value=st.session_state.get("radio_zh", False), key="radio_zh",
                            help="Show a Chinese translation under each transcript")
    if only_focus:
        clips = clips[clips["Driver"].isin(focus)]
    shown = clips.sort_values("SessionTime", ascending=False).head(12)
    texts = {c.Url: (transcribe.cached(c.Url) or {}).get("text") for c in shown.itertuples()}
    ui.note(f"{len(clips)} clips up to lap {lap}, newest first. A red microphone in the timing tower marks a "
            "driver with a clip on the current lap. Transcripts and translations are read from the prepared cache.")
    if any(not text for text in texts.values()):
        with st.expander("Prepare missing transcripts offline"):
            st.caption("Run this on your own computer before opening the replay. Model downloads and inference run in the CLI.")
            st.code(f"gridpulse radio --year {race.year} --event {race.round_number} "
                    f"--session {'S' if race.session_name == 'Sprint' else 'R'} --transcribe --translate", language="bash")
    elif chinese and any(translate.cached(url) is None for url in texts):
        ui.note("Chinese translations have not been prepared for every clip; the original transcript is shown where needed.")

    for clip in shown.itertuples():
        new = ' <span class="pl-pill" style="background:rgba(225,6,0,.14);color:#E10600">this lap</span>' \
            if clip.Lap == lap else ""
        st.html(f'<div style="margin-top:8px">{ui.driver_dot(race.team_colors.get(clip.Driver, "#999"))}'
                f"<b>{html.escape(explain.name(race, clip.Driver))}</b> <span style='opacity:.6'>· lap {clip.Lap}</span>{new}</div>")
        st.audio(clip.Url, format="audio/mpeg")
        if texts.get(clip.Url):
            ui.quote(texts[clip.Url], translate.cached(clip.Url) if chinese else None)


def messages_view(race: RaceData, lap: int) -> None:
    msgs = race.messages[race.messages["Lap"].fillna(0) <= lap]
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        kind = st.pills(
            "Race control filter",
            ["All", "Flags", "SC / VSC", "Track limits", "Investigations"],
            default="All",
            key="rc_filter",
            label_visibility="collapsed",
        ) or "All"
        blue = st.toggle("Show blue flags", value=False, key="blue_flags")
    if not blue:
        msgs = msgs[msgs["Flag"] != "BLUE"]
    text = msgs["Message"].fillna("").astype(str).str.upper()
    if kind == "Flags":
        msgs = msgs[msgs["Flag"].notna() | msgs["Category"].fillna("").eq("Flag")]
    elif kind == "SC / VSC":
        msgs = msgs[msgs["Category"].fillna("").eq("SafetyCar") | text.str.contains("SAFETY CAR|VSC", regex=True)]
    elif kind == "Track limits":
        msgs = msgs[text.str.contains("TRACK LIMITS|DELETED", regex=True)]
    elif kind == "Investigations":
        msgs = msgs[text.str.contains("NOTED|INVESTIGAT|PENALTY|INCIDENT|STEWARD", regex=True)]
    msgs = msgs.sort_values("Time", ascending=False)[["Lap", "Category", "Flag", "Message"]]
    st.dataframe(msgs, hide_index=True, width="stretch", height=460,
                 column_config={"Lap": st.column_config.NumberColumn(width=50),
                                "Category": st.column_config.TextColumn(width=90),
                                "Flag": st.column_config.TextColumn(width=80)})


def short_source(loss_source: str) -> str:
    """A few words for where the pit loss figure comes from (the full text goes in the tooltip)."""
    if loss_source.startswith("median"):
        return "race median"
    if loss_source.startswith("circuit"):
        return "circuit ref" + (" (SC)" if "safety" in loss_source else " (VSC)" if "VSC" in loss_source else "")
    return "scaled for SC/VSC" if "scaled" in loss_source else loss_source


def pits_view(race: RaceData, lap: int, focus: list[str]) -> None:
    """Every pit stop so far: how long it took, what it cost, places lost, and the quickest crews."""
    stops = race.stops_through(lap)
    stops = stops.assign(LaneOk=plausible_lane_times(stops), StillOk=ordinary_stationary_times(stops))
    still = stops["Stationary"].notna().any()
    status = race.lap_status.get(lap, "Green")
    loss, loss_source = pit_loss_now(stops[stops["Lap"] < lap], status, race.pit_loss_ref)

    def quickest(key: str, column: str, tip: str) -> str:
        timed = stops.dropna(subset=[column])
        timed = timed[timed["LaneOk" if column == "LaneTime" else "StillOk"]]
        if timed.empty:
            return ui.stat(key, "–")
        best = timed.sort_values([column, "Lap"]).iloc[0]
        return ui.stat(key, "", small=f"L{best['Lap']}", tip=tip, value_html=(
            ui.driver_dot(race.team_colors.get(best["Driver"], "#999")) + best["Driver"]
            + f' <span style="color:#A855F7">{best[column]:.1f} s</span>'))

    neutral = int(stops["Neutralised"].sum())
    stats = [ui.stat("Stops", str(len(stops)), small=f"{neutral} under SC/VSC" if neutral else "",
                     tip="Stops with a tyre change; drive-throughs on the same tyres aren't counted")]
    if still:
        stats.append(quickest("Quickest stop", "Stationary", "Shortest time stood still in the pit box"))
    stats += [
        quickest("Quickest pit lane", "LaneTime", "Shortest time from pit entry to pit exit"),
        ui.stat("Typical cost", f"{loss:.1f} s" if loss else "–", tip=f"Pit loss now: {loss_source}",
                small=short_source(loss_source) if loss else ""),
    ]
    ui.strip(stats)
    if stops.empty:
        ui.note("No stops yet.")
        return

    with st.container(horizontal=True, vertical_alignment="center"):
        ui.label("Every stop, newest first")
        only_focus = st.toggle("Focus drivers only", value=False, key="pits_focus")
    shown = stops[stops["Driver"].isin(focus)] if only_focus else stops
    ui.note("Pit lane is pit entry to pit exit. "
            + ("Stopped is the time stood still in the box. " if still else
               "The timing feed has no stationary times for this race. ")
            + "Cost is the time lost against the cars that stayed out; places are the end of the lap before "
            "the stop against the end of the out-lap. The quickest times are purple; grey ones are rough or "
            "doubtful (hover for why).")
    if shown.empty:
        ui.note("None of the focus drivers has stopped yet.")
    else:
        tables.pit_table(shown, race.team_colors, lap)
    lab.crews(race, lap)

    column = "Stationary" if still and stops["Stationary"].notna().any() else "LaneTime"
    with st.container(horizontal=True, vertical_alignment="center"):
        if st.session_state.get("pits_rank") == "Teams":
            ui.label("Typical stop by team" if column == "Stationary" else "Typical pit lane time by team")
        else:
            ui.label("Quickest stops" if column == "Stationary" else "Quickest through the pit lane")
        by = st.segmented_control("Rank", ["Stops", "Teams"], key="pits_rank", required=True, default="Stops",
                                  label_visibility="collapsed")
    ranked = stops[stops["LaneOk" if column == "LaneTime" else "StillOk"]].dropna(subset=[column])
    if ranked.empty:
        ui.note(f"{race.source} has no pit lane times for this race, only which lap each car stopped on.")
    elif by == "Teams":
        teams = dict(zip(race.entrants["Driver"], race.entrants["Team"]))
        fig = charts.team_stop_times(ranked, race.team_colors, teams, column)
    else:
        fig = charts.quickest_stops(ranked, race.team_colors, column)
    if not ranked.empty:
        st.plotly_chart(fig, width="stretch", key="chart_pit_rank", config={"displayModeBar": False})

    ui.label("What each stop cost")
    ui.note("Time lost to each stop against the cars that stayed out, by lap. Stops under a safety car or VSC "
            "(grey) cost far less, which is why teams pit then.")
    st.plotly_chart(pit_loss_chart(stops, loss, race.total_laps), width="stretch", key="chart_pitloss")


def _tyres(race: RaceData, tower: pd.DataFrame, driver: str, lap: int) -> tuple[str, float, set[str]]:
    """A car's compound and tyre age now, and every compound it has run so far."""
    row = tower.set_index("Driver").loc[driver]
    age = float(row["TyreAge"]) if pd.notna(row["TyreAge"]) else float("nan")
    used = set(race.laps[(race.laps["Driver"] == driver) & (race.laps["LapNumber"] <= lap)]["Compound"].dropna())
    return row["Compound"], age, used


def _plan(race: RaceData, tower: pd.DataFrame, model, lap: int, loss: float, driver: str):
    """The model's quickest plan for `driver` (and the full window), or None if it can't say."""
    return explain.plan(race, tower, lap, driver, explain.StrategyContext(loss, '', model))


def catch_text(race: RaceData, tower: pd.DataFrame, model, lap: int, loss: float, rejoin) -> str:
    """"4 laps": how long a car stopping now would take to close on the car it rejoins behind."""
    if not rejoin.CarAhead or model is None or rejoin.Driver not in model.base or rejoin.CarAhead not in model.base:
        return "–"
    best, _ = _plan(race, tower, model, lap, loss, rejoin.Driver)
    ahead_compound, ahead_age, _ = _tyres(race, tower, rejoin.CarAhead, lap)
    if best is None or ahead_compound not in DRY or pd.isna(ahead_age):
        return "–"
    n = laps_to_catch(model, rejoin.Driver, best["Compound"], 0, rejoin.CarAhead, ahead_compound, ahead_age,
                      rejoin.GapAhead, race.total_laps - lap)
    return "Not before flag" if n is None else f"{n} lap{'s' if n != 1 else ''}"


def _stay_delta(race: RaceData, tower: pd.DataFrame, model, lap: int, driver: str,
                compound: str, age: float, used: set[str], window: pd.DataFrame) -> float | None:
    laps_left = race.total_laps - lap
    if len(used & set(DRY)) < 2:
        return None
    return stay_out_time(model, driver, compound, age, laps_left) - float(window["Total"].min())


def _scenario_loss(race: RaceData, stops: pd.DataFrame, lap: int,
                   base_loss: float | None, base_source: str) -> tuple[str, float | None, str]:
    """Let visitors test VSC or safety-car pit loss without altering the actual race state."""
    actual_status = race.lap_status.get(lap, "Unknown")
    ref = race.pit_loss_ref or {}
    options = ["Actual"]
    if "vsc" in ref and actual_status not in ("VSC", "VSC ending"):
        options.append("VSC")
    if "sc" in ref and actual_status != "Safety car":
        options.append("Safety car")
    if len(options) <= 1:
        return "Actual", base_loss, base_source
    if st.session_state.get("strategy_scenario") not in options:
        st.session_state.strategy_scenario = "Actual"
    choice = st.segmented_control(
        "Pit loss scenario",
        options,
        key="strategy_scenario",
        required=True,
        format_func=lambda s: f"Actual ({actual_status})" if s == "Actual" else f"What-if {s}",
        help="Test how a VSC or safety car right now changes the stop window and rejoin order.",
    )
    if choice == "Actual":
        return choice, base_loss, base_source
    loss, source = pit_loss_now(stops[stops["Lap"] < lap], choice, race.pit_loss_ref)
    return choice, loss, source


def _focus_comparison(race: RaceData, tower: pd.DataFrame, lap: int, focus: list[str],
                      loss: float, model, proj: pd.DataFrame) -> None:
    """Side-by-side strategy snapshot for focus drivers using the active scenario pit loss."""
    if model is None or len(focus) < 2:
        return
    tower_rows = tower.set_index("Driver")
    proj_rows = proj.set_index("Driver")
    running = tower.loc[~tower["Out"] & (tower["LapsDown"] == 0), "Driver"].tolist()
    selected = st.session_state.get("window_driver")
    if selected not in running:
        selected = next((d for d in focus if d in running), running[0] if running else None)
    cards = []
    for driver in focus[:4]:
        if driver not in tower_rows.index:
            continue
        row = tower_rows.loc[driver]
        color = race.team_colors.get(driver, "#999999")
        name = html.escape(explain.name(race, driver))
        pos = "OUT" if row["Out"] else f"P{int(row['Pos'])}"
        active = " active" if driver == selected else ""
        if row["Out"] or row["LapsDown"] > 0:
            note = "Retired" if row["Out"] else f"+{int(row['LapsDown'])}L behind leader"
            cards.append(
                f'<div class="pl-focus-card{active}">'
                f'<div class="f-head"><span>{ui.driver_dot(color)}<b>{name}</b></span><span class="f-pos">{pos}</span></div>'
                f'<div class="f-plan muted">{note}</div></div>'
            )
            continue
        compound, age, used = _tyres(race, tower, driver, lap)
        tyre_text = f"{compound.title()} · {age:.0f}L" if pd.notna(age) else compound.title()
        best, window = _plan(race, tower, model, lap, loss, driver)
        if best is None:
            plan_html = '<div class="f-plan muted">No dry-stop window at this lap</div>'
        else:
            stay = _stay_delta(race, tower, model, lap, driver, compound, age, used, window)
            if stay is not None and stay <= 0:
                plan_html = '<div class="f-plan"><b>Stay out</b> · no more stops</div>'
            else:
                first = float(window[(window["Compound"] == best["Compound"]) & (window["LapsMore"] == 1)]["Lost"].iloc[0])
                plan_html = (
                    f'<div class="f-plan"><b>Stop L{lap + int(best["LapsMore"])}</b> · {html.escape(best["Compound"].title())}</div>'
                    f'<div class="f-meta">Window L{lap + int(best["From"])}–{lap + int(best["To"])} · next lap +{first:.1f} s</div>'
                )
        rejoin_html = ""
        if driver in proj_rows.index:
            r = proj_rows.loc[driver]
            ahead = race.last_names.get(r["CarAhead"]) or explain.name(race, r["CarAhead"]) if r["CarAhead"] else ""
            behind = f"behind {html.escape(ahead)} {r['GapAhead']:.1f}s" if ahead else "clear air ahead"
            rejoin_html = f'<div class="f-rejoin">Pit now → <b>P{int(r["Rejoin"])}</b> ({behind})</div>'
        cards.append(
            f'<div class="pl-focus-card{active}">'
            f'<div class="f-head"><span>{ui.driver_dot(color)}<b>{name}</b></span><span class="f-pos">{pos}</span></div>'
            f'<div class="f-tyre">{html.escape(tyre_text)}</div>'
            f'{plan_html}{rejoin_html}</div>'
        )
    if len(cards) >= 2:
        ui.label("Focus comparison")
        st.html('<div class="pl-focus-grid">' + "".join(cards) + "</div>")


def pit_window_view(race: RaceData, tower: pd.DataFrame, lap: int, focus: list[str], loss: float, model) -> None:
    """When the model says a car should make its (last) stop, and what waiting or stopping now costs."""
    ui.label("Pit window")
    if model is None:
        ui.note("The pit window needs dry running: there are no clean laps on slicks yet.")
        return
    running = tower.loc[~tower["Out"] & (tower["LapsDown"] == 0), "Driver"].tolist()
    options = [d for d in focus if d in running] + [d for d in running if d not in focus]
    if not options:
        return
    driver = st.selectbox("Driver", options, key="window_driver", format_func=explain.names(race).get,
                          label_visibility="collapsed")
    driver_picker.decorate('Driver', options, dict(zip(race.entrants.Driver, race.entrants.Team)),
                           key='window_driver', selected=driver)
    compound, age, used = _tyres(race, tower, driver, lap)
    best, window = _plan(race, tower, model, lap, loss, driver)
    if best is None:
        ui.note(f"{explain.name(race, driver)} is on {str(compound).title()} tyres; the model covers slicks with laps still to run.")
        return

    if model.prior_only:
        ui.label("Pre-race prior window · no measured dry laps")

    laps_left = race.total_laps - lap
    stay = _stay_delta(race, tower, model, lap, driver, compound, age, used, window)
    first = window[(window["Compound"] == best["Compound"]) & (window["LapsMore"] == 1)]["Lost"].iloc[0]
    if stay is not None and stay <= 0:
        verdict = (f"Quickest is no more stops: over {laps_left} laps a new set wouldn't pay back the "
                   f"{loss:.0f} s stop.")
    else:
        verdict = (f"Stop L{lap + int(best['LapsMore'])} for {best['Compound'].lower()}s. "
                   f"Window L{lap + best['From']}–{lap + best['To']}; stopping next lap costs +{first:.1f} s.")
    share = model.wear_information.get(compound, 0)
    evidence = "data-supported fit" if compound in model.deg_measured and share >= 0.5 else "prior-led fit"
    ui.insight(f"{explain.name(race, driver)} · {'Typical-tyre scenario' if model.prior_only else 'Model estimate'}: {verdict}")
    ui.note(f"{compound.title()} · age {age:.0f} laps · wear {model.deg[compound]:.2f} s/lap ({evidence}) · "
            f"{sum(model.sample_counts.values())} clean laps across the field. "
            "One final stop on fresh tyres; the window is within 1 s of the best plan, not a confidence interval.")
    if share < 0.5:
        st.caption("Wear is weakly identified separately from driver pace, compound and race trend. "
                   "Enough clean laps do not establish independently measured tyre wear; this scenario remains prior-led.")

    comparison = []
    for k, label in ((1, "Stop next lap"), (4, "Stop three laps later")):
        options = window[window["LapsMore"] == k]
        if not options.empty:
            plan = options.loc[options["Total"].idxmin()]
            comparison.append({"Plan": label, "Tyres": plan["Compound"].title(), "Total": plan["Total"]})
    if stay is not None:
        comparison.append({"Plan": "Stay out to the flag", "Tyres": compound.title(),
                           "Total": stay_out_time(model, driver, compound, age, laps_left)})
    baseline = min(window["Total"].min(), *(row["Total"] for row in comparison))
    with st.expander("Chart options · model ranges & actual stops"):
        actual = None
        if not st.session_state.get("no_spoilers", False):
            later = race.stops[(race.stops["Driver"] == driver) & (race.stops["Lap"] > lap)]
            show_actual = st.toggle("Show when they really stopped", value=False, key="window_actual",
                                   disabled=later.empty, help="Their next stop in this race (from the future, in a replay)")
            actual = int(later["Lap"].iloc[0]) if show_actual and not later.empty else None
        ranges = st.toggle('Show model ranges', value=True, key='window_ranges',
                           help='Approximate 90% parameter ranges versus the selected reference plan; '
                           'not a calibrated real-race probability.')
    st.plotly_chart(charts.pit_window_chart(window, lap, race.total_laps, best, actual, stay, show_ranges=ranges), width="stretch",
                    key="chart_window")
    if ranges and 'LostLow' in window:
        ui.note('Shading: approximate 90% model range versus the selected reference plan. Below zero means '
                'an alternative could be quicker. The coloured stopping window remains the separate within-1-second rule.')
    elif model.bounded_wear:
        ui.note('Model ranges are unavailable: a wear estimate reached its physical bound.')
    with st.expander("Compare stop plans"):
        st.dataframe(pd.DataFrame([{"Plan": row["Plan"], "Tyres": row["Tyres"],
                                    "Cost vs quickest plan": f"+{max(0, row['Total'] - baseline):.1f} s"}
                                   for row in comparison]), hide_index=True, width="stretch")

    with st.expander("How the model works"):
        ui.note("With no clean dry laps, typical compound pace and wear provide a baseline. "
                "It updates as observations arrive; five clean laps in a stint qualify the sample, but "
                "wear remains prior-led unless its conditional design information exceeds the wear prior. "
                "This diagnostic is not a confidence probability. No future race laps are used.")
        ui.note("Each clean lap so far is fitted as driver pace + compound offset + wear x tyre age + a trend for "
                "fuel and track that is the same for everyone. Each plan is one more stop then the new set to the "
                "flag, with the pit loss above. The window does not optimize traffic, rival stops, "
                "safety cars or tyre-life limits. The separate radar below explores a short rival-response scenario. "
                "Backtested on every 2024 and 2025 race (gridpulse pitwindow), its "
                "best lap is within five laps of the team's choice 59–66% of the time, a little better than "
                "splitting the remaining laps evenly between the stints.")
        st.dataframe(pd.DataFrame({
            "Compound": [c.title() for c in DRY],
            "Fresh pace vs medium": [f"{model.offset[c]:+.2f} s" for c in DRY],
            "Wear": [f"{model.deg[c]:.3f} s/lap" for c in DRY],
            "90% model ± (s/lap)": [
                f'{MODEL_Z * sd:.3f}' if (sd := model.contrast_sd(
                    lap_coefficients(model, None, c, 1) - lap_coefficients(model, None, c, 0))) is not None else '–'
                for c in DRY],
            "Pace evidence": ["race fit" if c in model.measured else "typical figures" for c in DRY],
            "Wear evidence": ["data-supported fit" if c in model.deg_measured and model.wear_information.get(c, 0) >= 0.5
                              else "prior-led" for c in DRY],
            "Clean laps": [model.sample_counts.get(c, 0) for c in DRY],
        }), hide_index=True, width="stretch")
        ui.note(f"Fuel and track: {model.trend:+.3f} s a lap, every car.")
        ui.note('Ranges propagate the full penalized-fit covariance, including parameter correlations. '
                'Residual noise has a 0.3 s floor. They are conditional Gaussian approximations after '
                'clean-lap filtering, not validated coverage of race outcomes. No range is shown after wear clipping.')


def strategy_view(race: RaceData, tower: pd.DataFrame, lap: int, focus: list[str], *, context=None) -> None:
    if not race.distance_known:
        st.info("Race distance is not confirmed. Pit-window and time-to-finish strategies are unavailable; "
                "timing, observed pace and tyres remain available.")
        return
    stops = race.stops_through(lap)
    battles = race.battles[race.battles["RivalStopLap"] + 1 <= lap]
    last = stops.iloc[-1] if not stops.empty else None
    context = context or explain.prepare(race, tower, lap)
    base_loss, base_source, model = context.loss, context.source, context.model
    scenario, loss, loss_source = _scenario_loss(race, stops, lap, base_loss, base_source)
    ref = race.pit_loss_ref
    loss_label = "Pit loss now" if scenario == "Actual" else f"What-if {scenario} loss"
    ui.strip([
        ui.stat(loss_label, f"{loss:.1f} s" if loss else "–", small=short_source(loss_source) if loss else "",
                tip=loss_source),
        ui.stat("Circuit reference", f"{ref['normal']:.1f} s" if ref else "–",
                small=f"VSC {ref['vsc']:.1f} · SC {ref['sc']:.1f}" if ref and "vsc" in ref and "sc" in ref else "",
                tip="Typical pit loss at this circuit (MultiViewer): green flag, under VSC and under safety car"),
        ui.stat("Stops", str(len(stops)),
                small=f"latest {explain.name(race, last['Driver'])} L{last['Lap']}" if last is not None else ""),
    ])
    if scenario != "Actual" and loss:
        ui.note(f"What-if {scenario} scenario active: testing {loss:.1f} s pit loss ({loss_source}). "
                f"Actual track status on lap {lap} is {race.lap_status.get(lap, 'Unknown')}.")

    with st.expander("Safety car risk & tyre crossover"):
        conditions_view.render(race, lap, base_loss)
    with st.expander("Full-field simulation · finish positions & podium odds"):
        field_view.render(race, tower, lap, model, base_loss, focus)
    ui.note('The pit window below assumes clear air, fixed pit loss and available tyres.')
    if loss:
        proj_all = rejoin_projection(tower, loss)
        _focus_comparison(race, tower, lap, focus, loss, model, proj_all)
        pit_window_view(race, tower, lap, focus, loss, model)
        stops_before = race.stops_through(lap)
        stops_before = stops_before[stops_before["Lap"] < lap]
        losses_by_mode = {}
        for mode_lbl, status_name in (("Green", "Green"), ("VSC", "VSC"), ("SC", "Safety car")):
            if mode_lbl != "Green" and mode_lbl.lower() not in (race.pit_loss_ref or {}):
                continue
            m_loss, _ = pit_loss_now(stops_before, status_name, race.pit_loss_ref)
            if m_loss:
                losses_by_mode[mode_lbl] = float(m_loss)
        if losses_by_mode and focus:
            ui.label("Pit window traffic radar · Green vs VSC vs SC")
            ui.note("Where focus drivers rejoin among the lead-lap traffic under Green-flag, VSC, or Safety Car pit loss.")
            st.plotly_chart(charts.pit_window_strip_chart(tower, focus, race.team_colors, losses_by_mode),
                            width="stretch", key="chart_pit_window_strip", config={"displayModeBar": False})
        ui.label("If they pit at the end of this lap")
        ui.note(f"Uses a pit loss of {loss:.1f} s ({loss_source}). Under a safety car or VSC a stop costs less, "
                "which is why teams pit then.")
        everyone = st.toggle("All cars on the lead lap", value=False, key="rejoin_all")
        proj = proj_all if everyone else proj_all[proj_all["Driver"].isin(focus)]
        if model is not None and model.prior_only:
            ui.note("Rejoin positions use the current gaps. Catch estimates wait for observed pace from both drivers.")
        def short_gap(code: str, gap: float) -> str:
            if not code:
                return "–"
            label = race.last_names.get(code) or explain.name(race, code)
            return f"{label} {gap:.1f}s"

        st.dataframe(
            pd.DataFrame(
                {
                    "Driver": proj["Driver"].map(explain.names(race)),
                    "Pos": [f"P{int(now)} → P{int(rejoin)}" for now, rejoin in zip(proj["Now"], proj["Rejoin"])],
                    "Behind": [short_gap(c, g) for c, g in zip(proj["CarAhead"], proj["GapAhead"])],
                    "Catch in": [catch_text(race, tower, model, lap, loss, r) for r in proj.itertuples()],
                    "Ahead of": [short_gap(c, g) for c, g in zip(proj["CarBehind"], proj["GapBehind"])],
                }
            ),
            hide_index=True,
            width="stretch",
            column_config={
                "Driver": st.column_config.TextColumn(width=106),
                "Pos": st.column_config.TextColumn(width=62),
                "Behind": st.column_config.TextColumn(width=96),
                "Catch in": st.column_config.TextColumn(
                    width=62,
                    help="Laps on new tyres until the gap to the car ahead is closed, from the tyre model below",
                ),
                "Ahead of": st.column_config.TextColumn(width=98),
            },
        )

    with st.expander("Advanced strategy · undercut radar & past battles"):
        radar_view.render(race, tower, lap, model, focus)
        ui.label(f"Undercuts and overcuts so far · {len(battles)}" if len(battles) else "Undercuts and overcuts so far")
        if battles.empty:
            ui.note("None yet: a battle needs two cars within 3.5 s to pit within six laps of each other.")
        else:
            labels = [f"Lap {b.Lap} · {explain.name(race, b.FirstStop)} vs {explain.name(race, b.Rival)} · {b.Verdict}" for b in battles.itertuples()]
            i = st.selectbox("Battle", range(len(battles)), index=len(battles) - 1, format_func=lambda i: labels[i],
                             label_visibility="collapsed")
            battle = battles.iloc[i]
            ui.note(
                f"{explain.name(race, battle.FirstStop)} pitted on lap {battle.Lap} from {abs(battle.GapBefore):.2f} s "
                f"{'behind' if battle.GapBefore > 0 else 'ahead of'} {explain.name(race, battle.Rival)}; {explain.name(race, battle.Rival)} answered on lap "
                f"{battle.RivalStopLap}. Afterwards {explain.name(race, battle.FirstStop)} was {abs(battle.GapAfter):.2f} s "
                f"{'behind' if battle.GapAfter > 0 else 'ahead'}."
            )
            gap = pair_gap(race.laps, battle.FirstStop, battle.Rival)
            st.plotly_chart(charts.readable(battle_chart(gap, battle, race.total_laps, through_lap=lap), race.full_names),
                            width="stretch", key="chart_battle")


def _compass_label(deg) -> tuple[str, str]:
    if pd.isna(deg):
        return "", ""
    idx = int((float(deg) % 360 + 22.5) // 45) % 8
    return ("N", "NE", "E", "SE", "S", "SW", "W", "NW")[idx], ("↓", "↙", "←", "↖", "↑", "↗", "→", "↘")[idx]


def weather_view(race: RaceData, lap: int) -> None:
    """Track temperature, air temperature, rain onset, wind and atmospheric pressure through `lap`."""
    from gridpulse.pitwall.data import lap_clock
    from gridpulse.sources.weather import rain_at

    if race.weather is None or race.weather.empty or "Time" not in race.weather:
        ui.note("Weather telemetry is unavailable for this session.")
        return
    lead_time = race.lead_times.get(lap)
    if lead_time is None:
        ui.note("Weather alignment requires lap timing data.")
        return
    w = race.weather[race.weather["Time"] <= lead_time].sort_values("Time").copy()
    if w.empty:
        ui.note("No weather readings recorded by this lap yet.")
        return

    # Map each weather sample's timestamp onto the race lap timeline (no future laps leaked).
    known_leads = race.lead_times[race.lead_times.index <= lap].dropna().sort_index()
    if known_leads.empty:
        ui.note("No lap completion timestamps available yet.")
        return
    lead_secs = known_leads.dt.total_seconds().to_numpy(dtype=float)
    lead_laps = known_leads.index.to_numpy(dtype=float)
    w_secs = w["Time"].dt.total_seconds().to_numpy(dtype=float)
    # Keep pre-start readings near lap 1 (within 5 min before lap 1) and all in-race readings.
    start_sec = lead_secs[0]
    w = w[w_secs >= start_sec - 300].copy()
    if w.empty:
        w = race.weather[race.weather["Time"] <= lead_time].tail(1).copy()
    w_secs = w["Time"].dt.total_seconds().to_numpy(dtype=float)
    w["Lap"] = pd.Series(
        [float(lead_laps[0]) if s <= start_sec else float(pd.Series(lead_laps).iloc[min(len(lead_laps) - 1, int(s >= lead_secs).sum())])
         if len(lead_secs) == 1 else float(
             lead_laps[0] + (s - start_sec) / max(1.0, lead_secs[-1] - start_sec) * (lead_laps[-1] - lead_laps[0])
         ) for s in w_secs],
        index=w.index,
    )
    if len(lead_secs) >= 2:
        import numpy as np
        w["Lap"] = np.interp(w_secs, lead_secs, lead_laps, left=lead_laps[0], right=lead_laps[-1])

    now = w.iloc[-1]
    first = w.iloc[0]
    t_now, t_first = now.get("TrackTemp"), first.get("TrackTemp")
    a_now, a_first = now.get("AirTemp"), first.get("AirTemp")
    t_delta = (float(t_now) - float(t_first)) if pd.notna(t_now) and pd.notna(t_first) else None
    a_delta = (float(a_now) - float(a_first)) if pd.notna(a_now) and pd.notna(a_first) else None

    wet_mask = w["Rainfall"].fillna(False).astype(bool) if "Rainfall" in w else pd.Series(False, index=w.index)
    is_wet_now = bool(wet_mask.iloc[-1])
    wet_samples = w[wet_mask]
    first_wet_lap = int(round(float(wet_samples["Lap"].iloc[0]))) if not wet_samples.empty else None
    mm = rain_at(race.rain_mm, lap_clock(race, lap))

    w_spd = now.get("WindSpeed")
    w_dir, w_arr = _compass_label(now.get("WindDirection"))
    peak_wind = float(w["WindSpeed"].max()) * 3.6 if "WindSpeed" in w and w["WindSpeed"].notna().any() else None
    hum = now.get("Humidity")
    pres = now.get("Pressure")

    stats = [
        ui.stat("Track temp", f"{float(t_now):.1f}°C" if pd.notna(t_now) else "—",
                small=(f"{t_delta:+.1f}° since start" if t_delta is not None and abs(t_delta) >= 0.2 else "Steady")),
        ui.stat("Air temp", f"{float(a_now):.1f}°C" if pd.notna(a_now) else "—",
                small=(f"{a_delta:+.1f}° since start" if a_delta is not None and abs(a_delta) >= 0.2 else "Steady")),
    ]
    if is_wet_now:
        rain_sub = f"since L{first_wet_lap}" if first_wet_lap is not None else "track sensor"
        if mm is not None and mm > 0:
            rain_sub += f" · {mm:.1f} mm/h"
        stats.append(ui.stat("Rain", "", value_html='<span class="pl-wet-pill">Wet</span>', small=rain_sub))
    elif first_wet_lap is not None:
        stats.append(ui.stat("Rain", "Drying", small=f"wet earlier (L{first_wet_lap})"))
    else:
        stats.append(ui.stat("Rain", "Dry", small=f"{mm:.1f} mm/h est." if mm is not None else "no rain detected"))
    if pd.notna(w_spd):
        stats.append(ui.stat("Wind", f"{w_arr} {float(w_spd) * 3.6:.1f} km/h".strip(),
                             small=f"{w_dir} · peak {peak_wind:.1f}" if peak_wind is not None else w_dir))
    if pd.notna(hum) or pd.notna(pres):
        h_txt = f"{float(hum):.0f}% RH" if pd.notna(hum) else "—"
        p_txt = f"{float(pres):.0f} hPa" + (" (high alt)" if pd.notna(pres) and float(pres) < 960 else "") if pd.notna(pres) else ""
        stats.append(ui.stat("Humidity & pressure", h_txt, small=p_txt))
    ui.strip(stats)

    wet_stops = race.stops[(race.stops["Lap"] <= lap) & race.stops["To"].isin(["INTERMEDIATE", "WET"])] if not race.stops.empty else pd.DataFrame()
    ui.label("Track & air temperature · rainfall")
    ui.note("Blue shading marks active track rain sensor readings; triangles mark laps where cars pitted for Intermediate or Wet tyres.")
    st.plotly_chart(charts.weather_temp_rain_chart(w, race.total_laps, lap, wet_stops),
                    width="stretch", key="chart_weather_temp", config={"displayModeBar": False})

    if ("WindSpeed" in w and w["WindSpeed"].notna().any()) or ("Humidity" in w and w["Humidity"].notna().any()):
        ui.label("Wind speed & humidity")
        st.plotly_chart(charts.weather_wind_humidity_chart(w, race.total_laps, lap),
                        width="stretch", key="chart_weather_wind", config={"displayModeBar": False})
