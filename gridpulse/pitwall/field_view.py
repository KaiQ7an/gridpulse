"""Full-field finishing order scenarios for the strategy panel."""

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from gridpulse.undercut.field import runners, simulate_field, stay_allowed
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
    st.caption(
        f"{len(cars)} running · {left} laps to go · green pit loss {loss:.1f} s · 5,000 paired runs per plan. "
        "Each rival picks its quickest dry plan with zero or one further stop. The selected driver also gets "
        "the model’s quickest plan, which may use another tyre."
    )
    try:
        policies, ranks = simulate_field(model, cars, driver, left, fresh, loss, sc=sc / 100, vsc=vsc / 100)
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
                "Mean finish": positions.mean(),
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
    st.dataframe(pd.DataFrame(rows).round(2), hide_index=True, width="stretch")
    chosen = st.selectbox("Inspect projected order", [p.label(lap) for p in ranks], key="field_order")
    plan = next(p for p in ranks if p.label(lap) == chosen)
    order = ranks[plan]
    full = pd.DataFrame(
        {
            "Driver": names,
            "Now": np.arange(1, len(names) + 1),
            "Plan": [(plan if n == driver else policies[n]).label(lap) for n in names],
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
