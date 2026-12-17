"""Paired full-field dry race scenarios using only the current tower and known tyre history."""

from dataclasses import dataclass

import numpy as np

from gridpulse.undercut.window import DRY, TyreModel, compounds_allowed


@dataclass(frozen=True)
class Runner:
    driver: str
    gap: float
    tyre: str
    age: float
    used: frozenset[str]


@dataclass(frozen=True)
class Plan:
    step: int  # zero means no further stop
    fresh: str = ""

    def label(self, lap):
        return f"L{lap + self.step} · {self.fresh.title()}" if self.step else "Stay out"


def runners(tower, laps, lap):
    """Include every running driver or decline the scenario. A timed lap gap already includes laps lost."""
    active = tower[~tower.Out].sort_values("Pos")
    if active.Pit.any():
        raise ValueError("A stop is still in progress. Advance the replay past the out-lap.")
    if active[["TyreAge", "GapSeconds"]].isna().any().any() or not active.Compound.isin(DRY).all():
        raise ValueError("Every running car needs a timed gap and dry tyre data.")
    used = laps[laps.LapNumber <= lap].groupby("Driver").Compound.agg(lambda x: frozenset(x.dropna()))
    return tuple(
        Runner(r.Driver, float(r.GapSeconds), r.Compound, float(r.TyreAge), used[r.Driver]) for r in active.itertuples()
    )


def stay_allowed(car):
    return len(car.used.intersection(DRY)) >= 2 or bool(car.used.intersection({"WET", "INTERMEDIATE"}))


def best_rival(model, car, left, loss, warmup):
    """Minimum deterministic elapsed time, either stay or make one more stop."""
    steps = np.arange(1, left + 1)
    old = np.cumsum(model.lap_time(car.driver, car.tyre, car.age + steps))
    best, plan = (old[-1] if stay_allowed(car) else np.inf), Plan(0)
    for tyre in DRY if stay_allowed(car) else compounds_allowed(car.used):
        new = np.cumsum(model.lap_time(car.driver, tyre, steps))
        times = old[:-1] + new[-2::-1] + loss + warmup
        i = int(times.argmin())
        if times[i] < best:
            best, plan = times[i], Plan(i + 1, tyre)
    return plan


def _plans(model, cars, driver, left, fresh, loss, sc, vsc, service_sd, warmup, runs):
    names = [c.driver for c in cars]
    if (
        len(set(names)) != len(cars)
        or len(cars) < 2
        or driver not in names
        or left < 2
        or runs < 1
        or model.prior_only
        or fresh not in DRY
        or not np.isfinite([loss, sc, vsc, service_sd, warmup, model.noise_sd]).all()
        or min(loss, sc, vsc, service_sd, warmup, model.noise_sd) < 0
        or sc + vsc > 1
    ):
        raise ValueError("Choose a valid field, driver, dry compound and scenario with at least two laps left.")
    if any(
        c.driver not in model.base
        or c.tyre not in DRY
        or c.tyre not in c.used
        or not np.isfinite([c.gap, c.age, model.base[c.driver]]).all()
        or min(c.gap, c.age) < 0
        for c in cars
    ):
        raise ValueError("Waiting for measured dry pace and valid timing for all running cars.")
    idx = names.index(driver)
    focus = cars[idx]
    if not stay_allowed(focus) and fresh not in compounds_allowed(focus.used):
        raise ValueError("Choose a different dry compound for the final stint.")
    policies = {c.driver: best_rival(model, c, left, loss, warmup) for c in cars}
    plans = [Plan(k, fresh) for k in (1, 4, 6) if k < left]
    if stay_allowed(focus):
        plans.append(Plan(0))
    if policies[driver] not in plans:
        plans.append(policies[driver])
    return policies, plans


def simulate_field(
    model: TyreModel,
    cars: tuple[Runner, ...],
    driver: str,
    left: int,
    fresh: str,
    loss: float,
    *,
    sc=0.0,
    vsc=0.0,
    service_sd=0.45,
    warmup=0.65,
    runs=5000,
    seed=42,
):
    """Return plans and run-by-car ranks. Rival choices and shocks are paired across all focal plans."""
    policies, plans = _plans(model, cars, driver, left, fresh, loss, sc, vsc, service_sd, warmup, runs)
    idx = next(i for i, c in enumerate(cars) if c.driver == driver)
    rng = np.random.default_rng(seed)
    flags = rng.random((runs, left))
    green = flags >= sc + vsc
    discounts = np.where(flags < sc, 0.55, np.where(green, 1.0, 0.70))
    # Independent Gaussian lap errors sum exactly to a Gaussian conditional on green lap count.
    noise = rng.normal(size=(runs, len(cars))) * (np.sqrt(green.sum(axis=1)) * model.noise_sd)[:, None]
    service = rng.normal(0, service_sd, size=noise.shape)
    steps = np.arange(1, left + 1)

    def clock(i, plan):
        car = cars[i]
        pace = model.lap_time(car.driver, car.tyre, car.age + steps)
        cost = 0.0
        if plan.step:
            k = plan.step
            pace[k:] = model.lap_time(car.driver, plan.fresh, steps[:-k])
            pace[k] += warmup
            cost = np.maximum(0.0, loss * discounts[:, k - 1] + service[:, i])
        return car.gap + noise[:, i] + np.einsum("ij,j->i", green, pace) + cost

    clocks = np.column_stack([clock(i, policies[c.driver]) for i, c in enumerate(cars)])
    ranks = {}
    for plan in plans:
        clocks[:, idx] = clock(idx, plan)
        order = clocks.argsort(axis=1, kind="stable")
        ranks[plan] = order.argsort(axis=1) + 1
    return policies, ranks


