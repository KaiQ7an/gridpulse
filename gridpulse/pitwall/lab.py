"""Scenario controls, pit crew diagnostics and a reproducible offline scorecard."""

import json

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from gridpulse.undercut.analysis import pit_loss_now
from gridpulse.undercut.calibration import adjust
from gridpulse.undercut.crew import crew_report, faster_stops
from gridpulse.undercut.evaluation import REPORT
from gridpulse.undercut.simulation import Car, Conditions, simulate


def scenarios(race, lap, tower, pairs, compound, delay, extra, model):
    st.markdown("#### Monte Carlo · two-car strategy")
    labels = {r.Chaser: f"{r.Chaser} chasing {r.Ahead} · {r.Gap:.2f} s · {r.Status}" for r in pairs.itertuples()}
    driver = st.selectbox("Battle", list(labels), format_func=labels.get, key="mc_battle")
    pair = pairs.set_index("Chaser").loc[driver]
    cars = tower.set_index("Driver")

    def car(d):
        return Car(d, cars.loc[d, "Compound"], float(cars.loc[d, "TyreAge"]), compound)

    loss, source = pit_loss_now(race.stops_through(lap).query("Lap < @lap"), "Green", race.pit_loss_ref)
    if not loss:
        st.caption("Waiting for a green-flag pit loss estimate.")
        return
    horizon = min(8, race.total_laps - lap)
    plans = tuple(s for s in (1, 4, 6) if s < horizon)
    st.caption(
        f"5,000 paired runs · compare at L{lap + horizon} · {pair.Ahead} pits L{lap + 1 + delay} in every plan. "
        f"Both take {compound.lower()}s. Green loss {loss:.1f} s ({source}). Radar extra cost applies to {driver}."
    )
    x, y, z = st.columns(3)
    sc = x.slider("SC per lap (%)", 0, 20, 0, key="mc_sc")
    vsc = y.slider("VSC per lap (%)", 0, 20, 0, key="mc_vsc")
    sd = z.slider("Stop σ (s)", 0.0, 2.0, 0.45, 0.05, key="mc_sd")
    traffic = x.slider("Max out-lap traffic (s)", 0.0, 4.0, 0.0, 0.1, key="mc_traffic")
    dirty = y.slider("Dirty air inside 1 s (s)", 0.0, 0.5, 0.0, 0.05, key="mc_dirty")
    cliff = z.slider("Cliff (ms/lap²)", 0, 10, 0, key="mc_cliff")
    warm = x.slider("Warm-up (s)", 0.0, 3.0, 0.65, 0.05, key="mc_warm")
    env = Conditions(loss, sc / 100, vsc / 100, sd, warm, traffic, dirty, cliff / 1000, extra)
    results = simulate(model, car(pair.Ahead), car(driver), pair.Gap, 1 + delay, plans, horizon, env)
    # The historical target is the rival's out-lap, not the common strategy horizon.
    if race.year > 2024 and REPORT.exists() and env == Conditions(loss):
        training = json.loads(REPORT.read_text())[0]
        if "temperature" in training:
            end = 2 + delay
            margin = simulate(model, car(pair.Ahead), car(driver), pair.Gap, 1 + delay, (1,), end, env)[1]
            raw = float((margin > 0).mean())
            scaled = adjust(raw, training["temperature"])
            st.info(
                f"Green undercut · {driver} pits next lap · ahead at L{lap + end}: "
                f"{raw:.1%} simulated → {scaled:.1%} after 2024 calibration. "
                "This check ends on the rival’s out-lap. The table compares all plans over the longer horizon when available."
            )
    else:
        st.caption("Calibration is available after 2024 with default green conditions and zero extra cost.")
    rows = []
    for step, margin in results.items():
        low, mid, high = np.quantile(margin, [0.05, 0.5, 0.95])
        rows.append(
            {
                "Pit lap": f"L{lap + step}",
                "Ahead %": round(100 * (margin > 0).mean(), 1),
                "P05 (s)": low,
                "Median (s)": mid,
                "P95 (s)": high,
            }
        )
    st.dataframe(
        pd.DataFrame(rows).round(2),
        hide_index=True,
        width="stretch",
        column_config={
            "Ahead %": st.column_config.ProgressColumn("Ahead %", min_value=0, max_value=100, format="%.1f%%")
        },
    )
    fig = go.Figure()
    for step, margin in results.items():
        fig.add_trace(go.Box(x=margin, name=f"L{lap + step}", orientation="h", boxpoints=False))
    fig.add_vline(x=0, line_dash="dot")
    fig.update_layout(
        height=215,
        showlegend=False,
        margin=dict(t=8, b=35, l=5, r=8),
        xaxis_title=f"{driver} margin at L{lap + horizon} (seconds)",
    )
    st.plotly_chart(fig, key="mc_margins", width="stretch")
    st.caption(
        f"Positive margin favours {driver}. Conditional clock comparisons only. One-lap SC/VSC freezes relative "
        "pace and reduces pit loss to 55%/70%. Equal warm-up cancels in clear air. Cliff begins after "
        "10/16/22 laps on S/M/H. Fixed fit, random lap and service noise. No passing model or field ranking."
    )


