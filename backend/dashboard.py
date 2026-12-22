"""
HTML for the /dashboard usage page. One self-contained page: no external
scripts, fonts or chart libraries, so it loads fast on Render's free plan.
"""
from __future__ import annotations

from html import escape
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

# Fixed colour per RapidAPI endpoint (never reassigned by rank), in the order
# a trip calls them. Light / dark steps of a colour-blind-checked palette.
ENDPOINTS: List[Tuple[str, str, str, str]] = [
    ("searchAirport", "Airport lookup", "#257de0", "#338ced"),
    ("searchFlights", "Flight search", "#f47230", "#e76624"),
    ("searchIncomplete", "Flight search follow-up", "#00b894", "#00a888"),
    ("searchDestinationOrHotel", "Hotel city lookup", "#f2a600", "#d28e05"),
    ("searchHotels", "Hotel search", "#ee7fac", "#e24d8b"),
]
OTHER = ("other", "Other", "#8a8a8a", "#7a7a7a")


def _n(v: Optional[float]) -> str:
    return "–" if v is None else f"{v:,}"


def _pct(part: int, whole: int) -> str:
    return "–" if not whole else f"{round(100 * part / whole)}%"


def _tile(label: str, value: str, note: str = "") -> str:
    return (
        f'<div class="tile"><div class="tile-label">{escape(label)}</div>'
        f'<div class="tile-value">{escape(value)}</div>'
        f'<div class="tile-note">{escape(note)}</div></div>'
    )


