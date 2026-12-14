"""Domain table renderers for race, qualifying and season pages.

The table markup lives here; shared design primitives stay in ui.py and all styles in assets/.
"""

import html

import pandas as pd
import streamlit as st

from gridpulse.mini_sectors import purple_holders
from gridpulse.pitwall.ui import TYRE_LETTERS, driver_dot, lap_time, tyre

FLAG_TAGS = {"Safety car": ("SC", ""), "VSC": ("VSC", ""), "VSC ending": ("VSC", ""), "Red flag": ("RED", " red")}


def standings_html(table: pd.DataFrame, category: str, year: int) -> str:
    """A readable primary score table. Full source fields stay in the native details table."""
    name_label = {'drivers': 'Driver', 'teams': 'Team', 'manufacturers': 'Manufacturer'}[category]
    extra = 'Team' if category == 'drivers' else 'Cars' if category == 'manufacturers' else None
    headings = ['Position', name_label, 'Points'] + ([extra] if extra else [])
    content = '<div class="scoreboard-scroll" tabindex="0" aria-label="Standings table"><table class="scoreboard">'
    content += f'<caption>{year} {html.escape(category)} championship · published order</caption><thead><tr>'
    content += ''.join(f'<th scope="col">{heading}</th>' for heading in headings) + '</tr></thead><tbody>'
    for row in table.to_dict('records'):
        pos = '–' if pd.isna(row['Pos']) else str(int(row['Pos']))
        score = '–' if pd.isna(row['Points']) else f'{row["Points"]:g}'
        content += f'<tr><td>{pos}</td><th scope="row">{html.escape(str(row["Name"]))}</th><td class="points">{score}</td>'
        if extra:
            content += '<td>' + html.escape(str(row[extra])) + '</td>'
        content += '</tr>'
    return content + '</tbody></table></div>'


def _places(before, after) -> str:
    if pd.isna(before) or pd.isna(after):
        return '<span class="muted">–</span>'
    delta = int(before) - int(after)
    change = (f' <span class="up">+{delta}</span>' if delta > 0 else
              f' <span class="down">−{-delta}</span>' if delta < 0 else "")
    return f"P{int(before)} → P{int(after)}{change}"


def pit_table(stops, colors: dict[str, str], lap: int) -> None:
    """Every stop so far, newest first: lap, driver, tyres, pit lane and stationary time, cost, places.

    The quickest pit lane and stationary times are purple, like a fastest lap. Pit lane times
    flagged false in `LaneOk` (implausibly short) are greyed out. Cost under a safety car or VSC
    is greyed too: the field's lap times swing too much then for it to be more than a rough
    guide. Cost and places need the out-lap, so a stop made on the current lap shows them once
    the next lap is done.
    """
    still = stops["Stationary"].notna().any()
    lane_ok = stops["LaneOk"] if "LaneOk" in stops else pd.Series(True, index=stops.index)
    still_ok = stops["StillOk"] if "StillOk" in stops else pd.Series(True, index=stops.index)
    best_lane = stops.loc[lane_ok, "LaneTime"].min()
    best_still = stops.loc[still_ok, "Stationary"].min() if still else None
    cls = "pl-pit" + ("" if still else " nostill")

    def secs(value, best, ok=True) -> str:
        if pd.isna(value):
            return '<span class="muted">–</span>'
        if value >= 100:  # cars held in the pit lane under a red flag, or repairs in the garage
            minutes, rest = divmod(round(value, 1), 60)
            return (f'<span class="muted" title="Held in the pit lane (red flag) or in the garage">'
                    f"{int(minutes)}:{rest:04.1f}</span>")
        if not ok:
            why = ("Too short for a normal trip down the pit lane, as when cars are sent through it behind the "
                   "safety car" if pd.isna(best) or value < best else "Far longer than a normal stop: repairs, or held")
            return f'<span class="muted" title="{why}">{value:.1f}</span>'
        return f'<span class="best">{value:.1f}</span>' if value == best else f"{value:.1f}"

    def stationary(value, best, ok) -> str:
        if pd.notna(value) and not ok:
            return f'<span class="muted" title="A long stop: a penalty served, or repairs">{value:.1f}</span>'
        return secs(value, best)

    head = (f'<div class="{cls} head"><span>Lap</span><span>Driver</span><span>Tyres</span>'
            f'<span class="num">Pit lane</span>' + ('<span class="num">Stopped</span>' if still else "")
            + '<span class="num">Cost</span><span>Places</span></div>')
    rows = []
    for s in stops.sort_values(["Lap", "Driver"], ascending=[False, True]).itertuples():
        pending = s.Lap + 1 > lap  # out-lap not finished yet
        flag, flag_cls = FLAG_TAGS.get(s.Status, ("", ""))
        flag_html = f'<span class="flag{flag_cls}">{flag}</span>' if flag else ""
        age = (f'<span class="age">{int(s.TyreAge)} lap{"" if int(s.TyreAge) == 1 else "s"}</span>'
               if pd.notna(s.TyreAge) else "")
        if pending:
            cost = '<span class="muted">…</span>'
        elif pd.isna(s.Loss):
            cost = '<span class="muted">–</span>'
        elif s.Neutralised and s.Loss < 0:  # the field queueing behind the safety car, not a real gain
            cost = ('<span class="muted" title="Under a safety car or VSC the field\'s lap times swing too much '
                    'to measure this stop">–</span>')
        elif s.Neutralised:
            cost = f'<span class="muted" title="Rough: under a safety car or VSC">{s.Loss:.1f}</span>'
        else:
            cost = f"{s.Loss:.1f}"
        places = '<span class="muted">…</span>' if pending else _places(s.PosBefore, s.PosAfter)
        rows.append(
            f'<div class="{cls}{" now" if s.Lap == lap else ""}"><span>L{s.Lap}{flag_html}</span>'
            f'<span>{driver_dot(colors.get(s.Driver, "#999"))}<b>{html.escape(s.Driver)}</b></span>'
            f'<span>{tyre(s.From)}<span class="arrow">→</span>{tyre(s.To)}{age}</span>'
            f'<span class="num">{secs(s.LaneTime, best_lane, lane_ok[s.Index])}</span>'
            + (f'<span class="num">{stationary(s.Stationary, best_still, still_ok[s.Index])}</span>' if still else "")
            + f'<span class="num">{cost}</span><span>{places}</span></div>'
        )
    st.html(f'<div class="pl-pits-wrap">{head}<div class="pl-pits">{"".join(rows)}</div></div>')


