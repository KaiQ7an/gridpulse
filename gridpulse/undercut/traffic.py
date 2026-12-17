"""Lap-resolved field experiments with two remaining stops and constrained passing."""

from dataclasses import dataclass

import numpy as np

from gridpulse.undercut.field import _plans, stay_allowed
from gridpulse.undercut.window import DRY, compounds_allowed


@dataclass(frozen=True)
class Strategy:
    stops: tuple[tuple[int, str], ...]

    def label(self, lap):
        return " → ".join(f"L{lap + k} {t.title()}" for k, t in self.stops) or "Stay out"


@dataclass
class Outcome:
    ranks: np.ndarray
    passes: np.ndarray
    lost: np.ndarray
    changed: np.ndarray


def strategies(model, car, left, loss, final=None):
    """Fastest legal green clock per stop count. Both ends of each stint are inclusive."""
    laps = np.arange(1, left + 1)
    old = np.r_[0.0, np.cumsum(model.lap_time(car.driver, car.tyre, car.age + laps))]
    new = {t: np.r_[0.0, np.cumsum(model.lap_time(car.driver, t, laps))] for t in DRY}
    best = {}
    if stay_allowed(car):
        best[0] = (old[-1], Strategy(()))
    first, second = np.triu_indices(left - 1, 1)
    first, second = first + 1, second + 1
    for t in DRY if final is None else [final]:
        if stay_allowed(car) or t != car.tyre:
            cost = old[1:left] + new[t][left - 1 : 0 : -1] + loss + 0.65
            k = int(cost.argmin()) + 1
            if 1 not in best or cost[k - 1] < best[1][0]:
                best[1] = (cost[k - 1], Strategy(((k, t),)))
        if left < 3:
            continue
        for mid in DRY:
            if not stay_allowed(car) and mid == t == car.tyre:
                continue
            cost = old[first] + new[mid][second - first] + new[t][left - second] + 2 * (loss + 0.65)
            j = int(cost.argmin())
            if 2 not in best or cost[j] < best[2][0]:
                best[2] = (cost[j], Strategy(((int(first[j]), mid), (int(second[j]), t))))
    return best


def resolve(clock, pace, green, draw, drag, ease):
    """Settle non-overlapping adjacent passes before pit entry. Matrices use driver columns."""
    order = clock.argsort(axis=1, kind="stable")
    rows = np.arange(len(order))[:, None]
    gaps = np.diff(clock[rows, order], axis=1)
    penalty = np.zeros_like(clock, dtype=float)
    penalty[rows, order[:, 1:]] = drag * np.maximum(0.0, 1.0 - gaps)
    free = clock + pace
    proposed = free + penalty
    edge = -np.diff(proposed[rows, order], axis=1)
    chance = np.minimum(1.0, ease * (0.5 + np.maximum(edge, 0.0)))
    success = (edge > 0) & (draw[rows, order[:, 1:]] < chance) & green[:, None]
    # A driver may take part in only one pass per lap.
    for i in range(1, success.shape[1]):
        success[:, i] &= ~success[:, i - 1]
    passed = np.zeros_like(clock, dtype=bool)
    passed[rows, order[:, 1:]] = success
    r, j = np.nonzero(success)
    order[r, j], order[r, j + 1] = order[r, j + 1].copy(), order[r, j].copy()
    # Hold queued cars behind the car ahead even when several catch up together.
    spacing = np.arange(order.shape[1]) * 0.05
    adjusted = np.maximum.accumulate(proposed[rows, order] - spacing, axis=1) + spacing
    proposed[rows, order] = adjusted
    return (
        np.where(green[:, None], proposed, clock),
        passed,
        np.where(green[:, None], np.maximum(0.0, proposed - free), 0.0),
    )


