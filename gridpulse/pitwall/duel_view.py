"""Shared Pit Wall widget for the animated virtual track duel player and GIF export."""

import streamlit as st

from gridpulse.onboard.charts import raw_telemetry_figure
from gridpulse.onboard.data import OnboardData
from gridpulse.onboard.duel import build_track_duel
from gridpulse.onboard.duel_gif import render_duel_gif
from gridpulse.onboard.duel_player import render_component
from gridpulse.pitwall import charts, ui


@st.cache_data(show_spinner=False, max_entries=6)
def _cached_gif(cache_id: tuple, payload: dict) -> bytes:
    return render_duel_gif(payload)


def render(data: OnboardData, labels: tuple[str, str], *, key_prefix: str = "duel",
           parts: tuple = (None, None), wet: bool = False, weather_note: str = "",
           sector_benchmarks: dict | None = None) -> None:
    """Render the interactive 60fps track duel player and an on-demand GIF video download."""
    duel = build_track_duel(data, display_names=labels, wet=wet, weather_note=weather_note,
                            sector_benchmarks=sector_benchmarks)
    if duel is None:
        st.info("Synchronized GPS is unavailable. Showing timing and controls by elapsed lap time; "
                "these traces do not imply track position or a spatial gap.")
        for lap, label, part in zip((data.ref, data.other), labels, parts):
            duration = lap.lap_time.total_seconds()
            st.caption(f"{label} · {part or 'Stage unavailable'} · L{lap.lap_number} · {ui.lap_time(duration)}")
        st.plotly_chart(charts.readable(raw_telemetry_figure(data), dict(zip(data.labels, labels))),
                        width="stretch", key=f"{key_prefix}_controls_fallback", config={"displayModeBar": False})
        return
    for car, part in zip((duel["ref"], duel["other"]), parts):
        car["part"] = part

    dark = getattr(getattr(st.context, "theme", None), "type", "dark") != "light"
    render_component(duel, dark=dark, key=f"{key_prefix}_player")
    if duel["caveats"]:
        st.caption("Animation note · " + " ".join(duel["caveats"]))

    cache_id = (data.name, data.session_name, data.ref.driver, data.ref.lap_number,
                data.other.driver, data.other.lap_number)
    gif_state_key = f"{key_prefix}_gif_ready"
    with st.container(horizontal=True, vertical_alignment="center"):
        if st.button("Export 2D map (.gif)", key=f"{key_prefix}_make_gif", icon=":material/movie:"):
            st.session_state[gif_state_key] = cache_id
        if st.session_state.get(gif_state_key) == cache_id:
            with st.spinner("Rendering 2D map GIF..."):
                gif_bytes = _cached_gif(cache_id, duel)
            fname = (f"gridpulse-duel-{data.ref.driver}-L{data.ref.lap_number}-"
                     f"{data.other.driver}-L{data.other.lap_number}.gif")
            st.download_button("Download 2D .gif", gif_bytes, file_name=fname, mime="image/gif",
                               icon=":material/download:", on_click="ignore", key=f"{key_prefix}_dl_gif")
    ui.note("Use ● Rec inside the player to capture live 3D / Drone / T-Cam WebM video; "
            "Export 2D map (.gif) generates a lightweight 2D track-view summary.")
