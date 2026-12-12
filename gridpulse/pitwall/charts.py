"""Interactive plotly charts for the pit wall dashboard.

Focus drivers are drawn in their team colour (the second driver of a team
dashed); everyone else stays a thin grey line for context.
"""

import html

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from gridpulse import plotstyle
from gridpulse.style import COMPOUND_COLORS, COMPOUND_ORDER, COMPOUND_SYMBOLS, teammate_color

CONTEXT_GREY = "rgba(150,150,150,0.35)"
HEIGHT = 460


def _layout(fig: go.Figure, total_laps: int, **kwargs) -> go.Figure:
    fig.update_layout(
        height=HEIGHT,
        margin=dict(l=10, r=45, t=30, b=10),  # right margin leaves room for end-of-line labels
        hovermode="closest",
        legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0, title=None),
        uirevision="keep",  # keep the user's zoom while the replay updates the data
        **kwargs,
    )
    plotstyle.apply(fig)
    fig.update_xaxes(title="Lap", range=[0.5, total_laps + 0.5], showgrid=False)
    return fig


def _line_styles(focus: list[str], colors: dict[str, str]) -> dict[str, dict]:
    styles, seen_colors = {}, set()
    for driver in focus:
        color = colors.get(driver)
        styles[driver] = {"color": color, "width": 2.5, "dash": "dash" if color in seen_colors else "solid"}
        seen_colors.add(color)
    return styles


def _driver_lines(df: pd.DataFrame, y: str, focus, colors, hover: str) -> go.Figure:
    fig = go.Figure()
    styles = _line_styles(focus, colors)
    others = [d for d in df["Driver"].unique() if d not in styles]
    for driver in others + list(styles):  # focus drivers drawn last, on top
        d = df[df["Driver"] == driver].sort_values("LapNumber")
        if d.empty:
            continue
        is_focus = driver in styles
        fig.add_trace(
            go.Scatter(
                x=d["LapNumber"],
                y=d[y],
                mode="lines",
                name=driver,
                line=styles[driver] if is_focus else {"color": CONTEXT_GREY, "width": 1},
                showlegend=is_focus,
                hovertemplate=f"<b>{driver}</b><br>Lap %{{x}}<br>{hover}<extra></extra>",
            )
        )
        if is_focus:  # label the end of each focus line so identity isn't colour-only
            last = d.iloc[-1]
            fig.add_annotation(
                x=last["LapNumber"], y=last[y], text=driver, showarrow=False, xanchor="left", xshift=6,
                font=dict(size=11, color=styles[driver]["color"]),
            )
    return fig


def _spread_end_labels(fig: go.Figure, y_span: float, min_px: float = 15, height: int = HEIGHT) -> None:
    """Nudge apart end-of-line labels that would overlap (cars finishing a few tenths apart)."""
    step = y_span * min_px / (height - 80)  # data units per label, from the plot's height in pixels
    labels = sorted((a for a in fig.layout.annotations if a.xanchor == "left"), key=lambda a: (a.x, a.y))
    prev = None
    for a in labels:
        if prev is not None and a.x == prev.x and a.y - prev.y < step:
            a.y = prev.y + step
        prev = a


PERIOD_STYLE = {"Safety car": ("SC", "rgba(240,180,0,0.18)"), "VSC": ("VSC", "rgba(240,180,0,0.10)"), "Red flag": ("RED", "rgba(225,6,0,0.15)")}


def shade_periods(fig: go.Figure, periods, lap: int | None = None) -> go.Figure:
    """Shade safety car, VSC and red flag laps behind the lines.

    A period still running at `lap` (the right-hand end of the lines) gets no label: it would sit on
    the drivers' end-of-line labels, and the status strip and tower banner already say it.
    """
    for status, first, last in periods:
        label, color = PERIOD_STYLE[status]
        fig.add_vrect(
            x0=first - 0.5, x1=last + 0.5, fillcolor=color, line_width=0, layer="below",
            annotation_text="" if lap is not None and last >= lap - 1 else label,
            annotation_position="top left", annotation_font_size=10,
        )
    return fig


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


def _minutes(seconds: float, decimals: int = 3) -> str:
    """98.5 -> "1:38.500" (or "1:38.5" with one decimal)."""
    if pd.isna(seconds):
        return ""
    minutes, rest = divmod(round(float(seconds), decimals), 60)  # round first: 59.95 is 1:00.0, not 0:60.0
    return f"{int(minutes)}:{rest:0{3 + decimals}.{decimals}f}"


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


def quickest_stops(stops: pd.DataFrame, colors: dict[str, str], column: str, top: int = 10) -> go.Figure:
    """The quickest stops so far as team-coloured bars, quickest on top. `column` is Stationary or LaneTime."""
    best = stops.dropna(subset=[column]).sort_values([column, "Lap"]).head(top).iloc[::-1]
    labels = best["Driver"] + " · L" + best["Lap"].astype(str)
    fig = go.Figure(
        go.Bar(
            x=best[column],
            y=labels,
            orientation="h",
            marker=dict(color=[colors.get(d, "#999999") for d in best["Driver"]]),
            text=best[column].map(lambda v: f"{v:.1f} s"),
            textposition="outside",
            cliponaxis=False,
            customdata=best[["From", "To"]].fillna("?").apply(lambda c: c.str.title()),
            hovertemplate="<b>%{y}</b><br>%{x:.1f} s<br>%{customdata[0]} → %{customdata[1]}<extra></extra>",
            showlegend=False,
        )
    )
    return _bar_layout(fig, len(best), "Stationary (s)" if column == "Stationary" else "Pit entry to exit (s)",
                       best[column])


def team_stop_times(stops: pd.DataFrame, colors: dict[str, str], teams: dict[str, str], column: str) -> go.Figure:
    """Each team's median stop so far (green-flag and neutralised alike), quickest on top."""
    s = stops.dropna(subset=[column]).assign(Team=lambda d: d["Driver"].map(teams))
    by_team = s.groupby("Team").agg(Median=(column, "median"), Stops=(column, "size"), Driver=("Driver", "first"))
    by_team = by_team.sort_values("Median", ascending=False)
    fig = go.Figure(
        go.Bar(
            x=by_team["Median"],
            y=by_team.index,
            orientation="h",
            marker=dict(color=[colors.get(d, "#999999") for d in by_team["Driver"]]),
            text=by_team["Median"].map(lambda v: f"{v:.1f} s"),
            textposition="outside",
            cliponaxis=False,
            customdata=by_team[["Stops"]],
            hovertemplate="<b>%{y}</b><br>median %{x:.1f} s over %{customdata[0]} stops<extra></extra>",
            showlegend=False,
        )
    )
    return _bar_layout(fig, len(by_team), "Median stationary (s)" if column == "Stationary" else
                       "Median pit entry to exit (s)", by_team["Median"])


def _bar_layout(fig: go.Figure, n: int, title: str, values: pd.Series) -> go.Figure:
    fig.update_layout(height=max(200, 30 * n + 70), margin=dict(l=10, r=50, t=10, b=10), bargap=0.32)
    plotstyle.apply(fig)
    if len(values):
        fig.update_xaxes(range=[0, float(values.max()) * 1.18])  # bars from zero; room for the labels
    fig.update_xaxes(title=title, tickangle=0, nticks=4)
    fig.update_yaxes(title=None)
    return fig


