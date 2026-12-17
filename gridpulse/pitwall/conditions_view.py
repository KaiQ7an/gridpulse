"""Independent risk and tyre-switch panels, available even in a wet replay."""

import json

import pandas as pd
import streamlit as st

from gridpulse import snapshots
from gridpulse.undercut.conditions import REPORT, counts, crossover, estimate, features, observation


def forecast(race, lap):
    rain, temp = observation(race.weather, race.lead_times.get(lap))
    meta = snapshots.race_metadata(race.year, race.round_number) or {}
    table = counts(json.loads(REPORT.read_text())["records"], race.year)
    return rain, temp, estimate(table, meta.get("circuit_key"), features(lap, race.total_laps, rain, temp))


def render(race, lap, loss):
    left = race.total_laps - lap
    if left < 1 or race.session_name != "Race":
        return
    rain, temp, risk = forecast(race, lap)
    sensor = "unavailable" if rain is None else ("rain" if rain else "dry")
    track = "unavailable" if temp is None else f"{temp:.1f} °C"
    st.caption(f"L{lap} · rain sensor {sensor} · track {track}. Readings older than three minutes are omitted.")
    if risk and race.lap_status.get(lap) == "Green":
        probs, prior, n, local = risk
        a, b, c = st.columns(3)
        a.metric("SC next lap", f"{probs[1]:.2%}")
        b.metric("VSC next lap", f"{probs[2]:.2%}")
        c.metric("Combined baseline", f"{prior[1:].sum():.2%}")
        st.caption(
            f"{n:,} earlier-season green laps · {local} at this circuit. Estimates use race phase, venue, "
            "rain sensor and track temperature when available. Flags are timing-feed labels. "
            "They do not identify accident causes. Rare events make these estimates uncertain."
        )
    else:
        st.caption("Next-lap estimates require green running and earlier-season observations.")
    if left < 2:
        return
    st.markdown("#### Tyre crossover · what if conditions change?")
    st.caption(
        "Specify a hypothetical window and pace differences. The rain sensor alone cannot establish grip. "
        "These assumptions are independent of the dry full-field simulation."
    )
    a, b = st.columns(2)
    scenario = a.selectbox(
        "Tyre change",
        [
            "Slick → Intermediate",
            "Slick → Wet",
            "Intermediate → Slick",
            "Wet → Slick",
            "Intermediate → Wet",
            "Wet → Intermediate",
        ],
        key="cross_tyres",
    )
    change = b.number_input(
        "Pit cost per change (s)",
        min_value=0.0,
        value=float(loss or 22.0),
        step=0.5,
        key=f"cross_cost_{race.year}_{race.round_number}_{lap}",
    )
    if not loss:
        st.caption("Pit cost defaults to an assumed 22 s because no estimate is available.")
    first = a.number_input(
        "First changed lap",
        min_value=lap + 1,
        max_value=race.total_laps,
        value=min(lap + 3, race.total_laps),
        key=f"cross_start_{lap}_{left}",
    )
    length = race.total_laps - first + 1
    duration = b.number_input(
        "Window length (laps)", min_value=1, max_value=length, value=min(8, length), key=f"cross_duration_{length}"
    )
    gain = a.number_input("New tyre advantage inside (s/lap)", min_value=0.0, value=4.0, step=0.5, key="cross_gain")
    penalty = b.number_input("New tyre penalty outside (s/lap)", min_value=0.0, value=3.0, step=0.5, key="cross_loss")
    rows = crossover(left, change, first - lap, duration, gain, penalty)
    start, target = scenario.split(" → ")

    def label(steps):
        if not steps:
            return f"Stay on {start}"
        text = f"L{lap + steps[0]} {target}"
        return text + (f" → L{lap + steps[1]} {start}" if len(steps) > 1 else "")

    st.dataframe(
        pd.DataFrame([{"Plan": label(k), "Gain vs stay (s)": round(-cost, 2)} for k, cost in rows]),
        hide_index=True,
        width="stretch",
    )
    st.caption(
        f"Window L{first}–L{first + duration - 1}. Stops occur at lap end. Positive gains save time. "
        "Comparisons assume constant pace differences, equal stop costs and no traffic."
    )
