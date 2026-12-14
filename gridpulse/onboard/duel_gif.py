"""Animated GIF export of a track duel: a 2D chase view with a mini-map and timing HUD."""

import io
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def _draw_pil_f1_car(draw: ImageDraw.ImageDraw, cx: float, cy: float, ang: float,
                     color: tuple[int, int, int], tyre_col: tuple[int, int, int],
                     scale: float, braking: bool) -> None:
    ca, sa = math.cos(ang), math.sin(ang)

    def pt(lx: float, ly: float) -> tuple[float, float]:
        return cx + (lx * ca - ly * sa) * scale, cy + (lx * sa + ly * ca) * scale

    def poly(pts, fill):
        draw.polygon([pt(x, y) for x, y in pts], fill=fill)

    dark = tuple(max(0, int(c * 0.6)) for c in color)
    poly([(-2.5, -0.95), (1.7, -0.55), (1.7, 0.55), (-2.5, 0.95)], (12, 15, 22))
    for tx, ty, tw, th in ((-1.7, -1.12, 1.1, 0.48), (1.2, -1.06, 1.0, 0.42),
                           (-1.7, 0.64, 1.1, 0.48), (1.2, 0.64, 1.0, 0.42)):
        poly([(tx, ty), (tx + tw, ty), (tx + tw, ty + th), (tx, ty + th)], (18, 20, 26))
        poly([(tx + 0.15, ty + 0.08), (tx + tw - 0.15, ty + 0.08),
              (tx + tw - 0.15, ty + th - 0.08), (tx + 0.15, ty + th - 0.08)], tyre_col)
    poly([(2.1, -1.16), (2.7, -0.85), (2.7, 0.85), (2.1, 1.16)], color)
    poly([(-2.65, -0.95), (-2.15, -0.95), (-2.15, 0.95), (-2.65, 0.95)], dark)
    poly([(2.6, -0.14), (0.9, -0.45), (0.4, -0.78), (-1.9, -0.35), (-2.2, 0.0),
          (-1.9, 0.35), (0.4, 0.78), (0.9, 0.45), (2.6, 0.14)], color)
    hx, hy = pt(0.08, 0.0)
    r_h = max(2.0, 0.25 * scale)
    draw.ellipse((hx - r_h, hy - r_h, hx + r_h, hy + r_h), fill=(241, 245, 249))
    if braking:
        lx, ly = pt(-2.72, 0.0)
        draw.ellipse((lx - 3, ly - 3, lx + 3, ly + 3), fill=(255, 40, 40))


