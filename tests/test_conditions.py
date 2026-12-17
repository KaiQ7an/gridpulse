import json

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from gridpulse.pitwall import app
from gridpulse.undercut.conditions import REPORT, counts, crossover, estimate, features, observation


def test_weather_cutoff():
    weather = pd.DataFrame(
        dict(Time=pd.to_timedelta([20, 70], unit="s"), Rainfall=[False, True], TrackTemp=[20.0, 45.0])
    )
    assert observation(weather, pd.Timedelta(seconds=60)) == (False, 20.0)
    assert observation(weather, pd.Timedelta(seconds=400)) == (None, None)
    assert observation(None, pd.NaT) == (None, None)


def test_prior_only():
    records = json.loads(REPORT.read_text())["records"]
    inputs = features(20, 60, False, 32.0)
    assert estimate(counts(records, 2023), 46, inputs) is None
    table = counts(records, 2025)
    assert table == counts([r for r in records if r["year"] < 2025], 2025)
    probs, base, n, local = estimate(table, 46, inputs)
    assert 0 < local < n
    assert np.all(probs >= 0) and probs.sum() == pytest.approx(1)
    assert base.sum() == pytest.approx(1)


def test_change_and_return():
    plans = dict(crossover(12, 10, 3, 5, 6, 3))
    assert plans[()] == 0
    assert plans[2, 7] == -10
    assert plans[2,] == -5
    assert plans[3, 7] == -4
    assert crossover(3, 22, 1, 1, 6, 3) == [((), 0)]
    with pytest.raises(ValueError):
        crossover(10, 20, 9, 3, 4, 3)


def test_strategy_conditions(monkeypatch):
    monkeypatch.setenv("GRIDPULSE_OFFLINE", "1")
    at = AppTest.from_file(app.__file__, default_timeout=60)
    at.query_params.update(year="2026", round="3", lap="9", mode="replay", view="Strategy")
    at.run()
    assert not at.exception
    at.toggle(key="field_risk").set_value(True).run()
    at.selectbox(key="cross_tyres").set_value("Wet → Slick").run()
    assert not at.exception
    assert any(c.key == "field_distribution" for c in at.get("plotly_chart"))
    at.slider(key="lap").set_value(52).run()
    assert not at.exception