def tyre_prior_chart() -> go.Figure:
    """A clearly labelled typical-wear reference, never a fabricated fit to an early stint."""
    from gridpulse.undercut.window import TYPICAL_DEG

    age = np.arange(31)
    fig = go.Figure()
    for compound, rate in TYPICAL_DEG.items():
        fig.add_trace(go.Scatter(x=age, y=age * rate, mode='lines', name=compound.title(),
                                line=dict(color=COMPOUND_COLORS[compound], width=2, dash='dash'),
                                hovertemplate=f'%{{x}} laps old<br>%{{y:.2f}} s typical wear loss'
                                              f'<extra>{compound.title()} · prior, not measured</extra>'))
    fig.update_layout(height=240, margin=dict(l=10, r=10, t=30, b=10), hovermode='x unified',
                      legend=dict(orientation='h', y=1.02, yanchor='bottom'))
    fig.update_xaxes(title='Tyre age (laps)')
    fig.update_yaxes(title='Typical wear loss (s)')
    return plotstyle.apply(fig)


def pit_window_chart(window: pd.DataFrame, lap: int, total_laps: int, best, actual: int | None = None,
                     stay_lost: float | None = None, *, show_ranges: bool = True) -> go.Figure:
    """Time lost against the best plan by the lap a car stops on, one line per compound it could fit."""
    fig = go.Figure()
    ranges = show_ranges and {'LostLow', 'LostHigh'} <= set(window.columns)
    for compound in [c for c in COMPOUND_ORDER if c in set(window["Compound"])]:
        w = window[window["Compound"] == compound]
        if ranges:
            color = COMPOUND_COLORS[compound].lstrip('#')
            rgb = ','.join(str(int(color[i:i + 2], 16)) for i in (0, 2, 4))
            for column, fill in (('LostLow', None), ('LostHigh', 'tonexty')):
                fig.add_trace(go.Scatter(
                    x=lap + w['LapsMore'], y=w[column], mode='lines', line=dict(width=0),
                    fill=fill, fillcolor=f'rgba({rgb},0.12)', hoverinfo='skip',
                    legendgroup=compound, showlegend=False, name=f'{compound.title()} model range',
                ))
        fig.add_trace(go.Scatter(
            x=lap + w["LapsMore"], y=w["Lost"], mode="lines", name=compound.title(),
            legendgroup=compound,
            line=dict(color=COMPOUND_COLORS[compound], width=2.5),
            customdata=w[['LostLow', 'LostHigh']].to_numpy() if ranges else None,
            hovertemplate="Stop at the end of lap %{x}<br>%{y:.1f} s vs selected reference"
                          + ("<br>90% model range: %{customdata[0]:.1f} to %{customdata[1]:.1f} s" if ranges else '')
                          + f"<extra>{compound.title()}</extra>",
        ))
    fig.add_vrect(x0=lap + best["From"] - 0.5, x1=lap + best["To"] + 0.5, line_width=0, layer="below",
                  fillcolor=COMPOUND_COLORS.get(best["Compound"], "#888888"), opacity=0.12,
                  annotation_text="within 1 s", annotation_position="top left", annotation_font_size=10,
                  annotation=dict(yshift=-8))
    if stay_lost is not None and stay_lost < 20:
        fig.add_hline(y=stay_lost, line=dict(color=CONTEXT_GREY, width=1.5, dash="dash"),
                      annotation_text="no more stops", annotation_position="top right", annotation_font_size=10)
    if actual is not None:
        fig.add_vline(x=actual, line=dict(color="#E10600", width=1.5, dash="dot"),
                      annotation_text=f"actual stop, lap {actual}", annotation_position="bottom right",
                      annotation_font=dict(size=10, color="#E10600"))
    top = min(15.0, float(window["Lost"].max())) if len(window) else 10.0
    fig.update_layout(height=320, margin=dict(l=10, r=20, t=38, b=10), hovermode="x unified",
                      legend=dict(orientation="h", yanchor="bottom", y=1.03, x=0))
    plotstyle.apply(fig)
    fig.update_xaxes(title="Stop at the end of lap", range=[lap + 0.5, total_laps + 0.5])
    bottom = min(-0.3, max(-5.0, float(window['LostLow'].min()))) if ranges else -0.3
    fig.update_yaxes(title="Time vs reference (s)", range=[bottom, max(top, 3.0)], zeroline=True,
                     zerolinecolor=plotstyle.AXIS)
    return fig


def undercut_radar_chart(pairs: pd.DataFrame, names: dict[str, str]) -> go.Figure:
    """Current adjacent-car scenarios. Positive means the first stopper would be ahead."""
    fig = go.Figure()
    colors = {'Model edge': '#16A34A', 'Uncertain': '#D99A00', 'No edge': '#8C8C8C',
              'Prior-led': '#6C86B8', 'Learning': '#8C8C8C', 'Range unavailable': '#8C8C8C'}
    for status, group in pairs.groupby('Status', sort=False):
        ranged = group.Low.notna().all()
        custom = [[r.Chaser, r.Ahead, r.Gap, r.Gain, r.Low, r.High,
                   names.get(r.Chaser, r.Chaser), names.get(r.Ahead, r.Ahead),
                   r.ChaserSamples, r.AheadSamples] for r in group.itertuples()]
        fig.add_trace(go.Scatter(
            x=group.Margin, y=group.Chaser + ' → ' + group.Ahead, mode='markers', name=status,
            marker=dict(size=12, color=colors[status], symbol='diamond' if status == 'Model edge' else 'circle'),
            error_x=dict(type='data', symmetric=False, array=group.High - group.Margin,
                         arrayminus=group.Margin - group.Low, thickness=1.5, width=4),
            customdata=custom,
            hovertemplate=('<b>%{customdata[6]} → %{customdata[7]}</b><br>Gap now: %{customdata[2]:.2f} s'
                           '<br>Scenario gain: %{customdata[3]:.2f} s<br>First stopper ahead: %{x:+.2f} s'
                           + ('<br>90% model range: %{customdata[4]:+.2f} to %{customdata[5]:+.2f} s' if ranged
                              else '<br>Model range unavailable')
                           +
                           '<br>Clean laps: %{customdata[8]} / %{customdata[9]}<extra>' + status + '</extra>'),
        ))
    fig.add_vline(x=0, line=dict(color=plotstyle.AXIS, width=1, dash='dot'))
    fig.update_layout(height=max(190, min(460, 100 + 32 * len(pairs))), margin=dict(l=10, r=15, t=35, b=10),
                      legend=dict(orientation='h', yanchor='bottom', y=1.02, x=0), clickmode='event+select')
    plotstyle.apply(fig)
    fig.update_xaxes(title='First stopper ahead after the response (s)')
    fig.update_yaxes(categoryorder='array', categoryarray=(pairs.Chaser + ' → ' + pairs.Ahead).tolist(),
                     autorange='reversed', showgrid=False)
    return fig


