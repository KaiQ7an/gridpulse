import json

import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

from gridpulse import snapshots
from gridpulse.pitwall import app
from gridpulse.undercut.field import Runner
from gridpulse.undercut.field_backtest import REPORT, forecast, summary
from gridpulse.undercut.traffic import Strategy, resolve, strategies, traffic_field
from gridpulse.undercut.window import DRY, TyreModel


@pytest.fixture
def field():
    cars = tuple(Runner(d, i * 2.0, "MEDIUM", 10.0, frozenset(["MEDIUM", "HARD"])) for i, d in enumerate("ABC"))
    model = TyreModel(
        base=dict.fromkeys("ABC", 80.0), offset=dict.fromkeys(DRY, 0.0), deg=dict.fromkeys(DRY, 0.0), noise_sd=0.0
    )
    return model, cars


def test_two_stop_cost_and_eligibility(field):
    model, cars = field
    plans = strategies(model, cars[0], 10, 20.0)
    assert plans[2][0] == pytest.approx(841.3)
    assert plans[1][0] == pytest.approx(820.65)
    assert plans[0][0] == 800.0
    car = Runner("A", 0.0, "MEDIUM", 7.0, frozenset(["MEDIUM"]))
    assert list(strategies(model, car, 2, 20.0)) == [1]
    assert strategies(model, car, 3, 20.0, "MEDIUM")[2][1].stops == ((1, "SOFT"), (2, "MEDIUM"))
    model.deg = dict.fromkeys(DRY, 0.3)
    best = strategies(model, car, 50, 20.0)
    assert best[2][0] < best[1][0]
    (k, _), (j, _) = best[2][1].stops
    assert 0 < k < j < 50
    lengths = [k, j - k, 50 - j]
    assert best[2][0] == pytest.approx(4000 + 41.3 + 0.3 * (7 * k + sum(n * (n + 1) / 2 for n in lengths)))


def test_pass_queue_and_neutralisation():
    clocks = np.array([[0.0, 0.5], [0.0, 0.5], [0.0, 0.5]])
    pace = np.tile([80.0, 79.0], (3, 1))
    result, passes, lost = resolve(
        clocks, pace, np.array([True, True, False]), np.array([[0.0, 0.0], [0.0, 0.99], [0.0, 0.0]]), 0.2, 0.8
    )
    assert passes.tolist() == [[False, True], [False, False], [False, False]]
    np.testing.assert_allclose(result, [[80.0, 79.6], [80.0, 80.05], [0.0, 0.5]])
    np.testing.assert_allclose(lost[:, 1], [0.1, 0.55, 0.0])


def test_train_allows_only_disjoint_moves():
    result, passes, _ = resolve(
        np.array([[0.0, 0.1, 0.2, 0.3]]),
        np.array([[82.0, 81.0, 80.0, 79.0]]),
        np.array([True]),
        np.zeros((1, 4)),
        0.0,
        1.0,
    )
    assert result.argsort().tolist() == [[1, 0, 3, 2]]
    assert passes.tolist() == [[False, True, False, True]]


def test_pit_changes_are_not_passes(field):
    _, out = traffic_field(*field, "A", 8, "HARD", 20.0, runs=50, dynamic=False, ease=0.0)
    assert np.all(out[Strategy(((1, "HARD"),))].ranks[:, 0] == 3)
    for result in out.values():
        assert not result.passes.any()
        assert not result.changed.any()
        assert np.all(np.sort(result.ranks, axis=1) == [1, 2, 3])


def test_dynamic_advances_but_keeps_driver_plan(field):
    model, cars = field
    model.deg = dict.fromkeys(DRY, 0.15)
    _, out = traffic_field(model, cars, "A", 35, "HARD", 20.0, runs=30, sc=1.0)
    for result in out.values():
        assert result.changed.tolist() == [0.0, 1.0, 1.0]
        assert not result.passes.any()
        assert not result.lost.any()


def test_full_history_and_boundary():
    rows = json.loads(REPORT.read_text())["rows"]
    assert summary(rows)[-1]["Policy"] == "Traffic"
    assert all(0 <= r["Traffic"][2] <= 1 for r in rows)
    data = snapshots.load_race(2026, 3, "R")
    laps = data["laps"]

    def predict(frame):
        return forecast(frame, 9, data["total_laps"], data["pit_loss_ref"], 17, include_traffic=True)[1][-1]

    order = predict(laps)
    assert order.shape == (1000, 22)
    assert np.all(np.sort(order, axis=1) == np.arange(1, 23))
    np.testing.assert_array_equal(order, predict(laps[laps.LapNumber <= 9]))


def test_traffic_replay(monkeypatch):
    monkeypatch.setenv("GRIDPULSE_OFFLINE", "1")
    at = AppTest.from_file(app.__file__, default_timeout=60)
    at.query_params.update(year="2025", round="4", lap="23", mode="replay", view="Strategy")
    at.run()
    at.toggle(key="field_traffic").set_value(True).run()
    assert not at.exception
    assert any("→" in label for label in at.selectbox(key="field_order").options)
    at.slider(key="field_ease").set_value(0).run()
    assert not at.exception
    table = next(t.value for t in at.dataframe if "Passes" in t.value.columns)
    assert table["Passes"].eq(0).all()
    at.toggle(key="field_traffic").set_value(False).run()
    assert not at.exception
