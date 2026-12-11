"""Colours and symbols shared by the static charts and the dashboard."""

import colorsys

# F1's own compound colours, adjusted to read on both light and dark
# backgrounds (hard is grey rather than white). Charts pair each colour with
# a marker shape so they still work for colour-blind readers.
COMPOUND_COLORS = {
    "SOFT": "#D7261E",
    "MEDIUM": "#D99A00",
    "HARD": "#8C8C8C",
    "INTERMEDIATE": "#2E9B3E",
    "WET": "#1F6FD1",
    "UNKNOWN": "#B0B0B0",
}
COMPOUND_ORDER = list(COMPOUND_COLORS)

# matplotlib marker codes and their plotly equivalents
COMPOUND_MARKERS = {"SOFT": "o", "MEDIUM": "s", "HARD": "^", "INTERMEDIATE": "D", "WET": "v", "UNKNOWN": "x"}
COMPOUND_SYMBOLS = {
    "SOFT": "circle",
    "MEDIUM": "square",
    "HARD": "triangle-up",
    "INTERMEDIATE": "diamond",
    "WET": "triangle-down",
    "UNKNOWN": "x",
}

FALLBACK_TEAM_COLOR = "#9A9A9A"

# Brand-authentic, same-family companion tones for the second driver of each team.
# Never borrows a rival constructor's signature hue (e.g. no McLaren orange on Mercedes).
TEAMMATE_COMPANIONS = {
    "mercedes": "#93BFC3",       # Silver Arrow cool silver-teal
    "ferrari": "#FF8590",        # Bright light Rosso
    "mclaren": "#FDBA74",        # Light warm Papaya
    "red bull": "#A3C4F7",       # Bright ice-cobalt blue
    "racing bulls": "#CBD5E1",   # Crisp pearl silver-white
    "aston martin": "#9DE0BD",   # Bright mint-racing green
    "alpine": "#86D5F7",         # Light ice-Alpine blue
    "williams": "#7CC4FA",       # Sky-blue Williams companion
    "audi": "#CBD5E1",           # Brushed titanium silver
    "haas": "#E2E8F0",           # Crisp Haas white
    "cadillac": "#D9C79E",       # Champagne silver-slate
    "sauber": "#9AE6B4",         # Light mint green
    "alfa romeo": "#F2A0AE",     # Soft burgundy rose
}


def teammate_color(primary_hex: str, team: str | None = None) -> str:
    """Return a team-authentic, same-family companion colour with clear tonal contrast."""
    if team:
        low = team.lower()
        for key, companion in TEAMMATE_COMPANIONS.items():
            if key in low:
                return companion
    h = (primary_hex or "").lstrip("#")
    if len(h) == 6:
        try:
            r, g, b = (int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
            hue, lig, sat = colorsys.rgb_to_hls(r, g, b)
            new_lig = min(0.84, lig + 0.28) if lig < 0.56 else max(0.28, lig - 0.28)
            new_sat = max(0.18, sat * 0.55) if sat > 0.35 else sat
            nr, ng, nb = colorsys.hls_to_rgb(hue, new_lig, new_sat)
            return f"#{int(nr * 255):02X}{int(ng * 255):02X}{int(nb * 255):02X}"
        except ValueError:
            pass
    return "#CBD5E1"
