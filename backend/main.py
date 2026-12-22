"""
FastAPI backend for TripCraft.

Run with: uvicorn backend.main:app --reload --port 8000
"""
from __future__ import annotations
from dotenv import load_dotenv
load_dotenv()  # must run before any tool/agent module reads os.getenv at import time

import os
import secrets

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.security import HTTPBasic, HTTPBasicCredentials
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


_basic = HTTPBasic(auto_error=False, realm="TripCraft admin")


def require_admin(creds: HTTPBasicCredentials | None = Depends(_basic)) -> None:
    """Owner-only pages. The browser shows a sign-in prompt; any user name
    works and the password is the ADMIN_PASSWORD set on the server. If
    ADMIN_PASSWORD isn't set, these pages stay closed for everyone."""
    expected = os.getenv("ADMIN_PASSWORD", "").strip()
    if not expected:
        raise HTTPException(503, "This page is turned off. Set ADMIN_PASSWORD on the server to use it.")
    if creds is None or not secrets.compare_digest(creds.password.encode(), expected.encode()):
        raise HTTPException(401, "Password required.", headers={"WWW-Authenticate": 'Basic realm="TripCraft admin"'})


@app.get("/debug/rapidapi", dependencies=[Depends(require_admin)])
def debug_rapidapi(probe: bool = False):
    """Shows which RapidAPI key/host the server loaded (key masked).
    Add ?probe=true to make one test call (uses one RapidAPI request)."""
    from backend.tools import booking_com
    return booking_com.rapidapi_diagnostics(probe=probe)


@app.get("/debug/llm", dependencies=[Depends(require_admin)])
def debug_llm(probe: bool = False):
    """Shows which LLM models the server will try (key masked).
    Add ?probe=true to send one tiny prompt (uses one Gemini request)."""
    from backend.agents import llm
    return llm.gemini_diagnostics(probe=probe)


@app.get("/dashboard", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def dashboard(days: int = Query(30, ge=1, le=180)):
    """Owner-only usage dashboard: RapidAPI calls, cache hits, Gemini calls per model."""
    from backend.dashboard import render_dashboard
    return HTMLResponse(render_dashboard(usage.summary(days)))


@app.get("/analytics/summary", dependencies=[Depends(require_admin)])
def analytics_summary(days: int = Query(30, ge=1, le=180)):
    """The dashboard's numbers as JSON."""
    return usage.summary(days)


@app.get("/analytics/locations", dependencies=[Depends(require_admin)])
def analytics_locations():
    """Every cached airport / hotel city, in the same shape as
    backend/data/location_seed.json, so new ones can be pasted into it and
    committed (then they survive redeploys without a database)."""
    return usage.export_locations()


@app.get("/health")
def health():
    return {"status": "ok"}
