"""
Usage tracking and the airport / city lookup cache.

Two jobs live here because they share one small database:

1. Location cache. Skyscanner (via the Air Scraper API on RapidAPI) needs its
   own airport skyId/entityId and hotel-city entityId for every search.
   Those never change, so each one is looked up once and saved. Lookups go:
   committed seed file -> database -> RapidAPI (and the answer is saved).
   The seed file (backend/data/location_seed.json) is part of the repo, so
   it survives Render restarts and redeploys even when the database doesn't.

2. Usage log. Every RapidAPI request, every Gemini call (per model), every
   cache hit or miss and every /plan run is written as one row, so the
   /dashboard page can show usage over time.

Storage: set DATABASE_URL to a Postgres URL (for example a free Neon or
Render Postgres database) and the data survives restarts and redeploys.
Without it, a SQLite file is used (USAGE_DB_PATH, default
./data/tripcraft_usage.db). On Render's free plan that file is wiped when the
instance restarts, spins down after being idle, or is redeployed.

Nothing in this module may break trip planning: every write is wrapped and
failures are only printed.
"""
from __future__ import annotations

import contextvars
import json
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

SEED_PATH = Path(__file__).resolve().parent.parent / "data" / "location_seed.json"
SQLITE_PATH = os.getenv("USAGE_DB_PATH", "./data/tripcraft_usage.db")
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
RETENTION_DAYS = int(os.getenv("USAGE_RETENTION_DAYS", "180") or 180)

# The id of the /plan run currently being processed, so each RapidAPI or
# Gemini call can be tied to the trip that caused it.
current_trip: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("current_trip", default=None)

_lock = threading.Lock()
_backend: Optional[str] = None  # "postgres" or "sqlite"
_backend_note = ""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_key(text: str) -> str:
    """Cache key for a place name: lower case, single spaces."""
    return " ".join((text or "").lower().split())


# ---------- database plumbing ----------

_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS usage_events (
        id {pk},
        ts TEXT NOT NULL,
        service TEXT NOT NULL,
        endpoint TEXT NOT NULL,
        status TEXT NOT NULL,
        trip_id TEXT,
        duration_ms INTEGER,
        tokens INTEGER,
        detail TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS usage_events_ts ON usage_events (ts)",
    """CREATE TABLE IF NOT EXISTS location_cache (
        kind TEXT NOT NULL,
        key TEXT NOT NULL,
        sky_id TEXT,
        entity_id TEXT NOT NULL,
        label TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (kind, key)
    )""",
    """CREATE TABLE IF NOT EXISTS usage_meta (
        k TEXT PRIMARY KEY,
        v TEXT,
        updated_at TEXT
    )""",
]


def _connect():
    if _backend == "postgres":
        import psycopg2  # only needed when DATABASE_URL is set

        return psycopg2.connect(DATABASE_URL, connect_timeout=5)
    Path(SQLITE_PATH).parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(SQLITE_PATH, timeout=5)


def _sql(query: str) -> str:
    return query.replace("?", "%s") if _backend == "postgres" else query


def _run(query: str, params: tuple = (), fetch: bool = False) -> List[tuple]:
    conn = _connect()
    try:
        cur = conn.cursor()
        cur.execute(_sql(query), params)
        rows = cur.fetchall() if fetch else []
        conn.commit()
        return rows
    finally:
        conn.close()


def _init() -> None:
    global _backend, _backend_note
    if _backend is not None:
        return
    with _lock:
        if _backend is not None:
            return
        chosen = "sqlite"
        if DATABASE_URL.startswith(("postgres://", "postgresql://")):
            try:
                _backend = "postgres"
                for stmt in _SCHEMA:
                    _run(stmt.format(pk="SERIAL PRIMARY KEY"))
                chosen = "postgres"
            except Exception as e:  # noqa: BLE001
                _backend_note = f"DATABASE_URL set but unusable ({type(e).__name__}); using SQLite instead."
                print(f"[usage] {_backend_note} {str(e)[:200]}")
        elif DATABASE_URL:
            _backend_note = "DATABASE_URL is not a postgres:// URL; using SQLite instead."
        _backend = chosen
        if chosen == "sqlite":
            try:
                for stmt in _SCHEMA:
                    _run(stmt.format(pk="INTEGER PRIMARY KEY AUTOINCREMENT"))
            except Exception as e:  # noqa: BLE001
                print(f"[usage] could not set up SQLite at {SQLITE_PATH}: {e}")
        try:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
            _run("DELETE FROM usage_events WHERE ts < ?", (cutoff,))
        except Exception:  # noqa: BLE001
            pass


def storage_info() -> Dict[str, Any]:
    _init()
    persistent = _backend == "postgres"
    return {
        "backend": _backend,
        "persistent": persistent,
        "note": _backend_note
        or (
            "Saved in Postgres; survives restarts and redeploys."
            if persistent
            else "Saved in a local SQLite file. On Render's free plan it resets when the "
            "instance restarts, sleeps or is redeployed. Set DATABASE_URL to a Postgres "
            "database to keep history."
        ),
    }


# ---------- usage events ----------

