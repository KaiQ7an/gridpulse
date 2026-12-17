"""Paired race-clock experiments. Only inputs available at the replay boundary enter here."""

from dataclasses import dataclass

import numpy as np

from gridpulse.undercut.window import DRY, TyreModel


@dataclass(frozen=True)
class Car:
    driver: str
    tyre: str
    age: float
    fresh: str


@dataclass(frozen=True)
class Conditions:
    loss: float = 21.0
    sc: float = 0.0
    vsc: float = 0.0
    service_sd: float = 0.45
    warmup: float = 0.65
    traffic: float = 0.0
    dirty_air: float = 0.0
    cliff: float = 0.0
    extra: float = 0.0


def simulate(
    model: TyreModel,
    ahead: Car,
    chase: Car,
    gap: float,
    reply: int,
    plans: tuple[int, ...],
    horizon: int,
    env: Conditions,
    *,
    seed=42,
    runs=5000,
):
    """Positive final margin means the chaser leads. Stop on step 1 means next lap end.

    All strategies see the same two drivers' shocks and the same flag timeline.
    A neutralisation discounts pit loss and freezes relative running pace for one step.
    """
    if (
        not np.isfinite([gap, ahead.age, chase.age, *vars(env).values()]).all()
        or min(gap, ahead.age, chase.age, *vars(env).values()) < 0
        or env.sc + env.vsc > 1
        or runs < 1
        or not plans
        or ahead.driver == chase.driver
        or any(not isinstance(n, int) or not 1 <= n < horizon for n in (*plans, reply))
        or model.prior_only
        or any(c.driver not in model.base or c.tyre not in DRY or c.fresh not in DRY for c in (ahead, chase))
    ):
        raise ValueError("Expected two measured dry cars, valid probabilities and a full out-lap for each stop.")
    rng = np.random.default_rng(seed)
    flags = rng.random((horizon, runs))
    factor = np.where(flags < env.sc, 0.55, np.where(flags < env.sc + env.vsc, 0.7, 1.0))
    noise = rng.normal(0, model.noise_sd * np.sqrt(2), (horizon, runs))
    service = rng.normal(0, env.service_sd, (2, runs))
    traffic = rng.random((2, runs)) * env.traffic

    def clock(car, step, stop, idx):
        rubber = car.tyre if step <= stop else car.fresh
        age = car.age + step if step <= stop else step - stop
        onset = {"SOFT": 10, "MEDIUM": 16, "HARD": 22}[rubber]
        pace = model.lap_time(car.driver, rubber, age) + env.cliff * max(age - onset, 0) ** 2
        if step == stop + 1:
            pace += env.warmup + traffic[idx]
        cost = 0.0
        if step == stop:
            cost = np.maximum(0.0, env.loss * factor[step - 1] + service[idx] + (env.extra if idx else 0))
        return pace, cost

    results = {}
    for stop in plans:
        margin = np.full(runs, -float(gap))
        for step in range(1, horizon + 1):
            a, cost_a = clock(ahead, step, reply, 0)
            b, cost_b = clock(chase, step, stop, 1)
            drag = np.where(np.abs(margin) < 1.0, np.sign(margin) * env.dirty_air, 0.0)
            margin += np.where(factor[step - 1] == 1.0, a - b + noise[step - 1] + drag, 0.0) + cost_a - cost_b
        results[stop] = margin
    return results
