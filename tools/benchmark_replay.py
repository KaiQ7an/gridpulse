"""Measure offline Streamlit script reruns, excluding browser paint and network time."""

import os
from pathlib import Path
from statistics import median
from time import perf_counter

from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "gridpulse/pitwall/app.py"


def measure(page: AppTest) -> float:
    start = perf_counter()
    page.run(timeout=90)
    elapsed = (perf_counter() - start) * 1000
    if page.exception or page.error:
        raise RuntimeError((list(page.exception), list(page.error)))
    return elapsed


def main():
    os.environ["GRIDPULSE_OFFLINE"] = "1"
    home = AppTest.from_file(str(APP))
    print(f"Home first render: {measure(home):.1f} ms")
    print(f"Home warm median: {median(measure(home) for _ in range(3)):.1f} ms")
    replay = AppTest.from_file(str(APP))
    replay.query_params.update(year="2026", round="15")
    print(f"Replay first render: {measure(replay):.1f} ms")
    times = []
    for lap in range(12, 20):
        replay.slider(key="lap").set_value(lap)
        times.append(measure(replay))
        if replay.slider(key="lap").value != lap:
            raise RuntimeError(f"Lap {lap} was not selected")
    print(f"Laps 12–19 median: {median(times):.1f} ms")


if __name__ == "__main__":
    main()
