"""Small, validated links shared by the replay and analysis pages."""

from urllib.parse import urlencode

import pandas as pd
import streamlit as st

from gridpulse.pitwall import event_names
from gridpulse.pitwall.data import completed_races


@st.cache_data(ttl=3600, show_spinner=False)
def cached_races(year: int) -> pd.DataFrame:
    return completed_races(year)


def integer(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def driver_codes(value: str) -> list[str]:
    return list(dict.fromkeys(c.strip().upper() for c in value.split(",") if c.strip()))[:6]


def select_season(years, *, key: str, target=None) -> int:
    """Keep the selected season when navigation removes another page's widget state."""
    years = list(years)
    ss = st.session_state
    if key not in ss and ss.get("selected_year") in years:
        ss[key] = ss.selected_year
    year = (st.sidebar if target is None else target).selectbox("Season", years, key=key)
    ss.selected_year = year
    return year


def default_round(year: int, rounds: list[int]) -> int:
    """Carry the current weekend across pages, otherwise start at the season opener."""
    selected = st.session_state.get("selected_race")
    if selected and selected[0] == year and selected[1] in rounds:
        return selected[1]
    return min(rounds)


def select_event(year: int, races: pd.DataFrame, requested: int | None, *, label: str, key: str) -> int:
    """Return the selected row position. Only a new, valid link overrides a manual pick."""
    rounds = races["RoundNumber"].astype(int).tolist()
    labels = [
        f"R{r.RoundNumber} · {event_names.title(year, r.EventName, getattr(r, 'Location', ''))}"
        + (" · Sprint" if "sprint" in str(getattr(r, "EventFormat", "")).lower() else "")
        for r in races.itertuples()
    ]
    if requested in rounds:
        st.session_state[key] = rounds.index(requested)
    elif st.session_state.get(key) not in range(len(rounds)):
        st.session_state[key] = rounds.index(default_round(year, rounds))
    return st.sidebar.selectbox(label, range(len(rounds)), format_func=labels.__getitem__, key=key)


def replay_params(year: int, round_number: int, kind: str = "R", *, lap: int | None = None,
                  focus: list[str] | None = None, view: str = "Gaps", no_spoilers: bool = False) -> dict[str, str]:
    params = {"year": str(year), "round": str(round_number)}
    if kind == "S":
        params["session"] = "sprint"
    if lap is not None:
        params["lap"] = str(lap)
    if focus is not None:
        params["drivers"] = ",".join(focus)
    if view != "Gaps":
        params["view"] = view
    if no_spoilers:
        params["mode"] = "replay"
    return params


def url(page: str, **params) -> str:
    return f"./{page}?{urlencode({k: v for k, v in params.items() if v is not None})}"