def quali_table(results, ideal, colors: dict[str, str], names=None, *, compare_urls=None, selected=(),
                sprint: bool = False) -> None:
    """Qualifying classification: Q1/Q2/Q3 (or SQ1/SQ2/SQ3) times, gap to pole, and ideal lap."""
    names = names or {}
    prefix = "SQ" if sprint else "Q"
    best = {q: results[q].min() for q in ("Q1", "Q2", "Q3")}
    pole = results["Q3"].min() if results["Q3"].notna().any() else results[["Q1", "Q2", "Q3"]].min().min()
    ideal = ideal.set_index("Driver") if len(ideal) else ideal
    head = (f'<div class="pl-q head"><span class="num">Pos</span><span>Driver</span><span class="num">{prefix}1</span>'
            f'<span class="num">{prefix}2</span><span class="num">{prefix}3</span><span class="num">Gap</span>'
            '<span class="num ideal">Ideal lap</span></div>')
    finals = []
    for r in results.itertuples():
        own = min((getattr(r, q) for q in ("Q1", "Q2", "Q3") if pd.notna(getattr(r, q))), default=float("nan"))
        finals.append(r.Q3 if (r.Out == "" and pd.notna(r.Q3)) else (own if r.Out == "" else getattr(r, r.Out)))
    valid_gaps = [f - pole for f in finals if pd.notna(f) and pd.notna(pole) and f >= pole]
    max_gap = max([g for g in valid_gaps if g < 4.5] or valid_gaps or [1.0]) or 1.0

    rows, group = [], ""
    for r, final in zip(results.itertuples(), finals):
        if r.Out != group:
            out_lbl = f"{prefix}{r.Out[1:]}" if r.Out.startswith("Q") else r.Out
            rows.append(f'<div class="pl-qcut">Out in {out_lbl}</div>')
            group = r.Out
        cells = []
        for q in ("Q1", "Q2", "Q3"):
            t = getattr(r, q)
            cls = "num best" if pd.notna(t) and t == best[q] else "num"
            cells.append(f'<span class="{cls}">{lap_time(t) or "<span class=muted>–</span>"}</span>')
        team_col = colors.get(r.Driver, "#94A3B8")
        if pd.isna(final) or pd.isna(pole):
            gap_cell = '<span class="num"><span class="muted">–</span></span>'
        elif final == pole:
            gap_cell = '<span class="num q-pole-tag">POLE</span>'
        else:
            g_val = final - pole
            pct = min(100.0, max(5.0, (g_val / max_gap) * 100.0))
            gap_cell = (f'<span class="num q-gap-cell">+{g_val:.3f}'
                        f'<i class="q-gap-bar" style="width:{pct:.1f}%;background:{html.escape(team_col)}"></i></span>')
        lap = ideal.loc[r.Driver] if r.Driver in getattr(ideal, "index", []) else None
        ideal_html = ""
        if lap is not None and pd.notna(lap["Ideal"]):
            left = f'<span class="left">−{lap["LeftOnTable"]:.3f}</span>' if lap["LeftOnTable"] > 0.0005 else ""
            ideal_html = f"{lap_time(lap['Ideal'])}{left}"
        pos = "" if pd.isna(r.Position) else int(r.Position)
        href = (compare_urls or {}).get(r.Driver)
        tag = "a" if href else "div"
        attrs = (f' href="{html.escape(href, quote=True)}" target="_self"'
                 f' aria-label="Compare {html.escape(names.get(r.Driver, str(r.Driver)), quote=True)}"') if href else ""
        chosen = " selected" if r.Driver in selected else ""
        rows.append(
            f'<{tag}{attrs} class="pl-q{chosen}{" out" if r.Out else ""}"><span class="pos">{pos}</span>'
            f'<span title="{html.escape(names.get(r.Driver, str(r.Driver)), quote=True)}">{driver_dot(team_col)}'
            f'<b class="name-full">{html.escape(names.get(r.Driver, str(r.Driver)))}</b>'
            f'<b class="name-code">{html.escape(str(r.Driver))}</b></span>'
            + "".join(cells) + f'{gap_cell}<span class="num ideal">{ideal_html}</span></{tag}>'
        )
    st.html(
        '<div class="pl-qwrap" role="region" tabindex="0" aria-label="Qualifying classification">'
        f'<div class="pl-qscroll">↔ Scroll to see every time column</div>{head}{"".join(rows)}</div>'
    )