def sector_gaps_chart(ideal: pd.DataFrame, order: list[str], dark: bool = True) -> go.Figure:
    """Each driver's best S1, S2 and S3 against the fastest of the session, as a heat map (redder: slower).

    Opaque colours for the page's theme, so plotly can pick readable text for each cell.
    """
    rows = ideal.set_index("Driver").reindex([d for d in order if d in set(ideal["Driver"])])
    sectors = rows[["S1", "S2", "S3"]]
    gaps = sectors - ideal[["S1", "S2", "S3"]].min()
    text = pd.DataFrame(index=gaps.index, columns=gaps.columns, dtype=object)
    hover = pd.DataFrame(index=gaps.index, columns=gaps.columns, dtype=object)
    for col in gaps.columns:
        for drv in gaps.index:
            g, s = gaps.at[drv, col], sectors.at[drv, col]
            if pd.isna(g) or pd.isna(s):
                text.at[drv, col] = ""
                hover.at[drv, col] = ""
            elif g == 0:
                text.at[drv, col] = f"fastest<br>{s:.3f}"
                hover.at[drv, col] = f"{s:.3f} s (fastest)"
            else:
                text.at[drv, col] = f"+{g:.3f}"
                hover.at[drv, col] = f"{s:.3f} s (+{g:.3f})"
    fig = go.Figure(go.Heatmap(
        z=gaps.to_numpy(), x=["Sector 1", "Sector 2", "Sector 3"], y=gaps.index,
        text=text.to_numpy(), customdata=hover.to_numpy(),
        texttemplate="%{text}", textfont=dict(size=10.5),
        colorscale=(
            [[0, "#7C3AED"], [0.0001, "#132620"], [0.18, "#1B2532"], [0.55, "#5B3418"], [1, "#C81E14"]]
            if dark else
            [[0, "#A855F7"], [0.0001, "#ECFDF5"], [0.18, "#F1F5F9"], [0.55, "#FEF3C7"], [1, "#E5483F"]]
        ),
        zmin=0, zmax=max(float(np.nanmax(gaps.to_numpy())) if gaps.size else 0.5, 0.3), showscale=False,
        hovertemplate="<b>%{y}</b> %{x}<br>%{customdata}<extra></extra>", xgap=3, ygap=3,
    ))
    fig.update_layout(height=max(260, 38 * len(gaps) + 80), margin=dict(l=10, r=10, t=10, b=10))
    plotstyle.apply(fig)
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(side="top", showgrid=False)
    return fig


def quali_evolution_chart(laps: pd.DataFrame, colors: dict[str, str], highlight: list[str], *,
                          full_range: bool = False, phase_windows: list[dict] | None = None,
                          sprint: bool = False, weather: pd.DataFrame | None = None) -> go.Figure:
    """Every valid push lap through the session; the highlighted drivers in team colours."""
    valid = laps[~laps["Deleted"]].dropna(subset=["LapTime", "Minute"])
    valid = valid[valid["LapTime"] < 1.07 * valid["LapTime"].min()] if not valid.empty else valid
    valid = valid.copy()
    def lap_hover(row):
        part = row.get("Part")
        number = row.get("LapNumber")
        return (f"{row.Driver} · {part if pd.notna(part) else 'Stage unavailable'} · "
                f"{f'L{int(number)}' if pd.notna(number) else 'Lap unavailable'} · {_minutes(row.LapTime)}")
    valid["Hover"] = valid.apply(lap_hover, axis=1) if not valid.empty else pd.Series(dtype=str)
    fig = go.Figure()
    others = valid[~valid["Driver"].isin(highlight)]
    fig.add_trace(go.Scatter(x=others["Minute"], y=others["LapTime"], mode="markers", name="Others",
                             marker=dict(size=6, color=CONTEXT_GREY), customdata=others[["Driver"]], text=others["Hover"],
                             hovertemplate="<b>%{text}</b><extra></extra>"))
    seen = set()
    for driver in highlight:
        d = valid[valid["Driver"] == driver]
        if d.empty:
            continue
        base_color = colors.get(driver, "#999")
        is_mate = base_color in seen
        color = teammate_color(base_color) if is_mate else base_color
        symbol = "diamond" if is_mate else "circle"
        seen.add(base_color)
        fig.add_trace(go.Scatter(x=d["Minute"], y=d["LapTime"], mode="markers+lines", name=driver,
                                 line=dict(color=color, width=1, dash="dot"),
                                 marker=dict(size=9, color=color, symbol=symbol), text=d["Hover"],
                                 hovertemplate="<b>%{text}</b><extra></extra>"))
    seen_parts = set()
    for window in phase_windows or []:
        part = window["part"]
        fig.add_vrect(x0=window["start"], x1=window["end"], line_width=0,
                      fillcolor={"Q1": "rgba(59,130,246,0.07)", "Q2": "rgba(168,85,247,0.08)",
                                 "Q3": "rgba(225,6,0,0.07)"}.get(part, "rgba(128,128,128,0.06)"), layer="below")
        if part not in seen_parts:
            stage_lbl = f"S{part}" if sprint and part.startswith("Q") else part
            fig.add_annotation(x=(window["start"]+window["end"])/2, y=1.015, yref="paper", text=stage_lbl,
                               showarrow=False, yanchor="bottom", font=dict(size=10, color="rgba(120,120,120,0.9)"))
            seen_parts.add(part)
    if weather is not None and not weather.empty and "Minute" in weather and "Rainfall" in weather:
        wet = weather[weather["Rainfall"].fillna(False).astype(bool)].sort_values("Minute")
        if not wet.empty:
            mins = wet["Minute"].to_numpy(dtype=float)
            run_s = run_e = mins[0]
            rain_spans = []
            for m in mins[1:]:
                if m - run_e <= 2.5:
                    run_e = m
                else:
                    rain_spans.append((run_s, run_e + 1.0))
                    run_s = run_e = m
            rain_spans.append((run_s, run_e + 1.0))
            for x0, x1 in rain_spans:
                fig.add_vrect(x0=x0, x1=x1, fillcolor="rgba(56,189,248,0.14)", line_width=0, layer="below")
            fig.add_annotation(x=rain_spans[0][0], y=0.02, yref="paper", text="Rain", showarrow=False,
                               xanchor="left", yanchor="bottom", font=dict(size=9.5, color="#38BDF8"))
    fig.update_layout(height=380, margin=dict(l=10, r=10, t=75, b=45),
                      legend=dict(orientation="h", yanchor="bottom", y=1.16, x=0, entrywidth=100))
    plotstyle.apply(fig)
    fig.update_xaxes(title="Minutes into the session")
    if not valid.empty:
        lo = float(valid["LapTime"].min())
        hi = float(valid["LapTime"].max() if full_range or len(valid) < 20 else valid["LapTime"].quantile(0.9))
        hi = max(lo + 1.0, hi)
        ticks = np.arange(np.floor(lo * 2) / 2, hi + 0.5, 0.5 if hi - lo < 4 else 1.0)
        fig.update_yaxes(title=None, range=[hi + 0.15, lo - 0.15], tickvals=ticks, ticktext=[_minutes(t, 1) for t in ticks])
    return fig


def quali_progression_chart(results: pd.DataFrame, colors: dict[str, str], highlight: list[str], *,
                            sprint: bool = False) -> go.Figure:
    """Each driver's qualifying pace progression across Q1/Q2/Q3 (or SQ1/SQ2/SQ3) with knockout cutoffs."""
    parts = ("Q1", "Q2", "Q3")
    labels = {p: (f"S{p}" if sprint else p) for p in parts}
    fig = go.Figure()
    rows = results.dropna(subset=["Driver"]).set_index("Driver")
    others = [d for d in rows.index if d not in highlight]
    seen = set()
    all_times = []
    for driver in [*others, *[d for d in highlight if d in rows.index]]:
        row = rows.loc[driver]
        raw_xs = [p for p in parts if p in row and pd.notna(row[p])]
        ys = [float(row[p]) for p in raw_xs]
        if not ys:
            continue
        xs = [labels[p] for p in raw_xs]
        all_times.extend(ys)
        is_hi = driver in highlight
        base_color = colors.get(driver, "#999")
        is_mate = is_hi and base_color in seen
        color = teammate_color(base_color) if is_mate else base_color
        dash = "dash" if is_mate else "solid"
        if is_hi:
            seen.add(base_color)
        fig.add_trace(go.Scatter(
            x=xs, y=ys, mode="lines+markers", name=driver, showlegend=is_hi,
            line=dict(color=color if is_hi else CONTEXT_GREY, width=2.4 if is_hi else 1.0, dash=dash),
            marker=dict(size=8 if is_hi else 5, color=color if is_hi else CONTEXT_GREY,
                        symbol="diamond" if dash == "dash" else "circle"),
            text=[_minutes(v) for v in ys],
            hovertemplate=f"<b>{driver}</b> %{{x}}<br>%{{text}}<extra></extra>",
        ))
    for part, mask in (("Q1", rows["Out"].isin(["Q2", ""])), ("Q2", rows["Out"] == "")):
        cut = rows.loc[mask, part].max() if part in rows else np.nan
        if pd.notna(cut):
            fig.add_hline(y=float(cut), line=dict(color="rgba(168,85,247,0.45)", width=1.1, dash="dot"))
            fig.add_annotation(x=1, xref="paper", y=float(cut), text=f"{labels[part]} cut {_minutes(float(cut))}",
                               showarrow=False, xanchor="right", yanchor="bottom",
                               font=dict(size=10, color="#A855F7"))
    fig.update_layout(height=380, margin=dict(l=10, r=10, t=75, b=45), hovermode="closest",
                      legend=dict(orientation="h", yanchor="bottom", y=1.16, x=0, entrywidth=100))
    plotstyle.apply(fig)
    fig.update_xaxes(title=None, type="category", categoryorder="array", categoryarray=[labels[p] for p in parts])
    if all_times:
        lo, hi = min(all_times), max(all_times)
        ticks = np.arange(np.floor(lo * 2) / 2, hi + 0.5, 0.5 if hi - lo < 4 else 1.0)
        fig.update_yaxes(title=None, autorange="reversed", tickvals=ticks, ticktext=[_minutes(t, 1) for t in ticks])
    return fig


