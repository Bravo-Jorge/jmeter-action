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
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
MAX_POINTS = 300  # timeline buckets per chart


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


def analyse(rows: list[dict]) -> dict:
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
        by_label[label].append(el)
        bytes_by_label[label] += nbytes
        all_el.append(el)
        all_bytes += nbytes
        if not ok:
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


def fmt_ms(v: float) -> str:
    return f"{v / 1000:.2f} s" if v >= 10000 else f"{v:,.0f} ms"


def fmt_num(v: float, digits: int = 0) -> str:
    return f"{v:,.{digits}f}"


def embed_json(obj) -> str:
    return json.dumps(obj, separators=(",", ":")).replace("</", "<\\/")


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
const t0 = T.t[0];
const clock = (ms) => new Date(ms).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", second: "2-digit"});
const elapsed = (ms) => { const s = Math.round((ms - t0) / 1000); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };
const xf = (v, i, short) => short ? elapsed(v) : clock(v) + "  (+" + elapsed(v) + ")";
const ms = (v) => Math.round(v).toLocaleString() + " ms";
Charts.lineChart(document.getElementById("c-rt"), {
  x: T.t, xFormat: xf, yFormat: ms, tableHeader: "Time", label: "Response time over the run",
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
const plans = [...new Set(runs.map((r) => r.name))].sort();
sel.innerHTML = '<option value="">All tests</option>' + plans.map((p) => `<option>${Charts.escapeHtml(p)}</option>`).join("");
try { const saved = localStorage.getItem("jmeter-history-plan"); if (saved && plans.includes(saved)) sel.value = saved; } catch (e) {}
const lastN = document.getElementById("lastn");
const day = (ms) => new Date(ms).toLocaleDateString([], {month: "short", day: "numeric"});
const stamp = (ms) => new Date(ms).toLocaleString([], {year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"});

function delta(cur, prev, key, lowerIsBetter, fmt) {
  if (!prev) return '<div class="delta">First run</div>';
  const d = cur[key] - prev[key];
  if (Math.abs(d) < 1e-9) return '<div class="delta">No change vs previous run</div>';
  const better = lowerIsBetter ? d < 0 : d > 0;
  const arrow = d > 0 ? "▲" : "▼";
  const pct = prev[key] ? ` (${d > 0 ? "+" : ""}${(d / prev[key] * 100).toFixed(0)}%)` : "";
  return `<div class="delta ${better ? "better" : "worse"}">${arrow} ${fmt(Math.abs(d))}${pct} vs previous run</div>`;
}

function render() {
  try { localStorage.setItem("jmeter-history-plan", sel.value); } catch (e) {}
  let list = runs.filter((r) => !sel.value || r.name === sel.value);
  const tableList = list.slice().reverse();
  const n = parseInt(lastN.value, 10);
  if (n > 0) list = list.slice(-n);

  const tiles = document.getElementById("tiles");
  if (!list.length) { tiles.innerHTML = ""; }
  else {
    const cur = list[list.length - 1], prev = list[list.length - 2];
    const ms = (v) => Math.round(v).toLocaleString() + " ms";
    tiles.innerHTML = `
      <div class="tile"><div class="label">Latest run</div><div class="value">#${Charts.escapeHtml(cur.run_number)}</div>
        <div class="delta"><span class="badge ${cur.status}">${cur.status === "pass" ? "Passed" : "Failed"}</span> ${Charts.escapeHtml(stamp(cur.started_ms))}</div></div>
      <div class="tile"><div class="label">p95 response time</div><div class="value">${Math.round(cur.p95_ms).toLocaleString()}<small>ms</small></div>${delta(cur, prev, "p95_ms", true, ms)}</div>
      <div class="tile"><div class="label">Throughput</div><div class="value">${Charts.compact(cur.throughput)}<small>req/s</small></div>${delta(cur, prev, "throughput", false, (v) => Charts.compact(v) + " req/s")}</div>
      <div class="tile"><div class="label">Error rate</div><div class="value">${cur.error_pct.toFixed(2)}<small>%</small></div>${delta(cur, prev, "error_pct", true, (v) => v.toFixed(2) + " pts")}</div>`;
  }

  const x = list.map((r) => r.started_ms);
  const xf = (v, i, short) => short ? day(v) : `Run #${list[i].run_number} · ${list[i].name} · ${stamp(v)}`;
  const open = (i) => { window.location.href = list[i].path; };
  const common = {x, xFormat: xf, markers: list.length <= 60, onClick: open, tableHeader: "Run"};
  Charts.lineChart(document.getElementById("h-p95"), {...common, label: "p95 response time by run",
    yFormat: (v) => Math.round(v).toLocaleString() + " ms",
    series: [{name: "p95 response time", color: "var(--series-1)", values: list.map((r) => r.p95_ms)}]});
  Charts.lineChart(document.getElementById("h-tp"), {...common, label: "Throughput by run",
    yFormat: (v) => Charts.compact(v) + " req/s",
    series: [{name: "Throughput", color: "var(--series-1)", values: list.map((r) => r.throughput)}]});
  Charts.lineChart(document.getElementById("h-err"), {...common, label: "Error rate by run",
    yFormat: (v) => v.toFixed(2) + " %", yTick: (v) => v + "%",
    series: [{name: "Error rate", color: "var(--series-1)", values: list.map((r) => r.error_pct)}]});

  const body = document.getElementById("runs");
  body.innerHTML = tableList.length ? tableList.map((r) => `
    <tr>
      <td><a href="${Charts.escapeHtml(r.path)}">#${Charts.escapeHtml(r.run_number)}</a></td>
      <td class="left">${Charts.escapeHtml(stamp(r.started_ms))}</td>
      <td class="left">${Charts.escapeHtml(r.name)}</td>
      <td class="left">${Charts.escapeHtml(r.environment || "—")}</td>
      <td class="left"><span class="badge ${r.status}">${r.status === "pass" ? "Passed" : "Failed"}</span></td>
      <td>${Charts.escapeHtml(r.threads ?? "—")}</td>
      <td>${Math.round(r.duration_s).toLocaleString()} s</td>
      <td>${r.samples.toLocaleString()}</td>
      <td>${Charts.compact(r.throughput)}</td>
      <td>${Math.round(r.avg_ms).toLocaleString()}</td>
      <td>${Math.round(r.p95_ms).toLocaleString()}</td>
      <td class="err-cell ${r.error_pct > 0 ? "has-errors" : ""}">${r.error_pct.toFixed(2)}%</td>
      <td class="left">${r.commit_url ? `<a href="${Charts.escapeHtml(r.commit_url)}"><code>${Charts.escapeHtml(r.sha.slice(0, 7))}</code></a>` : "—"}</td>
      <td class="left">${Charts.escapeHtml(r.actor || "—")}</td>
      <td class="left wrap muted">${Charts.escapeHtml(r.notes || "")}</td>
    </tr>`).join("") : '<tr><td colspan="15" class="left muted">No runs yet.</td></tr>';
  document.getElementById("count").textContent = `${tableList.length} run${tableList.length === 1 ? "" : "s"}`;
}
sel.addEventListener("change", render);
lastN.addEventListener("change", render);
render();
"""


def stat_tile(label: str, value: str, unit: str = "", sub: str = "") -> str:
    unit_html = f"<small>{esc(unit)}</small>" if unit else ""
    sub_html = f'<div class="delta">{sub}</div>' if sub else ""
    return f'<div class="tile"><div class="label">{esc(label)}</div><div class="value">{esc(value)}{unit_html}</div>{sub_html}</div>'


def label_rows(stats: dict, total: dict) -> str:
    def row(s: dict, name: str, cls: str = "") -> str:
        err_cls = "err-cell has-errors" if s["errors"] else "err-cell"
        return (
            f'<tr class="{cls}"><td class="left">{esc(name)}</td>'
            f'<td>{fmt_num(s["samples"])}</td>'
            f'<td class="{err_cls}">{s["error_pct"]:.2f}%</td>'
            f'<td>{fmt_num(s["throughput"], 2)}</td>'
            f'<td>{fmt_num(s["avg_ms"])}</td>'
            f'<td>{fmt_num(s["min_ms"])}</td>'
            f'<td>{fmt_num(s["p50_ms"])}</td>'
            f'<td>{fmt_num(s["p90_ms"])}</td>'
            f'<td>{fmt_num(s["p95_ms"])}</td>'
            f'<td>{fmt_num(s["p99_ms"])}</td>'
            f'<td>{fmt_num(s["max_ms"])}</td>'
            f'<td>{fmt_num(s["received_kbps"], 1)}</td></tr>'
        )
    return "".join(row(s, s["label"]) for s in stats) + row(total, "All requests", "total")


def build_run_page(run: dict, a: dict, previous: dict | None) -> str:
    t = a["total"]
    status_badge = f'<span class="badge {run["status"]}">{"Passed" if run["status"] == "pass" else "Failed"}</span>'
    started = dt.datetime.fromtimestamp(a["start_ms"] / 1000, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    def vs(key: str, lower_better: bool, fmt) -> str:
        if not previous:
            return "First run of this test"
        d = run[key] - previous[key]
        if abs(d) < 1e-9:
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
    threshold = run.get("max_error_pct")
    verdict = ""
    if threshold is not None:
        verdict = f"Limit {threshold:g}%"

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
  <p class="sub">The most common failures, grouped by response code and message.</p>
  <div class="table-wrap"><table>
    <thead><tr><th class="left">Code</th><th class="left">Message</th><th class="left">First seen on</th><th>Count</th><th>Share of errors</th></tr></thead>
    <tbody>{rows}</tbody>
  </table></div>
</section>"""

    gens_html = ""
    if len(a.get("generators", [])) > 1:
        gen_rows = label_rows(a["generators"], t).replace("All requests", "All generators")
        gens_html = f"""
<section class="card">
  <h2>Load generators</h2>
  <p class="sub">How the load was split across the {len(a["generators"])} JMeter workers. One worker with much higher response times or errors than the rest usually means that worker was overloaded, not the system under test.</p>
  <div class="table-wrap"><table>
    <thead><tr><th class="left">Worker</th><th>Samples</th><th>Errors</th><th>Req/s</th><th>Avg</th><th>Min</th>
      <th>p50</th><th>p90</th><th>p95</th><th>p99</th><th>Max</th><th>KB/s in</th></tr></thead>
    <tbody>{gen_rows}</tbody>
  </table></div>
</section>"""

    body = f"""
<header class="top">
  <div>
    <div class="crumb"><a href="../../">← All runs</a></div>
    <h1>{esc(run["name"])} · run #{esc(run["run_number"])} {status_badge}</h1>
    <div class="meta">{''.join(meta_bits)}</div>
    {notes}
  </div>
</header>

<div class="tiles">
  {stat_tile("Requests", fmt_num(t["samples"]), "", f'{fmt_num(t["throughput"], 1)} req/s average')}
  {stat_tile("p95 response time", fmt_num(t["p95_ms"]), "ms", vs("p95_ms", True, lambda v: f"{v:,.0f} ms"))}
  {stat_tile("Average response time", fmt_num(t["avg_ms"]), "ms", vs("avg_ms", True, lambda v: f"{v:,.0f} ms"))}
  {stat_tile("Throughput", fmt_num(t["throughput"], 1), "req/s", vs("throughput", False, lambda v: f"{v:,.1f} req/s"))}
  {stat_tile("Error rate", f'{t["error_pct"]:.2f}', "%", verdict or vs("error_pct", True, lambda v: f"{v:.2f} pts"))}
</div>

<div class="grid-2">
  <section class="card"><h2>Response time</h2><p class="sub">Per {a['timeline']['bucket_s']:g}-second window</p><div id="c-rt"></div></section>
  <section class="card"><h2>Throughput and errors</h2><p class="sub">Per {a['timeline']['bucket_s']:g}-second window</p><div id="c-tp"></div></section>
</div>
<div class="section-gap"></div>
<section class="card"><h2>Active threads</h2><p class="sub">Virtual users running at each point, across all load generators</p><div id="c-th"></div></section>

<section class="card">
  <h2>Requests</h2>
  <p class="sub">Every sampler in the plan. Times in milliseconds.</p>
  <div class="table-wrap"><table>
    <thead><tr><th class="left">Request</th><th>Samples</th><th>Errors</th><th>Req/s</th><th>Avg</th><th>Min</th>
      <th>p50</th><th>p90</th><th>p95</th><th>p99</th><th>Max</th><th>KB/s in</th></tr></thead>
    <tbody>{label_rows(a["labels"], t)}</tbody>
  </table></div>
</section>
{errors_html}
{gens_html}
<footer>Raw results are attached to the Actions run as an artifact. Report built {esc(dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))}.</footer>
"""
    return page(f"{run['name']} · run #{run['run_number']}", body, {"timeline": a["timeline"]}, RUN_SCRIPT, "../../")


def build_history_page(runs: list[dict], title: str, start_url: str | None) -> str:
    start_btn = f'<a class="button" href="{esc(start_url)}">▶ Start a test</a>' if start_url else ""
    body = f"""
<header class="top">
  <div>
    <h1>{esc(title)}</h1>
    <div class="meta"><span id="count"></span><span>Newest first in the table; click a point on a chart to open that run</span></div>
  </div>
  {start_btn}
</header>

<div class="toolbar">
  <label>Test <select id="plan"></select></label>
  <label>Chart range <select id="lastn">
    <option value="10">Last 10 runs</option>
    <option value="30" selected>Last 30 runs</option>
    <option value="100">Last 100 runs</option>
    <option value="0">All runs</option>
  </select></label>
</div>

<div class="tiles" id="tiles"></div>

<div class="grid-3">
  <section class="card"><h2>p95 response time</h2><p class="sub">Milliseconds, lower is better</p><div id="h-p95"></div></section>
  <section class="card"><h2>Throughput</h2><p class="sub">Requests per second, higher is better</p><div id="h-tp"></div></section>
  <section class="card"><h2>Error rate</h2><p class="sub">Share of failed requests, lower is better</p><div id="h-err"></div></section>
</div>

<section class="card">
  <h2>All runs</h2>
  <div class="table-wrap"><table>
    <thead><tr><th class="left">Run</th><th class="left">Started</th><th class="left">Test</th><th class="left">Environment</th>
      <th class="left">Result</th><th>Threads</th><th>Duration</th><th>Samples</th><th>Req/s</th><th>Avg ms</th><th>p95 ms</th>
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

    a = analyse(read_jtl(args.jtl))
    t = a["total"]
    name = args.name or (Path(args.plan).stem if args.plan else "load-test")

    server = env("GITHUB_SERVER_URL", "https://github.com")
    repo = env("GITHUB_REPOSITORY", "")
    sha = env("GITHUB_SHA", "")
    failures = []
    if args.max_error_pct is not None and t["error_pct"] > args.max_error_pct:
        failures.append(f"error rate {t['error_pct']:.2f}% is above {args.max_error_pct:g}%")
    if args.max_p95_ms is not None and t["p95_ms"] > args.max_p95_ms:
        failures.append(f"p95 {t['p95_ms']:.0f} ms is above {args.max_p95_ms:g} ms")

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
    history = json.loads(hist_path.read_text()) if hist_path.exists() else []
    history = [h for h in history if h.get("run_id") != run["run_id"]]  # a re-run replaces itself
    previous = max((h for h in history if h.get("name") == name), key=lambda h: h["started_ms"], default=None)

    run_dir = site / "runs" / args.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "index.html").write_text(build_run_page(run, a, previous), encoding="utf-8")
    (run_dir / "summary.json").write_text(json.dumps({**run, "analysis": {k: v for k, v in a.items() if k != "timeline"}}, indent=2))

    history.append(run)
    history.sort(key=lambda h: h["started_ms"])
    if args.keep > 0 and len(history) > args.keep:
        for old in history[:-args.keep]:
            shutil.rmtree(site / old["path"], ignore_errors=True)
        history = history[-args.keep:]
    hist_path.write_text(json.dumps(history, indent=1))

    start_url = f"{server}/{repo}/actions/workflows/{args.workflow_file}" if repo and args.workflow_file else None
    (site / "index.html").write_text(build_history_page(history, args.title, start_url), encoding="utf-8")

    print(f"{name} run #{run['run_number']}: {t['samples']:,} samples, {t['throughput']:.1f} req/s, "
          f"p95 {t['p95_ms']:.0f} ms, errors {t['error_pct']:.2f}% -> {run['status'].upper()}")
    for f in failures:
        print(f"  FAIL: {f}")

    out = env("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as fh:
            fh.write(f"status={run['status']}\nreport_path={run['path']}\n")
            fh.write(f"error_pct={t['error_pct']}\np95_ms={t['p95_ms']}\nthroughput={t['throughput']}\nsamples={t['samples']}\n")
    summary = env("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write(f"### {name} · run #{run['run_number']} · {'✅ Passed' if not failures else '❌ Failed'}\n\n")
            fh.write("| Samples | Req/s | Avg | p95 | p99 | Errors |\n|---:|---:|---:|---:|---:|---:|\n")
            fh.write(f"| {t['samples']:,} | {t['throughput']:.1f} | {t['avg_ms']:.0f} ms | {t['p95_ms']:.0f} ms | "
                     f"{t['p99_ms']:.0f} ms | {t['error_pct']:.2f}% |\n\n")
            for f in failures:
                fh.write(f"- ❌ {f}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
