# Changelog

All notable changes to these actions. Versions follow [semantic versioning](https://semver.org/): inside a major version (`v1`), inputs, outputs and the history format stay compatible.

## [Unreleased]

### Added
- Guide section on using only the `report` action with an existing JMeter setup, such as Windows runners or another action.
- Getting-started guide (`docs/getting-started.md`): forking, runner setup, property bindings in the `.jmx`, reading the report, several test plans.
- `examples/starter-plan.jmx`, a starter plan with every setting read from a property.

### Security
- `report`: the embedded page data escapes `<`, `>` and `&`, so no test name or note can break out of its script tag. The push token reaches git through environment variables, not the command line.
- `report`: `build_report.py` refuses a `--run-id` that isn't a plain folder name, and ignores `history.json` paths that point outside `runs/`, so a tampered history can't make `keep-runs` delete other folders.
- `report`: `report-dir` is checked before it's emptied: the workspace, the home folder, folders above them, and a folder holding anything but an earlier report are refused.
- Distributed mode needs RMI SSL. Workers won't start without a keystore, and `run` won't start a distributed test without one, unless you opt out with `ALLOW_INSECURE_RMI=1` and `insecure-rmi: true`. New `run` inputs `rmi-keystore-file` and `insecure-rmi`.
- The keystore password is no longer written to `jmeter.log` or `docker logs`. It's passed in a `-q` properties file only the runner's user can read, there's no `changeit` default any more, and the decoded keystore is always cleaned up.
- The worker container runs as a non-root user (uid 10001).
- The example and validation workflows split into a read-only test job on the self-hosted runner and a GitHub-hosted publish job, with `persist-credentials: false`, so a test plan can't get a token that can push.
- `validate.yml` only opens its test target to the network when `target_host` is set.
- Machine details stay out of what a public repo shows. JMeter's startup lines (IP, hostname, folders, every `-J` value) are left out of `jmeter.log`. With the new `run` input `hide-hosts` (on by default), worker and runner addresses are masked in the job log, and hostnames in the `.jtl` become `generator-1`, `generator-2`... The validation report no longer lists its workers.

### Changed
- `report` runs on Windows runners with Git Bash: it finds Python as `python3`, `python` or `py -3` and writes its files as UTF-8.
- Runs are compared only with earlier runs of the same test **in the same environment**. On the history page, each environment of a test gets its own card and trend line (`checkout · staging`). Runs without an `environment` behave as before.
- Redesigned the report pages.
  - History page: a card for each test with its latest result (p95, average, throughput, errors), change since its previous run and a p95 sparkline; an average response time trend chart next to p95; click a card to focus on that test. With all tests shown, the trend charts draw one line per test instead of mixing different plans into one line, and the headline tiles only appear for a single test.
  - Trend charts and run charts draw the p95 and error-rate limits as dashed lines, and mark runs that broke their limits.
  - Run report: a verdict banner at the top lists exactly which limit was broken; the tile for a broken limit is highlighted; the response-time chart is full width; errors move up when the run failed.
  - Requests table: slowest p95 first, with a bar and the change in p95 against the previous run of the same test.
- `history.json` entries gain a `max_p95_ms` field. Older entries without it still load.

## [1.0.0] - 2026-12-14

First release, validated end to end on a self-hosted runner (local and distributed mode).

### Added
- `run` action: local and distributed JMeter runs, JMeter download with checksum check (or the runner's own JMeter), properties passed to the plan and to workers, worker reachability check, optional RMI SSL.
- `report` action: report page per run, history page with trend charts, comparison with the previous run, pass/fail limits, safe concurrent publishing to `gh-pages`, build-only mode.
- Worker Docker image and compose file for distributed mode.
- Example caller workflow for teams.
- CI (unit tests, lint, real local run) and a self-hosted validation workflow (local and distributed).

### Fixed
- Workers no longer fail to start with "Duplicate options for -j" (the jmeter-server wrapper already sets its own log file).
- The validation workflow now fails right away, with the worker's logs, when a worker doesn't start.
- Report charts no longer spike or drop in the last second: requests are grouped by when they were sent, and a final window shorter than half a window is left off the charts (still counted in every total).

### Docs
- Rewrote the README as a short front page with screenshots and a quick start; the full input and output tables moved to `docs/reference.md`, and checks and release rules to `docs/maintaining.md`.
