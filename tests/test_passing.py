import json

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from gridpulse.pitwall import app
from gridpulse.undercut.field_backtest import REPORT, summary
from gridpulse.undercut.passing import BASE, PROFILE, estimate, exchanges


@pytest.fixture
def crossing():
    return pd.DataFrame(
        dict(
            Driver=list("ABAB"),
            LapNumber=[3, 3, 4, 4],
            Time=pd.to_timedelta([70, 70.6, 141, 140], unit="s"),
            TrackStatus="1",
            Compound="HARD",
            Stint=1,
            PitInTime=pd.Series([pd.NaT] * 4, dtype="timedelta64[ns]"),
            PitOutTime=pd.Series([pd.NaT] * 4, dtype="timedelta64[ns]"),
            IsAccurate=True,
        )
    )


def test_clean_adjacent_crossing_and_missing_car(crossing):
    assert exchanges(crossing) == (1, 1)
    assert exchanges(crossing.iloc[:-1]) == (0, 0)
    crossing.loc[3, "Time"] = pd.Timedelta(seconds=142)
    assert exchanges(crossing) == (1, 0)


@pytest.mark.parametrize(
    "column,value",
    [
        ("PitInTime", pd.Timedelta(seconds=120)),
        ("PitOutTime", pd.Timedelta(seconds=100)),
        ("Stint", 2),
        ("TrackStatus", "4"),
        ("Compound", "WET"),
        ("IsAccurate", False),
    ],
)
def test_filtered_crossings(crossing, column, value):
    crossing.loc[2, column] = value
    assert exchanges(crossing) == (0, 0)


def test_prior_only_and_smoothing():
    history = [dict(year=2023, key=1, n=100, flips=0), dict(year=2023, key=2, n=100, flips=20)]
    result = estimate(history, 2024, 1)
    assert result["ease"] == pytest.approx(0.39)
    assert estimate(history, 2023, 1)["ease"] == BASE
    assert estimate(history, 2024, 3)["ease"] == BASE
    history.extend([dict(year=y, key=1, n=100, flips=99) for y in [2024, 2025]])
    assert estimate(history, 2024, 1) == result


def test_report_and_toggle(monkeypatch):
    reports = json.loads(REPORT.read_text())["rows"]
    assert all(r["Circuit"] == r["Traffic"] for r in reports if not r["history"])
    assert "Circuit" in {row["Policy"] for row in summary(reports)}
    assert estimate(json.loads(PROFILE.read_text()), 2026, 22)["ease"] < BASE
    monkeypatch.setenv("GRIDPULSE_OFFLINE", "1")
    at = AppTest.from_file(app.__file__, default_timeout=60)
    at.query_params.update(year="2026", round="3", lap="9", mode="replay", view="Strategy")
    at.run()
    at.toggle(key="field_traffic").set_value(True).run()
    at.toggle(key="field_history").set_value(True).run()
    assert not at.exception
    assert not any(s.key == "field_ease" for s in at.slider)
    assert any("Suzuka" in c.value and "Suggested ease" in c.value for c in at.caption)
