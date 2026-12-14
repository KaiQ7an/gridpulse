"""Circuit history charts across saved years."""

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from gridpulse import plotstyle
from gridpulse.pitwall.charts.base import _minute_ticks, _minutes
from gridpulse.style import COMPOUND_COLORS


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


def season_degradation_chart(season_df: pd.DataFrame, mode: str = "Overall wear") -> go.Figure:
    """Rank every identifiable dry Grand Prix in a season by tyre wear, compound breakdown, or track evolution."""
    fig = go.Figure()
    if season_df is None or season_df.empty:
        plotstyle.apply(fig)
        return fig

    measured = season_df[season_df["Identifiable"] & season_df["OverallWear"].notna()].copy()
    if measured.empty:
        plotstyle.apply(fig)
        return fig

    measured["Label"] = "R" + measured["Round"].astype(str) + " · " + measured["Location"].astype(str)

    if mode == "Track evolution":
        sub = measured.dropna(subset=["TrackEvolution"]).sort_values("TrackEvolution", ascending=False)
        colors = ["#38BDF8" if v <= 0 else "#F59E0B" for v in sub["TrackEvolution"]]
        fig.add_trace(
            go.Bar(
                x=sub["TrackEvolution"],
                y=sub["Label"],
                orientation="h",
                marker_color=colors,
                text=sub["TrackEvolution"].map(lambda v: f"{v:+.3f}"),
                textposition="outside",
                cliponaxis=False,
                customdata=np.column_stack(
                    [
                        sub["LapTrend"].round(3),
                        sub["OverallWear"].round(3),
                        sub["OverlappingLaps"].astype(int),
                    ]
                ),
                hovertemplate=(
                    "<b>%{y}</b><br>Isolated track evolution: %{x:+.3f} s/lap"
                    "<br>Net lap trend (fuel + track): %{customdata[0]:+.3f} s/lap"
                    "<br>Overall tyre wear: %{customdata[1]:+.3f} s/lap (%{customdata[2]} mixed-age laps)<extra></extra>"
                ),
                showlegend=False,
            )
        )
        lo = min(float(sub["TrackEvolution"].min()), -0.01)
        hi = max(float(sub["TrackEvolution"].max()), 0.01)
        pad = max(hi - lo, 0.02) * 0.24
        fig.update_layout(height=max(260, 31 * len(sub) + 70), margin=dict(l=10, r=52, t=18, b=10), bargap=0.28)
        plotstyle.apply(fig)
        fig.update_xaxes(
            title="Track evolution beyond 0.060 s/lap fuel burn (s/lap; negative = rubbering in)",
            zeroline=True,
            zerolinecolor=plotstyle.AXIS,
            range=[lo - pad, hi + pad],
        )
        fig.update_yaxes(title=None, type="category")
        return fig

    if mode == "By compound":
        sub = measured.sort_values("OverallWear", ascending=True)
        for col_name, cmp_key, symbol in (
            ("HardWear", "HARD", "square"),
            ("MediumWear", "MEDIUM", "diamond"),
            ("SoftWear", "SOFT", "circle"),
        ):
            csub = sub[sub[col_name].notna()]
            if csub.empty:
                continue
            fig.add_trace(
                go.Scatter(
                    x=csub[col_name],
                    y=csub["Label"],
                    mode="markers",
                    name=cmp_key.title(),
                    marker=dict(
                        size=9.5,
                        symbol=symbol,
                        color=COMPOUND_COLORS[cmp_key],
                        line=dict(width=1.2, color="rgba(15,23,42,0.85)"),
                    ),
                    hovertemplate=f"<b>%{{y}}</b> · {cmp_key.title()}: %{{x:+.3f}} s/lap<extra></extra>",
                )
            )
        for row in sub.itertuples():
            vals = [v for v in (row.SoftWear, row.MediumWear, row.HardWear) if pd.notna(v)]
            if len(vals) >= 2:
                fig.add_shape(
                    type="line",
                    x0=min(vals),
                    x1=max(vals),
                    y0=row.Label,
                    y1=row.Label,
                    line=dict(color="rgba(148,163,184,0.36)", width=2),
                    layer="below",
                )
        fig.update_layout(
            height=max(260, 31 * len(sub) + 90),
            margin=dict(l=10, r=28, t=32, b=10),
            legend=dict(orientation="h", yanchor="bottom", y=1.01, x=0),
        )
        plotstyle.apply(fig)
        fig.update_xaxes(title="Same-lap tyre wear by compound (s/lap of tyre age)", zeroline=True, zerolinecolor=plotstyle.AXIS)
        fig.update_yaxes(title=None, type="category")
        return fig

    # Default: Overall wear ranking (highest at top -> ascending=True in horizontal Plotly bar)
    sub = measured.sort_values("OverallWear", ascending=True)
    med = float(sub["OverallWear"].median())
    bar_colors = [
        "#EF4444" if v >= med * 1.25 and v >= 0.065 else ("#F59E0B" if v >= med * 0.85 else "#22C55E")
        for v in sub["OverallWear"]
    ]
    cmp_notes = [
        " · ".join(
            f"{lbl} {val:+.3f}"
            for lbl, val in (("S", r.SoftWear), ("M", r.MediumWear), ("H", r.HardWear))
            if pd.notna(val)
        )
        or "—"
        for r in sub.itertuples()
    ]
    fig.add_trace(
        go.Bar(
            x=sub["OverallWear"],
            y=sub["Label"],
            orientation="h",
            marker_color=bar_colors,
            text=sub["OverallWear"].map(lambda v: f"{v:+.3f}"),
            textposition="outside",
            cliponaxis=False,
            customdata=np.column_stack(
                [
                    cmp_notes,
                    sub["TrackEvolution"].fillna(0.0).map(lambda v: f"{v:+.3f}"),
                    sub["StopsPerFinisher"].fillna(0.0).map(lambda v: f"{v:.2f}"),
                    sub["OverlappingLaps"].astype(int),
                ]
            ),
            hovertemplate=(
                "<b>%{y}</b><br>Overall tyre wear: %{x:+.3f} s/lap"
                "<br>Compounds: %{customdata[0]}"
                "<br>Track evolution: %{customdata[1]} s/lap · Stops/finisher: %{customdata[2]}"
                "<br>%{customdata[3]} mixed-age clean laps<extra></extra>"
            ),
            showlegend=False,
        )
    )
    lo = min(0.0, float(sub["OverallWear"].min()))
    hi = max(0.05, float(sub["OverallWear"].max()))
    pad = max(hi - lo, 0.02) * 0.22
    fig.update_layout(height=max(260, 31 * len(sub) + 70), margin=dict(l=10, r=52, t=18, b=10), bargap=0.28)
    plotstyle.apply(fig)
    fig.update_xaxes(
        title="Measured dry-tyre wear across circuits (s/lap of tyre age, track-evolution separated)",
        zeroline=True,
        zerolinecolor=plotstyle.AXIS,
        range=[lo - (pad if lo < 0 else 0), hi + pad],
    )
    fig.update_yaxes(title=None, type="category")
    return fig
