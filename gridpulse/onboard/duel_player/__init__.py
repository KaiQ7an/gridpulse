"""Frontend bundle loader and Streamlit component wrapper for the 3D/2D duel player."""

from pathlib import Path

import streamlit.components.v1 as components

ASSET_DIR = Path(__file__).resolve().parent
_component = components.declare_component("gridpulse_duel_player", path=str(ASSET_DIR))


def render_component(duel: dict, *, dark: bool, key: str):
    """Render the interactive WebGL/2D duel player via Streamlit custom component."""
    return _component(duel=duel, dark=dark, key=key, default=None)


def read_asset(name: str) -> str:
    """Read a UTF-8 asset file from the `duel_player` frontend bundle."""
    return (ASSET_DIR / name).read_text(encoding="utf-8")
