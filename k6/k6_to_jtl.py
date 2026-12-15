#!/usr/bin/env python3
"""Convert k6's CSV output (--out csv) into the CSV .jtl the report action reads.

One http_req_duration row becomes one sample. k6 stamps a sample when the request
ends, while JMeter stamps it when it starts, so the start is end minus duration.
The vus metric (sampled about once a second) fills JMeter's allThreads column.

k6 only records bytes received per iteration, not per request, so the bytes column
is left at 0 and the report's KB/s column reads 0 for k6 runs.

Standard library only, like build_report.py.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import sys
from pathlib import Path

JTL_FIELDS = [
    "timeStamp", "elapsed", "label", "responseCode", "responseMessage",
    "threadName", "success", "failureMessage", "bytes", "sentBytes",
    "grpThreads", "allThreads", "URL", "Latency", "IdleTime", "Connect", "Hostname",
]


def to_ms(value: str) -> float:
    """k6 writes timestamps in seconds unless K6_CSV_TIME_FORMAT=unix_milli is set."""
    t = float(value)
    return t * 1000 if t < 1e11 else t


def convert(src: Path, dst: Path, host: str = "local") -> int:
    vus_t: list[float] = []
    vus_n: list[int] = []
    requests = []
    with src.open(newline="", encoding="utf-8", errors="replace") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames or "metric_name" not in reader.fieldnames:
            sys.exit(f"{src} isn't k6 CSV output (no metric_name column). Run k6 with --out csv=<file>.")
        for row in reader:
            name = row.get("metric_name")
            try:
                if name == "vus":
                    vus_t.append(to_ms(row["timestamp"]))
                    vus_n.append(int(float(row["metric_value"])))
                elif name == "http_req_duration":
                    requests.append((to_ms(row["timestamp"]), float(row["metric_value"]), row))
            except (KeyError, TypeError, ValueError):
                continue  # a partial last line from a run that was killed

    order = sorted(range(len(vus_t)), key=vus_t.__getitem__)
    vus_t = [vus_t[i] for i in order]
    vus_n = [vus_n[i] for i in order]

    def vus_at(t: float) -> int:
        i = bisect.bisect_right(vus_t, t) - 1
        if i >= 0:
            return vus_n[i]
        return vus_n[0] if vus_n else 0

    requests.sort(key=lambda r: r[0] - r[1])
    with dst.open("w", newline="", encoding="utf-8") as fh:
        out = csv.writer(fh, lineterminator="\n")
        out.writerow(JTL_FIELDS)
        for end, dur, r in requests:
            start = round(end - dur)
            status = (r.get("status") or "").strip()
            error = (r.get("error") or "").strip()
            # k6 marks a request failed when its status isn't an expected one
            # (2xx/3xx unless the script sets http.setResponseCallback).
            ok = (r.get("expected_response") or "true").strip().lower() == "true"
            if status in ("", "0"):
                code = (r.get("error_code") or "").strip() or "—"
            else:
                code = status
            message = "" if ok else (error or f"HTTP {status}")
            label = (r.get("name") or r.get("url") or "").strip()
            threads = vus_at(end)
            out.writerow([
                start, round(dur), label, code, "OK" if ok else message,
                f"{r.get('scenario') or 'default'}", "true" if ok else "false", message,
                0, 0, threads, threads, r.get("url") or "", 0, 0, 0, host,
            ])
    return len(requests)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("src", type=Path, help="k6 CSV output")
    p.add_argument("dst", type=Path, help="JMeter-style CSV .jtl to write")
    p.add_argument("--host", default="local", help="Value for the Hostname column")
    a = p.parse_args()
    n = convert(a.src, a.dst, a.host)
    if n == 0:
        print(f"::error::{a.src} has no HTTP requests. Did the script make any http calls?")
        return 1
    print(f"Converted {n} requests to {a.dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