def _stacked_bars(daily: List[Dict[str, Any]], series: List[Tuple[str, str, str, str]], title: str) -> str:
    """Daily stacked bar chart as inline SVG, with a hover title per segment."""
    w, h, left, bottom, top = 760, 220, 36, 26, 10
    plot_h = h - bottom - top
    n = len(daily)
    slot = (w - left) / max(n, 1)
    bar_w = max(min(slot * 0.62, 22), 3)
    totals = [sum(d.get(k, 0) for k, *_ in series) for d in daily]
    peak = max(totals + [1])
    # Round the axis top up to a friendly number.
    step = next(s for s in (1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000, 10**9) if peak / s <= 4)
    axis_top = step * -(-peak // step)
    parts = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title)}" class="chart">']
    for i in range(0, int(axis_top) + 1, int(step)):
        y = top + plot_h - plot_h * i / axis_top
        parts.append(f'<line x1="{left}" x2="{w}" y1="{y:.1f}" y2="{y:.1f}" class="grid"/>')
        parts.append(f'<text x="{left - 6}" y="{y + 4:.1f}" class="axis" text-anchor="end">{i}</text>')
    for idx, d in enumerate(daily):
        x = left + slot * idx + (slot - bar_w) / 2
        y = top + plot_h
        segs = [(k, label, d.get(k, 0)) for k, label, *_ in series if d.get(k, 0)]
        for j, (k, label, v) in enumerate(segs):
            seg_h = plot_h * v / axis_top
            y -= seg_h
            gap = 2 if j < len(segs) - 1 else 0  # surface gap between stacked fills
            rx = 3 if j == len(segs) - 1 else 0
            parts.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{max(seg_h - gap, 1):.1f}" '
                f'rx="{rx}" class="s-{k}"><title>{escape(d["day"])} · {escape(label)}: {v}</title></rect>'
            )
        if idx % max(1, n // 6) == 0 or idx == n - 1:
            parts.append(
                f'<text x="{x + bar_w / 2:.1f}" y="{h - 8}" class="axis" text-anchor="middle">{escape(d["day"][5:])}</text>'
            )
    parts.append("</svg>")
    legend = "".join(
        f'<span class="key"><i class="s-{k}"></i>{escape(label)}</span>'
        for k, label, *_ in series
        if any(d.get(k) for d in daily)
    )
    table_rows = "".join(
        "<tr><td>" + escape(d["day"]) + "</td>"
        + "".join(f"<td>{d.get(k, 0)}</td>" for k, *_ in series)
        + f"<td><b>{totals[i]}</b></td></tr>"
        for i, d in enumerate(daily)
        if totals[i]
    )
    table = (
        '<details><summary>Show as a table</summary><table><tr><th>Day</th>'
        + "".join(f"<th>{escape(label)}</th>" for _, label, *_ in series)
        + "<th>Total</th></tr>" + (table_rows or '<tr><td colspan="9">No calls in this period.</td></tr>')
        + "</table></details>"
    )
    return f'<div class="legend">{legend or "No calls yet in this period."}</div>' + "".join(parts) + table


def render_dashboard(s: Dict[str, Any], token: Optional[str] = None) -> str:
    t = s["totals"]
    known = {k for k, *_ in ENDPOINTS}
    daily = []
    for d in s["rapidapi_daily"]:
        row = {"day": d["day"]}
        for k, v in d.items():
            if k == "day":
                continue
            row[k if k in known else "other"] = row.get(k if k in known else "other", 0) + v
        daily.append(row)
    series = ENDPOINTS + ([OTHER] if any(r.get("other") for r in daily) else [])

    css_vars_light = "".join(f"--c-{k}:{light};" for k, _, light, _ in series)
    css_vars_dark = "".join(f"--c-{k}:{dark};" for k, _, _, dark in series)
    series_css = "".join(f".s-{k}{{fill:var(--c-{k});background:var(--c-{k})}}" for k, *_ in series)

    quota = s.get("rapidapi_quota") or {}
    qv = quota.get("value") or {}
    q_limit = qv.get("x-ratelimit-requests-limit")
    q_left = qv.get("x-ratelimit-requests-remaining")
    q_reset = qv.get("x-ratelimit-requests-reset")
    if q_left is not None:
        reset_note = ""
        try:
            reset_note = f", resets in about {max(1, round(int(q_reset) / 86400))} days"
        except (TypeError, ValueError):
            pass
        quota_tile = _tile(
            "RapidAPI requests left",
            f"{q_left}" + (f" of {q_limit}" if q_limit else ""),
            f"From RapidAPI, {str(quota.get('updated_at', ''))[:16].replace('T', ' ')} UTC{reset_note}",
        )
    else:
        quota_tile = _tile("RapidAPI requests left", "–", "Shown after the next RapidAPI call")

    tiles = "".join([
        quota_tile,
        _tile("RapidAPI calls", _n(t["rapidapi_calls"]), f"{t['rapidapi_errors']} failed"),
        _tile("Calls per trip", _n(t["avg_rapidapi_per_trip"]), f"average over {t['trips']} trips"),
        _tile("Cache hit rate", _pct(t["cache_hits"], t["cache_lookups"]),
              f"{t['cache_hits']} of {t['cache_lookups']} place lookups"),
        _tile("Gemini calls", _n(t["gemini_calls"]), f"{t['gemini_failed']} failed"),
        _tile("LLM steps failed", _pct(t["llm_steps_failed"], t["llm_steps_ok"] + t["llm_steps_failed"]),
              f"{t['llm_steps_failed']} of {t['llm_steps_ok'] + t['llm_steps_failed']} after all fallbacks"),
    ])

    labels = {k: label for k, label, *_ in ENDPOINTS}
    ep_rows = "".join(
        f'<tr><td><i class="dot s-{k if k in known else "other"}"></i>{escape(labels.get(k, k))}'
        f' <span class="muted">{escape(k)}</span></td><td>{v["calls"]}</td><td>{v["errors"]}</td></tr>'
        for k, v in s["rapidapi_by_endpoint"].items()
    ) or '<tr><td colspan="3" class="muted">No RapidAPI calls in this period.</td></tr>'

    model_rows = "".join(
        f"<tr><td>{escape(m)}</td><td>{v['calls']}</td><td>{v['ok']}</td><td>{v['failed']}</td>"
        f"<td>{v['tokens']:,}</td><td class='muted small'>{escape(v['last_error'] or '')}</td></tr>"
        for m, v in sorted(s["gemini_by_model"].items(), key=lambda kv: -kv[1]["calls"])
    ) or '<tr><td colspan="6" class="muted">No Gemini calls in this period.</td></tr>'

    cache_names = {"airport": "Airports", "hotel_city": "Hotel cities"}
    cache_rows = "".join(
        f"<tr><td>{escape(cache_names.get(k, k))}</td><td>{v['hits']}</td><td>{v['misses']}</td>"
        f"<td>{_pct(v['hits'], v['hits'] + v['misses'])}</td></tr>"
        for k, v in s["cache"].items()
    ) or '<tr><td colspan="4" class="muted">No lookups in this period.</td></tr>'
    saved = ", ".join(f"{n} {cache_names.get(k, k).lower()}" for k, n in s["cached_locations"].items())

    trip_rows = "".join(
        f"<tr><td>{escape(tr['ts'][:16].replace('T', ' '))}</td><td>{escape(tr.get('route') or '')}</td>"
        f"<td>{escape(tr['status'])}</td><td>{tr['rapidapi']}</td><td>{tr['gemini']}</td></tr>"
        for tr in s["trips"]
    ) or '<tr><td colspan="5" class="muted">No trips planned in this period.</td></tr>'

    recent_rows = "".join(
        f"<tr><td>{escape(e['ts'][5:16].replace('T', ' '))}</td><td>{escape(e['service'])}</td>"
        f"<td>{escape(e['endpoint'])}</td><td>{escape(e['status'])}</td>"
        f"<td>{'' if e['duration_ms'] is None else e['duration_ms']}</td>"
        f"<td class='muted small'>{escape(e['detail'] or '')}</td></tr>"
        for e in s["recent"]
    ) or '<tr><td colspan="6" class="muted">Nothing yet.</td></tr>'

    gem_series = [("ok", "Answered", "#257de0", "#338ced"), ("error", "Failed", "#dc3c3d", "#dc3c3d")]
    gem_css = (
        ".s-ok{fill:var(--c-ok);background:var(--c-ok)}.s-error{fill:var(--c-error);background:var(--c-error)}"
    )
    tok = f"&token={quote(token)}" if token else ""
    range_links = " · ".join(
        f'<a href="?days={d}{tok}"{" class=on" if d == s["days"] else ""}>{d} days</a>' for d in (7, 30, 90)
    )
    storage = s["storage"]
    first = s.get("first_event")
    storage_note = escape(storage["note"]) + (
        f" Oldest record: {escape(first[:16].replace('T', ' '))} UTC." if first else ""
    )

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TripCraft usage</title>
<style>
:root{{color-scheme:light;--surface:#ffffff;--panel:#f6f6f4;--text:#191919;--muted:#666666;--grid:#e4e4e4;
{css_vars_light}--c-ok:#257de0;--c-error:#dc3c3d}}
@media (prefers-color-scheme: dark){{:root{{color-scheme:dark;--surface:#191919;--panel:#232323;--text:#efefef;
--muted:#9c9c9c;--grid:#333333;{css_vars_dark}--c-ok:#338ced;--c-error:#dc3c3d}}}}
body{{margin:0;background:var(--surface);color:var(--text);font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}}
main{{max-width:1040px;margin:0 auto;padding:24px 20px 48px}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:16px;margin:28px 0 8px}}
a{{color:inherit}} a.on{{font-weight:600;text-decoration:none}}
.muted{{color:var(--muted)}} .small{{font-size:12px}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fill,minmax(155px,1fr));gap:10px;margin-top:16px}}
.tile{{background:var(--panel);border-radius:10px;padding:12px 14px}}
.tile-label{{color:var(--muted);font-size:12px}} .tile-value{{font-size:24px;font-weight:600;margin:2px 0}}
.tile-note{{color:var(--muted);font-size:12px}}
.panel{{background:var(--panel);border-radius:10px;padding:14px 16px}}
.chart{{width:100%;height:auto;display:block}} .grid{{stroke:var(--grid);stroke-width:1}}
.axis{{fill:var(--muted);font-size:11px}}
.legend{{display:flex;flex-wrap:wrap;gap:6px 16px;margin-bottom:6px;font-size:12px}}
.key i,.dot{{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:-1px}}
{series_css}{gem_css}
table{{border-collapse:collapse;width:100%;font-size:13px}}
th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid var(--grid);vertical-align:top}}
th{{color:var(--muted);font-weight:500}} td:nth-child(n+2){{font-variant-numeric:tabular-nums}}
details{{margin-top:8px}} summary{{cursor:pointer;color:var(--muted);font-size:12px}}
.two{{display:grid;grid-template-columns:1fr 1fr;gap:14px}} @media (max-width:760px){{.two{{grid-template-columns:1fr}}}}
</style></head><body><main>
<h1>TripCraft usage</h1>
<div class="muted">Last {s['days']} days · {range_links} · <a href="/analytics/summary?days={s['days']}{tok}">JSON</a></div>
<div class="tiles">{tiles}</div>

<h2>RapidAPI calls per day</h2>
<div class="panel">{_stacked_bars(daily, series, "RapidAPI calls per day by endpoint")}</div>

<div class="two">
<div><h2>RapidAPI by endpoint</h2><div class="panel"><table>
<tr><th>Endpoint</th><th>Calls</th><th>Failed</th></tr>{ep_rows}</table></div></div>
<div><h2>Place lookup cache</h2><div class="panel"><table>
<tr><th>Lookup</th><th>Hits</th><th>Misses</th><th>Hit rate</th></tr>{cache_rows}</table>
<div class="muted small" style="margin-top:8px">Saved places: {escape(saved or "none")}.
Each hit saves one RapidAPI request. <a href="/analytics/locations{"?token=" + quote(token) if token else ""}">Export</a></div></div></div>
</div>

<h2>Gemini calls per day</h2>
<div class="panel">{_stacked_bars(s["gemini_daily"], gem_series, "Gemini calls per day, answered and failed")}</div>

<h2>Gemini by model</h2>
<div class="panel"><table><tr><th>Model</th><th>Calls</th><th>Answered</th><th>Failed</th><th>Tokens</th><th>Latest error</th></tr>
{model_rows}</table></div>

<h2>Recent trips</h2>
<div class="panel"><table><tr><th>Time (UTC)</th><th>Route</th><th>Result</th><th>RapidAPI calls</th><th>Gemini calls</th></tr>
{trip_rows}</table></div>

<h2>Latest calls</h2>
<div class="panel"><table><tr><th>Time (UTC)</th><th>Service</th><th>Endpoint</th><th>Result</th><th>ms</th><th>Detail</th></tr>
{recent_rows}</table></div>

<p class="muted small">{storage_note}</p>
</main></body></html>"""
