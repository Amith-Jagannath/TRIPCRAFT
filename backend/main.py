"""
FastAPI backend for TripCraft.

Run with: uvicorn backend.main:app --reload --port 8000
"""
from __future__ import annotations
from dotenv import load_dotenv
load_dotenv()  # must run before any tool/agent module reads os.getenv at import time

import os

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse

from backend.models import TripRequest, TripPlan
from backend.agents.graph import run_trip_planning
from backend.tools import memory, usage

app = FastAPI(title="TripCraft API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # fine for a local personal-project demo; tighten before any real deploy
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.post("/plan", response_model=TripPlan)
def plan_trip(request: TripRequest) -> TripPlan:
    if request.end_date <= request.start_date:
        raise HTTPException(400, "end_date must be after start_date")
    # Tag every RapidAPI / Gemini call made while planning with this trip's
    # id, so the dashboard can show calls per trip.
    token = usage.current_trip.set(usage.new_trip_id())
    route = f"{request.origin_city} -> {request.destination_city}"
    start = usage.timer()
    try:
        final_state = run_trip_planning(request)
        plan = final_state.plan
        outcome = "ok" if plan.selected_flight or plan.selected_hotel else "no_results"
        usage.record("trip", "plan", outcome, usage.elapsed_ms(start), detail=route)
        return plan
    except Exception as e:
        usage.record("trip", "plan", "error", usage.elapsed_ms(start), detail=route)
        raise HTTPException(500, f"Planning failed: {e}")
    finally:
        usage.current_trip.reset(token)


@app.post("/memory/{user_id}/note")
def add_memory_note(user_id: str, note: str):
    memory.add_preference(user_id, note)
    return {"status": "saved"}


@app.get("/memory/{user_id}")
def get_memory(user_id: str):
    return {"preferences": memory.list_all_preferences(user_id)}


@app.get("/debug/rapidapi")
def debug_rapidapi(probe: bool = False):
    """Shows which RapidAPI key/host the server loaded (key masked).
    Add ?probe=true to make one test call (uses one RapidAPI request)."""
    from backend.tools import booking_com
    return booking_com.rapidapi_diagnostics(probe=probe)


@app.get("/debug/llm")
def debug_llm(probe: bool = False):
    """Shows which LLM models the server will try (key masked).
    Add ?probe=true to send one tiny prompt (uses one Gemini request)."""
    from backend.agents import llm
    return llm.gemini_diagnostics(probe=probe)


def _check_token(token: str | None) -> None:
    """If ANALYTICS_TOKEN is set, the dashboard and its data need ?token=..."""
    expected = os.getenv("ANALYTICS_TOKEN", "").strip()
    if expected and token != expected:
        raise HTTPException(401, "Add ?token=<ANALYTICS_TOKEN> to the address.")


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(days: int = Query(30, ge=1, le=180), token: str | None = None):
    """Usage dashboard: RapidAPI calls, cache hits, Gemini calls per model."""
    _check_token(token)
    from backend.dashboard import render_dashboard
    return HTMLResponse(render_dashboard(usage.summary(days), token=token))


@app.get("/analytics/summary")
def analytics_summary(days: int = Query(30, ge=1, le=180), token: str | None = None):
    """The dashboard's numbers as JSON."""
    _check_token(token)
    return usage.summary(days)


@app.get("/analytics/locations")
def analytics_locations(token: str | None = None):
    """Every cached airport / hotel city, in the same shape as
    backend/data/location_seed.json, so new ones can be pasted into it and
    committed (then they survive redeploys without a database)."""
    _check_token(token)
    return usage.export_locations()


@app.get("/health")
def health():
    return {"status": "ok"}
