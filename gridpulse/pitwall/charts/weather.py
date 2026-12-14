"""Weather charts: temperatures, rain, wind and humidity."""

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from gridpulse import plotstyle


def _rain_lap_spans(laps: pd.Series, wet: pd.Series) -> list[tuple[float, float]]:
    """Merge contiguous wet lap samples into (x0, x1) shading intervals."""
    wet_laps = sorted({float(lp) for lp, w in zip(laps, wet) if pd.notna(lp) and bool(w)})
    if not wet_laps:
        return []
    spans: list[tuple[float, float]] = []
    start = end = wet_laps[0]
    for lp in wet_laps[1:]:
        if lp - end <= 1.5:
            end = lp
        else:
            spans.append((start - 0.5, end + 0.5))
            start = end = lp
    spans.append((start - 0.5, end + 0.5))
    return spans


def weather_temp_rain_chart(wx: pd.DataFrame, total_laps: int, current_lap: int,
                            wet_stops: pd.DataFrame | None = None) -> go.Figure:
    """Track & air temperature evolution by lap, with blue rain shading and wet-tyre pit switch markers."""
    fig = go.Figure()
    spans = _rain_lap_spans(wx["Lap"], wx["Rainfall"]) if "Rainfall" in wx else []
    for x0, x1 in spans:
        fig.add_vrect(x0=x0, x1=x1, fillcolor="rgba(56,189,248,0.16)", line_width=0, layer="below")
    if spans:
        fig.add_annotation(x=spans[0][0] + 0.5, y=0.98, yref="paper", text="Rain sensor active",
                           showarrow=False, xanchor="left", yanchor="top", font=dict(size=9.5, color="#38BDF8"))
    if "TrackTemp" in wx and wx["TrackTemp"].notna().any():
        fig.add_trace(go.Scatter(
            x=wx["Lap"], y=wx["TrackTemp"], mode="lines", name="Track temp",
            line=dict(color="#E8793A", width=2.4),
            hovertemplate="Track: %{y:.1f} °C<extra></extra>",
        ))
    if "AirTemp" in wx and wx["AirTemp"].notna().any():
        fig.add_trace(go.Scatter(
            x=wx["Lap"], y=wx["AirTemp"], mode="lines", name="Air temp",
            line=dict(color="#60A5FA", width=2.0, dash="dot"),
            hovertemplate="Air: %{y:.1f} °C<extra></extra>",
        ))
    if wet_stops is not None and not wet_stops.empty:
        by_lap = wet_stops.groupby(["Lap", "To"]).size().reset_index(name="Cars")
        for compound, color, label in (("INTERMEDIATE", "#22C55E", "Inter switch"), ("WET", "#38BDF8", "Wet switch")):
            sub = by_lap[by_lap["To"] == compound]
            if sub.empty:
                continue
            y_ref = float(wx["TrackTemp"].dropna().min()) if "TrackTemp" in wx and wx["TrackTemp"].notna().any() else 20.0
            fig.add_trace(go.Scatter(
                x=sub["Lap"], y=[y_ref] * len(sub), mode="markers+text", name=label,
                marker=dict(size=8, color=color, symbol="triangle-up"),
                text=[f"{int(n)}" if n > 1 else "" for n in sub["Cars"]],
                textposition="bottom center", textfont=dict(size=9, color=color),
                customdata=sub["Cars"],
                hovertemplate=f"<b>{label}</b> · Lap %{{x}}<br>%{{customdata}} car(s) pitted<extra></extra>",
            ))
    fig.add_vline(x=current_lap, line=dict(color="rgba(180,180,180,0.45)", width=1.2, dash="dash"))
    fig.update_layout(height=270, margin=dict(l=10, r=10, t=30, b=10), hovermode="x unified",
                      legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0))
    plotstyle.apply(fig)
    fig.update_xaxes(title="Lap", range=[0.5, max(total_laps, current_lap) + 0.5])
    fig.update_yaxes(title="Temperature (°C)")
    return fig


def weather_wind_humidity_chart(wx: pd.DataFrame, total_laps: int, current_lap: int) -> go.Figure:
    """Wind speed (km/h with compass bearing) and relative humidity (%) evolution by lap."""
    fig = go.Figure()
    spans = _rain_lap_spans(wx["Lap"], wx["Rainfall"]) if "Rainfall" in wx else []
    for x0, x1 in spans:
        fig.add_vrect(x0=x0, x1=x1, fillcolor="rgba(56,189,248,0.14)", line_width=0, layer="below")
    compass = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    if "WindSpeed" in wx and wx["WindSpeed"].notna().any():
        kmh = wx["WindSpeed"].astype(float) * 3.6
        dirs = [
            compass[int((float(d) % 360 + 22.5) // 45) % 8] if pd.notna(d) else ""
            for d in (wx["WindDirection"] if "WindDirection" in wx else [np.nan] * len(wx))
        ]
        fig.add_trace(go.Scatter(
            x=wx["Lap"], y=kmh, mode="lines", name="Wind (km/h)",
            line=dict(color="#14B8A6", width=2.2),
            customdata=dirs,
            hovertemplate="Wind: %{y:.1f} km/h %{customdata}<extra></extra>",
        ))
    if "Humidity" in wx and wx["Humidity"].notna().any():
        fig.add_trace(go.Scatter(
            x=wx["Lap"], y=wx["Humidity"], mode="lines", name="Humidity (%)", yaxis="y2",
            line=dict(color="#A78BFA", width=1.8, dash="dot"),
            hovertemplate="Humidity: %{y:.0f}%<extra></extra>",
        ))
    fig.add_vline(x=current_lap, line=dict(color="rgba(180,180,180,0.45)", width=1.2, dash="dash"))
    fig.update_layout(
        height=230, margin=dict(l=10, r=10, t=30, b=10), hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        yaxis2=dict(title="Humidity (%)", overlaying="y", side="right", range=[0, 105], showgrid=False),
    )
    plotstyle.apply(fig)
    fig.update_xaxes(title="Lap", range=[0.5, max(total_laps, current_lap) + 0.5])
    fig.update_yaxes(title="Wind (km/h)", rangemode="tozero")
    return fig
