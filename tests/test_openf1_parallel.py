"""Concurrent OpenF1 fetches still respect the public rate limit and keep their results in order."""

import threading
import time

import pytest

from gridpulse.sources import openf1


def test_parallel_keeps_call_order_and_raises_the_first_error():
    assert openf1.parallel(lambda: 1, lambda: 2, lambda: 3) == [1, 2, 3]
    assert openf1.parallel() == []

    def boom():
        raise openf1.OpenF1Error("no data")

    with pytest.raises(openf1.OpenF1Error, match="no data"):
        openf1.parallel(lambda: 1, boom)


def test_concurrent_requests_overlap_but_start_at_most_three_a_second(monkeypatch, tmp_path):
    monkeypatch.setattr(openf1, "CACHE", tmp_path)
    monkeypatch.setattr(openf1, "_last_call", 0.0)
    starts, lock = [], threading.Lock()

    class Reply:
        status_code, ok = 200, True

        @staticmethod
        def json():
            return [{"ok": 1}]

    def slow_get(url, **kwargs):
        with lock:
            starts.append(time.monotonic())
        time.sleep(0.5)  # a slow round trip
        return Reply()

    monkeypatch.setattr(openf1, "_http_get", slow_get)
    began = time.monotonic()
    rows = openf1.parallel(*(lambda n=n: openf1.get("laps", session_key=n) for n in range(4)))
    elapsed = time.monotonic() - began

    assert rows == [[{"ok": 1}]] * 4
    gaps = [b - a for a, b in zip(sorted(starts), sorted(starts)[1:])]
    assert all(gap >= openf1.MIN_INTERVAL - 0.02 for gap in gaps)
    # Sequentially this is 4 x 0.5 s plus spacing; overlapped it is about 3 x 0.35 + 0.5.
    assert elapsed < 1.9