def render_duel_gif(duel: dict, *, max_frames: int = 96, width: int = 840, height: int = 470) -> bytes:
    """Render an animated broadcast Chase Cam GIF with top mini-map and millisecond HUD."""
    bg = (17, 23, 31)
    panel = (19, 25, 36)
    ink = (241, 245, 249)
    muted = (148, 163, 184)

    def hex_rgb(value: str) -> tuple[int, int, int]:
        h = value.lstrip("#")
        return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4)) if len(h) == 6 else (56, 189, 248)

    c_ref, c_other = hex_rgb(duel["ref"]["color"]), hex_rgb(duel["other"]["color"])
    t_ref, t_other = hex_rgb(duel["ref"]["tyre_color"]), hex_rgb(duel["other"]["tyre_color"])
    font_lg = ImageFont.load_default(size=16)
    font_md = ImageFont.load_default(size=13)
    font_sm = ImageFont.load_default(size=11)

    track_h = height - 92
    world = np.asarray(duel["world_track"], dtype=float)
    total = len(duel["times"])
    step_idx = np.linspace(0, total - 1, min(max_frames, total)).round().astype(int)
    frames = []

    mw, mh = 180, 96
    mx0, my0 = (width - mw) // 2, 12
    mini_pts = [(mx0 + 8 + int(px * (mw - 16)), my0 + 6 + int(py * (mh - 12))) for px, py in duel["track"]]

    for i in step_idx:
        im = Image.new("RGB", (width, height), bg)
        d = ImageDraw.Draw(im)

        rmx, rmy, rang = duel["ref"]["mx"][i], duel["ref"]["my"][i], duel["ref"]["heading"][i]
        omx, omy, oang = duel["other"]["mx"][i], duel["other"]["my"][i], duel["other"]["heading"][i]
        cam_x, cam_y = (rmx + omx) * 0.5, (rmy + omy) * 0.5
        scale = min(width, track_h) / max(26.0, min(42.0, 26.0 + duel["ref"]["speed"][i] * 0.032))
        ca, sa = math.cos(-rang), math.sin(-rang)

        def to_screen(wx: float, wy: float, cam_x=cam_x, cam_y=cam_y, ca=ca, sa=sa, scale=scale) -> tuple[float, float]:
            dx, dy = wx - cam_x, wy - cam_y
            return width * 0.5 + (dx * ca - dy * sa) * scale, track_h * 0.56 + (dx * sa + dy * ca) * scale

        if len(world) > 1:
            near = np.hypot(world[:, 0] - cam_x, world[:, 1] - cam_y) < 160
            pts = [to_screen(p[0], p[1]) for p, ok in zip(world, near) if ok]
            if len(pts) > 2:
                seg, segs = [pts[0]], []
                for p in pts[1:]:
                    if math.hypot(p[0] - seg[-1][0], p[1] - seg[-1][1]) > 80:
                        if len(seg) > 1:
                            segs.append(seg)
                        seg = [p]
                    else:
                        seg.append(p)
                if len(seg) > 1:
                    segs.append(seg)
                for s in segs:
                    d.line(s, fill=(220, 38, 38), width=int(15.0 * scale), joint="curve")
                    d.line(s, fill=(248, 250, 252), width=int(13.2 * scale), joint="curve")
                    d.line(s, fill=(36, 41, 51), width=int(12.2 * scale), joint="curve")
                    d.line(s, fill=(26, 30, 38), width=int(6.0 * scale), joint="curve")

        for car, col, tcol, ang in (
            (duel["other"], c_other, t_other, oang),
            (duel["ref"], c_ref, t_ref, rang),
        ):
            trail = [to_screen(car["mx"][k], car["my"][k]) for k in range(max(0, i - 10), i + 1)]
            if len(trail) > 1:
                d.line(trail, fill=col, width=max(2, int(0.8 * scale)))
            px, py = trail[-1]
            _draw_pil_f1_car(d, px, py, ang - rang, col, tcol, scale, car["brake"][i] > 20)

        d.rounded_rectangle((mx0, my0, mx0 + mw, my0 + mh), radius=8, fill=(12, 16, 24), outline=(55, 65, 81))
        o_map_col = (245, 158, 11) if (duel["other"]["dashed"] or c_other == c_ref) else c_other
        if duel.get("microsectors"):
            for ms in duel["microsectors"]:
                pts = mini_pts[ms["i0"] : ms["i1"] + 1]
                if len(pts) > 1:
                    col = c_ref if ms["who"] == "ref" else (o_map_col if ms["who"] == "other" else (148, 163, 184))
                    d.line(pts, fill=col, width=2)
        elif len(mini_pts) > 1:
            d.line(mini_pts, fill=(203, 213, 225), width=2)
        for car, col in ((duel["other"], c_other), (duel["ref"], c_ref)):
            cx = mx0 + 8 + int(car["x"][i] * (mw - 16))
            cy = my0 + 6 + int(car["y"][i] * (mh - 12))
            d.ellipse((cx - 4, cy - 4, cx + 4, cy + 4), fill=col, outline=(255, 255, 255))

        d.rectangle((0, track_h, width, height), fill=panel)
        d.text((18, 12), f"{duel['title']} · {duel['session']}", fill=muted, font=font_sm)
        t = duel["times"][i]
        m = int(t // 60)
        d.text((width - 148, 12), f"Clock  {m}:{t - m * 60:06.3f}", fill=ink, font=font_md)
        gap = duel["gaps"][i]
        if abs(gap) < 0.005:
            gap_txt, gap_col = "EVEN", ink
        else:
            gap_txt = f"{duel['ref']['code']} {-gap:+.3f} s"
            gap_col = c_ref if gap > 0 else c_other
        d.text((width - 148, 34), gap_txt, fill=gap_col, font=font_lg)

        for car, col, side_x in ((duel["other"], c_other, width // 2 + 12), (duel["ref"], c_ref, 18)):
            y_hud = track_h + 10
            d.ellipse((side_x, y_hud + 3, side_x + 10, y_hud + 13), fill=col)
            d.text((side_x + 16, y_hud), f"{car['label']} · {car['speed'][i]} km/h · G{car['gear'][i]}",
                   fill=ink, font=font_md)
            d.text((side_x, y_hud + 28), f"Throttle {car['throttle'][i]}%", fill=muted, font=font_sm)
            d.rectangle((side_x + 88, y_hud + 31, side_x + 208, y_hud + 39), fill=(48, 56, 70))
            d.rectangle((side_x + 88, y_hud + 31, side_x + 88 + int(1.2 * car["throttle"][i]), y_hud + 39),
                        fill=(22, 163, 74))
            d.text((side_x + 222, y_hud + 28), f"Brake {car['brake'][i]}%", fill=muted, font=font_sm)
            d.rectangle((side_x + 292, y_hud + 31, side_x + 372, y_hud + 39), fill=(48, 56, 70))
            d.rectangle((side_x + 292, y_hud + 31, side_x + 292 + int(0.8 * car["brake"][i]), y_hud + 39),
                        fill=(225, 6, 0))
        frames.append(im.quantize(colors=128))

    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=65, loop=0, optimize=True)
    return buf.getvalue()
