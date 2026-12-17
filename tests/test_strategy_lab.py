import json

import numpy as np
import pandas as pd
import pytest

from gridpulse.undercut.crew import crew_report, faster_stops
from gridpulse.undercut.evaluation import REPORT, calibration, scores
from gridpulse.undercut.simulation import Car, Conditions, simulate
from gridpulse.undercut.window import DRY, TyreModel


def duel(env, plans=(1,), noise=0.0, horizon=3):
    model = TyreModel(
        base={"A": 80.0, "B": 80.0}, offset=dict.fromkeys(DRY, 0.0), deg=dict.fromkeys(DRY, 0.1), noise_sd=noise
    )
    return simulate(model, Car("A", "MEDIUM", 20, "HARD"), Car("B", "MEDIUM", 20, "HARD"), 1.2, 2, plans, horizon, env)


def test_duel_matches_hand_clock_and_uses_paired_noise():
    # A runs ages 21/22/1 and B runs 21/1/2. Gain = 2 s against a 1.2 s deficit.
    np.testing.assert_allclose(duel(Conditions(service_sd=0))[1], 0.8)
    both = duel(Conditions(), (1, 2), 0.35)
    assert len(both[1]) == 5000
    np.testing.assert_allclose(both[1] - both[2], 2.0)
    np.testing.assert_allclose(duel(Conditions(extra=1.0), noise=0.35)[1], both[1] - 1.0)
    np.testing.assert_array_equal(duel(Conditions(), (2, 1), 0.35)[1], both[1])


def test_flags_and_wear():
    np.testing.assert_allclose(duel(Conditions(sc=1, service_sd=0))[1], -1.2)
    np.testing.assert_allclose(duel(Conditions(cliff=0.01, service_sd=0))[1], 1.16)
    assert np.ptp(duel(Conditions(sc=0.5, service_sd=0))[1]) > 10


@pytest.mark.parametrize(
    "env,plans", [(Conditions(sc=0.8, vsc=0.3), (1,)), (Conditions(extra=-1), (1,)), (Conditions(), (3,))]
)
def test_guardrails(env, plans):
    with pytest.raises(ValueError):
        duel(env, plans)


def test_crew_masks_future_and_compares_with_same_team():
    entrants = pd.DataFrame(dict(Driver=["A", "B"], Team=["T", "T"]))
    stops = pd.DataFrame(
        dict(
            Driver=["A", "A", "B", "B"],
            Lap=[2, 6, 6, 10],
            PosBefore=[3] * 4,
            PosAfter=[2] * 4,
            Neutralised=[False] * 4,
            Stationary=[2.0, 2.0, 3.5, 20.0],
            LaneTime=[20.0, 21.0, 23.0, 30.0],
        )
    )
    summary, done = crew_report(stops, entrants, 10)
    assert summary.iloc[0].Timed == 3 and summary.iloc[0].StackStops == 2
    assert summary.iloc[0].Slow == pytest.approx(1 / 3)
    assert done["Lane excess (s)"].iloc[-1] == 3
    battles = pd.DataFrame(
        dict(
            FirstStop=["A", "A"],
            Lap=[2, 6],
            Rival=["B", "B"],
            RivalStopLap=[6, 10],
            GapBefore=[0.3, 0.7],
            GapAfter=[0.9, 0.2],
        )
    )
    assert faster_stops(done, battles, 10, 1.2)["Flips result"].tolist() == [True]
    assert faster_stops(done, battles, 10, 0.5)["Flips result"].tolist() == [False]


def test_report_bins_and_errors():
    assert scores([-3, 4])["mae"] == 3.5
    assert calibration([(0, 0), (1, 1)])[-1]["actual"] == 1.0
    for r in json.loads(REPORT.read_text()):
        assert sum(b["n"] for b in r["calibration"]) == r["battles"]
        assert r["pace"]["n"] == r["last"]["n"]
        assert 0 <= r["brier"] <= 1


def test_interactive_replay_and_completed_crews(monkeypatch):
    from streamlit.testing.v1 import AppTest

    from gridpulse.pitwall import app

    monkeypatch.setenv("GRIDPULSE_OFFLINE", "1")
    for view, lap, widget, value, chart in [
        ("Strategy", "23", "mc_sc", 5, "mc_margins"),
        ("Pit stops", "50", "crew_save", 0.5, "crew_distribution"),
    ]:
        at = AppTest.from_file(app.__file__, default_timeout=60)
        at.query_params.update(year="2025", round="4", lap=lap, mode="replay", view=view)
        at.run()
        assert not at.exception
        if view == "Strategy":
            assert any("2024 calibration" in msg.value for msg in at.info)
        at.slider(key=widget).set_value(value).run()
        if view == "Strategy":
            assert not any("2024 calibration" in msg.value for msg in at.info)
        assert not at.exception
        assert any(c.key == chart for c in at.get("plotly_chart"))


def test_temperature_scaling_softens_extremes_and_keeps_order():
    from gridpulse.undercut.calibration import adjust, fit_temperature

    temperature = fit_temperature([(0.99, 1), (0.99, 1), (0.99, 0), (0.01, 0), (0.01, 0), (0.01, 1)])
    assert adjust(0.99, temperature) == pytest.approx(2 / 3)
    assert adjust(0.5, temperature) == 0.5
    probs = adjust([0, 0.2, 0.5, 0.8, 1], temperature)
    assert np.all(np.diff(probs) > 0) and 0 < probs[0] < probs[-1] < 1
    with pytest.raises(ValueError):
        adjust(np.nan, temperature)
    with pytest.raises(ValueError):
        fit_temperature([(0.9, 1), (0.8, 1)])


def test_temporal_calibration_report():
    reports = json.loads(REPORT.read_text())
    assert [r["year"] for r in reports] == [2024, 2025, 2026]
    assert len({r["temperature"] for r in reports}) == 1
    for r in reports:
        assert sum(row["n"] for row in r["adjusted_bins"]) == r["battles"]
        assert 0 <= r["adjusted_brier"] <= 1