def record(
    service: str,
    endpoint: str,
    status: str,
    duration_ms: Optional[int] = None,
    tokens: Optional[int] = None,
    detail: Optional[str] = None,
) -> None:
    """Write one usage row. Never raises."""
    try:
        _init()
        _run(
            "INSERT INTO usage_events (ts, service, endpoint, status, trip_id, duration_ms, tokens, detail) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (_now(), service, endpoint, status, current_trip.get(), duration_ms, tokens, (detail or "")[:300]),
        )
    except Exception as e:  # noqa: BLE001
        print(f"[usage] could not record {service}/{endpoint}: {e}")


def new_trip_id() -> str:
    return uuid.uuid4().hex[:12]


def set_meta(key: str, value: Any) -> None:
    try:
        _init()
        _run(
            "INSERT INTO usage_meta (k, v, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT (k) DO UPDATE SET v = excluded.v, updated_at = excluded.updated_at",
            (key, json.dumps(value), _now()),
        )
    except Exception as e:  # noqa: BLE001
        print(f"[usage] could not save {key}: {e}")


def get_meta(key: str) -> Optional[Dict[str, Any]]:
    try:
        _init()
        rows = _run("SELECT v, updated_at FROM usage_meta WHERE k = ?", (key,), fetch=True)
        if rows:
            return {"value": json.loads(rows[0][0]), "updated_at": rows[0][1]}
    except Exception:  # noqa: BLE001
        pass
    return None


# ---------- location cache ----------

_seed: Optional[Dict[str, Dict[str, Dict[str, Any]]]] = None
_memory: Dict[str, Dict[str, Dict[str, Any]]] = {}


def _load_seed() -> Dict[str, Dict[str, Dict[str, Any]]]:
    global _seed
    if _seed is None:
        try:
            raw = json.loads(SEED_PATH.read_text(encoding="utf-8"))
            _seed = {
                kind: {normalize_key(k): v for k, v in entries.items()}
                for kind, entries in raw.items()
                if isinstance(entries, dict) and not kind.startswith("_")
            }
        except FileNotFoundError:
            _seed = {}
        except Exception as e:  # noqa: BLE001
            print(f"[usage] could not read {SEED_PATH.name}: {e}")
            _seed = {}
    return _seed


def get_location(kind: str, query: str) -> Optional[Dict[str, Any]]:
    """Cached location for kind ('airport' or 'hotel_city') and a place
    name. Records a cache hit or miss. Returns None on a miss."""
    key = normalize_key(query)
    found, source = None, None
    if key in _memory.get(kind, {}):
        found, source = _memory[kind][key], "memory"
    elif key in _load_seed().get(kind, {}):
        found, source = _load_seed()[kind][key], "seed"
    else:
        try:
            _init()
            rows = _run(
                "SELECT sky_id, entity_id, label FROM location_cache WHERE kind = ? AND key = ?",
                (kind, key),
                fetch=True,
            )
            if rows:
                found = {"sky_id": rows[0][0], "entity_id": rows[0][1], "label": rows[0][2]}
                source = "database"
        except Exception as e:  # noqa: BLE001
            print(f"[usage] cache read failed: {e}")
    if found:
        _memory.setdefault(kind, {})[key] = found
        record("cache", kind, "hit", detail=f"{key} ({source})")
    else:
        record("cache", kind, "miss", detail=key)
    return found


def put_location(kind: str, query: str, entity_id: str, sky_id: Optional[str] = None, label: Optional[str] = None) -> None:
    key = normalize_key(query)
    entry = {"sky_id": sky_id, "entity_id": entity_id, "label": label}
    _memory.setdefault(kind, {})[key] = entry
    try:
        _init()
        _run(
            "INSERT INTO location_cache (kind, key, sky_id, entity_id, label, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (kind, key) DO NOTHING",
            (kind, key, sky_id, entity_id, label, _now()),
        )
    except Exception as e:  # noqa: BLE001
        print(f"[usage] cache write failed: {e}")
    # Printed so the value can be copied into location_seed.json from the
    # Render logs even if the database is later wiped.
    print(f"[usage] cached {kind} {key!r}: " + json.dumps(entry))