_MINI_STATUS = {
    2051: ("purple", "Latest purple among displayed laps"),
    2049: ("green", "PB at the time"),
    2048: ("yellow", "Slower than personal best (Yellow)"),
    2064: ("pit", "Pit lane"),
}


def quali_minisector_board(ms_df: pd.DataFrame, drivers_order: list[str], colors: dict[str, str],
                           names: dict[str, str] | None = None, *, compare_urls: dict[str, str] | None = None,
                           selected: tuple = (), sprint: bool = False, positions: dict[str, int] | None = None) -> None:
    """MultiViewer / Pit-Wall style 20-driver FIA qualifying mini-sector & sector timing matrix."""
    names = names or {}
    positions = positions or {}
    prefix = "SQ" if sprint else "Q"
    by_drv = ms_df.set_index("Driver") if not ms_df.empty else pd.DataFrame()
    shown = [d for d in drivers_order if d in getattr(by_drv, "index", [])]
    if not shown:
        st.info("Official FIA mini-sector loop data is unavailable for this selection.")
        return

    sub = by_drv.loc[shown]
    holders = purple_holders(
        (getattr(r, "LapStartMs", None), (r.S1, r.S2, r.S3), (r.Seg1, r.Seg2, r.Seg3))
        for r in sub.itertuples()
    )
    best_s = {f"S{i}": sub[f"S{i}"].dropna().min() if sub[f"S{i}"].notna().any() else float("nan") for i in (1, 2, 3)}
    seg_counts = [
        max((len(sub.at[d, f"Seg{i}"]) for d in shown), default=0)
        for i in (1, 2, 3)
    ]

    legend = (
        '<div class="pl-ms-legend">'
        '<span class="ms-k">FIA TIMING LOOPS</span>'
        '<span><i class="ms-led purple"></i>Latest purple</span>'
        '<span><i class="ms-led green"></i>PB at the time</span>'
        '<span><i class="ms-led yellow"></i>Yellow (Slower)</span>'
        '<span><i class="ms-led pit"></i>Pit</span>'
        '</div>'
    )
    head_secs = []
    for i in (1, 2, 3):
        bs = best_s[f"S{i}"]
        bs_txt = f'<small>{bs:.3f}s</small>' if pd.notna(bs) else ""
        n_loops = f'<small class="ms-cnt">{seg_counts[i - 1]} loops</small>' if seg_counts[i - 1] else ""
        head_secs.append(f'<span class="ms-hsec"><b>Sector {i}</b><span>{bs_txt}{n_loops}</span></span>')
    head = (
        '<div class="pl-ms-row head">'
        '<span class="pos">Pos</span><span>Driver · Lap</span>'
        + "".join(head_secs)
        + '</div>'
    )

    body_rows = []
    for idx, drv in enumerate(shown, start=1):
        row = sub.loc[drv]
        team_col = colors.get(drv, "#94A3B8")
        pos_val = positions.get(drv, idx)
        part_raw = str(row["Part"]) if pd.notna(row.get("Part")) and row.get("Part") else ""
        part_lbl = f"{prefix}{part_raw[1:]}" if part_raw.startswith("Q") else part_raw
        lap_meta = f"{part_lbl + ' · ' if part_lbl else ''}L{int(row['LapNumber'])}"
        start = row.get("LapStartUTC")
        lap_tip = f"{lap_meta} · Lap start ~{start} UTC" if pd.notna(start) else lap_meta

        sec_cells = []
        for i in (1, 2, 3):
            s_val = row[f"S{i}"]
            b_val = best_s[f"S{i}"]
            segs = row[f"Seg{i}"] or ()
            n_slots = max(seg_counts[i - 1], len(segs), 1)
            if pd.notna(s_val) and pd.notna(b_val):
                diff = float(s_val - b_val)
                is_best = diff <= 0.0005
                t_cls = "ms-time purple" if is_best else "ms-time"
                if is_best:
                    d_html = '<span class="ms-delta purple">FASTEST</span>'
                else:
                    tier = "tight" if diff < 0.08 else ("mid" if diff < 0.25 else "slow")
                    d_html = f'<span class="ms-delta {tier}">+{diff:.3f}</span>'
                top_html = f'<div class="ms-sec-top"><span class="{t_cls}">{s_val:.3f}</span>{d_html}</div>'
            else:
                top_html = '<div class="ms-sec-top"><span class="ms-time muted">–</span></div>'

            leds = []
            for j in range(n_slots):
                code = segs[j] if j < len(segs) else None
                cls, label = _MINI_STATUS.get(code, ("empty", "No loop recorded"))
                if code == 2051 and j in holders[i - 1]:
                    holder = holders[i - 1][j]
                    if holder is None:
                        cls, label = "empty", "Purple recorded · order unknown"
                    elif holder != idx - 1:
                        cls, label = "green", f"Personal best · later beaten by {shown[holder]}"
                tip = f"{drv} · {lap_tip} · S{i} M{j + 1} · {label}"
                leds.append(f'<i class="ms-led {cls}" title="{html.escape(tip, quote=True)}"></i>')
            led_grid = (f'<div class="ms-leds" style="grid-template-columns:repeat({n_slots},minmax(0,1fr))">'
                        + "".join(leds) + '</div>')
            sec_cells.append(f'<div class="pl-ms-sec">{top_html}{led_grid}</div>')

        href = (compare_urls or {}).get(drv)
        tag = "a" if href else "div"
        full_name = names.get(drv, drv)
        attrs = (f' href="{html.escape(href, quote=True)}" target="_self"'
                 f' aria-label="Compare {html.escape(full_name, quote=True)} in 3D duel"') if href else ""
        chosen = " selected" if drv in selected else ""
        body_rows.append(
            f'<{tag}{attrs} class="pl-ms-row{chosen}">'
            f'<span class="pos">{pos_val}</span>'
            f'<span class="ms-drv" title="{html.escape(full_name, quote=True)}">'
            f'<i class="ms-team-bar" style="background:{html.escape(team_col)}"></i>'
            f'<span class="ms-drv-txt"><b>{html.escape(drv)}</b><small>{html.escape(lap_meta)}</small></span>'
            f'</span>'
            + "".join(sec_cells)
            + f'</{tag}>'
        )

    st.html(
        '<div class="pl-ms-wrap" role="region" tabindex="0" aria-label="FIA qualifying mini-sector timing matrix">'
        f'{legend}{head}<div class="pl-ms-body">{"".join(body_rows)}</div></div>'
    )


