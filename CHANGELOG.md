# Changelog

All notable changes to these actions. Versions follow [semantic versioning](https://semver.org/): inside a major version (`v1`), inputs, outputs and the history format stay compatible.

## [Unreleased]

### Added
- Getting-started guide (`docs/getting-started.md`): forking, runner setup, property bindings in the `.jmx`, reading the report, several test plans.
- `examples/starter-plan.jmx`, a starter plan with every setting read from a property.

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
