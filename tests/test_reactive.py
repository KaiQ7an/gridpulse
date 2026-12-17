import json

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from gridpulse import snapshots
from gridpulse.pitwall import app
from gridpulse.undercut.field import Plan, Runner, reactive_field
from gridpulse.undercut.field_backtest import REPORT, forecast, score, summary
from gridpulse.undercut.window import DRY, TyreModel


def duel(gap, sc=0.0, vsc=0.0):
    model = TyreModel(
        base={"A": 80.0, "B": 80.0}, offset=dict.fromkeys(DRY, 0.0), deg=dict.fromkeys(DRY, 0.05), noise_sd=0.0
    )
    cars = tuple(Runner(d, i * gap, "MEDIUM", 1.0, frozenset(["MEDIUM"])) for i, d in enumerate("AB"))
    return reactive_field(model, cars, 10, 20.0, driver="B", fresh="HARD", sc=sc, vsc=vsc, runs=50)


def test_cover_cost_and_gap():
    policies, pairs = duel(1.0)
    assert policies["A"].step > 2
    assert pairs[Plan(1, "HARD")][2].tolist() == [1.0, 0.0]
    for fixed, dynamic, changes in duel(2.1)[1].values():
        np.testing.assert_array_equal(fixed, dynamic)
        assert not changes.any()


@pytest.mark.parametrize("sc,vsc", [(1.0, 0.0), (0.0, 1.0)])
def test_discount_advance_keeps_selected_plan(sc, vsc):
    _, pairs = duel(12.0, sc, vsc)
    assert pairs[Plan(6, "HARD")][2].tolist() == [1.0, 0.0]


def test_history_ignores_future_laps_and_results():
    data = snapshots.load_race(2025, 4, "R")
    laps = data["laps"]
    args = 23, data["total_laps"], data["pit_loss_ref"], 1
    names, first = forecast(laps, *args)
    assert len(names) == 20
    _, second = forecast(laps[laps.LapNumber <= 23], *args)
    for a, b in zip(first, second):
        np.testing.assert_array_equal(a, b)
    for ranks in first[:2]:
        assert np.all(np.sort(ranks, axis=1) == np.arange(1, 21))
    assert forecast(laps, 10, *args[1:]) == "Pitting"


def test_score_uses_ranked_drivers_and_pooled_rmse():
    order = np.array([[1, 2, 3, 4]])
    results = pd.DataFrame({"Abbreviation": list("ABCD"), "Position": [4, 2, 3, np.nan]})
    row = score((list("ABCD"), (order, order, np.zeros(4))), results)
    assert row["n"] == 3 and row["unranked"] == 1
    assert row["Dynamic"] == pytest.approx([1, np.sqrt(3), 1 / 3])
    zero = score((list("ABCD"), (order, order, np.zeros(4))), results.assign(Position=[1, 2, 3, 4]))
    assert summary([row, zero])[2]["RMSE"] == pytest.approx(np.sqrt(9 / 7))


def test_report_coverage():
    data = json.loads(REPORT.read_text())
    assert len(data["rows"]) + sum(data["skipped"].values()) == 213
    assert len({(r["year"], r["round"], r["percent"]) for r in data["rows"]}) == len(data["rows"])


def test_mode_switch_and_history(monkeypatch):
    monkeypatch.setenv("GRIDPULSE_OFFLINE", "1")
    at = AppTest.from_file(app.__file__, default_timeout=60)
    at.query_params.update(year="2026", round="3", lap="9", mode="replay", view="Strategy")
    at.run()
    assert not at.exception
    at.radio(key="field_policy").set_value("Fixed").run()
    assert not at.exception and any(c.key == "field_distribution" for c in at.get("plotly_chart"))

    def render():
        from gridpulse.pitwall.field_view import history

        history()

    at = AppTest.from_function(render).run()
    at.selectbox(key="field_year").set_value(2025).run()
    assert not at.exception