def team_drivers(drivers, battles, color: str, *, year: int | None = None,
                 alt_color: str | None = None, show_h2h: bool = True) -> None:
    """A card per driver of a team: season numbers and optional teammate H2H line."""
    battle = battles.set_index("Driver") if len(battles) else battles
    cards = []
    for idx, d in enumerate(drivers.itertuples()):
        dot_color = color if idx == 0 or not alt_color else alt_color
        nums = [("Races", d.Races), ("Points", f"{d.Points:.0f}"), ("Wins", d.Wins), ("Podiums", d.Podiums),
                ("Best", f"P{d.Best}" if d.Best else "–"),
                ("Avg finish", f"{d.AverageFinish:.1f}" if pd.notna(d.AverageFinish) else "–"), ("DNFs", d.Dnf)]
        h2h = ""
        if show_h2h and d.Driver in getattr(battle, "index", []):
            b = battle.loc[d.Driver]
            parts = []
            if b["QualiOf"]:
                parts.append(f"qualifying <b>{int(b['QualiWon'])}–{int(b['QualiOf'] - b['QualiWon'])}</b>")
            if b["RaceOf"]:
                parts.append(f"races <b>{int(b['RaceWon'])}–{int(b['RaceOf'] - b['RaceWon'])}</b>")
            if pd.notna(b["QualiGap"]):
                parts.append(f"qualifying gap <b>{b['QualiGap']:+.3f} s</b>")
            if parts:
                h2h = f'<div class="h2h">Against their teammate: {" · ".join(parts)}</div>'
        cells = "".join(f"<div>{html.escape(k)}<b>{v}</b></div>" for k, v in nums)
        name = html.escape(d.FullName)
        if year is not None:
            name = f'<a href="./drivers?year={year}&driver={d.Driver}" target="_self">{name}</a>'
        cards.append(f'<div class="pl-drv"><div class="name">{driver_dot(dot_color)}{name}'
                     f'<span class="code">{html.escape(d.Driver)}</span></div><div class="nums">{cells}</div>{h2h}</div>')
    st.html("".join(cards))


