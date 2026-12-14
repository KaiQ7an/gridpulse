"""Qualifying charts: sector gaps, session evolution, knockout progression and execution."""

import html

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from gridpulse import plotstyle
from gridpulse.pitwall.charts.base import CONTEXT_GREY, _minutes
from gridpulse.style import teammate_color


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
