#!/usr/bin/env python3
"""Turn a JMeter results file (.jtl, CSV) into a report page and add it to the history.

Writes into the site folder (the checked-out gh-pages branch):

    index.html              history page: trends across runs and a table of every run
    history.json            one entry per run (the history page is rebuilt from this)
    assets/                 shared CSS and chart script
    runs/<run-id>/index.html  this run's report
    runs/<run-id>/summary.json

Standard library only, so it runs on any GitHub runner without installs.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import html
import json
import math
import os
import re
import shutil
import sys
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
MAX_POINTS = 300  # timeline buckets per chart
TRANSACTION_LABEL_PATTERNS = {
    "PSG_AEM_LoadTest": re.compile(r"^[0-9]+_"),
    "PCG_AEM_LoadTest": re.compile(r"^R[1-4]_"),
}


# --------------------------------------------------------------------------- stats

def percentile(sorted_vals: list[int], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    k = max(0, min(len(sorted_vals) - 1, math.ceil(pct / 100 * len(sorted_vals)) - 1))
    return float(sorted_vals[k])


def summarize(elapsed: list[int], errors: int, span_s: float, bytes_in: int) -> dict:
    elapsed.sort()
    n = len(elapsed)
    return {
        "samples": n,
        "errors": errors,
        "error_pct": round(errors / n * 100, 3) if n else 0.0,
        "avg_ms": round(sum(elapsed) / n, 1) if n else 0.0,
        "min_ms": elapsed[0] if n else 0,
        "max_ms": elapsed[-1] if n else 0,
        "p50_ms": percentile(elapsed, 50),
        "p90_ms": percentile(elapsed, 90),
        "p95_ms": percentile(elapsed, 95),
        "p99_ms": percentile(elapsed, 99),
        "throughput": round(n / span_s, 2) if span_s > 0 else float(n),
        "received_kbps": round(bytes_in / 1024 / span_s, 1) if span_s > 0 else 0.0,
    }


def is_success(value: str) -> bool:
    return str(value).strip().lower() == "true"


def read_jtl(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        first = fh.readline()
        if not first.startswith("timeStamp"):
            sys.exit(
                f"{path} has no CSV header. Run JMeter with "
                "-Jjmeter.save.saveservice.output_format=csv "
                "-Jjmeter.save.saveservice.print_field_names=true"
            )
        fh.seek(0)
        rows = []
        for row in csv.DictReader(fh):
            try:
                row["_ts"] = int(row["timeStamp"])
                row["_el"] = int(row["elapsed"])
            except (KeyError, TypeError, ValueError):
                continue  # skip partial lines (e.g. a run that was killed)
            rows.append(row)
    if not rows:
        sys.exit(f"{path} has no samples. Did the test plan run?")
    return rows


def analyse(rows: list[dict], test_name: str | None = None) -> dict:
    transaction_pattern = TRANSACTION_LABEL_PATTERNS.get(test_name)
    start = min(r["_ts"] for r in rows)
    end = max(r["_ts"] + r["_el"] for r in rows)
    span_s = max((end - start) / 1000, 0.001)

    by_label: dict[str, list[int]] = defaultdict(list)
    errs_by_label: Counter = Counter()
    bytes_by_label: Counter = Counter()
    all_el: list[int] = []
    all_errors = 0
    all_bytes = 0
    error_kinds: Counter = Counter()
    error_example: dict = {}

    # Timeline windows group requests by when they were sent (like JMeter's own dashboard).
    # Grouping by when they finished would leave only the slowest stragglers in the last window.
    last_start = max(r["_ts"] for r in rows)
    bucket_ms = max(1000, math.ceil((end - start) / MAX_POINTS / 1000) * 1000)
    nb = int((last_start - start) // bucket_ms) + 1
    b_count = [0] * nb
    b_err = [0] * nb
    b_el: list[list[int]] = [[] for _ in range(nb)]
    # Threads are counted per load generator, so in distributed mode we keep each
    # generator's peak per window and add them up.
    b_threads: list[dict] = [defaultdict(int) for _ in range(nb)]
    by_host: dict[str, list[int]] = defaultdict(list)
    errs_by_host: Counter = Counter()
    bytes_by_host: Counter = Counter()

    for r in rows:
        label = r.get("label", "") or "(no label)"
        ok = is_success(r.get("success", "true"))
        el = r["_el"]
        try:
            nbytes = int(r.get("bytes") or 0)
        except ValueError:
            nbytes = 0
        include_transaction = transaction_pattern is None or transaction_pattern.match(label) is not None
        if include_transaction:
            by_label[label].append(el)
            bytes_by_label[label] += nbytes
        all_el.append(el)
        all_bytes += nbytes
        if not ok:
            if include_transaction:
                errs_by_label[label] += 1
            all_errors += 1
            code = (r.get("responseCode") or "").strip() or "—"
            msg = (r.get("failureMessage") or r.get("responseMessage") or "").strip() or "(no message)"
            key = (code, msg[:200])
            error_kinds[key] += 1
            error_example.setdefault(key, label)

        b = min(int((r["_ts"] - start) // bucket_ms), nb - 1)
        b_count[b] += 1
        b_el[b].append(el)
        if not ok:
            b_err[b] += 1
        host = (r.get("Hostname") or "").strip() or "local"
        by_host[host].append(el)
        bytes_by_host[host] += nbytes
        if not ok:
            errs_by_host[host] += 1
        try:
            th = int(r.get("allThreads") or 0)
            if th > b_threads[b][host]:
                b_threads[b][host] = th
        except ValueError:
            pass

    labels = []
    for label in sorted(by_label):
        s = summarize(by_label[label], errs_by_label[label], span_s, bytes_by_label[label])
        s["label"] = label
        labels.append(s)

    per_s = bucket_ms / 1000
    # The last window is usually partial. Under half a window is too little to plot
    # honestly, so it's left off the charts (its requests still count in every total);
    # otherwise its rates are divided by the time it actually covers.
    widths = [per_s] * nb
    last_cover = (last_start - start - (nb - 1) * bucket_ms) / 1000 + 0.001
    keep = nb
    if nb > 1 and last_cover < per_s / 2:
        keep = nb - 1
    else:
        widths[-1] = max(last_cover, per_s / 2)
    timeline = {
        "bucket_s": per_s,
        "t": [start + i * bucket_ms for i in range(keep)],
        "rps": [round(c / w, 2) for c, w in zip(b_count[:keep], widths)],
        "eps": [round(e / w, 2) for e, w in zip(b_err[:keep], widths)],
        "avg": [round(sum(v) / len(v), 1) if v else None for v in b_el[:keep]],
        "p95": [percentile(sorted(v), 95) if v else None for v in b_el[:keep]],
        "threads": [sum(d.values()) for d in b_threads[:keep]],
    }

    errors = [
        {"code": code, "message": msg, "count": count, "label": error_example[(code, msg)],
         "pct_of_errors": round(count / all_errors * 100, 1)}
        for (code, msg), count in error_kinds.most_common(15)
    ]

    generators = []
    for host in sorted(by_host):
        g = summarize(by_host[host], errs_by_host[host], span_s, bytes_by_host[host])
        g["label"] = host
        generators.append(g)

    return {
        "start_ms": start,
        "end_ms": end,
        "duration_s": round(span_s, 1),
        "total": summarize(all_el, all_errors, span_s, all_bytes),
        "labels": labels,
        "timeline": timeline,
        "errors": errors,
        "peak_threads": max(timeline["threads"]) if timeline["threads"] else 0,
        "generators": generators,
    }


# --------------------------------------------------------------------------- html

def esc(v) -> str:
    return html.escape(str(v), quote=True)


def fmt_seconds(v: float) -> str:
    """Format a millisecond response time as seconds with decimal half-up rounding."""
    return f"{(Decimal(str(v)) / Decimal(1000)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"


def fmt_num(v: float, digits: int = 0) -> str:
    return f"{v:,.{digits}f}"


# Characters that could end or confuse a <script> block (</script>, <!--, ]]>) or that
# some JavaScript parsers reject. As \u escapes they mean the same to JSON.parse.
_SCRIPT_UNSAFE = {"<": "\\u003c", ">": "\\u003e", "&": "\\u0026", "\u2028": "\\u2028", "\u2029": "\\u2029"}


def embed_json(obj) -> str:
    """JSON that is safe inside <script type="application/json">, whatever the test names,
    notes or error messages contain."""
    text = json.dumps(obj, separators=(",", ":"))
    return "".join(_SCRIPT_UNSAFE.get(c, c) for c in text)


def page(title: str, body: str, data: dict, script: str, asset_prefix: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<link rel="stylesheet" href="{asset_prefix}assets/report.css">
</head>
<body>
<main>
{body}
</main>
<script type="application/json" id="data">{embed_json(data)}</script>
<script src="{asset_prefix}assets/charts.js"></script>
<script>
{script}
</script>
</body>
</html>
"""


