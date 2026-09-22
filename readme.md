# TripCraft — Autonomous Travel Planning Agent

TripCraft plans a trip end-to-end from a single form submission: it
researches real flights, hotels, and weather; writes a day-by-day
itinerary; checks the whole thing against your budget and re-plans if it's
over; and asks for your sign-off before calling it done. It also remembers
your preferences across sessions, so "no early flights" said once gets
respected next time without being asked again.

It's built as a **multi-agent LangGraph system**, not a single prompt —
the goal was to build something that demonstrates real agentic engineering
patterns (planning, genuine LLM-driven tool use over MCP, a reflection
loop, long-term memory, human approval gates), not a thin wrapper around
one API call.

## Why this project exists

Most "AI travel planner" demos are a single prompt that hallucinates
plausible-sounding flights. TripCraft is deliberately built the other way:
every number in the final itinerary traces back to either a real API call
or an auditable, deterministic calculation — the LLM's job is reasoning
and judgment (what to prioritize, how to phrase a day's plan, which tool
to call next), not inventing facts.

## Architecture

```
                    ┌────────────────────────────────────────┐
                    │                                          │
                    ▼                                          │
 planner ──▶ tool_gathering ──▶ itinerary ──▶ budget_critic ────┘
                                                    │   (over budget,
                                                    │    retries left)
                                                    ▼
                                          (within budget, or
                                           retries exhausted)
                                                    │
                                                    ▼
                                    awaiting_approval (Streamlit UI)
```

Built with **LangGraph**, which turns this into an explicit, inspectable
state graph instead of hidden control flow — the loop-back edge above is a
real edge in the compiled graph, not a while-loop buried in a function.

`tool_gathering` looks like one node, but it's not a single function call —
it's a tool-calling LLM connected to this project's own **MCP server**
(`backend/mcp_server/server.py`), which exposes `search_flights`,
`search_hotels`, and `get_weather_forecast` as MCP tools. The LLM decides
which tools to call, in what order, and with what arguments; the graph
doesn't hardcode the sequence the way an earlier version of this project
did (see `backend/agents/workers_legacy.py`, kept for comparison — it
called those same functions directly from Python, with no LLM involved in
the decision). What stays deterministic on purpose: which flight/hotel to
actually *select* from the candidates the tools return
(`backend/agents/tool_agent.py::_select_best_options`) and the budget math
(`backend/agents/budget_critic.py`) — auditable heuristics, not more LLM
calls, since those are decisions a human should be able to check exactly.

## End-to-end flow

This is what actually happens between the person clicking "Plan my trip"
in the Streamlit UI and seeing a finished itinerary.

**1. Request comes in** (`frontend/app.py` → `POST /plan` → `backend/main.py`)
The Streamlit form collects origin, destination, dates, budget, travelers,
free-text preferences, and a `user_id`. FastAPI validates it as a
`TripRequest` (`backend/models.py`) and hands it to
`run_trip_planning()`, which builds a fresh `AgentState` and runs it
through the compiled LangGraph graph.