def export_locations() -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Everything known (seed + database + this process), in the same shape
    as location_seed.json, so it can be pasted into that file."""
    out: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for kind, entries in _load_seed().items():
        out.setdefault(kind, {}).update(entries)
    try:
        _init()
        for kind, key, sky_id, entity_id, label in _run(
            "SELECT kind, key, sky_id, entity_id, label FROM location_cache", fetch=True
        ):
            out.setdefault(kind, {})[key] = {"sky_id": sky_id, "entity_id": entity_id, "label": label}
    except Exception:  # noqa: BLE001
        pass
    for kind, entries in _memory.items():
        out.setdefault(kind, {}).update(entries)
    for kind in out:
        for v in out[kind].values():
            if not v.get("sky_id"):
                v.pop("sky_id", None)
        out[kind] = dict(sorted(out[kind].items()))
    return out


# ---------- summary for the dashboard ----------

def summary(days: int = 30) -> Dict[str, Any]:
    _init()
    days = max(1, min(int(days), RETENTION_DAYS))
    since_dt = datetime.now(timezone.utc) - timedelta(days=days - 1)
    since = since_dt.strftime("%Y-%m-%dT00:00:00Z")
    try:
        rows = _run(
            "SELECT ts, service, endpoint, status, trip_id, duration_ms, tokens, detail "
            "FROM usage_events WHERE ts >= ? ORDER BY ts DESC LIMIT 50000",
            (since,),
            fetch=True,
        )
        first = _run("SELECT MIN(ts) FROM usage_events", fetch=True)
        first_ts = first[0][0] if first else None
    except Exception as e:  # noqa: BLE001
        rows, first_ts = [], None
        print(f"[usage] summary read failed: {e}")

    day_list = [(since_dt + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]
    rapid_daily: Dict[str, Dict[str, int]] = {d: {} for d in day_list}
    rapid_by_endpoint: Dict[str, Dict[str, int]] = {}
    gemini_by_model: Dict[str, Dict[str, Any]] = {}
    gemini_daily: Dict[str, Dict[str, int]] = {d: {"ok": 0, "error": 0} for d in day_list}
    cache: Dict[str, Dict[str, int]] = {}
    llm_steps = {"ok": 0, "failed": 0}
    trips: Dict[str, Dict[str, Any]] = {}
    recent: List[Dict[str, Any]] = []

    for ts, service, endpoint, status, trip_id, duration_ms, tokens, detail in rows:
        day = ts[:10]
        if len(recent) < 25 and service != "cache":
            recent.append({"ts": ts, "service": service, "endpoint": endpoint, "status": status,
                           "duration_ms": duration_ms, "detail": detail})
        if service == "rapidapi":
            e = rapid_by_endpoint.setdefault(endpoint, {"calls": 0, "errors": 0})
            e["calls"] += 1
            if status != "ok":
                e["errors"] += 1
            if day in rapid_daily:
                rapid_daily[day][endpoint] = rapid_daily[day].get(endpoint, 0) + 1
            if trip_id:
                trips.setdefault(trip_id, {"rapidapi": 0, "gemini": 0})["rapidapi"] += 1
        elif service == "gemini":
            m = gemini_by_model.setdefault(endpoint, {"calls": 0, "ok": 0, "failed": 0, "tokens": 0, "last_error": None})
            m["calls"] += 1
            if status == "ok":
                m["ok"] += 1
                m["tokens"] += tokens or 0
            else:
                m["failed"] += 1
                if m["last_error"] is None:
                    m["last_error"] = f"{ts[:16].replace('T', ' ')} UTC: {detail}"
            if day in gemini_daily:
                gemini_daily[day]["ok" if status == "ok" else "error"] += 1
            if trip_id:
                trips.setdefault(trip_id, {"rapidapi": 0, "gemini": 0})["gemini"] += 1
        elif service == "llm_step":
            llm_steps["ok" if status == "ok" else "failed"] += 1
        elif service == "cache":
            c = cache.setdefault(endpoint, {"hits": 0, "misses": 0})
            c["hits" if status == "hit" else "misses"] += 1
        elif service == "trip":
            t = trips.setdefault(trip_id or ts, {"rapidapi": 0, "gemini": 0})
            t["status"] = status
            t["route"] = detail
            t["ts"] = ts

    finished = [dict(id=k, **v) for k, v in trips.items() if "status" in v]
    finished.sort(key=lambda t: t["ts"], reverse=True)
    total_hits = sum(c["hits"] for c in cache.values())
    total_lookups = total_hits + sum(c["misses"] for c in cache.values())
    rapid_total = sum(e["calls"] for e in rapid_by_endpoint.values())
    gemini_total = sum(m["calls"] for m in gemini_by_model.values())

    return {
        "days": days,
        "since": since,
        "first_event": first_ts,
        "storage": storage_info(),
        "totals": {
            "rapidapi_calls": rapid_total,
            "rapidapi_errors": sum(e["errors"] for e in rapid_by_endpoint.values()),
            "gemini_calls": gemini_total,
            "gemini_failed": sum(m["failed"] for m in gemini_by_model.values()),
            "llm_steps_ok": llm_steps["ok"],
            "llm_steps_failed": llm_steps["failed"],
            "cache_hits": total_hits,
            "cache_lookups": total_lookups,
            "trips": len(finished),
            "avg_rapidapi_per_trip": round(sum(t["rapidapi"] for t in finished) / len(finished), 1) if finished else None,
        },
        "rapidapi_by_endpoint": dict(sorted(rapid_by_endpoint.items(), key=lambda kv: -kv[1]["calls"])),
        "rapidapi_daily": [{"day": d, **rapid_daily[d]} for d in day_list],
        "rapidapi_quota": get_meta("rapidapi_quota"),
        "gemini_by_model": gemini_by_model,
        "gemini_daily": [{"day": d, **gemini_daily[d]} for d in day_list],
        "cache": cache,
        "trips": finished[:15],
        "recent": recent,
        "cached_locations": {k: len(v) for k, v in export_locations().items()},
    }


def timer() -> float:
    return time.perf_counter()


def elapsed_ms(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)