def _round_ticks(values) -> list:
    items = list(values)
    if len(items) <= 10:
        return items
    indices = sorted(set(np.linspace(0, len(items) - 1, 5 if len(items) > 16 else 6).round().astype(int)))
    return [items[i] for i in indices]


_teammate_color = teammate_color


def team_results_chart(results: pd.DataFrame, rounds: pd.DataFrame, drivers: list[str], color: str,
                       *, team: str | None = None) -> go.Figure:
    """Teammate race-by-race finishing positions with per-round H2H stems, podium/points zones,
    Sprint markers, and clean non-colliding DNF indicators."""
    names = dict(zip(rounds["Round"], rounds["Location"]))
    all_rounds = sorted(rounds["Round"].astype(int).tolist())
    sprint_rounds = set(rounds.loc[rounds["Sprint"], "Round"].astype(int)) if "Sprint" in rounds else set()
    if "Kind" in results:
        sprint_rounds |= set(results.loc[results["Kind"] == "S", "Round"].astype(int))
    gp = results[(results["Kind"] == "R") & results["Driver"].isin(drivers)]
    sp = results[(results["Kind"] == "S") & results["Driver"].isin(drivers)] if "Kind" in results else pd.DataFrame()
    max_pos = int(gp["Position"].max()) if not gp.empty and gp["Position"].notna().any() else 20
    floor = max(min(max_pos + 3, 22), 14)
    fig = go.Figure()

    # Restrained editorial bands: Podium (P1–P3), Points (P4–P10), and separated DNF rail.
    fig.add_hrect(y0=0.35, y1=3.5, fillcolor="rgba(232,185,49,0.065)", line_width=0, layer="below")
    fig.add_hrect(y0=3.5, y1=10.5, fillcolor="rgba(128,128,128,0.035)", line_width=0, layer="below")
    fig.add_hline(y=3.5, line=dict(color="rgba(232,185,49,0.22)", width=1, dash="dot"))
    fig.add_hline(y=10.5, line=dict(color="rgba(150,150,150,0.34)", width=1, dash="dot"))
    fig.add_hline(y=floor - 1.15, line=dict(color="rgba(150,150,150,0.20)", width=1))
    fig.add_annotation(x=1, xref="paper", y=3.45, text="Podium", showarrow=False,
                       xanchor="right", yanchor="bottom", font=dict(size=9, color="rgba(232,185,49,0.72)"))
    fig.add_annotation(x=1, xref="paper", y=10.45, text="Points (P10)", showarrow=False,
                       xanchor="right", yanchor="bottom", font=dict(size=9, color=CONTEXT_GREY))

    palette = [color, _teammate_color(color, team)]
    per_driver = {}
    for driver in drivers:
        d = gp[gp["Driver"] == driver].drop_duplicates("Round").set_index("Round")
        per_driver[driver] = d

    # Per-round vertical H2H stems connecting teammates (tinted by whichever driver finished ahead).
    if len(drivers) >= 2:
        d0, d1 = per_driver[drivers[0]], per_driver[drivers[1]]
        stem_x0, stem_y0, stem_x1, stem_y1 = [], [], [], []
        for rnd in all_rounds:
            if rnd not in d0.index or rnd not in d1.index:
                continue
            r0, r1 = d0.loc[rnd], d1.loc[rnd]
            if not (r0["Classified"] and pd.notna(r0["Position"]) and r1["Classified"] and pd.notna(r1["Position"])):
                continue
            p0, p1 = float(r0["Position"]), float(r1["Position"])
            if p0 <= p1:
                stem_x0 += [rnd, rnd, None]
                stem_y0 += [p0, p1, None]
            else:
                stem_x1 += [rnd, rnd, None]
                stem_y1 += [p0, p1, None]
        for sx, sy, col in ((stem_x0, stem_y0, palette[0]), (stem_x1, stem_y1, palette[1])):
            if sx:
                fig.add_trace(go.Scatter(
                    x=sx, y=sy, mode="lines", showlegend=False, hoverinfo="skip",
                    line=dict(color=col, width=4), opacity=0.26,
                ))

    # Track double-DNF rounds so retirement markers only spread horizontally when both cars DNF together.
    dnf_counts: dict[int, int] = {}
    for driver in drivers:
        d = per_driver[driver]
        for rnd, row_d in d.iterrows():
            if not row_d["Classified"] or pd.isna(row_d["Position"]):
                dnf_counts[int(rnd)] = dnf_counts.get(int(rnd), 0) + 1

    for i, driver in enumerate(drivers):
        d = per_driver[driver]
        if d.empty:
            continue
        sp_d = sp[sp["Driver"] == driver].drop_duplicates("Round").set_index("Round") if not sp.empty else pd.DataFrame()
        drv_color = palette[i % len(palette)]
        xs, ys, hovers, m_line_colors, m_line_widths = [], [], [], [], []
        for rnd in all_rounds:
            xs.append(rnd)
            loc = names.get(rnd, f"R{rnd}")
            if rnd in d.index and d.loc[rnd, "Classified"] and pd.notna(d.loc[rnd, "Position"]):
                pos = int(d.loc[rnd, "Position"])
                ys.append(float(pos))
                grid = d.loc[rnd, "Grid"] if "Grid" in d.columns else np.nan
                grid_txt = f" (from P{int(grid)})" if pd.notna(grid) and grid > 0 else ""
                sp_txt = ""
                if rnd in sprint_rounds and not sp_d.empty and rnd in sp_d.index:
                    sr = sp_d.loc[rnd]
                    sp_pos = f"P{int(sr['Position'])}" if sr["Classified"] and pd.notna(sr["Position"]) else "DNF"
                    sp_txt = f" · Sprint {sp_pos}"
                hovers.append(f"R{rnd} {loc} · P{pos}{grid_txt}{sp_txt}")
                is_win = pos == 1
                m_line_colors.append("#E8B931" if is_win else ("#11151C" if i == 0 else drv_color))
                m_line_widths.append(2.2 if is_win else (1.4 if i == 0 else 2.0))
            else:
                ys.append(None)
                hovers.append("")
                m_line_colors.append("#11151C")
                m_line_widths.append(1.4)
        fig.add_trace(go.Scatter(
            x=xs, y=ys, mode="lines+markers", name=driver, connectgaps=False,
            line=dict(color=drv_color, width=2.2 if i == 0 else 1.6, dash="solid" if i == 0 else "dot"),
            marker=dict(
                size=9 if i == 0 else 8,
                color=drv_color if i == 0 else "#11151C",
                symbol="circle" if i == 0 else "diamond",
                line=dict(width=m_line_widths, color=m_line_colors),
            ),
            customdata=hovers,
            hovertemplate=f"<b>{driver}</b> · %{{customdata}}<extra></extra>",
        ))
        out = gp[(gp["Driver"] == driver) & (~gp["Classified"] | gp["Position"].isna())].sort_values("Round")
        if not out.empty:
            out_xs = [
                float(r) + ((-0.22 if i == 0 else 0.22) if dnf_counts.get(int(r), 0) > 1 else 0.0)
                for r in out["Round"]
            ]
            fig.add_trace(go.Scatter(
                x=out_xs, y=[floor] * len(out), mode="markers", showlegend=False,
                marker=dict(size=8, color=drv_color, symbol="x-thin-open", line=dict(width=2.1, color=drv_color)),
                customdata=[[int(r), names.get(int(r), ""), s] for r, s in zip(out["Round"], out["Status"])],
                hovertemplate=f"<b>{driver}</b> · R%{{customdata[0]}} %{{customdata[1]}}<br>%{{customdata[2]}}<extra></extra>",
            ))

    for r in sorted(sprint_rounds):
        if r in all_rounds:
            fig.add_annotation(
                x=r, y=0.32, text="S", showarrow=False, yanchor="bottom",
                font=dict(size=8.5, color="#F5B700", family="Titillium Web, sans-serif"),
            )

    fig.update_layout(height=350, margin=dict(l=10, r=10, t=34, b=10), hovermode="x unified",
                      legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0))
    plotstyle.apply(fig)
    ticks = [t for t in (1, 3, 5, 10, 15, 20) if t <= floor - 2]
    fig.update_yaxes(title=None, autorange=False, range=[floor + 0.9, 0.05], tickvals=ticks + [floor],
                     ticktext=[f"P{t}" for t in ticks] + ["DNF"])
    shown_r = _round_ticks(rounds["Round"])
    fig.update_xaxes(title=None, tickvals=shown_r, ticktext=[f"R{r}" for r in shown_r], tickangle=0,
                     range=[0.35, rounds["Round"].max() + 0.65] if len(rounds) else None)
    return fig


