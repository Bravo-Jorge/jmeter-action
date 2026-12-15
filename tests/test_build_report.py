"""Tests for report/build_report.py. Run with: python3 -m unittest discover -s tests -v"""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "report"))
import build_report as br  # noqa: E402

FIELDS = ("timeStamp,elapsed,label,responseCode,responseMessage,threadName,dataType,success,"
          "failureMessage,bytes,sentBytes,grpThreads,allThreads,URL,Latency,IdleTime,Connect,Hostname").split(",")


def write_jtl(path, rows):
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(FIELDS)
        for r in rows:
            w.writerow([r.get(k, "") for k in FIELDS])


def row(ts, elapsed, label="GET /", ok=True, threads=1, host="lg1", code=None, msg=""):
    return {"timeStamp": ts, "elapsed": elapsed, "label": label, "responseCode": code or ("200" if ok else "500"),
            "responseMessage": "OK" if ok else "Server Error", "threadName": "TG 1-1", "dataType": "text",
            "success": "true" if ok else "false", "failureMessage": msg, "bytes": 1000, "sentBytes": 100,
            "grpThreads": threads, "allThreads": threads, "URL": "http://x/", "Latency": elapsed,
            "IdleTime": 0, "Connect": 1, "Hostname": host}


class Analyse(unittest.TestCase):
    def test_totals_and_percentiles(self):
        with tempfile.TemporaryDirectory() as d:
            jtl = Path(d, "r.jtl")
            # 100 samples, elapsed 1..100 ms, one per 100 ms over ~10 s; 5 failures.
            write_jtl(jtl, [row(1_000_000 + i * 100, i + 1, ok=(i % 20 != 0)) for i in range(100)])
            a = br.analyse(br.read_jtl(jtl))
        t = a["total"]
        self.assertEqual(t["samples"], 100)
        self.assertEqual(t["errors"], 5)
        self.assertAlmostEqual(t["error_pct"], 5.0)
        self.assertEqual(t["p50_ms"], 50)
        self.assertEqual(t["p95_ms"], 95)
        self.assertEqual(t["p99_ms"], 99)
        self.assertEqual(t["max_ms"], 100)
        self.assertAlmostEqual(t["throughput"], 100 / a["duration_s"], places=1)
        self.assertEqual(a["errors"][0]["code"], "500")

    def test_partial_last_window_is_not_a_fake_drop(self):
        with tempfile.TemporaryDirectory() as d:
            jtl = Path(d, "r.jtl")
            # Steady 10 req/s for 5.5 s.
            write_jtl(jtl, [row(1_000_000 + i * 100, 1) for i in range(55)])
            tl = br.analyse(br.read_jtl(jtl))["timeline"]
        self.assertTrue(all(8 <= r <= 12 for r in tl["rps"]), tl["rps"])  # no fake drop at the end

    def test_slow_last_requests_dont_spike_the_last_window(self):
        with tempfile.TemporaryDirectory() as d:
            jtl = Path(d, "r.jtl")
            # Steady 10 ms responses, then the final requests take 3 s to come back.
            rows = [row(1_000_000 + i * 100, 10) for i in range(50)]
            rows += [row(1_005_000 + i * 100, 3000) for i in range(3)]
            write_jtl(jtl, rows)
            tl = br.analyse(br.read_jtl(jtl))["timeline"]
        # The slow ones are plotted when they were sent, not piled into a window 3 s later.
        self.assertLessEqual(len(tl["t"]), 6)

    def test_threads_add_up_across_load_generators(self):
        with tempfile.TemporaryDirectory() as d:
            jtl = Path(d, "r.jtl")
            rows = []
            for i in range(40):
                rows.append(row(1_000_000 + i * 50, 10, threads=25, host="lg1"))
                rows.append(row(1_000_000 + i * 50, 30, threads=25, host="lg2"))
            write_jtl(jtl, rows)
            a = br.analyse(br.read_jtl(jtl))
        self.assertEqual(a["peak_threads"], 50)
        self.assertEqual([g["label"] for g in a["generators"]], ["lg1", "lg2"])
        self.assertEqual(a["generators"][1]["avg_ms"], 30)

    def test_partial_lines_are_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            jtl = Path(d, "r.jtl")
            write_jtl(jtl, [row(1_000_000, 5), row(1_000_100, 6)])
            with open(jtl, "a") as fh:
                fh.write("1000200,")  # killed mid-write
            a = br.analyse(br.read_jtl(jtl))
        self.assertEqual(a["total"]["samples"], 2)


