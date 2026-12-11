"""2026 energy-management context beside measured lap controls."""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from gridpulse import plotstyle
from gridpulse.onboard.data import OnboardData
from gridpulse.onboard.energy import PHASES, driving_phases, speed_loss_windows
from gridpulse.pitwall import ui

FIA_SOURCE = "https://www.fia.com/news/refinements-2026-fia-formula-1-regulations-agreed-all-stakeholders"
DATA_SOURCE = "https://openf1.org/docs/#car-data"


def render(data: OnboardData, labels: tuple[str, str], *, expanded: bool = False) -> None:
    with st.expander("2026 energy context · observed driving phases", expanded=expanded):
        ui.note("Battery state of charge, MGU-K power and harvested MJ are not available in the telemetry "
                "loaded here. These are measured driving controls, not a battery estimate.")
        st.markdown("**Why it matters in 2026:** energy deployment and harvesting affect how a lap is driven. "
                    "FIA energy-management refinements during the season mean a single season-wide recharge "
                    "or power limit would be misleading; session, circuit and zone rules matter. "
                    f"[FIA announcement · 2026]({FIA_SOURCE}) · "
                    f"[OpenF1 telemetry fields]({DATA_SOURCE})")
        rows, windows = [], []
        for label, lap in zip(labels, (data.ref, data.other)):
            phases = driving_phases(lap.telemetry)
            seconds = phases.groupby("Phase")["Seconds"].sum()
            observed = float(phases.Seconds.sum())
            duration = lap.lap_time.total_seconds()
            rows.append({"Lap": label, **{phase: float(seconds.get(phase, 0)) for phase in PHASES},
                         "Observed (s)": observed,
                         "Coverage (%)": min(100.0, 100 * observed / duration) if duration > 0 else None})
            loss = speed_loss_windows(phases)
            if not loss.empty:
                loss.insert(0, "Lap", label)
                windows.append(loss)
        table = pd.DataFrame(rows)
        if not table["Observed (s)"].gt(0).any():
            st.info("No usable adjacent control samples for these laps.")
            return
        if len(rows) == 2:
            r0, r1 = rows[0], rows[1]
            ft_diff = r0["Full throttle"] - r1["Full throttle"]
            br_diff = r0["Braking"] - r1["Braking"]
            lc_diff = r0["Lifted, no brake"] - r1["Lifted, no brake"]
            notes = []
            if abs(ft_diff) >= 0.1:
                who = labels[0] if ft_diff > 0 else labels[1]
                notes.append(f"**{who}** spent **+{abs(ft_diff):.2f} s** longer at full throttle")
            if abs(br_diff) >= 0.1:
                who = labels[0] if br_diff > 0 else labels[1]
                notes.append(f"**{who}** spent **+{abs(br_diff):.2f} s** longer braking")
            if abs(lc_diff) >= 0.1:
                who = labels[0] if lc_diff > 0 else labels[1]
                notes.append(f"**{who}** lifted without braking **+{abs(lc_diff):.2f} s** longer")
            if notes:
                ui.insight("Measured control split: " + "; ".join(notes) + ".")
        fig = go.Figure()
        for phase, color in zip(PHASES, ("#16A34A", "#EF4444", "#F5B700", "#64748B")):
            fig.add_bar(y=table.Lap, x=table[phase], name=phase, orientation="h", marker_color=color,
                        hovertemplate="%{y}<br>%{x:.2f} s<extra>%{fullData.name}</extra>")
        fig.update_layout(barmode="stack", height=235, margin=dict(l=10, r=10, t=42, b=10),
                          xaxis_title="Observed seconds",
                          legend=dict(orientation="h", yanchor="bottom", y=1.03, x=0))
        plotstyle.apply(fig)
        st.plotly_chart(fig, width="stretch", key="ob_energy_phases", config={"displayModeBar": False})
        st.dataframe(table, hide_index=True, width="stretch")
        st.caption("Both sample endpoints must agree: full throttle ≥98%; lifted/no brake ≤5% throttle "
                   "and ≥100 km/h; braking uses the brake flag. Gaps over 1 s, missing channels and invalid "
                   "samples are excluded. Coverage is observed time / official lap time. Interpolated "
                   "source channels and sampling resolution limit these observations.")
        ui.label("Full-throttle runs with net speed loss")
        ui.note("Peak-to-end portions of full-throttle runs, lasting at least 1 s and losing at least 5 km/h. Speed loss can "
                "also reflect gradient, drag, traffic or other factors. It does not confirm ERS clipping, "
                "superclipping, charging or an empty battery; braking time does not measure recovered energy.")
        if windows:
            st.dataframe(pd.concat(windows, ignore_index=True).rename(columns={
                "StartM": "From (m)", "EndM": "To (m)", "Seconds": "Duration (s)",
                "SpeedLossKmh": "Net speed loss (km/h)",
            }), hide_index=True, width="stretch")
        else:
            st.caption("No qualifying net speed-loss run was observed; this does not establish battery status.")