def traffic_field(
    model, cars, driver, left, fresh, loss, *, sc=0.0, vsc=0.0, drag=0.25, ease=0.65, dynamic=True, runs=1000, seed=42
):
    """Compare the selected car's schedules under identical draws. Opponents may advance either stop."""
    if not cars:
        raise ValueError("Empty field")
    anchor = cars[0]
    _plans(
        model,
        cars,
        driver if driver is not None else anchor.driver,
        left,
        fresh if driver is not None else compounds_allowed(anchor.used)[0],
        loss,
        sc,
        vsc,
        0.45,
        0.65,
        runs,
    )
    if not 0 <= ease <= 1 or not 0 <= drag <= 2:
        raise ValueError("Invalid passing or traffic setting.")
    choices = [strategies(model, c, left, loss) for c in cars]
    plans = [min(opts.values(), key=lambda p: p[0])[1] for opts in choices]
    if driver is None:
        # Historical evaluation lets every driver react without locking a focal car.
        idx, options = -1, [None]
    else:
        idx = next(i for i, c in enumerate(cars) if c.driver == driver)
        options = [p for _, p in strategies(model, cars[idx], left, loss, fresh).values()]
        for plan in [Strategy(((1, fresh),)), plans[idx]]:
            if plan not in options:
                options.append(plan)
    names = [c.driver for c in cars]
    base = np.array([model.base[d] for d in names])
    deg = np.array([model.deg[t] for t in DRY])
    offset = np.array([model.offset[t] for t in DRY])
    n = len(cars)
    rows = np.arange(runs)[:, None]
    cols = np.arange(n)
    results = {}
    for option in options:
        rng = np.random.default_rng(seed)
        schedule = np.full((3, n), left + 1, dtype=int)
        compounds = np.zeros_like(schedule)
        for i, plan in enumerate(plans):
            for j, (step, tyre) in enumerate((option if i == idx else plan).stops):
                schedule[j, i] = step
                compounds[j, i] = DRY.index(tyre)
        clock = np.broadcast_to(np.array([c.gap for c in cars], float), (runs, n)).copy()
        age = np.broadcast_to(np.array([c.age for c in cars], float), clock.shape).copy()
        tyre = np.broadcast_to([DRY.index(c.tyre) for c in cars], clock.shape).copy()
        count = np.zeros_like(clock, dtype=int)
        changed = np.zeros_like(clock, dtype=bool)
        cover = np.zeros_like(changed)
        passes = np.zeros_like(count)
        lost = np.zeros_like(clock)
        for step in range(1, left + 1):
            flag = rng.random(runs)
            green = flag >= sc + vsc
            discount = np.where(flag < sc, 0.55, np.where(green, 1.0, 0.7))
            age += 1
            pace = (
                base
                + offset[tyre]
                + deg[tyre] * age
                + 0.65 * ((age == 1) & (count > 0))
                + rng.normal(0, model.noise_sd, clock.shape)
            )
            clock, won, delay = resolve(clock, pace, green, rng.random(clock.shape), drag, ease)
            passes += won
            lost += delay
            due = schedule[count, cols]
            advance = np.zeros_like(changed)
            if dynamic:
                # Protect the selected schedule. Only pull a planned stop forward in a short window.
                advance = (
                    (due > step)
                    & (due < left)
                    & (cols != idx)
                    & (age >= 2)
                    & (((~green[:, None]) & (due - step <= 4)) | (cover & (due - step <= 2)))
                )
            pit = (due == step) | advance
            changed |= advance
            cover.fill(False)
            if dynamic and pit.any():
                order = clock.argsort(axis=1, kind="stable")
                gaps = np.diff(clock[rows, order], axis=1)
                cover[rows, order[:, :-1]] = (
                    pit[rows, order[:, 1:]] & (~pit[rows, order[:, :-1]]) & (gaps <= 2) & green[:, None]
                )
            service = rng.normal(0, 0.45, clock.shape)
            clock += pit * np.maximum(0.0, loss * discount[:, None] + service)
            tyre = np.where(pit, compounds[count, cols], tyre)
            count += pit
            age[pit] = 0
        ranks = clock.argsort(axis=1, kind="stable").argsort(axis=1) + 1
        results[option] = Outcome(ranks, passes.mean(axis=0), lost.mean(axis=0), changed.mean(axis=0))
    return dict(zip(names, plans)), results
