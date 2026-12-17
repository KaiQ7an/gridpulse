"""Fixed vs reactive policies on identical historical running fields and random draws."""

import json
from collections import Counter
from pathlib import Path

import numpy as np

from gridpulse import snapshots
from gridpulse.pitwall.events import lap_status
from gridpulse.pitwall.timing import timing_tower
from gridpulse.stints.pace import clean_race_laps
from gridpulse.undercut.analysis import pit_loss_now, pit_stops
from gridpulse.undercut.field import reactive_field, runners
from gridpulse.undercut.passing import PROFILE, estimate
from gridpulse.undercut.traffic import traffic_field
from gridpulse.undercut.window import fit_tyre_model

REPORT = Path(__file__).with_name("field_scores.json")


def forecast(laps, lap, total, reference, seed, *, include_traffic=False, circuit_ease=None):
    known = laps[laps.LapNumber <= lap]
    if lap_status(known).get(lap) != "Green":
        return "Flag"
    # Same-distance crossings only. Do not use final retirement status.
    current = known[known.LapNumber == lap]
    if current.PitInTime.notna().any():
        return "Pitting"
    if current.Time.isna().any() or current.empty:
        return "Timing"
    tower = timing_tower(current, lap, official=False)
    if not tower.Compound.isin(["SOFT", "MEDIUM", "HARD"]).all() or tower.TyreAge.isna().any():
        return "Tyres"
    model = fit_tyre_model(clean_race_laps(known))
    if model is None or len(tower) < 2 or not set(tower.Driver) <= model.base.keys():
        return "Pace"
    loss, _ = pit_loss_now(pit_stops(known), "Green", reference)
    if not loss:
        return "Pit loss"
    cars = runners(tower, known, lap)
    _, results = reactive_field(model, cars, total - lap, loss, sc=0.01, vsc=0.01, runs=1000, seed=seed)
    predictions = results[None]
    if include_traffic:
        _, traffic = traffic_field(model, cars, None, total - lap, None, loss, sc=0.01, vsc=0.01, runs=1000, seed=seed)
        predictions = (*predictions, traffic[None].ranks)
        if circuit_ease is not None:
            _, circuit = traffic_field(
                model, cars, None, total - lap, None, loss, sc=0.01, vsc=0.01, runs=1000, seed=seed, ease=circuit_ease
            )
            predictions = (*predictions, circuit[None].ranks)
    return [c.driver for c in cars], predictions


def score(prediction, results):
    names, (fixed, dynamic, changes, *extra) = prediction
    truth = results.set_index("Abbreviation").Position.reindex(names).to_numpy(dtype=float, na_value=np.nan)
    mask = np.isfinite(truth)
    if not mask.any():
        return None
    row = dict(n=int(mask.sum()), unranked=int((~mask).sum()), changed=float(changes.mean()))
    policies = {"Current": np.arange(1, len(names) + 1)[None, :], "Fixed": fixed, "Dynamic": dynamic}
    if extra:
        policies["Traffic"] = extra[0]
    if len(extra) > 1:
        policies["Circuit"] = extra[1]
    for name, ranks in policies.items():
        error = ranks.mean(axis=0)[mask] - truth[mask]
        brier = ((ranks[:, mask] <= 3).mean(axis=0) - (truth[mask] <= 3)) ** 2
        row[name] = [float(abs(error).mean()), float(np.sqrt((error**2).mean())), float(brier.mean())]
    return row


def summary(rows):
    weights = [r["n"] for r in rows]
    output = []
    for policy in ("Current", "Fixed", "Dynamic", "Circuit", "Traffic"):
        if policy not in rows[0]:
            continue
        metrics = np.asarray([r[policy] for r in rows])
        metrics[:, 1] **= 2
        mae, mse, brier = np.average(metrics, axis=0, weights=weights)
        output.append({"Policy": policy, "MAE": mae, "RMSE": float(np.sqrt(mse)), "Podium Brier": brier})
    return output


def run():
    rows = []
    skipped = Counter()
    history = json.loads(PROFILE.read_text())
    for year, count in [(2024, 24), (2025, 24), (2026, 23)]:
        for rnd in range(1, count + 1):
            data = snapshots.load_race(year, rnd, "R")
            total = data["total_laps"]
            setting = estimate(history, year, data["circuit_key"])
            for percent in (33, 50, 75):
                lap = round(total * percent / 100)
                prediction = forecast(
                    data["laps"],
                    lap,
                    total,
                    data["pit_loss_ref"],
                    year * 10000 + rnd * 100 + percent,
                    include_traffic=True,
                    circuit_ease=setting["ease"],
                )
                if isinstance(prediction, str):
                    skipped[prediction] += 1
                    continue
                metrics = score(prediction, data["results"])
                if metrics:
                    rows.append(
                        dict(
                            year=year,
                            round=rnd,
                            lap=lap,
                            percent=percent,
                            ease=setting["ease"],
                            history=setting["n"],
                            **metrics,
                        )
                    )
                else:
                    skipped["Unranked"] += 1
            print(year, rnd, len(rows), flush=True)
    REPORT.write_text(json.dumps(dict(rows=rows, skipped=skipped), allow_nan=False, indent=1) + "\n")


if __name__ == "__main__":
    run()
