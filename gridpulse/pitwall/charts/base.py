"""Shared layout, line styles and readability helpers."""

import html

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from gridpulse import plotstyle
from gridpulse.style import teammate_color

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
    styles = _line_styles(focus, colors)
    # Group once, preserving first appearance and drawing focused drivers on top.
    groups = {driver: rows for driver, rows in df.groupby("Driver", sort=False, observed=True)}
    traces, labels = [], []
    for driver in [d for d in groups if d not in styles] + list(styles):
        if driver not in groups:
            continue
        rows = groups[driver]
        if not rows["LapNumber"].is_monotonic_increasing:
            rows = rows.sort_values("LapNumber", kind="stable")
        x, values = rows["LapNumber"].to_numpy(), rows[y].to_numpy()
        is_focus = driver in styles
        traces.append(dict(
            type="scatter", x=x, y=values, mode="lines", name=driver,
            line=styles[driver] if is_focus else {"color": CONTEXT_GREY, "width": 1},
            showlegend=is_focus,
            hovertemplate=f"<b>{driver}</b><br>Lap %{{x}}<br>{hover}<extra></extra>",
        ))
        if is_focus:
            labels.append(dict(
                x=x[-1], y=values[-1], text=driver, showarrow=False, xanchor="left", xshift=6,
                font=dict(size=11, color=styles[driver]["color"]),
            ))
    return go.Figure(data=traces, layout=dict(annotations=labels))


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


def _minutes(seconds: float, decimals: int = 3) -> str:
    """98.5 -> "1:38.500" (or "1:38.5" with one decimal)."""
    if pd.isna(seconds):
        return ""
    minutes, rest = divmod(round(float(seconds), decimals), 60)  # round first: 59.95 is 1:00.0, not 0:60.0
    return f"{int(minutes)}:{rest:0{3 + decimals}.{decimals}f}"


def _bar_layout(fig: go.Figure, n: int, title: str, values: pd.Series) -> go.Figure:
    fig.update_layout(height=max(200, 30 * n + 70), margin=dict(l=10, r=50, t=10, b=10), bargap=0.32)
    plotstyle.apply(fig)
    if len(values):
        fig.update_xaxes(range=[0, float(values.max()) * 1.18])  # bars from zero; room for the labels
    fig.update_xaxes(title=title, tickangle=0, nticks=4)
    fig.update_yaxes(title=None)
    return fig


def _round_ticks(values) -> list:
    items = list(values)
    if len(items) <= 10:
        return items
    indices = sorted(set(np.linspace(0, len(items) - 1, 5 if len(items) > 16 else 6).round().astype(int)))
    return [items[i] for i in indices]


_teammate_color = teammate_color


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


def _minute_ticks(values: pd.Series) -> dict:
    """Y-axis ticks in m:ss for lap times in seconds: whole seconds, about five of them."""
    lo, hi = float(values.min()), float(values.max())
    step = max(1, int(np.ceil((hi - lo) / 5)))
    ticks = np.arange(np.floor(lo) - step, np.ceil(hi) + 2 * step, step)
    return dict(tickvals=ticks, ticktext=[f"{int(t // 60)}:{int(t % 60):02d}" for t in ticks])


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