def reactive_field(model, cars, left, loss, *, driver=None, fresh=None, sc=0.0, vsc=0.0, runs=5000, seed=42):
    """Compare fixed and reacting plans with common draws. With no driver, all cars can react.

    A car can advance its stop for a discount or cover a close chaser on the following
    lap. Before its only stop each car follows its original tyres, so all pre-stop
    gaps can be computed once, without conditioning on future flags or lap times.
    """
    if not cars:
        raise ValueError("Empty field")
    anchor = cars[0]
    tyre = fresh if driver is not None else compounds_allowed(anchor.used)[0]
    policies, fixed = _plans(
        model, cars, driver if driver is not None else anchor.driver, left, tyre, loss, sc, vsc, 0.45, 0.65, runs
    )
    # The field experiment uses its own paired lap-by-lap noise for both policies.
    plans = list(fixed) if driver is not None else [None]
    n = len(cars)
    rng = np.random.default_rng(seed)
    flags = rng.random((left, runs))
    green = flags >= sc + vsc
    discounts = np.where(flags < sc, 0.55, np.where(green, 1.0, 0.70))
    service = rng.normal(0, 0.45, (runs, n))
    steps = np.arange(1, left + 1)
    old = np.array([model.lap_time(c.driver, c.tyre, c.age + steps) for c in cars])
    base = np.array([policies[c.driver].step for c in cars])
    # Net cost vs staying on the original set for each possible stop and tyre.
    # Use deterministic green pace for decisions. No realised future shocks enter.
    delta = np.full((left, n, len(DRY)), np.inf)
    for i, c in enumerate(cars):
        for j, t in enumerate(DRY):
            if not stay_allowed(c) and t == c.tyre:
                continue
            new = np.cumsum(model.lap_time(c.driver, t, steps))
            delta[1:, i, j] = new[-2::-1] + loss + 0.65 - np.cumsum(old[i, ::-1])[-2::-1]
    cheapest = delta.argmin(axis=2)
    costs = delta.min(axis=2)
    costs[0] = 0.0
    regret = costs - costs[base, np.arange(n)]
    # Before the first service, elapsed pace is independent of the planned stop.
    clocks = np.broadcast_to(np.asarray([c.gap for c in cars], float), (runs, n)).copy()
    before = {}
    for k in range(1, left + 1):
        clocks += green[k - 1, :, None] * (old[:, k - 1] + rng.normal(0, model.noise_sd, (runs, n)))
        if k < left - 1:
            before[k] = clocks.copy()

    def finish(stops, chosen):
        total = clocks.copy()
        for i, c in enumerate(cars):
            k = stops[:, i]
            total[:, i] += np.where(k > 0, np.maximum(0, loss * discounts[k - 1, np.arange(runs)] + service[:, i]), 0)
            for stop in np.unique(k[k > 0]):
                tyre = policies[c.driver].fresh if stop == base[i] else DRY[cheapest[stop, i]]
                if c.driver == driver:
                    tyre = chosen.fresh
                change = model.lap_time(c.driver, tyre, steps[:-stop]) - old[i, stop:]
                change[0] += 0.65
                rows = k == stop
                total[rows, i] += np.einsum("ij,i->j", green[stop:, rows], change)
        return total.argsort(axis=1, kind="stable").argsort(axis=1) + 1

    results = {}
    for plan in plans:
        target = base.copy()
        flexible = np.ones(n, bool)
        if driver is not None:
            index = next(i for i, c in enumerate(cars) if c.driver == driver)
            target[index] = plan.step
            flexible[index] = False
        original = np.broadcast_to(target, (runs, n))
        stops = original.copy()
        cover = np.zeros((runs, n), bool)
        for k in range(1, left):
            can_move = (stops == 0) | (stops > k)
            discount = (1 - discounts[k - 1, :, None]) * loss
            advance = (discount > 0) & (regret[k] <= discount)
            respond = cover & (regret[k] <= 1.0) & (stops > k)
            stops[can_move & flexible & (advance | respond)] = k
            if k == left - 1:
                break
            cover.fill(False)
            # Each stopping car can threaten the closest still-running car ahead.
            for i in np.flatnonzero((stops == k).any(axis=0)):
                rows = np.flatnonzero(stops[:, i] == k)
                gaps = before[k][rows, i, None] - before[k][rows]
                pending = (stops[rows] > k) | (stops[rows] == 0)
                gaps[~pending | (gaps <= 0) | (gaps > 2.0)] = np.inf
                nearest = gaps.argmin(axis=1)
                close = np.isfinite(gaps.min(axis=1))
                cover[rows[close], nearest[close]] = True
        results[plan] = (finish(original, plan), finish(stops, plan), (stops != original).mean(axis=0))
    return policies, results