RUN_SCRIPT = r"""
const D = JSON.parse(document.getElementById("data").textContent);
const T = D.timeline;
const L = D.limits || {};
const t0 = T.t[0];
const clock = (ms) => new Date(ms).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", second: "2-digit"});
const elapsed = (ms) => { const s = Math.round((ms - t0) / 1000); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };
const xf = (v, i, short) => short ? elapsed(v) : clock(v) + "  (+" + elapsed(v) + ")";
const seconds = (v) => (Math.round(v / 10) / 100).toFixed(2) + " s";
Charts.lineChart(document.getElementById("c-rt"), {
  x: T.t, xFormat: xf, yFormat: seconds, yTick: seconds, tableHeader: "Time", label: "Response time over the run", height: 280,
  refLines: [{name: "p95 limit", value: L.max_p95_ms}],
  series: [{name: "p95", color: "var(--series-1)", values: T.p95}, {name: "Average", color: "var(--series-2)", values: T.avg}],
});
Charts.lineChart(document.getElementById("c-tp"), {
  x: T.t, xFormat: xf, yFormat: (v) => Charts.compact(v) + " req/s", tableHeader: "Time", label: "Throughput over the run",
  series: [{name: "Requests/s", color: "var(--series-1)", values: T.rps}, {name: "Errors/s", color: "var(--series-2)", values: T.eps}],
});
Charts.lineChart(document.getElementById("c-th"), {
  x: T.t, xFormat: xf, yFormat: (v) => Math.round(v) + " threads", tableHeader: "Time", label: "Active threads over the run",
  series: [{name: "Active threads", color: "var(--series-1)", values: T.threads}],
});
"""


