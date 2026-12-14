"""Race replay charts: gaps, positions, stints, pace and degradation."""

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from gridpulse import plotstyle
from gridpulse.pitwall.charts.base import HEIGHT, _driver_lines, _layout, _minute_ticks, _minutes, _spread_end_labels
from gridpulse.style import COMPOUND_COLORS, COMPOUND_ORDER, COMPOUND_SYMBOLS, teammate_color


def gap_chart(gaps: pd.DataFrame, focus, colors, total_laps: int) -> go.Figure:
    """Race trace: seconds behind the leader, lap by lap (leader on top)."""
    fig = _driver_lines(gaps, "Gap", focus, colors, "+%{y:.1f} s to leader")
    focus_gaps = gaps.loc[gaps["Driver"].isin(focus), "Gap"]
    if focus_gaps.empty:
        fig.update_yaxes(autorange="reversed")
    else:
        # Scale to the focus drivers; lapped back-markers would flatten everyone else.
        top = max(focus_gaps.max(), 5) * 1.15
        fig.update_yaxes(range=[top, -0.04 * top])
        _spread_end_labels(fig, 1.04 * top)
    fig.update_yaxes(title="Gap to leader (s)", zeroline=False)
    return _layout(fig, total_laps)


def position_chart(laps: pd.DataFrame, focus, colors, total_laps: int) -> go.Figure:
    df = laps.dropna(subset=["Position"])
    fig = _driver_lines(df, "Position", focus, colors, "P%{y:.0f}")
    n = int(df["Position"].max()) if not df.empty else 20
    fig.update_yaxes(title="Position", autorange=False, range=[n + 0.5, 0.5], dtick=1)
    return _layout(fig, total_laps)


def strategy_chart(stints: pd.DataFrame, order: list[str], total_laps: int) -> go.Figure:
    """Tyre stints per driver as horizontal bars, in running order."""
    fig = go.Figure()
    for compound in COMPOUND_ORDER:
        s = stints[stints["Compound"] == compound]
        if s.empty:
            continue
        fig.add_trace(
            go.Bar(
                y=s["Driver"],
                x=s["Laps"],
                base=s["StartLap"] - 0.5,
                orientation="h",
                name=compound.title(),
                marker=dict(color=COMPOUND_COLORS[compound], line=dict(color="rgba(128,128,128,0.55)", width=1.5)),
                customdata=s[["Stint", "StartLap", "EndLap", "StartAge"]],
                hovertemplate=(
                    "<b>%{y}</b> stint %{customdata[0]}<br>"
                    f"{compound.title()}, laps %{{customdata[1]}}–%{{customdata[2]}}"
                    "<br>%{x} laps, started at age %{customdata[3]}<extra></extra>"
                ),
            )
        )
    fig.update_layout(barmode="overlay", bargap=0.35)
    fig.update_yaxes(categoryorder="array", categoryarray=list(reversed(order)), title=None)
    fig = _layout(fig, total_laps)
    fig.update_layout(height=max(HEIGHT, 24 * len(order) + 80))
    return fig


