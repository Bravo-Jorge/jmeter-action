# Changelog

All notable changes to these actions. Versions follow [semantic versioning](https://semver.org/): inside a major version (`v1`), inputs, outputs and the history format stay compatible.

## [Unreleased]

### Added
- `run` action: local and distributed JMeter runs, JMeter download with checksum check (or the runner's own JMeter), properties passed to the plan and to workers, worker reachability check, optional RMI SSL.
- `report` action: report page per run, history page with trend charts, comparison with the previous run, pass/fail limits, safe concurrent publishing to `gh-pages`, build-only mode.
- Worker Docker image and compose file for distributed mode.
- Example caller workflow for teams.
- CI (unit tests, lint, real local run) and a self-hosted validation workflow (local and distributed).