HISTORY_SCRIPT = r"""
const D = JSON.parse(document.getElementById("data").textContent);
const runs = D.runs.slice().sort((a, b) => a.started_ms - b.started_ms);
const sel = document.getElementById("plan");
// A test is its name plus its environment: staging runs are never compared with production.
const testOf = (r) => r.environment ? `${r.name} · ${r.environment}` : r.name;
const plans = [...new Set(runs.map(testOf))].sort();
// Colour follows the test, never its rank: a test keeps its slot whatever the filter shows.
const color = (name) => `var(--series-${(plans.indexOf(name) % 8) + 1})`;
sel.innerHTML = '<option value="">All tests</option>' + plans.map((p) => `<option>${Charts.escapeHtml(p)}</option>`).join("");
try { const saved = localStorage.getItem("jmeter-history-plan"); if (saved !== null && (saved === "" || plans.includes(saved))) sel.value = saved; } catch (e) {}
const lastN = document.getElementById("lastn");
const day = (ms) => new Date(ms).toLocaleDateString([], {month: "short", day: "numeric"});
const stamp = (ms) => new Date(ms).toLocaleString([], {year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"});
const badge = (r) => `<span class="badge ${r.status}"${r.failures && r.failures.length ? ` title="${Charts.escapeHtml(r.failures.join("; "))}"` : ""}>${r.status === "pass" ? "Passed" : "Failed"}</span>`;
const seconds = (v) => (Math.round(v / 10) / 100).toFixed(2) + " s";
const rpsf = (v) => Charts.compact(v) + " req/s";
const pctf = (v) => v.toFixed(2) + " %";

function ago(ms) {
  const s = (Date.now() - ms) / 1000;
  if (s < 3600) return Math.max(1, Math.round(s / 60)) + " min ago";
  if (s < 86400) return Math.round(s / 3600) + " h ago";
  if (s < 86400 * 1.5) return "yesterday";
  if (s < 86400 * 45) return Math.round(s / 86400) + " days ago";
  return day(ms);
}

function delta(cur, prev, key, lowerIsBetter, fmt, short) {
  if (!prev) return `<div class="delta">${short ? "First run" : "First run of this test"}</div>`;
  const d = cur[key] - prev[key];
  if (Math.abs(d) < 1e-9) return `<div class="delta">${short ? "No change" : "No change vs previous run"}</div>`;
  const better = lowerIsBetter ? d < 0 : d > 0;
  const arrow = d > 0 ? "▲" : "▼";
  const rel = prev[key] ? d / prev[key] * 100 : null;
  if (rel !== null && Math.abs(rel) < 1) return `<div class="delta">${short ? "≈ same" : "About the same as previous run"}</div>`;
  const pct = rel !== null ? ` (${d > 0 ? "+" : ""}${rel.toFixed(0)}%)` : "";
  return `<div class="delta ${better ? "better" : "worse"}">${arrow} ${short ? pct.trim().replace(/[()]/g, "") || fmt(Math.abs(d)) : fmt(Math.abs(d)) + pct + " vs previous run"}</div>`;
}

// One card per test: how each .jmx is doing now, and its p95 over the last runs.
function renderCards() {
  const box = document.getElementById("tests");
  box.innerHTML = plans.map((p) => {
    const mine = runs.filter((r) => testOf(r) === p);
    const cur = mine[mine.length - 1], prev = mine[mine.length - 2];
    return `<button type="button" class="test-card" data-plan="${Charts.escapeHtml(p)}" aria-pressed="${(sel.value || (plans.length === 1 ? plans[0] : "")) === p}">
      <div class="tc-head">${plans.length > 1 ? `<span class="swatch" style="background:${color(p)}"></span>` : ""}
        <span class="tc-name">${Charts.escapeHtml(p)}</span>${badge(cur)}</div>
      <div class="tc-meta">Run #${Charts.escapeHtml(cur.run_number)} · ${Charts.escapeHtml(ago(cur.started_ms))} · ${mine.length} run${mine.length === 1 ? "" : "s"}</div>
      <div class="tc-stats">
        <div><div class="k">p95</div><div class="v">${seconds(cur.p95_ms)}</div>${delta(cur, prev, "p95_ms", true, seconds, true)}</div>
        <div><div class="k">Average</div><div class="v">${seconds(cur.avg_ms)}</div>${delta(cur, prev, "avg_ms", true, seconds, true)}</div>
        <div><div class="k">Throughput</div><div class="v">${Charts.compact(cur.throughput)}<small>req/s</small></div>${delta(cur, prev, "throughput", false, rpsf, true)}</div>
        <div><div class="k">Errors</div><div class="v">${cur.error_pct.toFixed(2)}<small>%</small></div>${delta(cur, prev, "error_pct", true, (v) => v.toFixed(2) + " pts", true)}</div>
      </div>
      <div class="tc-spark"><span class="sp"></span><span>p95, last ${Math.min(mine.length, 20)} run${mine.length === 1 ? "" : "s"}</span></div>
    </button>`;
  }).join("") || '<p class="hint">No runs yet.</p>';
  box.querySelectorAll(".test-card").forEach((card) => {
    const mine = runs.filter((r) => testOf(r) === card.dataset.plan).slice(-20);
    Charts.sparkline(card.querySelector(".sp"), mine.map((r) => r.p95_ms),
      {color: plans.length > 1 ? color(card.dataset.plan) : "var(--series-1)", failed: mine.map((r) => r.status === "fail"),
       label: `p95 of ${card.dataset.plan} over its last runs`});
    card.addEventListener("click", () => { sel.value = sel.value === card.dataset.plan ? "" : card.dataset.plan; render(); });
  });
}

function render() {
  try { localStorage.setItem("jmeter-history-plan", sel.value); } catch (e) {}
  renderCards();
  const chosen = sel.value || (plans.length === 1 ? plans[0] : "");
  let list = runs.filter((r) => !chosen || testOf(r) === chosen);
  const tableList = list.slice().reverse();
  const n = parseInt(lastN.value, 10);
  if (n > 0) list = list.slice(-n);
  const single = !!chosen;

  // Headline tiles only make sense for one test: comparing a checkout run with a search run says nothing.
  const tiles = document.getElementById("tiles");
  if (!single || !list.length) { tiles.innerHTML = ""; }
  else {
    const cur = list[list.length - 1], prev = list[list.length - 2];
    tiles.innerHTML = `
      <div class="tile"><div class="label">Latest run of ${Charts.escapeHtml(testOf(cur))}</div><div class="value">#${Charts.escapeHtml(cur.run_number)}</div>
        <div class="delta">${badge(cur)} ${Charts.escapeHtml(stamp(cur.started_ms))}</div></div>
      <div class="tile"><div class="label">p95 response time</div><div class="value">${seconds(cur.p95_ms)}</div>${delta(cur, prev, "p95_ms", true, seconds)}</div>
      <div class="tile"><div class="label">Average response time</div><div class="value">${seconds(cur.avg_ms)}</div>${delta(cur, prev, "avg_ms", true, seconds)}</div>
      <div class="tile"><div class="label">Throughput</div><div class="value">${Charts.compact(cur.throughput)}<small>req/s</small></div>${delta(cur, prev, "throughput", false, rpsf)}</div>
      <div class="tile"><div class="label">Error rate</div><div class="value">${cur.error_pct.toFixed(2)}<small>%</small></div>${delta(cur, prev, "error_pct", true, (v) => v.toFixed(2) + " pts")}</div>`;
  }

  const hint = document.getElementById("trend-hint");
  hint.textContent = single
    ? `Trends for ${chosen}. Click a point to open that run; ✕ marks a run that broke its limits.`
    : (plans.length > 1 ? "One line per test, so different test plans are never mixed. Pick a test above to see its limits and headline numbers." : "");

  const x = list.map((r) => r.started_ms);
  const xf = (v, i, short) => short ? day(v) : `${testOf(list[i])} · run #${list[i].run_number} · ${stamp(v)}`;
  const open = (i) => { window.location.href = list[i].path; };
  const failed = list.map((r) => r.status === "fail");
  const latest = list[list.length - 1] || {};
  const tests = single ? [chosen] : plans.filter((p) => list.some((r) => testOf(r) === p));
  // Several tests share one time axis; each test is its own line, drawn through the other tests' runs.
  const seriesFor = (field) => tests.map((p) => ({
    name: single ? {p95_ms: "p95 response time", avg_ms: "Average response time", throughput: "Throughput", error_pct: "Error rate"}[field] : p,
    color: single ? "var(--series-1)" : color(p),
    values: list.map((r) => testOf(r) === p ? r[field] : null),
  }));
  const common = {x, xFormat: xf, markers: list.length <= 60, onClick: open, tableHeader: "Run", failed, connectGaps: !single};
  Charts.lineChart(document.getElementById("h-p95"), {...common, label: "p95 response time by run",
    yFormat: seconds, yTick: seconds, refLines: single ? [{name: "Limit", value: latest.max_p95_ms}] : [], series: seriesFor("p95_ms")});
  Charts.lineChart(document.getElementById("h-avg"), {...common, label: "Average response time by run",
    yFormat: seconds, yTick: seconds, series: seriesFor("avg_ms")});
  Charts.lineChart(document.getElementById("h-tp"), {...common, label: "Throughput by run",
    yFormat: rpsf, series: seriesFor("throughput")});
  Charts.lineChart(document.getElementById("h-err"), {...common, label: "Error rate by run",
    yFormat: pctf, yTick: (v) => v + "%", refLines: single ? [{name: "Limit", value: latest.max_error_pct}] : [], series: seriesFor("error_pct")});

  const body = document.getElementById("runs");
  body.innerHTML = tableList.length ? tableList.map((r) => `
    <tr class="${r.status === "fail" ? "failed-run" : ""}">
      <td><a href="${Charts.escapeHtml(r.path)}">#${Charts.escapeHtml(r.run_number)}</a></td>
      <td class="left">${Charts.escapeHtml(stamp(r.started_ms))}</td>
      <td class="left">${plans.length > 1 ? `<span class="dot-swatch" style="background:${color(testOf(r))}"></span>` : ""}${Charts.escapeHtml(r.name)}</td>
      <td class="left">${Charts.escapeHtml(r.environment || "—")}</td>
      <td class="left">${badge(r)}</td>
      <td>${Charts.escapeHtml(r.threads ?? "—")}</td>
      <td>${Math.round(r.duration_s).toLocaleString()} s</td>
      <td>${r.samples.toLocaleString()}</td>
      <td>${Charts.compact(r.throughput)}</td>
      <td>${seconds(r.avg_ms)}</td>
      <td>${seconds(r.p95_ms)}</td>
      <td class="err-cell ${r.error_pct > 0 ? "has-errors" : ""}">${r.error_pct.toFixed(2)}%</td>
      <td class="left">${r.commit_url ? `<a href="${Charts.escapeHtml(r.commit_url)}"><code>${Charts.escapeHtml(r.sha.slice(0, 7))}</code></a>` : "—"}</td>
      <td class="left">${Charts.escapeHtml(r.actor || "—")}</td>
      <td class="left wrap muted">${Charts.escapeHtml(r.notes || "")}</td>
    </tr>`).join("") : '<tr><td colspan="15" class="left muted">No runs yet.</td></tr>';
  document.getElementById("count").textContent = `${runs.length} run${runs.length === 1 ? "" : "s"} of ${plans.length} test${plans.length === 1 ? "" : "s"}`;
  document.getElementById("table-count").textContent = single ? `${tableList.length} run${tableList.length === 1 ? "" : "s"} of ${chosen}, newest first` : "Newest first";
}
sel.addEventListener("change", render);
lastN.addEventListener("change", render);
render();
"""


