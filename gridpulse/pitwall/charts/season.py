"""Season, team and driver charts: results, points by round and championship progress."""

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from gridpulse import plotstyle
from gridpulse.pitwall.charts.base import (
    CONTEXT_GREY,
    _bar_layout,
    _fmt_pts,
    _pos_label,
    _round_ticks,
    _spread_end_labels,
    _teammate_color,
)
from gridpulse.style import teammate_color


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