def team_h2h_bars(drivers, battles, color: str, alt_color: str) -> None:
    """Visual split bars comparing the team's two main drivers on points, qualifying and races."""
    if len(drivers) < 2:
        return
    top2 = drivers.sort_values("Races", ascending=False).head(2).reset_index(drop=True)
    d1, d2 = top2.iloc[0], top2.iloc[1]
    battle = battles.set_index("Driver") if len(battles) else pd.DataFrame()
    rows_html = ['<div class="pl-h2h-title">Against their teammate</div>']

    def split_bar(title: str, left_val: float, right_val: float, left_txt: str, right_txt: str, sub: str = "") -> str:
        total = max(left_val + right_val, 1e-6)
        lp = max(0.0, min(100.0, 100.0 * left_val / total))
        rp = 100.0 - lp
        sub_html = f'<span class="sub">{html.escape(sub)}</span>' if sub else ""
        return (
            f'<div class="pl-h2h-row">'
            f'<div class="pl-h2h-top"><span class="l">{html.escape(left_txt)}</span>'
            f'<span class="mid">{html.escape(title)}{sub_html}</span>'
            f'<span class="r">{html.escape(right_txt)}</span></div>'
            f'<div class="pl-h2h-track">'
            f'<span class="seg-l" style="width:{lp:.1f}%;background:{color}"></span>'
            f'<span class="seg-r" style="width:{rp:.1f}%;background:{alt_color}"></span>'
            f'</div></div>'
        )

    rows_html.append(split_bar("Points", float(d1.Points), float(d2.Points),
                               f"{d1.Driver} {d1.Points:.0f}", f"{d2.Points:.0f} {d2.Driver}"))
    if d1.Driver in battle.index:
        b = battle.loc[d1.Driver]
        if b["QualiOf"]:
            qw1 = int(b["QualiWon"])
            qw2 = int(b["QualiOf"] - qw1)
            gap_str = f" · median {b['QualiGap']:+.3f}s" if pd.notna(b["QualiGap"]) else ""
            rows_html.append(split_bar("Qualifying", qw1, qw2, f"{d1.Driver} {qw1}", f"{qw2} {d2.Driver}", gap_str))
        if b["RaceOf"]:
            rw1 = int(b["RaceWon"])
            rw2 = int(b["RaceOf"] - rw1)
            rows_html.append(split_bar("Race", rw1, rw2, f"{d1.Driver} {rw1}", f"{rw2} {d2.Driver}"))
    st.html('<div class="pl-h2h-card">' + "".join(rows_html) + "</div>")


def team_weekend_log(season, team: str, main_drivers: list[str], year: int) -> None:
    """Round-by-round team scorecard with Q→R, Sprint finish, GP+Sprint points split, and direct links."""
    if season.rounds.empty or not main_drivers:
        return
    team_res = season.results[season.results["Team"] == team]
    gp = team_res[team_res["Kind"] == "R"]
    sp = team_res[team_res["Kind"] == "S"]
    quali = season.quali[season.quali["Team"] == team] if not season.quali.empty else pd.DataFrame()
    gp_pts_by_rnd = gp.groupby("Round")["Points"].sum()
    sp_pts_by_rnd = sp.groupby("Round")["Points"].sum()
    sprint_rounds = set(season.rounds.loc[season.rounds["Sprint"], "Round"].astype(int)) if "Sprint" in season.rounds else set()
    sprint_rounds |= set(season.results.loc[season.results["Kind"] == "S", "Round"].astype(int))
    d1 = main_drivers[0]
    d2 = main_drivers[1] if len(main_drivers) > 1 else None
    head = (
        f'<div class="pl-tlog head"><span>Rd</span><span>Grand Prix</span>'
        f'<span class="num">{html.escape(d1)} (Q→R)</span>'
        + (f'<span class="num">{html.escape(d2)} (Q→R)</span>' if d2 else "<span></span>")
        + '<span class="num">Pts</span><span class="num">Jump</span></div>'
    )
    rows_out = []
    for rnd_row in season.rounds.sort_values("Round", ascending=False).itertuples():
        rnd = int(rnd_row.Round)
        is_sprint = rnd in sprint_rounds
        ev = html.escape(str(rnd_row.Location)) + (' <span class="pl-sp-tag">SPRINT</span>' if is_sprint else "")
        sub = gp[gp["Round"] == rnd].set_index("Driver")
        sp_sub = sp[sp["Round"] == rnd].set_index("Driver") if not sp.empty else pd.DataFrame()
        qsub = quali[quali["Round"] == rnd].set_index("Driver") if not quali.empty else pd.DataFrame()

        def cell_for(frame: pd.DataFrame, sframe: pd.DataFrame, qframe: pd.DataFrame,
                     code: str | None, has_sprint: bool) -> str:
            if not code or code not in frame.index:
                return '<span class="num"><span class="pl-pos none">–</span></span>'
            r = frame.loc[code]
            if isinstance(r, pd.DataFrame):
                r = r.iloc[0]
            q_html = ""
            if code in qframe.index:
                qr = qframe.loc[code]
                if isinstance(qr, pd.DataFrame):
                    qr = qr.iloc[0]
                if pd.notna(qr["Position"]):
                    q_html = f'<span class="muted q-mini">Q{int(qr["Position"])}→</span>'
            sp_html = ""
            if has_sprint and not sframe.empty and code in sframe.index:
                sr = sframe.loc[code]
                if isinstance(sr, pd.DataFrame):
                    sr = sr.iloc[0]
                s_lbl = "DSQ" if bool(sr["Dsq"]) else (f"S{int(sr['Position'])}" if bool(sr["Classified"]) and pd.notna(sr["Position"]) else "SDNF")
                s_pts = float(sr["Points"]) if pd.notna(sr["Points"]) else 0.0
                s_cls = "pl-sp-mini pts" if s_pts > 0 else "pl-sp-mini"
                sp_html = f'<span class="{s_cls}" title="Sprint: {s_lbl} ({s_pts:g} pts)">{s_lbl}</span>'
            return f'<span class="num">{q_html}{position_cell(r["Position"], bool(r["Classified"]), bool(r["Dsq"]))}{sp_html}</span>'

        gpts = float(gp_pts_by_rnd.get(rnd, 0.0))
        spts = float(sp_pts_by_rnd.get(rnd, 0.0))
        tpts = gpts + spts
        if spts > 0:
            pts_html = (f'<span class="num" title="GP {gpts:g} + Sprint {spts:g} = {tpts:g} pts">'
                        f'<b>{tpts:g}</b><span class="pl-pts-sub">{gpts:g}+{spts:g}</span></span>')
        elif tpts:
            pts_html = f'<span class="num"><b>{tpts:g}</b></span>'
        else:
            pts_html = '<span class="num"><span class="muted">0</span></span>'
        drv_param = f"{d1},{d2}" if d2 else d1
        links = (
            f'<a href="./?year={year}&round={rnd}&drivers={drv_param}" target="_self">Race</a>'
            + (f' · <a href="./?year={year}&round={rnd}&session=sprint&drivers={drv_param}" target="_self">Sprint</a>'
               if is_sprint else "")
            + f' · <a href="./qualifying?year={year}&round={rnd}&drivers={drv_param}" target="_self">Quali</a>'
            + (f' · <a href="./qualifying?year={year}&round={rnd}&session=SQ&drivers={drv_param}" target="_self">SQ</a>'
               if is_sprint else "")
            + (f' · <a href="./onboard?year={year}&round={rnd}&session=Q&drivers={drv_param}" target="_self">Onboard</a>'
               if d2 else "")
        )
        rows_out.append(
            f'<div class="pl-tlog"><span class="muted">R{rnd}</span><span>{ev}</span>'
            f'{cell_for(sub, sp_sub, qsub, d1, is_sprint)}{cell_for(sub, sp_sub, qsub, d2, is_sprint)}{pts_html}'
            f'<span class="num links">{links}</span></div>'
        )
    st.html(
        '<div class="pl-tlog-wrap" role="region" tabindex="0" aria-label="Team weekend scorecard">'
        + head + "".join(rows_out) + "</div>"
    )