def stat_tile(label: str, value: str, unit: str = "", sub: str = "", limit: str = "", breach: bool = False) -> str:
    unit_html = f"<small>{esc(unit)}</small>" if unit else ""
    sub_html = f'<div class="delta">{sub}</div>' if sub else ""
    limit_html = f'<div class="limit">{"✕ " if breach else ""}{esc(limit)}</div>' if limit else ""
    cls = "tile breach" if breach else "tile"
    return (f'<div class="{cls}"><div class="label">{esc(label)}</div><div class="value">{esc(value)}{unit_html}</div>'
            f'{sub_html}{limit_html}</div>')


def stat_cells(s: dict) -> str:
    err_cls = "err-cell has-errors" if s["errors"] else "err-cell"
    return (
        f'<td>{fmt_num(s["samples"])}</td>'
        f'<td class="{err_cls}">{s["error_pct"]:.2f}%</td>'
        f'<td>{fmt_num(s["throughput"], 2)}</td>'
        f'<td>{fmt_seconds(s["avg_ms"])}</td>'
        f'<td>{fmt_seconds(s["min_ms"])}</td>'
        f'<td>{fmt_seconds(s["p50_ms"])}</td>'
        f'<td>{fmt_seconds(s["p90_ms"])}</td>'
        f'<td>{fmt_seconds(s["p95_ms"])}</td>'
        f'<td>{fmt_seconds(s["p99_ms"])}</td>'
        f'<td>{fmt_seconds(s["max_ms"])}</td>'
        f'<td>{fmt_num(s["received_kbps"], 1)}</td>'
    )


