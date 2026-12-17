"""Full-field finishing order scenarios for the strategy panel."""

import json

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from gridpulse.undercut.field import reactive_field, runners, stay_allowed
from gridpulse.undercut.field_backtest import REPORT, summary
from gridpulse.undercut.window import DRY, compounds_allowed


def render(race, tower, lap, model, loss, focus):
    left = race.total_laps - lap
    if race.session_name != "Race" or not race.distance_known or left < 2:
        st.caption("Full-field projections need a Grand Prix with at least two known laps remaining.")
        return
    if race.lap_status.get(lap) != "Green" or not loss or model is None or model.prior_only:
        st.caption("Waiting for green running, dry pace and a pit loss estimate.")
        return
    try:
        cars = runners(tower, race.laps, lap)
    except ValueError as exc:
        st.caption(str(exc))
        return
    names = [c.driver for c in cars]
    if len(names) < 2 or any(d not in model.base for d in names):
        st.caption("Waiting for measured dry pace from every running car.")
        return
    a, b, c, d = st.columns(4)
    default = next((x for x in focus if x in names), names[0])
    driver = a.selectbox("Project driver", names, index=names.index(default), key="field_driver")
    idx = names.index(driver)
    car = cars[idx]
    choices = list(DRY) if stay_allowed(car) else compounds_allowed(car.used)
    fresh = b.selectbox("Final tyre", choices, index=len(choices) - 1, key="field_tyre")
    sc = c.slider("Field SC per lap (%)", 0, 20, 0, key="field_sc")
    vsc = d.slider("Field VSC per lap (%)", 0, 20, 0, key="field_vsc")
    mode = st.radio("Rival strategy", ["Dynamic", "Fixed"], horizontal=True, key="field_policy")
    st.caption(
        f"{len(cars)} running · {left} laps to go · green pit loss {loss:.1f} s · 5,000 paired runs per plan. "
        "Each rival picks its quickest dry plan with zero or one further stop. The selected driver also gets "
        "the model’s quickest plan, which may use another tyre."
    )
    st.caption(
        "Dynamic rivals can stop early under SC/VSC or cover a chaser within 2 s on the following lap "
        "if it costs at most 1 s against their plan. Your selected stop stays fixed. "
        "Both modes share the same draws. Field flag inputs are independent of the two-car controls."
    )
    try:
        policies, pairs = reactive_field(
            model, cars, left, loss, driver=driver, fresh=fresh, sc=sc / 100, vsc=vsc / 100
        )
        ranks = {plan: pair[int(mode == "Dynamic")] for plan, pair in pairs.items()}
    except ValueError as exc:
        st.caption(str(exc))
        return
    rows = []
    fig = go.Figure()
    for plan, order in ranks.items():
        positions = order[:, idx]
        label = plan.label(lap)
        rows.append(
            {
                "Strategy": label,
                "Fixed mean": pairs[plan][0][:, idx].mean(),
                "Dynamic mean": pairs[plan][1][:, idx].mean(),
                "Rivals changing %": 100 * pairs[plan][2].sum() / (len(cars) - 1),
                "Win %": 100 * (positions == 1).mean(),
                "Podium %": 100 * (positions <= 3).mean(),
                "Top 10 %": 100 * (positions <= 10).mean(),
            }
        )
        fig.add_bar(
            name=label,
            x=np.arange(1, len(cars) + 1),
            y=np.bincount(positions, minlength=len(cars) + 1)[1:] / len(positions),
            hovertemplate=label + " · P%{x} · %{y:.1%}<extra></extra>",
        )
    fig.update_layout(
        barmode="group",
        height=320,
        margin=dict(t=15, b=15, l=5, r=10),
        legend=dict(orientation="h", y=-0.22),
        xaxis=dict(dtick=1, tickprefix="P", title="Finish position"),
        yaxis=dict(tickformat=".0%", rangemode="tozero", title="Share of runs"),
    )
    st.plotly_chart(fig, key="field_distribution", width="stretch")
    st.caption(
        f"Chart and probabilities use {mode.lower()} rivals. Mean finish is shown for both policies. "
        "Rivals changing % measures the average share that alter their stop under dynamic rules."
    )
    st.dataframe(pd.DataFrame(rows).round(2), hide_index=True, width="stretch")
    chosen = st.selectbox("Inspect projected order", [p.label(lap) for p in ranks], key="field_order")
    plan = next(p for p in ranks if p.label(lap) == chosen)
    order = ranks[plan]
    full = pd.DataFrame(
        {
            "Driver": names,
            "Now": np.arange(1, len(names) + 1),
            "Initial plan": [(plan if n == driver else policies[n]).label(lap) for n in names],
            "Changed %": 100 * pairs[plan][2] if mode == "Dynamic" else 0.0,
            "Mean finish": order.mean(axis=0),
            "Win %": 100 * (order == 1).mean(axis=0),
            "Podium %": 100 * (order <= 3).mean(axis=0),
            "Top 10 %": 100 * (order <= 10).mean(axis=0),
        }
    )
    st.dataframe(full.sort_values("Mean finish").round(2), hide_index=True, width="stretch", height=245)
    st.caption(
        "Elapsed-time ranking at equal distance. Current gaps include any timed lap deficit. "
        "Single-lap SC/VSC draws freeze relative pace and cut pit loss to 55%/70%. "
        "Fixed tyre fits, independent lap and service noise. No traffic, passing constraints, new retirements, "
        "tyre stock or special event rules. These scenario shares have no full-field probability calibration."
    )


def history():
    if not REPORT.exists():
        st.caption("Offline field report unavailable.")
        return
    data = json.loads(REPORT.read_text())
    a, b = st.columns(2)
    year = a.selectbox("Field season", ["All", 2024, 2025, 2026], key="field_year")
    checkpoint = b.selectbox(
        "Race distance",
        ["All", 33, 50, 75],
        key="field_checkpoint",
        format_func=lambda p: "All" if p == "All" else f"{p}%",
    )
    rows = [r for r in data["rows"] if year in ("All", r["year"]) and checkpoint in ("All", r["percent"])]
    if not rows:
        st.caption("No matching checkpoints.")
        return
    races = len({(r["year"], r["round"]) for r in rows})
    st.markdown(
        f"**{races} races · {len(rows)} checkpoints · {sum(r['n'] for r in rows):,} scored driver observations**"
    )
    st.dataframe(pd.DataFrame(summary(rows)).round(5), width="stretch", hide_index=True)
    st.caption(
        "Lower is better. Current holds running order. Fixed and dynamic use 1,000 paired draws with 1% SC "
        "and 1% VSC per lap. MAE and RMSE compare mean finish to recorded position. Podium Brier scores "
        "top-three shares. Each driver at each checkpoint counts once."
    )
    detail = pd.DataFrame(
        [
            {
                "Race": f"{r['year']} R{r['round']:02}",
                "Lap": r["lap"],
                "Scored": r["n"],
                "Unranked": r["unranked"],
                "Changed %": 100 * r["changed"],
                **{k + " MAE": r[k][0] for k in ("Current", "Fixed", "Dynamic")},
            }
            for r in rows
        ]
    )
    st.dataframe(detail.round(3), width="stretch", hide_index=True, height=230)
    st.caption(
        "Scoring excludes drivers without a recorded final position. They still affect the simulation. "
        "Changed % covers all simulated drivers. Checkpoints from the same race are correlated."
    )
    st.caption(
        "All seasons · skipped checkpoints by reason · " + " · ".join(f"{k} {v}" for k, v in data["skipped"].items())
    )