def position_cell(position, classified: bool = True, dsq: bool = False, pole: bool = False,
                  fastest: bool = False, points_from: int = 10) -> str:
    """A finishing position as a small coloured cell: gold, silver and bronze for the podium, green in the
    points, red for a retirement; a purple ring for pole, a purple underline for the fastest lap."""
    extra = (" pole" if pole else "") + (" fl" if fastest else "")
    if dsq:
        return f'<span class="pl-pos out{extra}" title="Disqualified">DSQ</span>'
    if not classified or pd.isna(position):
        return f'<span class="pl-pos out{extra}" title="Did not finish">DNF</span>'
    p = int(position)
    cls = {1: "p1", 2: "p2", 3: "p3"}.get(p, "pts" if p <= points_from else "")
    return f'<span class="pl-pos {cls}{extra}">{p}</span>'


def driver_results_table(rows, year: int, *, driver: str | None = None) -> None:
    """A driver's season: one row per Grand Prix with grid, finish, sprint, GP+Sprint points and qualifying;
    each race and sprint links directly to its replay."""
    sprints = ("Sprint" in rows and rows["Sprint"].notna().any()) or (
        "HasSprint" in rows and rows["HasSprint"].any()
    )
    cls = "pl-res sprints" if sprints else "pl-res"
    head = (f'<div class="{cls} head"><span>Rd</span><span>Grand Prix</span><span class="num">Quali</span>'
            '<span class="num">Grid</span><span class="num">Finish</span>'
            + ('<span class="num">Sprint</span>' if sprints else "") + '<span class="num">Points</span></div>')
    out = []
    for r in rows.itertuples():
        grid = "" if pd.isna(r.Grid) else ('<span class="muted">pit</span>' if r.Grid <= 0 else int(r.Grid))
        quali = "" if pd.isna(r.Quali) else int(r.Quali)
        has_sp = bool(getattr(r, "HasSprint", False)) or pd.notna(getattr(r, "Sprint", float("nan")))
        gpts = float(getattr(r, "GpPoints", r.Points))
        spts = float(getattr(r, "SprintPoints", 0.0))
        if spts > 0:
            points = (f'<span title="GP {gpts:g} + Sprint {spts:g} = {r.Points:g} pts">'
                      f'<b>{r.Points:g}</b><span class="pl-pts-sub">{gpts:g}+{spts:g}</span></span>')
        elif r.Points:
            points = f"<b>{r.Points:g}</b>"
        else:
            points = '<span class="muted">0</span>'
        sprint_cell = ""
        if sprints and has_sp:
            sp_classified = bool(getattr(r, "SprintClassified", pd.notna(r.Sprint)))
            sp_dsq = bool(getattr(r, "SprintDsq", False))
            sp_badge = position_cell(r.Sprint, sp_classified, sp_dsq, points_from=8)
            sp_href = f'./?year={year}&round={r.Round}&session=sprint{"&drivers=" + driver if driver else ""}'
            sprint_cell = f'<a href="{sp_href}" target="_self" title="Open Sprint replay">{sp_badge}</a>'
        sp_tag = ' <span class="pl-sp-tag">SPRINT</span>' if has_sp else ""
        out.append(
            f'<div class="{cls}"><span class="muted">{r.Round}</span>'
            f'<span><a href="./?year={year}&round={r.Round}{"&drivers=" + driver if driver else ""}" '
            f'target="_self">{html.escape(r.Event)}</a>{sp_tag}</span>'
            f'<span class="num">{quali}</span><span class="num">{grid}</span>'
            f'<span class="num">{position_cell(r.Position, r.Classified, r.Dsq, r.Pole, r.Fastest)}</span>'
            + (f'<span class="num">{sprint_cell}</span>' if sprints else "") + f'<span class="num">{points}</span></div>'
        )
    st.html(
        '<div class="pl-res-wrap" role="region" tabindex="0" aria-label="Driver season results">'
        f"{head}{''.join(out)}</div>"
    )