def _fmt_pts(value: float) -> str:
    return f"{value:.0f}" if abs(value - round(value)) < 1e-6 else f"{value:g}"


def _pos_label(row) -> str:
    if row is None:
        return ""
    if bool(row.get("Dsq", False)):
        return "DSQ"
    if not bool(row.get("Classified", True)) or pd.isna(row.get("Position")):
        return "DNF"
    return f"P{int(row['Position'])}"


def team_points_by_round_chart(results: pd.DataFrame, rounds: pd.DataFrame, drivers: list[str], color: str,
                               *, team: str | None = None) -> go.Figure:
    """Stacked points scored per Grand Prix weekend (GP + Sprint) by each driver of the team."""
    names = dict(zip(rounds["Round"], rounds["Location"]))
    all_rounds = sorted(rounds["Round"].astype(int).tolist())
    sprint_rounds = set(rounds.loc[rounds["Sprint"], "Round"].astype(int)) if "Sprint" in rounds else set()
    if "Kind" in results:
        sprint_rounds |= set(results.loc[results["Kind"] == "S", "Round"].astype(int))
    sub = results[results["Driver"].isin(drivers)]
    palette = [color, _teammate_color(color, team)]
    fig = go.Figure()
    totals = {r: 0.0 for r in all_rounds}
    for i, driver in enumerate(drivers):
        dsub = sub[sub["Driver"] == driver]
        gp_rows = dsub[dsub["Kind"] == "R"].drop_duplicates("Round").set_index("Round") if "Kind" in dsub else dsub.drop_duplicates("Round").set_index("Round")
        sp_rows = dsub[dsub["Kind"] == "S"].drop_duplicates("Round").set_index("Round") if "Kind" in dsub else pd.DataFrame()
        ys, details = [], []
        for r in all_rounds:
            gp_row = gp_rows.loc[r] if r in gp_rows.index else None
            sp_row = sp_rows.loc[r] if not sp_rows.empty and r in sp_rows.index else None
            gp_p = float(gp_row["Points"]) if gp_row is not None and pd.notna(gp_row["Points"]) else 0.0
            sp_p = float(sp_row["Points"]) if sp_row is not None and pd.notna(sp_row["Points"]) else 0.0
            tot = gp_p + sp_p
            ys.append(tot)
            totals[r] += tot
            loc = names.get(r, f"R{r}")
            gp_pos = _pos_label(gp_row)
            sp_pos = _pos_label(sp_row)
            if r in sprint_rounds:
                gp_txt = f"GP {_fmt_pts(gp_p)}" + (f" ({gp_pos})" if gp_pos else "")
                sp_txt = f"Sprint {_fmt_pts(sp_p)}" + (f" ({sp_pos})" if sp_pos else "")
                details.append(f"R{r} {loc} · Sprint weekend<br>{_fmt_pts(tot)} pts ({gp_txt} + {sp_txt})")
            else:
                pos_txt = f" ({gp_pos})" if gp_pos else ""
                details.append(f"R{r} {loc}<br>{_fmt_pts(tot)} pts{pos_txt}")
        fig.add_trace(go.Bar(
            x=all_rounds, y=ys, name=driver,
            marker=dict(color=palette[i % len(palette)], line=dict(width=0)),
            customdata=details,
            hovertemplate=f"<b>{driver}</b> · %{{customdata}}<extra></extra>",
        ))
    max_total = max(totals.values(), default=0.0)
    for r in sorted(sprint_rounds):
        if r in totals:
            fig.add_annotation(
                x=r, y=totals[r] + max(1.4, max_total * 0.045), text="S",
                showarrow=False, font=dict(size=9, color="#F5B700", family="Titillium Web, sans-serif"),
            )
    fig.update_layout(barmode="stack", height=340, margin=dict(l=10, r=10, t=30, b=10), hovermode="x unified",
                      legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0))
    plotstyle.apply(fig)
    shown_r = _round_ticks(rounds["Round"])
    fig.update_yaxes(title="Weekend points", rangemode="tozero",
                     range=[0, max(10, max_total * 1.15)] if max_total else None)
    fig.update_xaxes(title=None, tickvals=shown_r, ticktext=[f"R{r}" for r in shown_r], tickangle=0)
    return fig


def _team_bars(table: pd.DataFrame, value: str, colors: dict[str, str], team: str, fmt: str, title: str) -> go.Figure:
    """Horizontal bars, first row of `table` on top, `team` in full colour and the rest faded (all in
    full colour when `team` is None)."""
    t = table.iloc[::-1]
    fig = go.Figure(go.Bar(
        x=t[value], y=t["Team"], orientation="h",
        marker=dict(color=[colors.get(x, "#888888") for x in t["Team"]],
                    opacity=[1.0 if team is None or x == team else 0.35 for x in t["Team"]]),
        text=[fmt.format(v) for v in t[value]], textposition="outside", cliponaxis=False,
        hovertemplate="<b>%{y}</b><br>" + fmt.replace("{:", "%{x:").replace("}", "}") + "<extra></extra>",
        showlegend=False,
    ))
    return _bar_layout(fig, len(t), title, t[value])