def pace_chart(clean: pd.DataFrame, focus: list[str], total_laps: int) -> go.Figure:
    """Clean lap times of the focus drivers, one panel each, marked by compound."""
    df = clean[clean["Driver"].isin(focus)].copy()
    df["Compound"] = pd.Categorical(df["Compound"], categories=COMPOUND_ORDER)
    df["Shown"] = df["LapTime"].map(_minutes)
    df["ShownCorr"] = df["LapTimeFuelCorr"].map(_minutes)
    fig = px.scatter(
        df,
        x="LapNumber",
        y="LapTime",
        color="Compound",
        symbol="Compound",
        facet_col="Driver",
        facet_col_wrap=min(3, max(len(focus), 1)),
        category_orders={"Driver": focus, "Compound": COMPOUND_ORDER},
        color_discrete_map=COMPOUND_COLORS,
        symbol_map=COMPOUND_SYMBOLS,
        custom_data=["TyreLife", "Shown", "ShownCorr"],
    )
    fig.update_traces(
        marker=dict(size=7),
        hovertemplate="Lap %{x}<br>%{customdata[1]} (fuel-corrected %{customdata[2]})<br>tyre age %{customdata[0]:.0f}"
                      "<extra></extra>",
    )
    fig.for_each_annotation(lambda a: a.update(text=a.text.split("=")[-1]))
    fig.for_each_trace(lambda t: t.update(name=t.name.title()))
    rows = -(-max(len(focus), 1) // 3)
    fig = _layout(fig, total_laps)
    # Legend above the facet titles rather than on top of them.
    fig.update_layout(height=280 * rows + 80, margin=dict(t=60), legend=dict(y=0.99, yanchor="top", yref="container"))
    fig.update_xaxes(title=None)
    fig.update_yaxes(title=None)
    if not df.empty:
        # Explicit range: plotly's autorange misfires on facets drawn inside a hidden tab.
        lo, hi = df["LapTime"].min(), df["LapTime"].max()
        pad = max((hi - lo) * 0.08, 0.3)
        fig.update_yaxes(range=[lo - pad, hi + pad])
        # Lap times read as 1:38.5, not 98.5 s.
        step = 0.5 if hi - lo < 3 else 1.0
        ticks = np.arange(np.ceil((lo - pad) / step) * step, hi + pad, step)
        fig.update_yaxes(tickvals=ticks, ticktext=[_minutes(t, 1) for t in ticks])
    return fig


def degradation_chart(deg: pd.DataFrame) -> go.Figure:
    """Fuel-corrected degradation per stint, ranked."""
    deg = deg.sort_values("DegPerLap").copy()
    deg["Label"] = deg["Driver"] + " · stint " + deg["Stint"].astype(str)
    fig = go.Figure(
        go.Bar(
            x=deg["DegPerLap"],
            y=deg["Label"],
            orientation="h",
            marker=dict(color=[COMPOUND_COLORS.get(c, COMPOUND_COLORS["UNKNOWN"]) for c in deg["Compound"]]),
            text=deg["DegPerLap"].map(lambda v: f"{v:+.3f}"),
            textposition="outside",
            cliponaxis=False,
            customdata=deg[["Compound", "StartLap", "EndLap", "CleanLaps"]],
            hovertemplate=(
                "<b>%{y}</b><br>%{customdata[0]}, laps %{customdata[1]}–%{customdata[2]}"
                "<br>%{x:+.3f} s/lap over %{customdata[3]} clean laps<extra></extra>"
            ),
            showlegend=False,
        )
    )
    # Legend entries for the compounds present, since bar colour alone isn't enough.
    for compound in [c for c in COMPOUND_ORDER if c in set(deg["Compound"])]:
        fig.add_trace(go.Bar(x=[None], y=[None], name=compound.title(), marker_color=COMPOUND_COLORS[compound]))
    fig.update_layout(
        height=max(220, 34 * len(deg) + 110),
        margin=dict(l=10, r=40, t=30, b=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0),
        bargap=0.3,
    )
    plotstyle.apply(fig)
    # Room either side for the value labels, which sit outside the bars.
    lo, hi = min(float(deg["DegPerLap"].min()), 0.0), max(float(deg["DegPerLap"].max()), 0.0)
    pad = max(hi - lo, 0.02) * 0.22
    fig.update_xaxes(title="Stint pace slope (s/lap of tyre age, fuel-corrected)", zeroline=True,
                     zerolinecolor=plotstyle.AXIS, range=[lo - (pad if lo < 0 else 0), hi + pad])
    return fig


def circuit_map(track: dict) -> go.Figure:
    """The circuit outline (from the race's fastest lap where available), with the start/finish line."""
    from gridpulse.onboard.compare import rotate

    x, y = rotate(track["x"], track["y"], track["rotation"])
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=x, y=y, mode="lines", line=dict(color="rgba(128,128,128,0.16)", width=12, shape="spline",
                             smoothing=0.6), hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=x, y=y, mode="lines", line=dict(color="rgba(150,150,150,0.95)", width=3.5,
                             shape="spline", smoothing=0.6), hoverinfo="skip", showlegend=False))
    # Start/finish: a short bar across the track where the lap begins.
    span = max(float(np.ptp(x)), float(np.ptp(y)))
    dx, dy = x[min(4, len(x) - 1)] - x[0], y[min(4, len(y) - 1)] - y[0]
    norm = float(np.hypot(dx, dy)) or 1.0
    px, py = -dy / norm * span * 0.03, dx / norm * span * 0.03
    fig.add_shape(type="line", x0=x[0] - px, y0=y[0] - py, x1=x[0] + px, y1=y[0] + py,
                  line=dict(color="#E10600", width=4))
    fig.update_layout(height=300, margin=dict(l=8, r=8, t=8, b=8))
    plotstyle.apply(fig)
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False, scaleanchor="x", scaleratio=1)
    return fig


