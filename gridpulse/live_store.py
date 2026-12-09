"""Versioned live snapshots shared across processes, without executable serialization."""

import io
import json
import math
import os
import sqlite3
import zipfile
from contextlib import closing
from dataclasses import fields
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pandas as pd

from gridpulse.pitwall.data import RaceData
from gridpulse.session import CACHE_DIR

VERSION = 1
MAX_BYTES = 64 * 1024 * 1024


def store_path() -> Path:
    return Path(os.environ.get("GRIDPULSE_LIVE_DB", str(CACHE_DIR / "live.sqlite3"))).expanduser().resolve()


def session_key(year: int, round_number: int, kind: str, start: str) -> str:
    stamp = pd.Timestamp(start)
    stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
    return f"{year}:{round_number}:{kind}:{stamp.isoformat()}"


def _json_value(value):
    if isinstance(value, pd.Timestamp):
        return {"__timestamp__": value.isoformat()}
    if isinstance(value, np.ndarray):
        return _json_value(value.tolist())
    if isinstance(value, np.generic):
        return _json_value(value.item())
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, set):
        return {"__set__": [_json_value(v) for v in sorted(value)]}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    if value is pd.NA or value is pd.NaT or isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _object(value):
    if set(value) == {"__timestamp__"}:
        return pd.Timestamp(value["__timestamp__"])
    if set(value) == {"__set__"}:
        return set(value["__set__"])
    return value


def encode(race: RaceData) -> bytes:
    output = io.BytesIO()
    manifest = {"version": VERSION, "values": {}, "tables": {}}
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for field in fields(RaceData):
            value = getattr(race, field.name)
            if isinstance(value, (pd.DataFrame, pd.Series)):
                is_series = isinstance(value, pd.Series)
                manifest["tables"][field.name] = {"series": is_series, "name": _json_value(value.name) if is_series else None}
                frame = value.to_frame(name="value") if is_series else value
                archive.writestr(f"{field.name}.parquet", frame.to_parquet(index=True))
            else:
                manifest["values"][field.name] = _json_value(value)
        archive.writestr("manifest.json", json.dumps(manifest, allow_nan=False))
    payload = output.getvalue()
    if len(payload) > MAX_BYTES:
        raise ValueError("Live snapshot exceeds the storage size limit")
    return payload


def decode(payload: bytes) -> RaceData:
    if len(payload) > MAX_BYTES:
        raise ValueError("Live snapshot exceeds the storage size limit")
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > MAX_BYTES:
            raise ValueError("Expanded live snapshot exceeds the storage size limit")
        manifest = json.loads(archive.read("manifest.json"), object_hook=_object)
        if manifest["version"] != VERSION:
            raise ValueError("Unsupported live snapshot version; restart the collector")
        values = manifest["values"]
        for name, spec in manifest["tables"].items():
            table = pd.read_parquet(io.BytesIO(archive.read(f"{name}.parquet")), use_threads=False, pre_buffer=False)
            if spec["series"]:
                table = table.iloc[:, 0].rename(spec["name"])
            values[name] = table
    return RaceData(**values)


class SnapshotStore:
    def __init__(self, path: Path | None = None):
        self.path = store_path() if path is None else Path(path).resolve()

    def publish(self, key: str, race: RaceData, duration_s: float) -> dict:
        if race.live_observed_at is None:
            raise ValueError("A snapshot needs a receipt timestamp")
        observed = pd.Timestamp(race.live_observed_at).tz_convert("UTC")
        payload = encode(race)
        kind = "S" if race.session_name == "Sprint" else "R"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5)) as conn, conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE IF NOT EXISTS snapshots (session TEXT, observed TEXT, payload BLOB, "
                         "PRIMARY KEY(session, observed))")
            conn.execute("CREATE TABLE IF NOT EXISTS sessions (session TEXT PRIMARY KEY, year INTEGER, "
                         "round INTEGER, kind TEXT, start TEXT, laps INTEGER, event_name TEXT, location TEXT, "
                         "observed TEXT, duration REAL, bytes INTEGER)")
            conn.execute("INSERT OR REPLACE INTO snapshots VALUES (?, ?, ?)", (key, observed.isoformat(), payload))
            conn.execute("INSERT OR REPLACE INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (key, race.year, race.round_number, kind, str(race.start_utc),
                          race.total_laps if race.distance_known else None, race.event_name, race.location,
                          observed.isoformat(), duration_s, len(payload)))
            conn.execute("DELETE FROM snapshots WHERE session=? AND observed NOT IN "
                         "(SELECT observed FROM snapshots WHERE session=? ORDER BY observed DESC LIMIT 32)", (key, key))
            conn.execute("DELETE FROM snapshots WHERE observed < ?", ((observed - pd.Timedelta(minutes=5)).isoformat(),))
            conn.execute("DELETE FROM sessions WHERE observed < ?", ((observed - pd.Timedelta(days=1)).isoformat(),))
        return {"observed": observed.isoformat(), "duration_s": round(duration_s, 3), "snapshot_bytes": len(payload)}

    def _read(self, sql: str, params: tuple):
        if not self.path.exists():
            return None
        with closing(sqlite3.connect(f"file:{quote(str(self.path))}?mode=ro", uri=True, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            try:
                row = conn.execute(sql, params).fetchone()
            except sqlite3.OperationalError as exc:
                if "no such table" in str(exc):
                    return None
                raise
        return dict(row) if row is not None else None

    def read(self, key: str, before: pd.Timestamp) -> RaceData | None:
        stamp = pd.Timestamp(before)
        stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
        row = self._read("SELECT payload FROM snapshots WHERE session=? AND observed<=? "
                         "ORDER BY observed DESC LIMIT 1", (key, stamp.isoformat()))
        return decode(row["payload"]) if row else None

    def active(self, now: pd.Timestamp) -> dict | None:
        row = self._read("SELECT * FROM sessions WHERE observed>=? AND observed<=? ORDER BY observed DESC LIMIT 1",
                         ((now - pd.Timedelta(seconds=120)).isoformat(), now.isoformat()))
        if row is None:
            return None
        return {"year": row["year"], "round": row["round"], "kind": row["kind"],
                "race_utc_iso": row["start"], "scheduled_laps": row["laps"],
                "event_name": row["event_name"], "location": row["location"]}
