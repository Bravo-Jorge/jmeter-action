# jmeter-action

[![CI](https://github.com/Bravo-Jorge/jmeter-action/actions/workflows/ci.yml/badge.svg)](https://github.com/Bravo-Jorge/jmeter-action/actions/workflows/ci.yml)
[![License: MIT-0](https://img.shields.io/badge/license-MIT--0-blue.svg)](LICENSE)

**Self-service JMeter load testing on GitHub Actions.** Anyone on your team presses **Run workflow**. The test runs on your own machines, alone or spread across several, and every result is added to a history site with trend charts and a report for each run.

**[See it live →](https://bravo-jorge.github.io/jmeter-action/)** (this repo's own validation runs)

![History page: a card per test with its latest result and p95 trend, then trend charts with one line per test](docs/images/history.png)

## What you get

- **A Run button with a form.** Pick the test plan, users, duration and limits, then run. No JMeter install on anyone's laptop.
- **A report for every run.** A pass/fail verdict that names the limit that was broken, headline numbers compared with the last run, charts over time with the limit drawn in, every request slowest first with its change since the last run, the top errors, and a per-machine breakdown for distributed tests.
- **A history page.** A card for each test plan with its latest result and trend, trend charts with one line per test (so different plans are never mixed), and every run in one table. It's plain static files on GitHub Pages, so there's no server or database to run.
- **Pass/fail limits.** Set a maximum error rate or p95, and a run that breaks one is marked **Failed** and fails the workflow.
- **Distributed mode.** Spread the load across `jmeter-server` workers when one machine isn't enough. A Docker setup for the workers is included.

![A run's report: the failed verdict, headline numbers with the broken limit marked, and response time over the run with the p95 limit line](docs/images/report.png)

## Quick start

You need a repo with your `.jmx` test plans, and a Linux machine to run them on. It takes about 30 minutes the first time. **New to this? Follow the [getting-started guide](docs/getting-started.md)**: forking, runner setup, which property goes in which JMeter field, and how to read the report.

1. **Copy the workflow.** Put [`examples/load-test.yml`](examples/load-test.yml) in your repo as `.github/workflows/load-test.yml`.
2. **Make your plan read its settings.** In JMeter, type `${__P(threads,10)}` instead of a fixed number of threads, and do the same for ramp-up, duration and host. [`examples/starter-plan.jmx`](examples/starter-plan.jmx) shows all of them, and the [guide](docs/getting-started.md#4-write-a-test-plan-property-bindings) lists what goes where.
3. **Add a runner.** Go to **Settings → Actions → Runners → New self-hosted runner**, and give it the label `jmeter` when you configure it. ([Runner requirements](#self-hosted-runners))
4. **Run it once.** Go to **Actions → Load test → Run workflow**. This creates the `gh-pages` branch that holds the history.
5. **Turn on the site.** Go to **Settings → Pages → Deploy from a branch** and pick `gh-pages`, `/ (root)`. Its **▶ Start a test** button opens the Run form from then on.

Anyone with write access to the repo can start tests. Each runner takes one test at a time, and extra runs wait in line; nothing is cancelled.

## How it works

The example workflow is two steps, one per action:

```yaml
- id: jmeter
  uses: Bravo-Jorge/jmeter-action/run@v1        # runs the test
  with:
    test-plan: tests/checkout.jmx
    workers: ${{ inputs.workers }}               # blank = run on this machine
    properties: |
      host=${{ inputs.host }}
      threads=${{ inputs.threads }}

- uses: Bravo-Jorge/jmeter-action/report@v1     # builds the report, adds it to the history
  with:
    jtl: ${{ steps.jmeter.outputs.jtl }}
    test-plan: tests/checkout.jmx
    threads: ${{ inputs.threads }}
    worker-count: ${{ steps.jmeter.outputs.worker-count }}
    max-error-pct: "5"
```

- **`run`** finds JMeter on the runner, or downloads it once and checks the download. It passes your properties into the plan and runs the test. In distributed mode, it first checks that every worker answers.
- **`report`** turns the results into a report page and pushes it, with the updated history, to the `gh-pages` branch. If two runs finish at the same moment, the later one rebuilds on top of the newer history, so no run is ever lost.

Every input and output is listed in the **[reference](docs/reference.md)**.

## Self-hosted runners

The actions run on **Linux** machines you control, so tests can reach internal systems. Each runner needs:

- `git`, `curl`, `python3` (3.8 or newer) and Java 8 or newer (17 recommended). If Java is missing, it's downloaded on every run.
- Outbound HTTPS to GitHub, and network access to the systems you test.
- Enough CPU and memory for the load. The `heap` input sets JMeter's memory (default 2 GB).

**Locked-down networks:** install JMeter on the runner yourself, with any plugins your plans need. Then set `JMETER_HOME=/path/to/jmeter` in the runner's `.env` file, and the action never downloads anything.

**Keep test repos private**, or require approval for workflows from outside contributors (**Settings → Actions → General**). Self-hosted runners run whatever code a workflow gives them.

**Is the runner the bottleneck?** If throughput stops rising while the system under test looks healthy, the load generator is probably maxed out. Use a bigger machine, raise `heap`, or switch to distributed mode.

## Distributed mode

```
        GitHub ── job ──▶ runner (controller) ──RMI──▶ worker 1  ─┐
                              ▲                    ──▶ worker 2  ─┼──▶ system under test
                              └──── results ─────  ──▶ worker 3  ─┘
```

Fill in the form's **workers** box with `host:port` for each worker, e.g. `10.0.4.21:1099,10.0.4.22:1099`. The runner becomes the controller.

**Each worker runs the whole plan**, so 50 threads × 3 workers is 150 users. The report shows the total, plus a **Load generators** table: a worker with much worse numbers than the rest was probably overloaded.

**Starting a worker** (on each worker machine):

```bash
cd workers
cp .env.example .env      # set RMI_HOSTNAME to this machine's IP
docker compose up -d --build
```

- Workers need the **same JMeter version and plugins** as the runner.
- **Data files** (CSV Data Set etc.) are read on the workers. Put them in `workers/data/`, and refer to them in plans as `/data/<file>`.
- A worker runs **one test at a time**. If teams test at the same time, give each team its own workers.

**Firewall:** RMI connects in both directions.

| From → to | Ports |
|---|---|
| Runner → each worker | `1099` and `50000` (set in the worker's `.env`) |
| Each worker → runner | `60000` and up, one per worker (the `client-rmi-port` input) |

**Encryption:** RMI traffic is unencrypted by default. To turn on SSL, create a keystore with JMeter's `bin/create-rmi-keystore.sh` and put it in `workers/keystore/` on every worker. Then pass it, base64-encoded, to `run` as a secret (`rmi-keystore`, `rmi-keystore-password`). SSL must be on everywhere or off everywhere.

## Using this at work

This repo is meant to be forked into a company's own GitHub organization:

1. **Fork or import** the repo into your org.
2. **If it's private,** go to **Settings → Actions → General → Access** and allow other repos in the org to use it.
3. **Change the references:** in `examples/load-test.yml`, replace `Bravo-Jorge/jmeter-action` with your fork's path.
4. **Pin third-party actions** (`checkout`, `setup-java`, `upload-artifact`) to commit SHAs. Dependabot is already set up to keep them current.
5. **Validate** on one of your own runners, then tag `v1.0.0` and `v1`. See [maintaining](docs/maintaining.md).

## Contributing

Checks, the validation setup and the release rules are in **[docs/maintaining.md](docs/maintaining.md)**. Run the unit tests with `python3 -m unittest discover -s tests -v`.

## License

[MIT No Attribution](LICENSE): use, copy, change and share it for anything, with no conditions, not even keeping the copyright notice.
