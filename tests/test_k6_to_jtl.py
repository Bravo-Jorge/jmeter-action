"""Tests for k6/k6_to_jtl.py. Run with: python3 -m unittest discover -s tests -v"""
import csv
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "k6"))
sys.path.insert(0, str(ROOT / "report"))
import build_report as br  # noqa: E402
import k6_to_jtl  # noqa: E402

HEADER = ("metric_name,timestamp,metric_value,check,error,error_code,expected_response,group,method,"
          "name,proto,scenario,service,status,subproto,tls_version,url,extra_tags,metadata")


def k6_row(metric, ts, value, name="", status="", expected="", error="", error_code="", url=""):
    cols = dict(metric_name=metric, timestamp=ts, metric_value=value, check="", error=error,
                error_code=error_code, expected_response=expected, group="", method="GET", name=name,
                proto="HTTP/1.1", scenario="default", service="", status=status, subproto="",
                tls_version="", url=url or name, extra_tags="", metadata="")
    return ",".join(str(cols[c]) for c in HEADER.split(","))


class ConvertTest(unittest.TestCase):
    def convert(self, lines):
        d = Path(tempfile.mkdtemp())
        src, dst = d / "k6.csv", d / "results.jtl"
        src.write_text(HEADER + "\n" + "\n".join(lines) + "\n")
        n = k6_to_jtl.convert(src, dst)
        with dst.open(newline="") as fh:
            return n, list(csv.DictReader(fh)), dst

    def test_requests_become_samples_with_start_times_and_threads(self):
        n, rows, _ = self.convert([
            k6_row("vus", 1797000000000, 2),
            k6_row("http_reqs", 1797000000500, 1, "home", "200", "true"),
            k6_row("http_req_duration", 1797000000500, 120.4, "home", "200", "true"),
            k6_row("vus", 1797000001000, 5),
            k6_row("http_req_duration", 1797000001300, 80, "missing", "404", "false"),
        ])
        self.assertEqual(n, 2)
        home, missing = rows
        self.assertEqual(home["timeStamp"], "1797000000380")  # end minus duration
        self.assertEqual(home["elapsed"], "120")
        self.assertEqual(home["success"], "true")
        self.assertEqual(home["allThreads"], "2")
        self.assertEqual(missing["success"], "false")
        self.assertEqual(missing["responseCode"], "404")
        self.assertEqual(missing["failureMessage"], "HTTP 404")
        self.assertEqual(missing["allThreads"], "5")

    def test_network_errors_use_k6_error_code(self):
        _, rows, _ = self.convert([
            k6_row("http_req_duration", 1797000000500, 0, "api", "0", "false",
                   error="dial: connection refused", error_code="1212"),
        ])
        self.assertEqual(rows[0]["responseCode"], "1212")
        self.assertEqual(rows[0]["failureMessage"], "dial: connection refused")

    def test_second_timestamps_are_scaled(self):
        _, rows, _ = self.convert([k6_row("http_req_duration", 1797000000, 10, "a", "200", "true")])
        self.assertEqual(rows[0]["timeStamp"], "1796999999990")

    def test_label_falls_back_to_url(self):
        _, rows, _ = self.convert([k6_row("http_req_duration", 1797000000500, 10, "", "200", "true",
                                          url="http://x/a")])
        self.assertEqual(rows[0]["label"], "http://x/a")

    def test_output_is_readable_by_the_report(self):
        _, _, dst = self.convert([
            k6_row("vus", 1797000000000, 1),
            k6_row("http_req_duration", 1797000000500, 50, "home", "200", "true"),
            k6_row("http_req_duration", 1797000001500, 70, "home", "500", "false"),
        ])
        a = br.analyse(br.read_jtl(dst))
        self.assertEqual(a["total"]["samples"], 2)
        self.assertEqual(a["total"]["errors"], 1)

    def test_rejects_non_k6_files(self):
        d = Path(tempfile.mkdtemp())
        (d / "x.csv").write_text("timeStamp,elapsed\n1,2\n")
        with self.assertRaises(SystemExit):
            k6_to_jtl.convert(d / "x.csv", d / "out.jtl")


if __name__ == "__main__":
    unittest.main()