def label_rows(stats: list, total: dict, total_name: str = "All requests") -> str:
    rows = "".join(f'<tr><td class="left">{esc(s["label"])}</td>{stat_cells(s)}</tr>' for s in stats)
    return rows + f'<tr class="total"><td class="left">{esc(total_name)}</td>{stat_cells(total)}</tr>'


def p95_change(cur: float, before: float | None) -> str:
    """Cell content for a request's p95 against the previous run of the same test."""
    if before is None:
        return '<span class="delta flat">new</span>'
    d = cur - before
    # Under 5% or 5 ms is noise between two runs, not a change worth colouring.
    if abs(d) < max(5.0, 0.05 * before):
        return '<span class="delta flat">≈ same</span>'
    pct = f" ({d / before * 100:+.0f}%)" if before else ""
    cls = "worse" if d > 0 else "better"
    arrow = "▲" if d > 0 else "▼"
    return f'<span class="delta {cls}">{arrow} {fmt_seconds(abs(d))} s{pct}</span>'


def request_rows(stats: list, total: dict, prev_labels: dict | None) -> str:
    """Requests, slowest p95 first, with a bar for the p95 and its change since the previous run."""
    top = max((s["p95_ms"] for s in stats), default=0) or 1
    out = []
    for s in sorted(stats, key=lambda s: (-s["p95_ms"], s["label"])):
        width = max(2, round(s["p95_ms"] / top * 100))
        bar = f'<div class="bar"><span class="track"><i style="width:{width}%"></i></span>{fmt_seconds(s["p95_ms"])}</div>'
        change = ""
        if prev_labels is not None:
            change = f'<td>{p95_change(s["p95_ms"], prev_labels.get(s["label"]))}</td>'
        err_cls = "err-cell has-errors" if s["errors"] else "err-cell"
        out.append(
            f'<tr><td class="left">{esc(s["label"])}</td>'
            f'<td class="bar-cell">{bar}</td>{change}'
            f'<td>{fmt_num(s["samples"])}</td><td class="{err_cls}">{s["error_pct"]:.2f}%</td>'
            f'<td>{fmt_num(s["throughput"], 2)}</td><td>{fmt_seconds(s["avg_ms"])}</td><td>{fmt_seconds(s["min_ms"])}</td>'
            f'<td>{fmt_seconds(s["p50_ms"])}</td><td>{fmt_seconds(s["p90_ms"])}</td><td>{fmt_seconds(s["p99_ms"])}</td>'
            f'<td>{fmt_seconds(s["max_ms"])}</td><td>{fmt_num(s["received_kbps"], 1)}</td></tr>'
        )
    t = total
    change = ""
    if prev_labels is not None:
        change = f'<td>{p95_change(t["p95_ms"], prev_labels.get("__total__"))}</td>'
    err_cls = "err-cell has-errors" if t["errors"] else "err-cell"
    out.append(
        f'<tr class="total"><td class="left">All requests</td><td>{fmt_seconds(t["p95_ms"])}</td>{change}'
        f'<td>{fmt_num(t["samples"])}</td><td class="{err_cls}">{t["error_pct"]:.2f}%</td>'
        f'<td>{fmt_num(t["throughput"], 2)}</td><td>{fmt_seconds(t["avg_ms"])}</td><td>{fmt_seconds(t["min_ms"])}</td>'
        f'<td>{fmt_seconds(t["p50_ms"])}</td><td>{fmt_seconds(t["p90_ms"])}</td><td>{fmt_seconds(t["p99_ms"])}</td>'
        f'<td>{fmt_seconds(t["max_ms"])}</td><td>{fmt_num(t["received_kbps"], 1)}</td></tr>'
    )
    return "".join(out)