def standings_table(table, colors: dict[str, str], year: int, *, show_sprint_split: bool = True) -> None:
    """The drivers' championship: position, driver (opening their Drivers page), team, wins, points (with
    optional GP+Sprint split tooltip) and the gap to the leader."""
    lead = table["Points"].iloc[0] if len(table) else 0
    has_split = show_sprint_split and "SprintPoints" in table and table["SprintPoints"].gt(0).any()
    head = ('<div class="pl-std head"><span>Pos</span><span>Driver</span><span class="num">Wins</span>'
            '<span class="num">Points</span><span class="num">Gap</span></div>')
    rows = []
    for i, r in enumerate(table.itertuples(), start=1):
        gap = "" if i == 1 else f"-{lead - r.Points:g}"
        sp = float(getattr(r, "SprintPoints", 0.0)) if has_split else 0.0
        gp_p = float(getattr(r, "GpPoints", r.Points - sp)) if has_split else float(r.Points)
        pts_title = f' title="GP {gp_p:g} + Sprint {sp:g} = {r.Points:g} pts"' if has_split and sp > 0 else ""
        pts_sub = f'<span class="pl-pts-sub">+{sp:g}S</span>' if has_split and sp > 0 else ""
        rows.append(
            f'<div class="pl-std"><span class="muted">{i}</span>'
            f'<span>{driver_dot(colors.get(r.Team, "#888888"))}'
            f'<a href="./drivers?year={year}&driver={r.Driver}" target="_self">{html.escape(r.FullName)}</a>'
            f'<span class="team">{html.escape(r.Team)}</span></span>'
            f'<span class="num">{r.Wins or ""}</span>'
            f'<span class="num"{pts_title}><b>{r.Points:g}</b>{pts_sub}</span>'
            f'<span class="num muted">{gap}</span></div>'
        )
    st.html(
        '<div class="pl-cy-wrap" role="region" tabindex="0" aria-label="Drivers championship standings">'
        f'{head}{"".join(rows)}</div>'
    )


def results_matrix(results, table, rounds, poles, fastest, colors: dict[str, str], year: int) -> None:
    """Every Grand Prix finish in one grid: drivers down the side in championship order, rounds across
    (each opening its replay, with S marks for Sprint weekends), points at the end."""
    gp = results[results["Kind"] == "R"].set_index(["Driver", "Round"])
    sprint_rounds = set(rounds.loc[rounds["Sprint"], "Round"].astype(int)) if "Sprint" in rounds else set()
    sprint_rounds |= set(results.loc[results["Kind"] == "S", "Round"].astype(int))
    events = dict(zip(rounds["Round"], rounds["Event"]))
    head = '<th class="who"></th>' + "".join(
        f'<th><a href="./?year={year}&round={r}" target="_self" '
        f'title="{html.escape(events[r]) + (" · Sprint weekend" if int(r) in sprint_rounds else "")}">'
        f'{r}{"<span class=sp-dot>S</span>" if int(r) in sprint_rounds else ""}</a></th>'
        for r in rounds["Round"]) + '<th class="pts">Pts</th>'
    body = []
    for d in table.itertuples():
        cells = []
        for r in rounds["Round"]:
            if (d.Driver, r) not in gp.index:
                cells.append("<td></td>")
                continue
            x = gp.loc[(d.Driver, r)]
            if isinstance(x, pd.DataFrame):
                x = x.iloc[0]
            cell = position_cell(x["Position"], x["Classified"], x["Dsq"], poles.get(r) == d.Driver,
                                 fastest.get(r) == d.Driver)
            cells.append(f'<td title="{html.escape(events[r])}">{cell}</td>')
        who = (f'<td class="who">{driver_dot(colors.get(d.Team, "#888888"))}'
               f'<a href="./drivers?year={year}&driver={d.Driver}" target="_self" title="{html.escape(d.FullName)}">'
               f'{html.escape(d.Driver)}</a></td>')
        body.append(f"<tr>{who}{''.join(cells)}<td class=\"pts\">{d.Points:g}</td></tr>")
    st.html(
        '<div class="pl-mx" role="region" tabindex="0" aria-label="Championship results matrix">'
        f'<table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'
    )