class BuildSite(unittest.TestCase):
    def run_build(self, site, jtl, run_id, *extra, env=None):
        e = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}
        e.update(env or {})
        return subprocess.run([sys.executable, str(ROOT / "report" / "build_report.py"), "--jtl", str(jtl),
                               "--site", str(site), "--run-id", run_id, "--plan", "tests/checkout.jmx", *extra],
                              capture_output=True, text=True, env=e)

    def test_history_rerun_keep_and_limits(self):
        with tempfile.TemporaryDirectory() as d:
            site, jtl, out = Path(d, "site"), Path(d, "r.jtl"), Path(d, "out")
            write_jtl(jtl, [row(1_000_000 + i * 100, 10 + i, ok=(i % 10 != 0)) for i in range(50)])
            for rid in ("1-1", "2-1", "3-1"):
                p = self.run_build(site, jtl, rid, "--keep", "2")
                self.assertEqual(p.returncode, 0, p.stderr)
            hist = json.loads(Path(site, "history.json").read_text())
            self.assertEqual([h["run_id"] for h in hist], ["2-1", "3-1"])
            self.assertFalse(Path(site, "runs", "1-1").exists())

            # Re-running the same id replaces its entry instead of adding one.
            self.run_build(site, jtl, "3-1", "--keep", "2")
            self.assertEqual(len(json.loads(Path(site, "history.json").read_text())), 2)

            # 10% errors breaks a 5% limit.
            p = self.run_build(site, jtl, "4-1", "--max-error-pct", "5", env={"GITHUB_OUTPUT": str(out)})
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("status=fail", out.read_text())
            self.assertIn("samples=50", out.read_text())

    def test_verdict_and_per_request_change(self):
        with tempfile.TemporaryDirectory() as d:
            site, jtl = Path(d, "site"), Path(d, "r.jtl")
            write_jtl(jtl, [row(1_000_000 + i * 100, 100, label="GET /a") for i in range(20)])
            self.assertEqual(self.run_build(site, jtl, "1-1").returncode, 0)
            # Second run: GET /a is twice as slow and breaks a p95 limit; GET /b is new.
            rows = [row(2_000_000 + i * 100, 200, label="GET /a") for i in range(20)]
            rows += [row(2_000_050 + i * 100, 50, label="GET /b") for i in range(20)]
            write_jtl(jtl, rows)
            p = self.run_build(site, jtl, "2-1", "--max-p95-ms", "150")
            self.assertEqual(p.returncode, 0, p.stderr)
            page = Path(site, "runs", "2-1", "index.html").read_text()
            hist = json.loads(Path(site, "history.json").read_text())
        self.assertIn("Failed its limits", page)
        self.assertIn("p95 200 ms is above 150 ms", page)
        self.assertIn("p95 vs run #0", page)
        self.assertIn("▲ 100 ms (+100%)", page)  # GET /a against the previous run
        self.assertIn('<span class="delta flat">new</span>', page)  # GET /b wasn't in it
        self.assertEqual(hist[-1]["max_p95_ms"], 150)

    def test_runs_are_compared_only_within_their_environment(self):
        with tempfile.TemporaryDirectory() as d:
            site, jtl = Path(d, "site"), Path(d, "r.jtl")
            pages = {}
            for rid, start, ms, environment in (("1-1", 1_000_000, 100, "staging"), ("2-1", 2_000_000, 200, "production"),
                                                ("3-1", 3_000_000, 200, "staging")):
                write_jtl(jtl, [row(start + i * 100, ms, label="GET /a") for i in range(20)])
                p = self.run_build(site, jtl, rid, "--environment", environment)
                self.assertEqual(p.returncode, 0, p.stderr)
                pages[rid] = Path(site, "runs", rid, "index.html").read_text()
        self.assertNotIn("▲ 100 ms (+100%)", pages["2-1"])  # production isn't compared with staging
        self.assertIn("▲ 100 ms (+100%)", pages["3-1"])     # staging is compared with the earlier staging run

    def test_bad_run_ids_are_refused(self):
        with tempfile.TemporaryDirectory() as d:
            site, jtl = Path(d, "site"), Path(d, "r.jtl")
            write_jtl(jtl, [row(1_000_000, 5)])
            for bad in ("..", ".", "../x", "a/b", "-x", "a b", ""):
                p = self.run_build(site, jtl, bad)
                self.assertNotEqual(p.returncode, 0, bad)
                self.assertIn("--run-id", p.stderr)
            self.assertFalse(Path(d, "x").exists())
            self.assertEqual(self.run_build(site, jtl, "123-1.retry_2").returncode, 0)

    def test_history_paths_cannot_leave_the_runs_folder(self):
        with tempfile.TemporaryDirectory() as d:
            site, jtl, outside = Path(d, "site"), Path(d, "r.jtl"), Path(d, "precious")
            outside.mkdir()
            Path(outside, "keep.txt").write_text("x")
            write_jtl(jtl, [row(1_000_000, 5)])
            site.mkdir()
            # A tampered history.json pointing outside runs/.
            Path(site, "history.json").write_text(json.dumps([
                {"run_id": "0-1", "run_number": "0", "name": "checkout", "environment": "", "started_ms": 1,
                 "status": "pass", "path": "../precious/", "p95_ms": 1, "avg_ms": 1, "error_pct": 0,
                 "throughput": 1, "samples": 1}]))
            p = self.run_build(site, jtl, "1-1", "--keep", "1")
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue(Path(outside, "keep.txt").exists())

    def test_history_from_older_versions_still_builds(self):
        # Entries written before max_p95_ms existed, and a previous run whose summary.json is gone.
        with tempfile.TemporaryDirectory() as d:
            site, jtl = Path(d, "site"), Path(d, "r.jtl")
            write_jtl(jtl, [row(1_000_000 + i * 100, 10) for i in range(20)])
            self.assertEqual(self.run_build(site, jtl, "1-1").returncode, 0)
            hist_path = Path(site, "history.json")
            hist = json.loads(hist_path.read_text())
            del hist[0]["max_p95_ms"]
            hist_path.write_text(json.dumps(hist))
            Path(site, "runs", "1-1", "summary.json").unlink()
            write_jtl(jtl, [row(2_000_000 + i * 100, 10) for i in range(20)])
            p = self.run_build(site, jtl, "2-1")
            self.assertEqual(p.returncode, 0, p.stderr)
            page = Path(site, "runs", "2-1", "index.html").read_text()
        self.assertNotIn("p95 vs run", page)  # no per-request comparison without the old summary
        self.assertNotIn("Passed its limits", page)  # no limits set, so no verdict banner

    def test_untrusted_text_is_escaped(self):
        with tempfile.TemporaryDirectory() as d:
            site, jtl = Path(d, "site"), Path(d, "r.jtl")
            evil = '<script>alert(1)</script>'
            write_jtl(jtl, [row(1_000_000, 5, label=evil, ok=False, msg=evil)])
            p = self.run_build(site, jtl, "1-1", "--notes", evil, "--name", "</script><b>x")
            self.assertEqual(p.returncode, 0, p.stderr)
            page = Path(site, "runs", "1-1", "index.html").read_text()
            history = Path(site, "index.html").read_text()
        self.assertNotIn(evil, page)
        self.assertIn("&lt;script&gt;", page)
        # Data embedded in <script> tags can't close them early.
        self.assertNotIn("</script><b>", history)

    def test_embedded_json_cannot_break_out_of_its_script_tag(self):
        nasty = ["</script><b>x", "<!--<script>", "]]>", "a & b", "line\u2028sep"]
        embedded = br.embed_json({"names": nasty})
        for ch in "<>&\u2028\u2029":
            self.assertNotIn(ch, embedded)
        self.assertEqual(json.loads(embedded), {"names": nasty})
        with tempfile.TemporaryDirectory() as d:
            site, jtl = Path(d, "site"), Path(d, "r.jtl")
            write_jtl(jtl, [row(1_000_000, 5)])
            p = self.run_build(site, jtl, "1-1", "--name", "<!--<script>", "--notes", "ünïcode ✅")
            self.assertEqual(p.returncode, 0, p.stderr)
            history = Path(site, "index.html").read_text(encoding="utf-8")
        data = history.split('<script type="application/json" id="data">', 1)[1].split("</script>", 1)[0]
        self.assertNotIn("<", data)
        self.assertIn("<!--<script>", json.dumps(json.loads(data), ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