def crews(race, lap):
    table, done = crew_report(race.stops_through(lap), race.entrants, lap)
    if done.empty:
        return
    with st.expander("Pit crew intelligence · consistency & double stacks"):
        st.caption(
            "All teams through the last completed out-lap. Service times in seconds. Spread = interquartile range. "
            "Slow share = over 1 s slower than the field median. Stops above twice the median are excluded. "
            "A slow stop alone cannot establish crew error."
        )
        if done.Service.notna().any():
            dist = go.Figure()
            for team, group in done.dropna(subset=["Service"]).groupby("Team"):
                dist.add_trace(
                    go.Box(
                        x=group.Service,
                        name=team,
                        orientation="h",
                        boxpoints="all",
                        jitter=0.35,
                        pointpos=0,
                        text=group.Driver + " L" + group.Lap.astype(str),
                    )
                )
            dist.update_layout(
                showlegend=False,
                xaxis_title="Stationary time (s)",
                margin=dict(t=10, b=40, l=5, r=8),
                height=max(185, 36 * len(dist.data) + 70),
            )
            st.plotly_chart(dist, key="crew_distribution", width="stretch")
            st.dataframe(table.round(3), hide_index=True, width="stretch")
        else:
            st.caption("No usable stationary times. Lane timing includes transit.")
        st.caption(
            "Stack flags same-team, same-lap stops. Lane excess compares with that team's solo green median "
            "when available. Places gained spans the pre-stop lap to out-lap, including on-track changes."
        )
        st.dataframe(
            done[["Team", "Driver", "Lap", "Service", "LaneTime", "Stack", "Lane excess (s)", "Places gained"]].round(
                2
            ),
            hide_index=True,
            width="stretch",
        )
        if done.Service.notna().any():
            saving = st.slider("First stopper saves (s)", 0.0, 2.0, 1.2, 0.1, key="crew_save")
            what = faster_stops(done, race.battles, lap, saving)
            st.caption(
                "Completed undercuts with measured service longer than the saving. Negative gap means ahead. "
                "Only the first stop changes. Rival response and all subsequent pace stay fixed."
            )
            if what.empty:
                st.caption("No qualifying completed battle yet.")
            else:
                st.dataframe(what.round(2), hide_index=True, width="stretch")


def evaluation():
    st.markdown("### Model evaluation")
    if not REPORT.exists():
        st.caption("Offline report unavailable.")
        return
    reports = json.loads(REPORT.read_text())
    rows = []
    for report in reports:
        for key, name, unit in [
            ("pace", "Next lap", "s"),
            ("last", "Last lap baseline", "s"),
            ("pit", "Pit window", "laps"),
            ("split", "Even split baseline", "laps"),
        ]:
            rows.append(dict(Year=str(report["year"]), Target=name, Unit=unit, **report[key]))
    st.dataframe(pd.DataFrame(rows).round(3), hide_index=True, width="stretch")
    st.caption(
        "MAE and RMSE · lower is better. Every fifth lap from L10 predicts the next clean same-stint lap. "
        "Pit timing uses the actual next compound ten laps before the last green stop. Team calls are proxies for strategy."
    )
    st.markdown("#### Undercut reliability")
    st.caption(
        f"Temperature {reports[0]['temperature']:.2f} fitted on 2024 only. Lower Brier is better. "
        "The diagonal represents perfect calibration. Each bin groups predictions by probability."
    )
    data = []
    for r in reports:
        data.append(
            {
                "Season": str(r["year"]),
                "Role": "Fit" if r["year"] == 2024 else "Validation",
                "Races": r["rounds"],
                "Battles": r["battles"],
                "Raw Brier": r["brier"],
                "Adjusted Brier": r["adjusted_brier"],
                "50% baseline": 0.25,
                "P95 (ms)": r["p95"],
            }
        )
    st.dataframe(pd.DataFrame(data).round(3), hide_index=True, width="stretch")
    selected = st.selectbox("Reliability season", [r["year"] for r in reports], index=1, key="reliability_year")
    report = next(r for r in reports if r["year"] == selected)
    for col, label, key in zip(st.columns(2), ["Raw", "Adjusted"], ["calibration", "adjusted_bins"]):
        col.markdown(f"**{label} · {selected}**")
        bins = pd.DataFrame(report[key])
        fig = go.Figure(
            go.Scatter(x=[0, 1], y=[0, 1], mode="lines", line=dict(dash="dot", color="#8994A3"), hoverinfo="skip")
        )
        fig.add_scatter(
            x=bins.predicted,
            y=bins.actual,
            mode="markers+lines",
            customdata=bins.n,
            hovertemplate="%{x:.1%} predicted · %{y:.1%} observed · n=%{customdata}<extra></extra>",
        )
        fig.update_layout(
            showlegend=False,
            height=265,
            margin=dict(t=10, b=35, l=40, r=12),
            xaxis=dict(range=[0, 1], tickformat=".0%", title="Predicted"),
            yaxis=dict(range=[0, 1], tickformat=".0%", title="Observed"),
        )
        col.plotly_chart(fig, key=f"reliability_{key}", width="stretch")
        col.dataframe(bins.round(3), hide_index=True, width="stretch")
    st.caption(
        "Predicted and actual shares of first stoppers finishing the exchange ahead. Green-only historical "
        "battles, conditioned on actual stop laps and compounds. Each fit uses pre-stop observations. "
        "5,000 draws per battle. Small bins are noisy. These are retrospective checks, not live odds."
    )