def build_run_page(run: dict, a: dict, previous: dict | None, prev_labels: dict | None = None) -> str:
    t = a["total"]
    failed = run["status"] == "fail"
    status_badge = f'<span class="badge {run["status"]}">{"Failed" if failed else "Passed"}</span>'
    started = dt.datetime.fromtimestamp(a["start_ms"] / 1000, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    max_err = run.get("max_error_pct")
    max_p95 = run.get("max_p95_ms")

    def vs(key: str, lower_better: bool, fmt) -> str:
        if not previous:
            return "First run of this test"
        d = run[key] - previous[key]
        if abs(d) < 1e-9 or fmt(abs(d)) == fmt(0):
            return "No change vs previous run"
        better = d < 0 if lower_better else d > 0
        arrow = "▲" if d > 0 else "▼"
        cls = "better" if better else "worse"
        return f'<span class="delta {cls}">{arrow} {esc(fmt(abs(d)))} vs run #{esc(previous["run_number"])}</span>'

    meta_bits = [
        f"<span>Started <b>{esc(started)}</b></span>",
        f"<span>Duration <b>{a['duration_s']:,.0f} s</b></span>",
        f"<span>Peak threads <b>{a['peak_threads']}</b></span>",
    ]
    if run.get("environment"):
        meta_bits.append(f"<span>Environment <b>{esc(run['environment'])}</b></span>")
    if run.get("ref"):
        meta_bits.append(f"<span>Branch <b>{esc(run['ref'])}</b></span>")
    if run.get("commit_url"):
        meta_bits.append(f'<span>Commit <a href="{esc(run["commit_url"])}"><code>{esc(run["sha"][:7])}</code></a></span>')
    if run.get("actor"):
        meta_bits.append(f"<span>Started by <b>{esc(run['actor'])}</b></span>")
    if run.get("run_url"):
        meta_bits.append(f'<span><a href="{esc(run["run_url"])}">Actions run log</a></span>')
    if run.get("parameters"):
        meta_bits.append("<span>Parameters <b>" + esc(", ".join(f"{k}={v}" for k, v in run["parameters"].items())) + "</b></span>")

    notes = f'<p class="sub" style="margin-top:8px">{esc(run["notes"])}</p>' if run.get("notes") else ""

    # The verdict first: did it pass, and if not, exactly which limit it broke.
    limits = []
    if max_p95 is not None:
        limits.append(f"p95 under {fmt_seconds(max_p95)} s")
    if max_err is not None:
        limits.append(f"errors under {max_err:g}%")
    if failed:
        items = "".join(f"<li>{esc(f)}</li>" for f in run.get("failures", []))
        verdict = f"""
<section class="verdict fail" role="status">
  <div class="icon" aria-hidden="true">✕</div>
  <div><h2>Failed its limits</h2><ul>{items}</ul></div>
</section>"""
    elif limits:
        verdict = f"""
<section class="verdict pass" role="status">
  <div class="icon" aria-hidden="true">✓</div>
  <div><h2>Passed its limits</h2><p>Limits: {esc(" and ".join(limits))}.</p></div>
</section>"""
    else:
        verdict = ""

    errors_html = ""
    if a["errors"]:
        rows = "".join(
            f'<tr><td class="left"><code>{esc(e["code"])}</code></td><td class="left wrap">{esc(e["message"])}</td>'
            f'<td class="left">{esc(e["label"])}</td><td>{fmt_num(e["count"])}</td><td>{e["pct_of_errors"]:.1f}%</td></tr>'
            for e in a["errors"]
        )
        errors_html = f"""
<section class="card">
  <h2>Errors</h2>
  <p class="sub">{fmt_num(t["errors"])} failed requests, grouped by response code and message. Most common first.</p>
  <div class="table-wrap"><table>
    <thead><tr><th class="left">Code</th><th class="left">Message</th><th class="left">First seen on</th><th>Count</th><th>Share of errors</th></tr></thead>
    <tbody>{rows}</tbody>
  </table></div>
</section>"""

    gens_html = ""
    if len(a.get("generators", [])) > 1:
        gens_html = f"""
<section class="card">
  <h2>Load generators</h2>
  <p class="sub">How the load was split across the {len(a["generators"])} JMeter workers. One worker with much higher response times or errors than the rest usually means that worker was overloaded, not the system under test.</p>
  <div class="table-wrap"><table>
    <thead><tr><th class="left">Worker</th><th>Samples</th><th>Errors</th><th>Req/s</th><th>Avg (s)</th><th>Min (s)</th>
      <th>p50 (s)</th><th>p90 (s)</th><th>p95 (s)</th><th>p99 (s)</th><th>Max (s)</th><th>KB/s in</th></tr></thead>
    <tbody>{label_rows(a["generators"], t, "All generators")}</tbody>
  </table></div>
</section>"""

    change_head = f'<th>p95 vs run #{esc(previous["run_number"])}</th>' if prev_labels is not None and previous else ""
    if prev_labels is not None and not previous:
        change_head = "<th>p95 change</th>"
    req_sub = "Every sampler in the plan, slowest p95 first. Response times in seconds."
    if prev_labels is not None:
        req_sub += " Changes under 5% (or 5 ms) count as the same."

    p95_breach = max_p95 is not None and t["p95_ms"] > max_p95
    err_breach = max_err is not None and t["error_pct"] > max_err
    bucket = a["timeline"]["bucket_s"]
    body = f"""
<header class="top">
  <div>
    <div class="crumb"><a href="../../">← All runs</a></div>
    <h1>{esc(run["name"])} · run #{esc(run["run_number"])} {status_badge}</h1>
    <div class="meta">{''.join(meta_bits)}</div>
    {notes}
  </div>
</header>
{verdict}
<div class="tiles">
  {stat_tile("p95 response time", fmt_seconds(t["p95_ms"]), "s", vs("p95_ms", True, lambda v: f"{fmt_seconds(v)} s"),
             f"Limit {fmt_seconds(max_p95)} s" if max_p95 is not None else "", p95_breach)}
  {stat_tile("Error rate", f'{t["error_pct"]:.2f}', "%", vs("error_pct", True, lambda v: f"{v:.2f} pts"),
             f"Limit {max_err:g}%" if max_err is not None else "", err_breach)}
  {stat_tile("Throughput", fmt_num(t["throughput"], 1), "req/s", vs("throughput", False, lambda v: f"{v:,.1f} req/s"))}
  {stat_tile("Average response time", fmt_seconds(t["avg_ms"]), "s", vs("avg_ms", True, lambda v: f"{fmt_seconds(v)} s"))}
  {stat_tile("Requests", fmt_num(t["samples"]), "", f'{fmt_num(t["errors"])} failed')}
</div>

<section class="card"><h2>Response time</h2><p class="sub">Per {bucket:g}-second window{", with the p95 limit" if max_p95 is not None else ""}</p><div id="c-rt"></div></section>
<div class="grid-2">
  <section class="card"><h2>Throughput and errors</h2><p class="sub">Per {bucket:g}-second window</p><div id="c-tp"></div></section>
  <section class="card"><h2>Active threads</h2><p class="sub">Virtual users across all load generators</p><div id="c-th"></div></section>
</div>
<div class="section-gap"></div>
{errors_html if failed else ""}
<section class="card">
  <h2>Requests</h2>
  <p class="sub">{req_sub}</p>
  <div class="table-wrap"><table>
    <thead><tr><th class="left">Request</th><th>p95 (s)</th>{change_head}<th>Samples</th><th>Errors</th><th>Req/s</th><th>Avg (s)</th><th>Min (s)</th>
      <th>p50 (s)</th><th>p90 (s)</th><th>p99 (s)</th><th>Max (s)</th><th>KB/s in</th></tr></thead>
    <tbody>{request_rows(a["labels"], t, prev_labels)}</tbody>
  </table></div>
</section>
{"" if failed else errors_html}
{gens_html}
<footer>Raw results are attached to the Actions run as an artifact. Report built {esc(dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))}.</footer>
"""
    data = {"timeline": a["timeline"], "limits": {"max_p95_ms": max_p95, "max_error_pct": max_err}}
    return page(f"{run['name']} · run #{run['run_number']}", body, data, RUN_SCRIPT, "../../")


# A run id becomes a folder name under runs/, so it may only hold these characters and
# can't be "." or "..". publish.sh cleans it already; this also covers running the
# script directly.
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def run_folder(site: Path, path) -> Path | None:
    """The folder of a run listed in history.json, or None if its path would leave runs/.
    history.json lives on the pages branch, where anyone who can push could edit it."""
    if not isinstance(path, str):
        return None
    runs = (site / "runs").resolve()
    folder = (site / path).resolve()
    return folder if folder.parent == runs else None


def previous_label_p95(site: Path, previous: dict | None) -> dict | None:
    """p95 per request of the previous run of the same test, from its summary.json (None if not available)."""
    if not previous:
        return None
    try:
        folder = run_folder(site, previous.get("path"))
        if folder is None:
            return None
        summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
        analysis = summary["analysis"]
        out = {lbl["label"]: lbl["p95_ms"] for lbl in analysis["labels"]}
        out["__total__"] = analysis["total"]["p95_ms"]
        return out
    except (OSError, KeyError, TypeError, ValueError):
        return None


def build_history_page(runs: list[dict], title: str, start_url: str | None) -> str:
    start_btn = f'<a class="button" href="{esc(start_url)}">▶ Start a test</a>' if start_url else ""
    body = f"""
<header class="top">
  <div>
    <h1>{esc(title)}</h1>
    <div class="meta"><span id="count"></span></div>
  </div>
  {start_btn}
</header>

<h2 class="section-title">Tests</h2>
<div class="tests" id="tests"></div>

<div class="toolbar">
  <label>Test <select id="plan"></select></label>
  <label>Chart range <select id="lastn">
    <option value="10">Last 10 runs</option>
    <option value="30" selected>Last 30 runs</option>
    <option value="100">Last 100 runs</option>
    <option value="0">All runs</option>
  </select></label>
</div>
<p class="hint" id="trend-hint"></p>

<div class="tiles" id="tiles"></div>

<div class="grid-2 trends">
  <section class="card"><h2>p95 response time</h2><p class="sub">Seconds, lower is better</p><div id="h-p95"></div></section>
  <section class="card"><h2>Average response time</h2><p class="sub">Seconds, lower is better</p><div id="h-avg"></div></section>
  <section class="card"><h2>Throughput</h2><p class="sub">Requests per second, higher is better</p><div id="h-tp"></div></section>
  <section class="card"><h2>Error rate</h2><p class="sub">Share of failed requests, lower is better</p><div id="h-err"></div></section>
</div>

<section class="card">
  <h2>All runs</h2>
  <p class="sub" id="table-count"></p>
  <div class="table-wrap"><table>
    <thead><tr><th class="left">Run</th><th class="left">Started</th><th class="left">Test</th><th class="left">Environment</th>
      <th class="left">Result</th><th>Threads</th><th>Duration</th><th>Samples</th><th>Req/s</th><th>Avg (s)</th><th>p95 (s)</th>
      <th>Errors</th><th class="left">Commit</th><th class="left">By</th><th class="left">Notes</th></tr></thead>
    <tbody id="runs"></tbody>
  </table></div>
</section>
<noscript><p>Turn on JavaScript to see the charts and the table of runs.</p></noscript>
"""
    return page(title, body, {"runs": runs}, HISTORY_SCRIPT, "")


# --------------------------------------------------------------------------- main

def main() -> int:
    env = os.environ.get
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--jtl", required=True, type=Path)
    p.add_argument("--site", required=True, type=Path, help="checked-out gh-pages folder")
    p.add_argument("--name", help="test name shown in the history (default: plan file name)")
    p.add_argument("--plan", default="", help="path of the .jmx that ran")
    p.add_argument("--run-id", default=f"{env('GITHUB_RUN_ID', 'local')}-{env('GITHUB_RUN_ATTEMPT', '1')}")
    p.add_argument("--run-number", default=env("GITHUB_RUN_NUMBER", "0"))
    p.add_argument("--environment", default="")
    p.add_argument("--threads", default="")
    p.add_argument("--notes", default="")
    p.add_argument("--param", action="append", default=[], help="KEY=VALUE shown on the report; repeatable")
    p.add_argument("--max-error-pct", type=float, default=None, help="fail the run above this error rate")
    p.add_argument("--max-p95-ms", type=float, default=None, help="fail the run above this p95")
    p.add_argument("--keep", type=int, default=0, help="keep only the newest N runs (0 = keep all)")
    p.add_argument("--title", default="Load test history")
    p.add_argument("--workflow-file", default="", help="e.g. load-test.yml, for the Start a test button")
    args = p.parse_args()
    if not RUN_ID.fullmatch(args.run_id):
        p.error(f"--run-id {args.run_id!r}: use 1-128 letters, digits, '.', '_' or '-', starting with a letter or digit")

    name = args.name or (Path(args.plan).stem if args.plan else "load-test")
    a = analyse(read_jtl(args.jtl), name)
    t = a["total"]

    server = env("GITHUB_SERVER_URL", "https://github.com")
    repo = env("GITHUB_REPOSITORY", "")
    sha = env("GITHUB_SHA", "")
    failures = []
    if args.max_error_pct is not None and t["error_pct"] > args.max_error_pct:
        failures.append(f"error rate {t['error_pct']:.2f}% is above {args.max_error_pct:g}%")
    if args.max_p95_ms is not None and t["p95_ms"] > args.max_p95_ms:
        failures.append(f"p95 {fmt_seconds(t['p95_ms'])} s is above {fmt_seconds(args.max_p95_ms)} s")

    run = {
        "run_id": args.run_id,
        "run_number": str(args.run_number),
        "name": name,
        "plan": args.plan,
        "environment": args.environment,
        "threads": args.threads,
        "notes": args.notes,
        "parameters": dict(kv.split("=", 1) for kv in args.param if "=" in kv),
        "started_ms": a["start_ms"],
        "duration_s": a["duration_s"],
        "samples": t["samples"],
        "error_pct": t["error_pct"],
        "avg_ms": t["avg_ms"],
        "p95_ms": t["p95_ms"],
        "p99_ms": t["p99_ms"],
        "throughput": t["throughput"],
        "status": "fail" if failures else "pass",
        "failures": failures,
        "max_error_pct": args.max_error_pct,
        "max_p95_ms": args.max_p95_ms,
        "ref": env("GITHUB_REF_NAME", ""),
        "sha": sha,
        "commit_url": f"{server}/{repo}/commit/{sha}" if repo and sha else "",
        "run_url": f"{server}/{repo}/actions/runs/{env('GITHUB_RUN_ID')}" if repo and env("GITHUB_RUN_ID") else "",
        "actor": env("GITHUB_ACTOR", ""),
        "path": f"runs/{args.run_id}/",
    }

    site = args.site
    (site / "assets").mkdir(parents=True, exist_ok=True)
    for f in ASSETS.iterdir():
        shutil.copy2(f, site / "assets" / f.name)
    (site / ".nojekyll").touch()

    hist_path = site / "history.json"
    history = json.loads(hist_path.read_text(encoding="utf-8")) if hist_path.exists() else []
    history = [h for h in history if h.get("run_id") != run["run_id"]]  # a re-run replaces itself
    # Compare only with the same test in the same environment.
    previous = max((h for h in history if h.get("name") == name and (h.get("environment") or "") == args.environment),
                   key=lambda h: h["started_ms"], default=None)

    run_dir = site / "runs" / args.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "index.html").write_text(
        build_run_page(run, a, previous, previous_label_p95(site, previous)), encoding="utf-8")
    (run_dir / "summary.json").write_text(json.dumps({**run, "analysis": {k: v for k, v in a.items() if k != "timeline"}}, indent=2), encoding="utf-8")

    history.append(run)
    history.sort(key=lambda h: h["started_ms"])
    if args.keep > 0 and len(history) > args.keep:
        for old in history[:-args.keep]:
            folder = run_folder(site, old.get("path"))
            if folder is not None:
                shutil.rmtree(folder, ignore_errors=True)
        history = history[-args.keep:]
    hist_path.write_text(json.dumps(history, indent=1), encoding="utf-8")

    start_url = f"{server}/{repo}/actions/workflows/{args.workflow_file}" if repo and args.workflow_file else None
    (site / "index.html").write_text(build_history_page(history, args.title, start_url), encoding="utf-8")

    print(f"{name} run #{run['run_number']}: {t['samples']:,} samples, {t['throughput']:.1f} req/s, "
          f"p95 {fmt_seconds(t['p95_ms'])} s, errors {t['error_pct']:.2f}% -> {run['status'].upper()}")
    for f in failures:
        print(f"  FAIL: {f}")

    out = env("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"status={run['status']}\nreport_path={run['path']}\n")
            fh.write(f"error_pct={t['error_pct']}\np95_ms={t['p95_ms']}\nthroughput={t['throughput']}\nsamples={t['samples']}\n")
    summary = env("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### {name} · run #{run['run_number']} · {'✅ Passed' if not failures else '❌ Failed'}\n\n")
            fh.write("| Samples | Req/s | Avg (s) | p95 (s) | p99 (s) | Errors |\n|---:|---:|---:|---:|---:|---:|\n")
            fh.write(f"| {t['samples']:,} | {t['throughput']:.1f} | {fmt_seconds(t['avg_ms'])} | "
                     f"{fmt_seconds(t['p95_ms'])} | {fmt_seconds(t['p99_ms'])} | {t['error_pct']:.2f}% |\n\n")
            for f in failures:
                fh.write(f"- ❌ {f}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