def constructors_chart(table: pd.DataFrame, colors: dict[str, str], team: str | None = None) -> go.Figure:
    """Constructors' points so far, this team in full colour."""
    return _team_bars(table, "Points", colors, team, "{:.0f}", "Points")


def pit_crews_chart(table: pd.DataFrame, colors: dict[str, str], team: str) -> go.Figure:
    """Every team's median stationary time this season, quickest on top, this team in full colour."""
    return _team_bars(table.sort_values("Median"), "Median", colors, team, "{:.2f} s", "Median time stood still (s)")


def driver_results_chart(rows: pd.DataFrame, color: str) -> go.Figure:
    """Grid slot to finishing position for every Grand Prix: a line up in green for places gained,
    down in red for places lost; a cross at the foot for a retirement."""
    floor = 23
    fig = go.Figure()
    for r in rows.itertuples():
        if pd.isna(r.Grid) or r.Grid <= 0 or not r.Classified or pd.isna(r.Position):
            continue
        gained = r.Grid - r.Position
        fig.add_trace(go.Scatter(x=[r.Round, r.Round], y=[r.Grid, r.Position], mode="lines", showlegend=False,
                                 hoverinfo="skip",
                                 line=dict(width=3, color="#16A34A" if gained > 0 else "#E10600" if gained < 0
                                           else CONTEXT_GREY)))
    grid = rows[rows["Grid"].notna() & (rows["Grid"] > 0)]
    fig.add_trace(go.Scatter(x=grid["Round"], y=grid["Grid"], mode="markers", name="Grid",
                             marker=dict(size=8, color="rgba(0,0,0,0)", line=dict(width=1.5, color=CONTEXT_GREY)),
                             customdata=grid[["Event"]], hovertemplate="%{customdata[0]}<br>started P%{y:.0f}<extra></extra>"))
    done = rows[rows["Classified"] & rows["Position"].notna()]
    fig.add_trace(go.Scatter(x=done["Round"], y=done["Position"], mode="markers", name="Finish",
                             marker=dict(size=10, color=color), customdata=done[["Event"]],
                             hovertemplate="%{customdata[0]}<br>finished P%{y:.0f}<extra></extra>"))
    out = rows[~rows["Classified"] | rows["Position"].isna()]
    fig.add_trace(go.Scatter(x=out["Round"], y=[floor] * len(out), mode="markers", name="Retired",
                             marker=dict(size=11, color=color, symbol="x"), customdata=out[["Event", "Status"]],
                             hovertemplate="%{customdata[0]}<br>%{customdata[1]}<extra></extra>"))
    fig.update_layout(height=340, margin=dict(l=10, r=10, t=30, b=10), hovermode="closest",
                      legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0))
    plotstyle.apply(fig)
    ticks = [1, 3, 5, 10, 15, 20]
    fig.update_yaxes(autorange=False, range=[floor + 0.8, 0.2], tickvals=ticks + [floor],
                     ticktext=[f"P{t}" for t in ticks] + ["DNF"], title=None)
    shown = _round_ticks(rows["Round"])
    fig.update_xaxes(title=None, tickvals=shown, ticktext=[f"R{r}" for r in shown], tickangle=0)
    return fig


def driver_points_by_round_chart(rows: pd.DataFrame, color: str, *, team: str | None = None) -> go.Figure:
    """Stacked Grand Prix + Sprint points scored per weekend for one driver."""
    has_split = "GpPoints" in rows and "SprintPoints" in rows
    gp_pts = rows["GpPoints"].astype(float) if has_split else rows["Points"].astype(float)
    sp_pts = rows["SprintPoints"].astype(float) if has_split else pd.Series(0.0, index=rows.index)
    has_sprint_col = rows["HasSprint"] if "HasSprint" in rows else sp_pts.gt(0)
    totals = (gp_pts + sp_pts).tolist()
    max_total = max(totals, default=0.0)
    fig = go.Figure()
    gp_details, sp_details = [], []
    for r, g, s, hs in zip(rows.itertuples(), gp_pts, sp_pts, has_sprint_col):
        pos = "DSQ" if getattr(r, "Dsq", False) else (
            "DNF" if not getattr(r, "Classified", True) or pd.isna(getattr(r, "Position", np.nan))
            else f"P{int(r.Position)}"
        )
        sp_pos = f"P{int(r.Sprint)}" if pd.notna(getattr(r, "Sprint", np.nan)) else ("DNF" if hs else "")
        gp_details.append(f"R{int(r.Round)} {r.Event}<br>Grand Prix: {_fmt_pts(g)} pts ({pos})")
        sp_details.append(
            f"Sprint: {_fmt_pts(s)} pts ({sp_pos}) · Weekend total: {_fmt_pts(g + s)} pts"
            if hs else f"No sprint · Weekend total: {_fmt_pts(g)} pts"
        )
    fig.add_trace(go.Bar(
        x=rows["Round"], y=gp_pts, name="Grand Prix", marker=dict(color=color),
        customdata=gp_details, hovertemplate="%{customdata}<extra></extra>",
    ))
    if sp_pts.gt(0).any() or has_sprint_col.any():
        sp_color = _teammate_color(color, team)
        fig.add_trace(go.Bar(
            x=rows["Round"], y=sp_pts, name="Sprint",
            marker=dict(color=sp_color, line=dict(width=1, color=color)),
            customdata=sp_details, hovertemplate="%{customdata}<extra></extra>",
        ))
        for rnd, tot, hs in zip(rows["Round"], totals, has_sprint_col):
            if hs:
                fig.add_annotation(
                    x=rnd, y=tot + max(1.0, max_total * 0.05), text="S",
                    showarrow=False, font=dict(size=9, color="#F5B700", family="Titillium Web, sans-serif"),
                )
    fig.update_layout(barmode="stack", height=340, margin=dict(l=10, r=10, t=30, b=10), hovermode="x unified",
                      showlegend=bool(sp_pts.gt(0).any() or has_sprint_col.any()),
                      legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0))
    plotstyle.apply(fig)
    shown = _round_ticks(rows["Round"])
    fig.update_yaxes(title="Weekend points", rangemode="tozero",
                     range=[0, max(10, max_total * 1.15)] if max_total else None)
    fig.update_xaxes(title=None, tickvals=shown, ticktext=[f"R{r}" for r in shown], tickangle=0)
    return fig


def points_progress_chart(progress: pd.DataFrame, lines: list[tuple[str, str, str]], rounds: pd.DataFrame,
                          legend: bool = True) -> go.Figure:
    """Cumulative points after each round. `lines`: (column, label, colour), drawn in order; a colour
    repeated (teammates) is dashed. Each line is named at its end, by its column with the legend or by
    its label without one."""
    names = dict(zip(rounds["Round"], rounds["Location"]))
    sprint_rounds = set(rounds.loc[rounds["Sprint"], "Round"].astype(int)) if "Sprint" in rounds else set()
    fig = go.Figure()
    seen = set()
    for column, label, color in lines:
        if column not in progress:
            continue
        is_repeat = color in seen
        stroke = teammate_color(color) if is_repeat else color
        dash = "dash" if is_repeat else "solid"
        seen.add(color)
        y = progress[column]
        custom = [names.get(r, "") + (" · Sprint weekend" if int(r) in sprint_rounds else "") for r in progress.index]
        fig.add_trace(go.Scatter(x=progress.index, y=y, mode="lines", name=label,
                                 line=dict(color=stroke, width=2.5, dash=dash),
                                 customdata=custom,
                                 hovertemplate=f"<b>{label}</b> after %{{customdata}}<br>%{{y:.0f}} pts<extra></extra>"))
        fig.add_annotation(x=progress.index[-1], y=y.iloc[-1], text=column if legend else label, showarrow=False,
                           xanchor="left", xshift=6, font=dict(size=11, color=stroke))
    top = max((progress[c].max() for c, _, _ in lines if c in progress), default=0)
    _spread_end_labels(fig, max(top, 1), height=340)
    longest = max((len(c if legend else label) for c, label, _ in lines), default=3)
    fig.update_layout(height=340, margin=dict(l=10, r=max(48, 7 * longest + 14), t=30 if legend else 10, b=10),
                      hovermode="x unified", showlegend=legend, legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0))
    plotstyle.apply(fig)
    shown_idx = _round_ticks(progress.index)
    fig.update_xaxes(title=None, tickvals=shown_idx, ticktext=[f"R{r}" for r in shown_idx], tickangle=0)
    fig.update_yaxes(title="Points", rangemode="tozero")
    return fig


