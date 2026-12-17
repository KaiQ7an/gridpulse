"""Complete field permutations, timing boundaries and interactive scenario controls."""

from dataclasses import replace

import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

from gridpulse.pitwall import app
from gridpulse.pitwall.data import load_race
from gridpulse.pitwall.explain import prepare
from gridpulse.pitwall.timing import timing_tower
from gridpulse.undercut.field import Plan, Runner, runners, simulate_field
from gridpulse.undercut.window import DRY, TyreModel


@pytest.fixture
def field():
    cars = tuple(Runner(d, i * 2.0, "MEDIUM", 10.0, frozenset(["MEDIUM", "HARD"])) for i, d in enumerate("ABC"))
    model = TyreModel(
        base=dict.fromkeys("ABC", 80.0), offset=dict.fromkeys(DRY, 0.0), deg=dict.fromkeys(DRY, 0.0), noise_sd=0.0
    )
    return model, cars


def test_exact_clocks_and_no_stop(field):
    model, cars = field
    policies, ranks = simulate_field(model, cars, "A", 8, "HARD", 20.0, service_sd=0, runs=20)
    assert all(p == Plan(0) for p in policies.values())
    assert np.all(ranks[Plan(0)] == [1, 2, 3])
    assert np.all(ranks[Plan(1, "HARD")] == [3, 1, 2])
    for k in (4, 6):
        np.testing.assert_array_equal(ranks[Plan(1, "HARD")], ranks[Plan(k, "HARD")])


def test_paired_shocks_and_flags(field):
    model, cars = field
    model = replace(model, noise_sd=0.8)
    _, ranks = simulate_field(model, cars, "A", 8, "HARD", 3.0)
    np.testing.assert_array_equal(ranks[Plan(1, "HARD")], ranks[Plan(6, "HARD")])
    _, flags = simulate_field(model, cars, "A", 8, "HARD", 3.0, sc=1.0, service_sd=0, warmup=0.0)
    assert np.all(flags[Plan(1, "HARD")] == [1, 2, 3])


def test_final_two_laps_and_required_change(field):
    model, cars = field
    cars = tuple(replace(c, used=frozenset(["MEDIUM"])) for c in cars)
    policies, ranks = simulate_field(model, cars, "B", 2, "HARD", 20.0)
    assert all(p.step == 1 and p.fresh != "MEDIUM" for p in policies.values())
    assert Plan(0) not in ranks
    with pytest.raises(ValueError):
        simulate_field(model, cars, "B", 2, "MEDIUM", 20.0)


@pytest.mark.parametrize("options", [{"sc": 0.7, "vsc": 0.5}, {"service_sd": -1}, {"warmup": np.nan}, {"runs": 0}])
def test_invalid_inputs(field, options):
    with pytest.raises(ValueError):
        simulate_field(*field, "A", 8, "HARD", 20.0, **options)


@pytest.mark.parametrize("year,rnd,lap,size", [(2025, 4, 23, 20), (2026, 3, 9, 22), (2026, 4, 23, 18)])
def test_snapshot_ranks_and_replay_boundary(year, rnd, lap, size, monkeypatch):
    monkeypatch.setenv("GRIDPULSE_OFFLINE", "1")
    race = load_race(year, rnd)
    tower = timing_tower(race.laps, lap, race.retired, race.entrants)
    cars = runners(tower, race.laps, lap)
    assert len(cars) == size
    assert runners(tower, race.laps[race.laps.LapNumber <= lap], lap) == cars
    context = prepare(race, tower, lap)
    args = (
        context.model,
        cars,
        cars[0].driver,
        race.total_laps - lap,
        "HARD" if cars[0].tyre != "HARD" else "MEDIUM",
        context.loss,
    )
    _, orders = simulate_field(*args, sc=0.01, vsc=0.01)
    _, repeat = simulate_field(*args, sc=0.01, vsc=0.01)
    for plan, order in orders.items():
        assert order.shape == (5000, size)
        assert np.all(np.sort(order, axis=1) == np.arange(1, size + 1))
        np.testing.assert_array_equal(order, repeat[plan])
        assert (order <= 3).mean(axis=0).sum() == pytest.approx(3)
    with pytest.raises(ValueError):
        runners(tower.assign(Pit=True), race.laps, lap)
    with pytest.raises(ValueError):
        runners(tower.assign(GapSeconds=np.nan), race.laps, lap)


def test_field_controls(monkeypatch):
    monkeypatch.setenv("GRIDPULSE_OFFLINE", "1")
    at = AppTest.from_file(app.__file__, default_timeout=60)
    at.query_params.update(year="2025", round="4", lap="23", mode="replay", view="Strategy")
    at.run()
    assert not at.exception
    at.selectbox(key="field_driver").set_value("NOR").run()
    at.slider(key="field_sc").set_value(4).run()
    assert not at.exception
    assert any(c.key == "field_distribution" for c in at.get("plotly_chart"))
    at.slider(key="lap").set_value(1).run()
    assert not at.exception and not any(c.key == "field_distribution" for c in at.get("plotly_chart"))