**2. `planner` node** (`backend/agents/planner.py`)
Looks up this `user_id`'s relevant past preferences from ChromaDB
(`backend/tools/memory.py`), then makes one LLM call asking it to state a
short planning strategy in 2-3 sentences given the stated + remembered
preferences (e.g. "prioritize a hotel walkable to the old town given the
'walkable areas' preference; keep two days flexible for weather"). This
gets logged to the plan's `trace` so it's visible in the UI. It also lays
down empty `DayPlan` placeholders for every day of the trip, for later
steps to fill in. No flights/hotels/weather are touched here.

**3. `tool_gathering` node** (`backend/agents/tool_agent.py`)
Spawns the MCP server as a subprocess (`backend/agents/mcp_client.py`),
binds its three tools to a tool-calling LLM (Gemini or Claude), and lets
the model decide what to call:
- `search_flights(origin_city, destination_city, depart_date, ...)`
- `search_hotels(destination_city, checkin, checkout, ...)`
- `get_weather_forecast(city, start_date, end_date)`

Each tool call is logged to the trace (`[ToolAgent] MCP call
search_flights(...) succeeded`), so you can see exactly what the agent
decided to look up. Once results come back for all three (or the model
decides it's done), a **deterministic** selection step picks the cheapest
flight and the best-rated hotel that fits under 40% of the total budget —
and if this is a *second* pass through this node (the budget critic looped
back), it skips calling the tools again entirely and just re-selects from
the candidates it already has, since nothing about the trip changed.

**4. `itinerary` node** (`backend/agents/itinerary.py`)
One LLM call generates a day-by-day plan as structured JSON — a short
theme, 2-4 activities, and an estimated cost per day — adapted to that
day's weather (indoor options if it's forecast to rain) and to stated/
remembered preferences. The prompt insists on compact JSON with a token
budget scaled to trip length; if the model still truncates mid-response,
`_repair_truncated_json` salvages whichever complete days came through
rather than discarding the whole thing.

**5. `budget_critic` node** (`backend/agents/budget_critic.py`) — the reflection loop
Sums flights + hotel×nights + activities + a fixed 10% buffer, compares to
the budget, and if over:
- **Hotel is the biggest cost** → flags `status = "replanning"`, loops
  back to `tool_gathering` (which, per step 3, just re-selects rather than
  re-searching)
- **Activities are the biggest cost** → trims each day's estimated cost
  proportionally in place, no loop-back needed
- **Flights are the biggest cost** → nothing more it can safely do without
  a human in the loop, so it stops the loop and escalates

This repeats for up to `max_iterations` (default 3) before escalating
regardless, so a genuinely unsolvable budget doesn't loop forever.

**6. Human approval** (Streamlit UI)
Once `status` is `awaiting_approval`, the API returns the full `TripPlan` —
selected flight/hotel, day-by-day itinerary, budget breakdown, and the
entire `trace` log — and the Streamlit frontend renders it for review. This
is the human-in-the-loop gate: nothing gets marked `approved` without an
explicit click, and a rejection can feed `human_feedback` back in for
another pass.

**7. Memory write-back**
Anything the user notes during/after the trip (`POST
/memory/{user_id}/note`) gets embedded and stored in ChromaDB, so the next
`planner` call for this `user_id` retrieves it as a remembered preference —
closing the loop between sessions.

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| Orchestration | LangGraph | Explicit state graph with a real loop-back edge, easy to draw/explain |
| Tool layer | MCP (Model Context Protocol) | `backend/mcp_server/` — tools are a standalone server, callable by any MCP client, not just this codebase |
| LLM | Gemini (free tier) or Claude, swappable | `backend/agents/llm.py` — one config line to swap; the tool-calling agent needs gemini or claude specifically |
| Flights + Hotels | Booking.com API via RapidAPI, wrapped as MCP tools | Real, self-serve, free-tier signup |
| Weather | Open-Meteo, wrapped as an MCP tool | Free, keyless |
| Currency | Frankfurter | Free, keyless |
| Memory | ChromaDB (local, persistent) | Semantic search over past preferences |
| Backend | FastAPI | `/plan` endpoint runs the full agent graph (async, since MCP is async) |
| Frontend | Streamlit | Approval UI + reasoning trace viewer |

## Project structure

```
backend/
  main.py               FastAPI app — /plan, /memory/*, /health
  models.py              TripRequest, TripPlan, AgentState, etc. (Pydantic)
  agents/
    graph.py              LangGraph wiring — nodes, edges, the reflection loop
    planner.py             Kickoff node: memory lookup + planning strategy
    tool_agent.py           MCP-backed tool-calling agent (see above)
    mcp_client.py            Connects to the MCP server, loads its tools
    itinerary.py            Day-by-day itinerary generation
    budget_critic.py        Budget check + replanning heuristic
    llm.py                  Provider-agnostic LLM calls + tool-calling model getter
    workers_legacy.py       Superseded pre-MCP version, kept for comparison
  mcp_server/
    server.py               The MCP server itself — exposes the 3 tools
  tools/
    booking_com.py          Flight/hotel search (RapidAPI)
    weather.py               Weather forecast (Open-Meteo)
    currency.py               INR conversion (Frankfurter)
    memory.py                  ChromaDB read/write for long-term preferences
frontend/
  app.py                  Streamlit UI — form, plan review, approval, notes
render.yaml              Render deployment config
requirements.txt
.env.example
```

## Setup

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Configure environment
cp .env.example .env
# Edit .env and fill in:
#   LLM_PROVIDER         gemini or claude (tool-calling agent needs one of these two)
#   GEMINI_API_KEY        (aistudio.google.com/apikey)
#   ANTHROPIC_API_KEY     only needed if LLM_PROVIDER=claude
#   RAPIDAPI_KEY          (rapidapi.com -> Booking.com API)

# 3. Run the backend (terminal 1)
uvicorn backend.main:app --reload --port 8000

# 4. Run the frontend (terminal 2)
streamlit run frontend/app.py
```

Then open the Streamlit URL it prints (usually http://localhost:8501).

## API

| Endpoint | Method | Purpose |
|---|---|---|
| `/plan` | POST | Runs the full agent graph for a `TripRequest`, returns the `TripPlan` |
| `/memory/{user_id}/note` | POST | Adds a free-text preference note to long-term memory |
| `/memory/{user_id}` | GET | Lists everything remembered for that user |
| `/health` | GET | Liveness check |

## Known rough edges (be upfront about these in interviews — it shows maturity)

- **RapidAPI response shapes drift.** The Booking.com listing on RapidAPI
  has changed field names before. If `search_flights`/`search_hotels`
  return empty lists, hit the endpoint once in RapidAPI's "Test Endpoint"
  playground and compare the real JSON shape to
  `backend/tools/booking_com.py`'s parsing logic — it's written
  defensively (try/except per-item) for exactly this reason, but the field
  names may need a one-line update.
- **Weather only covers ~16 days out.** Open-Meteo's free forecast has a
  real horizon limit; trips planned further ahead will show "weather
  unknown" rather than a guess. This is intentional — better to be honest
  about missing data than fabricate a forecast.
- **Budget critic's replanning is a heuristic, not another LLM call.** This
  is deliberate: arithmetic-based decisions (biggest cost lever) should be
  deterministic and auditable, not subject to LLM variance.
- **MCP server is spawned per-request over stdio**, not run as a
  long-lived service. Fine for this project's traffic; a production
  version handling concurrent requests would keep a small pool of warm MCP
  sessions instead of paying subprocess-startup cost every time (see
  `backend/agents/mcp_client.py` docstring).

## Next steps / extension ideas

- Add a maps/distance tool (OpenRouteService) to sanity-check that daily
  activities aren't geographically scattered
- Add observability (e.g. Langfuse) around the tool-calling agent — trace
  which tools got called, token cost per planning run, latency per MCP call
- Add an eval harness: a handful of fixed trip scenarios (tight budget,
  ambiguous preferences) with pass/fail or LLM-as-judge scoring, run in CI
- Switch the MCP server from a per-request stdio subprocess to a persistent
  streamable-HTTP service, so it can be reused across requests and called
  by other MCP clients (Claude Desktop, another agent) at the same time
- Persist full trip history (not just preference notes) for "show me what
  changed since last time" diffing