def _minute_ticks(values: pd.Series) -> dict:
    """Y-axis ticks in m:ss for lap times in seconds: whole seconds, about five of them."""
    lo, hi = float(values.min()), float(values.max())
    step = max(1, int(np.ceil((hi - lo) / 5)))
    ticks = np.arange(np.floor(lo) - step, np.ceil(hi) + 2 * step, step)
    return dict(tickvals=ticks, ticktext=[f"{int(t // 60)}:{int(t % 60):02d}" for t in ticks])


def circuit_laps_chart(years: pd.DataFrame) -> go.Figure:
    """Pole and the race's fastest lap at one circuit, year by year."""
    fig = go.Figure()
    shown = []
    for column, driver, name, color in (("PoleTime", "Pole", "Pole", "#A855F7"),
                                        ("FastestTime", "Fastest", "Fastest race lap", "#F5B700")):
        y = years[column]
        if y.isna().all():
            continue
        shown.append(y.dropna())
        fig.add_trace(go.Scatter(
            x=years["Year"].astype(str), y=y, mode="lines+markers+text", name=name,
            line=dict(color=color, width=2.5), marker=dict(size=9, color=color),
            text=[f"{_minutes(v)} {d}" if pd.notna(v) else "" for v, d in zip(y, years[driver])],
            textposition="top center", textfont=dict(size=10), cliponaxis=False,
            hovertemplate="%{x}: %{text}<extra>" + name + "</extra>",
        ))
    fig.update_layout(height=320, margin=dict(l=10, r=40, t=30, b=10),
                      legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0))
    plotstyle.apply(fig)
    fig.update_xaxes(title=None, type="category", range=[-0.6, len(years) - 0.4])  # room for the end labels
    if shown:
        fig.update_yaxes(title="Lap time", **_minute_ticks(pd.concat(shown)))
    return fig


STOP_BANDS = [(0, "No stop", "#9CA3AF"), (1, "1 stop", "#22C55E"), (2, "2 stops", "#F5B700"), (3, "3 or more", "#E10600")]


def circuit_stops_chart(years: pd.DataFrame) -> go.Figure:
    """How many times the finishers stopped at one circuit, a bar per year."""
    fig = go.Figure()
    for stops, name, color in STOP_BANDS:
        counts = [sum(n for s, n in by.items() if (s >= stops if stops == 3 else s == stops)) for by in years["Stops"]]
        if not any(counts):
            continue
        fig.add_trace(go.Bar(
            y=years["Year"].astype(str), x=counts, orientation="h", name=name, marker_color=color,
            text=[c or "" for c in counts], textposition="inside", insidetextanchor="middle",
            hovertemplate="%{y}: %{x} finishers<extra>" + name + "</extra>",
        ))
    fig.update_layout(barmode="stack", height=max(170, 52 * len(years) + 90), margin=dict(l=10, r=10, t=30, b=10),
                      bargap=0.35, legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0, traceorder="normal"))
    plotstyle.apply(fig)
    fig.update_xaxes(title="Finishers")
    fig.update_yaxes(title=None, type="category", autorange="reversed")
    return fig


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
    fig.update_yaxes(title="Fuel-corrected lap time", **_minute_ticks(sub["Sec"]))
    return fig


def pit_window_strip_chart(tower: pd.DataFrame, focus: list[str], colors: dict[str, str],
                           losses: dict[str, float]) -> go.Figure:
    """Horizontal track-gap strip showing where focus drivers rejoin under Green / VSC / SC pit loss."""
    lead = tower[tower["GapSeconds"].notna() & ~tower["Out"]].copy()
    if "LapsDown" in lead:
        lead = lead[lead["LapsDown"] == 0]
    fig = go.Figure()
    if lead.empty or not losses:
        plotstyle.apply(fig)
        return fig
    # Field traffic line at y = 0
    fig.add_trace(go.Scatter(
        x=lead["GapSeconds"], y=[0.0] * len(lead), mode="markers+text", name="On-track field",
        marker=dict(size=9, color=[colors.get(d, "#888888") for d in lead["Driver"]],
                    line=dict(width=1, color="rgba(255,255,255,0.45)")),
        text=lead["Driver"], textposition="top center", textfont=dict(size=9.5),
        customdata=lead["Pos"],
        hovertemplate="<b>%{text}</b> (P%{customdata})<br>+%{x:.1f} s behind leader<extra></extra>",
        showlegend=False,
    ))
    focus_rows = [d for d in focus if d in set(lead["Driver"])]
    mode_styles = (("Green", "#E10600", "diamond"), ("VSC", "#F5B700", "circle"), ("SC", "#38BDF8", "square"))
    gap_map = dict(zip(lead["Driver"], lead["GapSeconds"]))
    for idx, drv in enumerate(focus_rows, start=1):
        g0 = float(gap_map[drv])
        y = -0.55 * idx
        col = colors.get(drv, "#888888")
        max_proj = max(g0 + loss for loss in losses.values())
        fig.add_trace(go.Scatter(
            x=[g0, max_proj], y=[y, y], mode="lines", showlegend=False, hoverinfo="skip",
            line=dict(color=col, width=1.8, dash="dot"), opacity=0.55,
        ))
        fig.add_trace(go.Scatter(
            x=[g0], y=[y], mode="markers+text", showlegend=False,
            marker=dict(size=8, color=col), text=[f"{drv} now"], textposition="middle left",
            textfont=dict(size=9.5, color=col),
            hovertemplate=f"<b>{drv}</b> now: +{g0:.1f} s<extra></extra>",
        ))
        for label, m_col, sym in mode_styles:
            if label not in losses:
                continue
            rejoin_gap = g0 + float(losses[label])
            rivals = lead[lead.Driver != drv].sort_values("GapSeconds")
            ahead = rivals[rivals.GapSeconds <= rejoin_gap]
            behind = rivals[rivals.GapSeconds > rejoin_gap]
            front = ahead.Driver.iloc[-1] if len(ahead) else "—"
            rear = behind.Driver.iloc[0] if len(behind) else "—"
            pack = 0
            previous = rejoin_gap
            for gap in reversed(ahead.GapSeconds.tolist()):
                if previous - gap > 1.0:
                    break
                pack += 1
                previous = gap
            fig.add_trace(go.Scatter(
                x=[rejoin_gap], y=[y], mode="markers", name=f"{label} pit (+{losses[label]:.1f}s)",
                showlegend=(idx == 1),
                marker=dict(size=9.5, color=m_col, symbol=sym, line=dict(width=1, color="#0f172a")),
                hovertemplate=(f"<b>{drv} · {label} · P{len(ahead) + 1}</b><br>+{rejoin_gap:.1f} s to leader"
                               f"<br>Ahead {front} · Behind {rear}<br>Cars ahead within successive 1 s gaps: {pack}<extra></extra>"),
            ))
    max_x = max([float(lead["GapSeconds"].max()),
                 *([float(gap_map[d]) + max(losses.values()) for d in focus_rows] if focus_rows else [10.0])])
    fig.update_layout(height=max(185, 115 + 38 * len(focus_rows)), margin=dict(l=14, r=14, t=30, b=10),
                      hovermode="closest", legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0))
    plotstyle.apply(fig)
    fig.update_xaxes(title="Seconds behind race leader (+s → further back on track)",
                     range=[-max(3.5, max_x * 0.09), max_x * 1.06])
    fig.update_yaxes(visible=False, range=[-0.55 * max(1, len(focus_rows)) - 0.4, 0.58])
    return fig