def round_winners_table(winners, results, colors: dict[str, str], year: int) -> None:
    """Round by round: pole, winner, fastest lap and the sprint winner (opening the Sprint replay)."""
    team = results.drop_duplicates(["Round", "Driver"]).set_index(["Round", "Driver"])["Team"]

    def who(rnd, driver) -> str:
        if not isinstance(driver, str):
            return '<span class="muted">–</span>'
        return driver_dot(colors.get(team.get((rnd, driver)), "#888888")) + html.escape(driver)

    sprints = winners["SprintWinner"].notna().any()
    head = ('<div class="pl-rw head"><span>Rd</span><span>Grand Prix</span><span>Pole</span><span>Winner</span>'
            '<span>Fastest lap</span><span>' + ("Sprint" if sprints else "") + "</span></div>")
    rows = []
    for w in winners.itertuples():
        event = html.escape(w.Event.replace(" Grand Prix", ""))
        sp_html = ""
        if w.Sprint:
            if isinstance(w.SprintWinner, str):
                sp_html = (f'<a href="./?year={year}&round={w.Round}&session=sprint" target="_self" '
                           f'title="Open Sprint replay">{who(w.Round, w.SprintWinner)}</a>')
            else:
                sp_html = '<span class="muted">–</span>'
        rows.append(
            f'<div class="pl-rw"><span class="muted">{w.Round}</span>'
            f'<span><a href="./?year={year}&round={w.Round}" target="_self">{event}</a></span>'
            f"<span>{who(w.Round, w.Pole)}</span><span><b>{who(w.Round, w.Winner)}</b></span>"
            f"<span>{who(w.Round, w.Fastest)}</span>"
            f"<span>{sp_html}</span></div>"
        )
    st.html(
        '<div class="pl-cy-wrap" role="region" tabindex="0" aria-label="Season round winners">'
        f'{head}{"".join(rows)}</div>'
    )


def circuit_years_table(years) -> None:
    """A circuit's Grands Prix, one row per year: winner (and where they started), pole, fastest lap,
    safety cars and red flags, and the winner's tyres. Each year opens its replay."""
    letters = {v: k for k, v in TYRE_LETTERS.items()}

    def who(driver, color, extra="") -> str:
        if not isinstance(driver, str):
            return '<span class="muted">–</span>'
        return f"{driver_dot(color or '#888888')}{html.escape(driver)}{extra}"

    head = ('<div class="pl-cy head"><span>Year</span><span>Winner</span><span>Pole</span><span>Fastest lap</span>'
            "<span>Neutralised</span><span>Winner's tyres</span></div>")
    rows = []
    for y in years.itertuples():
        grid = f"<small>from P{y.WinnerGrid}</small>" if y.WinnerGrid else ""
        pole = f"<small>{lap_time(y.PoleTime)}</small>" if pd.notna(y.PoleTime) else ""
        fastest = f"<small>{lap_time(y.FastestTime)}</small>" if pd.notna(y.FastestTime) else ""
        flags = [f"{n} {name}{'s' if n > 1 and name != 'VSC' else ''}" for n, name in
                 ((y.SafetyCars, "safety car"), (y.VSCs, "VSC"), (y.RedFlags, "red flag")) if n]
        if y.Wet:
            flags.append("wet")
        if y.Laps < y.Scheduled:
            flags.append(f"{y.Laps} of {y.Scheduled} laps")
        tyres = "".join(tyre(letters.get(c, "UNKNOWN")) for c in y.WinnerTyres.split("-") if c)
        rows.append(
            f'<div class="pl-cy"><span><a href="./?year={y.Year}&round={y.Round}" target="_self">{y.Year}</a></span>'
            f"<span><b>{who(y.Winner, y.WinnerColor, grid)}</b></span><span>{who(y.Pole, y.PoleColor, pole)}</span>"
            f"<span>{who(y.Fastest, y.FastestColor, fastest)}</span>"
            f'<span>{html.escape(", ".join(flags)) if flags else "<span class=muted>none</span>"}</span>'
            f"<span>{tyres}</span></div>"
        )
    st.html(
        '<div class="pl-cy-wrap" role="region" tabindex="0" aria-label="Circuit history by year">'
        f'{head}{"".join(rows)}</div>'
    )
