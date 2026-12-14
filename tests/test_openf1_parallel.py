"""Concurrent OpenF1 fetches still respect the public rate limit and keep their results in order."""

import threading
import time
from types import SimpleNamespace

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


def test_archive_misses_share_one_fetch_and_return_independent_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(openf1, "CACHE", tmp_path)
    calls = []
    start = threading.Barrier(4)

    def download(endpoint, params, api_key):
        calls.append(endpoint)
        time.sleep(0.05)
        return [{"segments": [len(calls)]}]

    def load():
        start.wait(timeout=3)
        return openf1.get("laps", session_key=7)

    monkeypatch.setattr(openf1, "_download", download)
    results = openf1.parallel(load, load, load, load)
    assert calls == ["laps"]
    results[0][0]["segments"].append(9)
    assert results[1:] == [[{"segments": [1]}]] * 3
    assert openf1.get("laps", cache=False, session_key=7) == [{"segments": [2]}]
    assert openf1.get("laps", session_key=7) == [{"segments": [1]}]
    assert openf1.get("laps", refresh=True, session_key=7) == [{"segments": [3]}]
    assert openf1.get("laps", session_key=7) == [{"segments": [3]}]


def test_error_and_unpublished_laps_can_be_retried(monkeypatch, tmp_path):
    monkeypatch.setattr(openf1, "CACHE", tmp_path)
    attempts = iter([None, [], [{"lap_number": 3}]])

    def download(*args):
        rows = next(attempts)
        if rows is None:
            raise openf1.OpenF1Error("unavailable")
        return rows

    monkeypatch.setattr(openf1, "_download", download)
    with pytest.raises(openf1.OpenF1Error, match="unavailable"):
        openf1.get("laps", session_key=7)
    assert openf1.get("laps", session_key=7) == []
    assert openf1.get("laps", session_key=7) == [{"lap_number": 3}]


def test_rate_limit_postpones_other_workers_already_waiting(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(openf1, "_last_call", 100.0)
    monkeypatch.setattr(openf1, "_retry_at", 0.0)

    def sleep(seconds):
        clock[0] += seconds
        if clock[0] < 101:
            openf1._retry_at = 105.0

    monkeypatch.setattr(openf1, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep))
    starts = []

    def get(*args, **kwargs):
        starts.append(clock[0])
        if len(starts) == 1:
            return SimpleNamespace(status_code=429, headers={"Retry-After": "7"})
        return SimpleNamespace(status_code=200, ok=True, json=lambda: [])

    monkeypatch.setattr(openf1, "_http_get", get)
    assert openf1.get("laps", cache=False) == []
    assert starts == [105.0, 112.0]


def test_one_season_lookup_handles_sprint_alias_and_cancelled_sessions(monkeypatch, tmp_path):
    monkeypatch.setattr(openf1, "CACHE", tmp_path)
    race = dict(session_name="Race", meeting_key=1, date_start="2023-04-30T11:00:00Z")
    shootout = dict(session_name="Sprint Shootout", meeting_key=1, session_key=7)
    sessions = [race, dict(shootout, meeting_key=2), shootout,
                dict(shootout, session_name="Sprint Qualifying", is_cancelled=True)]
    calls = []

    def download(endpoint, params, api_key):
        calls.append((endpoint, params))
        return sessions

    monkeypatch.setattr(openf1, "_download", download)
    assert openf1.weekend_session(2023, "2023-04-30", "SQ") == shootout
    assert openf1.weekend_session(2023, "2023-04-30", "R") == race
    assert calls == [("sessions", {"year": 2023})]


def test_legacy_weekend_cache_and_stale_schedule(monkeypatch, tmp_path):
    monkeypatch.setattr(openf1, "CACHE", tmp_path)
    race = dict(session_name="Race", meeting_key=1, date_start="2026-12-06T13:00:00Z")
    quali = dict(session_name="Qualifying", meeting_key=1, session_key=7)
    calls = []
    responses = iter([[race], [quali], [race], [race, quali]])

    def download(endpoint, params, api_key):
        calls.append(params)
        return next(responses)

    monkeypatch.setattr(openf1, "_download", download)
    openf1.get("sessions", year=2026, session_name="Race")
    openf1.get("sessions", meeting_key=1, session_name="Qualifying")
    assert openf1.weekend_session(2026, "2026-12-06", "Q") == quali
    assert len(calls) == 2
    openf1.get("sessions", year=2026)
    assert openf1.weekend_session(2026, "2026-12-06", "Q") == quali
    assert calls[2:] == [{"year": 2026}, {"year": 2026}]