def quali_execution_chart(ideal: pd.DataFrame, colors: dict[str, str], order: list[str]) -> go.Figure:
    """Compare each driver's observed best lap with their best-sector sum."""
    rows = ideal[ideal.Driver.isin(order)].dropna(subset=["Best", "Ideal", "LeftOnTable"])
    rows = rows[(rows.Ideal > 0) & (rows.LeftOnTable >= -0.002)]
    fig = go.Figure()
    if not rows.empty:
        low, high = min(rows.Ideal.min(), rows.Best.min()), max(rows.Ideal.max(), rows.Best.max())
        fig.add_shape(type="line", x0=low, y0=low, x1=high, y1=high, line=dict(color=CONTEXT_GREY, dash="dot"))
        fig.add_scatter(x=rows.Ideal, y=rows.Best, text=rows.Driver, mode="markers+text", textposition="top center",
                        marker=dict(size=9, color=[colors.get(d, CONTEXT_GREY) for d in rows.Driver]),
                        customdata=rows.LeftOnTable, showlegend=False,
                        hovertemplate="%{text}<br>Ideal %{x:.3f} s · Actual %{y:.3f} s<br>Difference %{customdata:+.3f} s<extra></extra>")
    plotstyle.apply(fig)
    fig.update_layout(height=340, margin=dict(l=14, r=14, t=24, b=10))
    fig.update_xaxes(title="Ideal lap (s)")
    fig.update_yaxes(title="Actual best lap (s)", scaleanchor="x", scaleratio=1)
    return fig


def saturday_sunday_quadrant_chart(df: pd.DataFrame, colors: dict[str, str]) -> go.Figure:
    """4-quadrant engineer diagnostic: median qualifying gap to teammate vs average race places gained."""
    fig = go.Figure()
    if df.empty:
        plotstyle.apply(fig)
        return fig
    fig.add_vline(x=0, line=dict(color="rgba(150,150,150,0.38)", width=1, dash="dot"))
    fig.add_hline(y=0, line=dict(color="rgba(150,150,150,0.38)", width=1, dash="dot"))
    seen_teams: set[str] = set()
    for r in df.sort_values("Points", ascending=False).itertuples():
        base = colors.get(r.Team, "#888888")
        col = teammate_color(base, r.Team) if r.Team in seen_teams else base
        sym = "diamond" if r.Team in seen_teams else "circle"
        seen_teams.add(r.Team)
        fig.add_trace(go.Scatter(
            x=[r.QualiGap], y=[r.Gained], mode="markers+text", name=r.Driver, showlegend=False,
            marker=dict(size=8 + 8 * r.FinishRate, color=col, symbol=sym, line=dict(width=1.2, color="#0f172a")),
            text=[r.Driver], textposition="top center", textfont=dict(size=9.5),
            hovertemplate=(f"<b>{html.escape(str(r.FullName))}</b> ({html.escape(str(r.Team))})<br>"
                           f"Quali vs teammate: {r.QualiGap:+.3f} s<br>"
                           f"Avg Sunday places: {r.Gained:+.2f}<br>Classified: {r.FinishRate:.0%} of {r.Races} starts<extra></extra>"),
        ))
    max_x = max(0.35, float(df["QualiGap"].abs().max()) * 1.22)
    max_y = max(1.5, float(df["Gained"].abs().max()) * 1.25)
    for txt, ax, ay, xanc, yanc in (
        ("Quicker Sat · Gains Sun", -max_x * 0.96, max_y * 0.94, "left", "top"),
        ("Slower Sat · Sunday Climber", max_x * 0.96, max_y * 0.94, "right", "top"),
        ("Quali Specialist", -max_x * 0.96, -max_y * 0.94, "left", "bottom"),
        ("Behind Sat & Losses Sun", max_x * 0.96, -max_y * 0.94, "right", "bottom"),
    ):
        fig.add_annotation(x=ax, y=ay, text=txt, showarrow=False, xanchor=xanc, yanchor=yanc,
                           font=dict(size=9, color=CONTEXT_GREY))
    fig.update_layout(height=360, margin=dict(l=10, r=14, t=16, b=10), hovermode="closest")
    plotstyle.apply(fig)
    # Reverse X so negative (quicker in qualifying) sits on the left/front or keep conventional?
    # Quicker on left (-s) with clear axis title makes left-top the double-positive corner.
    fig.update_xaxes(title="← Quicker than teammate · Median Qualifying gap (s) · Slower →",
                     range=[-max_x, max_x])
    fig.update_yaxes(title="Avg places gained Grid → Finish", range=[-max_y, max_y])
    return fig


def readable(fig: go.Figure, names: dict[str, str]) -> go.Figure:
    """Expand presentation labels only; model IDs, categories and callback customdata stay stable."""
    from gridpulse.pitwall.explain import expand_codes

    labels = {key: html.escape(str(value)) for key, value in names.items() if isinstance(value, str)}
    def text(value):
        return expand_codes(value, labels) if isinstance(value, str) else value

    for trace in fig.data:
        trace.name = text(trace.name)
        if hasattr(trace, 'hovertemplate') and isinstance(trace.hovertemplate, str):
            trace.hovertemplate = text(trace.hovertemplate)
        if (trace.type != 'heatmap' and getattr(trace, 'y', None) is not None
                and isinstance(getattr(trace, 'hovertemplate', None), str) and '%{y}' in trace.hovertemplate
                and any(text(v) != v for v in trace.y if isinstance(v, str))):
            # Append readable hover identity; keep every pre-existing callback field in place.
            custom = list(trace.customdata) if trace.customdata is not None else [[] for _ in trace.y]
            rows = [list(v) if isinstance(v, (list, tuple, np.ndarray)) else [v] for v in custom]
            if len(rows) == len(trace.y) and rows and len({len(row) for row in rows}) == 1:
                column = len(rows[0])
                trace.customdata = [row + [text(v)] for row, v in zip(rows, trace.y)]
                trace.hovertemplate = trace.hovertemplate.replace('%{y}', f'%{{customdata[{column}]}}')
        if hasattr(trace, 'text') and trace.text is not None:
            trace.text = text(trace.text) if isinstance(trace.text, str) else [text(t) for t in trace.text]
    for annotation in fig.layout.annotations:
        annotation.text = text(annotation.text)
        # Keep full end labels inside the plot, rather than reserving half a phone screen.
        if annotation.xanchor == 'left' and annotation.xshift == 6:
            annotation.xanchor, annotation.xshift = 'right', -5
    for axis in fig.select_yaxes():
        key = axis.plotly_name.replace('axis', '')
        values = list(axis.categoryarray) if axis.categoryarray is not None else []
        if not values:
            for trace in fig.data:
                if getattr(trace, 'yaxis', None) in (None, key) and getattr(trace, 'y', None) is not None:
                    values.extend(v for v in trace.y if isinstance(v, str))
            values = list(dict.fromkeys(values))
        if any(text(v) != v for v in values):
            axis.update(tickmode='array', tickvals=values, ticktext=[text(v) for v in values], automargin=True)
    return fig