def tyre_age_pace_chart(clean: pd.DataFrame, fits: pd.DataFrame, drivers: list[str],
                        colors: dict[str, str], *, time_col: str = "LapTimeFuelCorr") -> go.Figure:
    """Fuel-corrected lap time vs tyre age scatter with per-stint fitted degradation slopes."""
    fig = go.Figure()
    sub = clean[clean["Driver"].isin(drivers)].dropna(subset=["TyreLife", time_col]).copy()
    if sub.empty:
        plotstyle.apply(fig)
        return fig
    sub["Sec"] = (sub[time_col].dt.total_seconds() if pd.api.types.is_timedelta64_dtype(sub[time_col])
                  else sub[time_col].astype(float))
    seen_colors: set[str] = set()
    stroke_of: dict[str, tuple[str, str]] = {}
    for d in drivers:
        base = colors.get(d, "#888888")
        is_mate = base in seen_colors
        seen_colors.add(base)
        stroke_of[d] = (teammate_color(base) if is_mate else base, "dash" if is_mate else "solid")

    comp_symbols = {"SOFT": "circle", "MEDIUM": "diamond", "HARD": "square",
                    "INTERMEDIATE": "triangle-up", "WET": "cross"}
    for drv in drivers:
        dsub = sub[sub["Driver"] == drv]
        if dsub.empty:
            continue
        col, dash = stroke_of[drv]
        syms = [comp_symbols.get(str(c).upper(), "circle") for c in dsub.get("Compound", ["SOFT"] * len(dsub))]
        fig.add_trace(go.Scatter(
            x=dsub["TyreLife"], y=dsub["Sec"], mode="markers", name=drv,
            marker=dict(size=7.5, color=col, symbol=syms, opacity=0.82,
                        line=dict(width=1, color="rgba(15,23,42,0.7)")),
            customdata=np.column_stack([
                dsub["LapNumber"].astype(int),
                dsub.get("Compound", pd.Series([""] * len(dsub))).astype(str).str.title(),
                [_minutes(v) for v in dsub["Sec"]],
            ]),
            hovertemplate=f"<b>{drv}</b> · L%{{customdata[0]}} (%{{customdata[1]}}, age %{{x:.0f}})<br>%{{customdata[2]}}<extra></extra>",
        ))
        if not fits.empty:
            dfits = fits[fits["Driver"] == drv]
            for f in dfits.itertuples():
                xs = np.array([f.AgeMin, f.AgeMax], dtype=float)
                ys = f.Intercept + f.Slope * xs
                comp_short = str(f.Compound)[:1].upper()
                fig.add_trace(go.Scatter(
                    x=xs, y=ys, mode="lines", showlegend=False,
                    line=dict(color=col, width=2.2, dash=dash),
                    hovertemplate=f"<b>{drv}</b> Stint {int(f.Stint)} ({comp_short})<br>Slope: {f.Slope:+.3f} s/lap<extra></extra>",
                ))
    fig.update_layout(height=300, margin=dict(l=10, r=10, t=32, b=10), hovermode="closest",
                      legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0))
    plotstyle.apply(fig)
    fig.update_xaxes(title="Tyre age (laps)", rangemode="tozero")
    y_title = "Track & fuel-corrected lap time" if time_col == "LapTimeTrackCorr" else "Fuel-corrected lap time"
    fig.update_yaxes(title=y_title, **_minute_ticks(sub["Sec"]))
    return fig


def track_evolution_chart(fit, total_laps: int) -> go.Figure:
    """Per-lap field pace state (fuel burn + track evolution) vs fixed 0.060 s/lap fuel-only reference."""
    fig = go.Figure()
    if fit is None or not fit.identifiable or fit.lap_effects.empty:
        plotstyle.apply(fig)
        return fig
    valid = [ln for ln in fit.lap_effects.index if int(fit.lap_car_counts.get(ln, 0)) >= 2]
    if not valid:
        valid = list(fit.lap_effects.index)
    xs = np.asarray(valid, dtype=int)
    ref_obs = float(max(fit.lap_effects.index))
    end_shift = (float(total_laps) - ref_obs) * fit.lap_trend
    ys = np.asarray([float(fit.lap_effects.loc[ln]) - end_shift for ln in xs], dtype=float)
    counts = np.asarray([int(fit.lap_car_counts.get(ln, 1)) for ln in xs], dtype=int)

    fuel_line = (float(total_laps) - xs) * fit.fuel_effect
    trend_line = (xs - float(total_laps)) * fit.lap_trend

    fig.add_trace(go.Scatter(
        x=xs, y=fuel_line, mode="lines", name=f"Fuel burn only (−{fit.fuel_effect:.3f} s/lap)",
        line=dict(color="rgba(148,163,184,0.65)", width=1.8, dash="dot"),
        hovertemplate="L%{x} · Fuel reference: %{y:+.2f} s vs end<extra></extra>",
    ))
    fig.add_trace(go.Scatter(
        x=xs, y=ys, mode="markers", name="Observed field lap state (fuel + track)",
        marker=dict(size=6.5, color="#38BDF8", opacity=0.78),
        customdata=counts,
        hovertemplate="<b>Lap %{x}</b> · %{y:+.2f} s vs finish (%{customdata} clean cars)<extra></extra>",
    ))
    fig.add_trace(go.Scatter(
        x=xs, y=trend_line, mode="lines",
        name=f"Fitted lap trend ({fit.lap_trend:+.3f} s/lap; track {fit.track_evolution:+.3f})",
        line=dict(color="#38BDF8", width=2.3),
        hovertemplate="L%{x} · Fitted fuel + track trend: %{y:+.2f} s<extra></extra>",
    ))
    fig.update_layout(
        height=240,
        margin=dict(l=10, r=14, t=30, b=10),
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
    )
    plotstyle.apply(fig)
    fig.update_xaxes(title="Lap", range=[1, max(int(total_laps), int(xs.max())) + 0.5])
    fig.update_yaxes(title="Pace offset vs finish (s)", zeroline=True, zerolinecolor=plotstyle.AXIS)
    return fig
