"""Pit stop and strategy charts: stop times, tyre model, pit window and undercut radar."""

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from gridpulse import plotstyle
from gridpulse.pitwall.charts.base import CONTEXT_GREY, _bar_layout
from gridpulse.style import COMPOUND_COLORS, COMPOUND_ORDER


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
