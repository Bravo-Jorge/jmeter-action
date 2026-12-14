# jmeter-action

GitHub Actions for self-service load testing with JMeter. A team presses **Run workflow**, the test runs on their own self-hosted machines (alone or as a distributed test), and the result is filed into a history site on GitHub Pages, with a report page for every run.

| Piece | What it does |
|---|---|
| [`run/`](run/action.yml) | Runs a `.jmx` plan, either locally on the runner or as the controller for distributed `jmeter-server` workers. Finds or installs JMeter and passes properties into the plan. |
| [`report/`](report/action.yml) | Turns the results into a report page and adds it to the history on `gh-pages`. Safe when several runs publish at once. Can fail the job on error-rate or p95 limits. |
| [`workers/`](workers/) | Docker image and compose file for distributed-mode workers. |
| [`examples/load-test.yml`](examples/load-test.yml) | The workflow a team copies: the Run form plus the two actions. |

## For a team: getting started

1. **Copy** [`examples/load-test.yml`](examples/load-test.yml) to `.github/workflows/load-test.yml` in the repo that holds your test plans. If you're using a fork, replace `Bravo-Jorge/jmeter-action` with the fork's path. Keep the `@v1` (or a full version like `@v1.0.0`).
2. **Make your plans read properties** instead of fixed numbers, e.g. Number of Threads = `${__P(threads,10)}`. [`tests/plans/example.jmx`](tests/plans/example.jmx) reads `host`, `protocol`, `port`, `threads`, `rampup`, `duration` and `think` this way.
3. **Register a self-hosted runner** with the label `jmeter` (see [Runners](#self-hosted-runners)).
4. **Run it once** from the Actions tab. This creates the `gh-pages` branch.
5. **Turn on Pages:** Settings → Pages → *Deploy from a branch* → `gh-pages`, `/ (root)`. The history page lives there, and its **▶ Start a test** button opens the Run form.

Anyone with **write** access to the repo can start tests. Each runner runs one test at a time, and other runs wait in GitHub's queue (nothing is cancelled).

## The actions

### `run`

```yaml
- id: jmeter
  uses: Bravo-Jorge/jmeter-action/run@v1
  with:
    test-plan: tests/checkout.jmx
    workers: ${{ inputs.workers }}       # blank = local run
    properties: |
      host=staging.example.internal
      threads=50
```

| Input | Default | |
|---|---|---|
| `test-plan` | *required* | Path to the `.jmx`. |
| `properties` | | `key=value` per line, read in the plan with `${__P(key,default)}`. Sent to workers too in distributed mode. Blank lines and `#` comments are ignored. |
| `workers` | | Distributed mode: `host` or `host:port` (default port 1099), separated by commas or new lines. |
| `jmeter-version` | `5.6.3` | Version to download (checksum-verified) when the runner has none. |
| `jmeter-home` | | Use this JMeter install. Falls back to the runner's `JMETER_HOME`, then the tool cache. |
| `heap` | `-Xms1g -Xmx2g` | JMeter's Java heap on the runner. |
| `results-dir` | `jmeter-results` | Where `results.jtl` and `jmeter.log` go. Emptied first. |
| `extra-args` | | Extra JMeter arguments, one per line. |
| `controller-host` | | Address workers send results back to. Default: the runner's `JMETER_CONTROLLER_HOST`, else its first IP. |
| `client-rmi-port` | | First port workers connect back to. Default: the runner's `JMETER_CLIENT_RMI_PORT`, else `60000`. |
| `rmi-keystore`, `rmi-keystore-password` | | RMI SSL for distributed mode: the keystore as base64, and its password (use secrets). |

Outputs: `jtl`, `log`, `results-dir`, `exit-code`, `mode` (`local`/`distributed`), `worker-count`, `workers`.

### `report`

```yaml
- uses: Bravo-Jorge/jmeter-action/report@v1
  with:
    jtl: ${{ steps.jmeter.outputs.jtl }}
    test-plan: tests/checkout.jmx
    threads: "50"
    worker-count: ${{ steps.jmeter.outputs.worker-count }}
    max-error-pct: "5"
```

| Input | Default | |
|---|---|---|
| `jtl` | *required* | The results file. |
| `test-plan`, `name` | | The test's name in the history (default: the plan's file name). Runs with the same name are compared. |
| `environment`, `notes` | | Shown in the history table. |
| `threads`, `worker-count` | `0` workers | Threads per load generator, and the worker count from `run`. The report shows the total and the mode. |
| `parameters` | | Extra `key=value` lines shown on the report page. |
| `max-error-pct`, `max-p95-ms` | | Limits. Breaking one marks the run **Failed**. |
| `fail-on-limits` | `true` | Fail the step (after publishing) when a limit is broken. |
| `publish` | `true` | `false` builds the report without pushing anywhere. |
| `pages-branch` | `gh-pages` | Branch the history site lives on. |
| `keep-runs` | `0` | Keep only the newest N runs (`0` = all). |
| `title` | `Load test history` | History page heading. |
| `start-workflow` | this workflow | Workflow file for the **Start a test** button (`none` hides it). |
| `run-id` | run id + attempt | Set this when one workflow run publishes more than one report. |
| `report-dir` | `jmeter-report` | Local copy of this run's report, for `upload-artifact`. |
| `token`, `repository` | `github.token`, this repo | Where to publish. The token needs `contents: write`. |

Outputs: `status` (`pass`/`fail`), `error-pct`, `p95-ms`, `throughput`, `samples`, `report-path`, `report-dir`.

## Self-hosted runners

The actions expect **Linux** runners with `git`, `curl`, `python3` (3.8+), and Java 8+ (17 recommended). If Java is missing, `setup-java` downloads it on each run. Each runner also needs outbound HTTPS to GitHub, and network access to whatever it tests.

- **Installing a runner:** Settings → Actions → Runners → *New self-hosted runner*. Add the label `jmeter` during `./config.sh` (`--labels jmeter`), then install it as a service (`sudo ./svc.sh install && sudo ./svc.sh start`).
- **JMeter on the runner:** with internet access, the first run downloads JMeter into the runner's tool cache, and later runs reuse it. On locked-down networks, or for plans that need plugins, install JMeter yourself. Then set `JMETER_HOME=/opt/apache-jmeter-5.6.3` in the runner's `.env` file and restart the runner.
- **Keep test repos private** when they use self-hosted runners, so nobody outside can get code running on your machines.
- **Is the runner the bottleneck?** If throughput stops rising while the target looks healthy, the runner is probably maxed out. Use a bigger machine, raise `heap`, or switch to distributed mode.

## Distributed mode

```
        GitHub ── job ──▶ runner (controller) ──RMI──▶ worker 1  ─┐
                              ▲                    ──▶ worker 2  ─┼──▶ system under test
                              └──── results ─────  ──▶ worker 3  ─┘
```

**Each worker runs the whole plan**, so 50 threads × 3 workers is 150 virtual users. The report shows the total, and adds a **Load generators** table: a worker with much worse numbers than the others was probably overloaded, not your system.

**Setting up a worker** (on each worker machine):

```bash
cd workers
cp .env.example .env      # set RMI_HOSTNAME to this machine's IP; JMETER_VERSION must match the runner's
docker compose up -d --build
```

- Workers need the **same JMeter version and plugins** as the controller runner.
- Data files (CSV Data Set etc.) are read **on the workers**. Put them in `workers/data/`, and refer to them as `/data/<file>` in plans.
- Building the image needs internet access. On a locked-down network, build it once somewhere that has access, push it to an internal registry, and point `image:` at it.
- A worker runs **one test at a time**. If teams use distributed mode at the same time, give each team its own workers.

**Network.** RMI goes both ways:

| From → to | Ports | Set by |
|---|---|---|
| Runner → each worker | `1099` and `50000` | `SERVER_PORT`, `RMI_LOCALPORT` in the worker's `.env` |
| Each worker → runner | `60000` and up, one per worker | `client-rmi-port` input or `JMETER_CLIENT_RMI_PORT` |

If the runner has more than one network card, set `JMETER_CONTROLLER_HOST=<runner IP>` in the runner's `.env`.

**RMI SSL** (recommended outside a trusted network):
1. Create a keystore with JMeter's `bin/create-rmi-keystore.sh`.
2. Put it in `workers/keystore/rmi_keystore.jks` on every worker, and set `KEYSTORE_PASSWORD` in each worker's `.env`.
3. Pass the keystore (as base64: `base64 -w0 rmi_keystore.jks`) and its password to `run` as secrets.

SSL must be on everywhere or off everywhere.

## Developing and validating

| Check | Where | When |
|---|---|---|
| [`ci.yml`](.github/workflows/ci.yml): unit tests, shellcheck, actionlint, and a real local JMeter run | GitHub-hosted runners | Every push and PR |
| [`validate.yml`](.github/workflows/validate.yml): local **and** distributed runs on real hardware, publishing to this repo's history | A self-hosted runner (label `jmeter`) | Before every release |

`validate.yml` starts its own test target on the runner, so it never sends load anywhere else. By default it also starts two workers as Docker containers on the runner (that needs Docker). To test across the network and through firewalls, pass real workers in its `workers` input, plus `target_host` set to the runner's IP so the workers can reach the target.

Run the unit tests locally with `python3 -m unittest discover -s tests -v`.

## Releasing

1. Run **Validate on self-hosted** and check that it passes and both reports appear in the history.
2. Update [`CHANGELOG.md`](CHANGELOG.md).
3. Tag the release and move the major tag:
   ```bash
   git tag -a v1.2.0 -m "v1.2.0" && git push origin v1.2.0
   git tag -f v1 v1.2.0 && git push -f origin v1
   ```

Inside `v1`, never remove or rename an input or output, never change a default's meaning, and keep reading every `history.json` an older version wrote. Anything that breaks those rules is `v2`. Changing the default `jmeter-version` counts as breaking too, because workers must match it.

## Using this at work (forking)

1. **Get the code into your org:** fork the repo, or import it if your org doesn't allow forks from personal accounts.
2. **Let other repos use it:** if the repo is private, go to Settings → Actions → General → **Access** and choose *Accessible from repositories in the organization*.
3. **Update the references:** replace `Bravo-Jorge/jmeter-action` in `examples/load-test.yml` and this README with the new path.
4. **Pin third-party actions:** pin `actions/checkout`, `actions/setup-java` and `actions/upload-artifact` to full commit SHAs, and turn on Dependabot ([`.github/dependabot.yml`](.github/dependabot.yml) is included) to keep them current.
5. **Validate before the first release there:** register a runner on the org repo and run `validate.yml`, then tag `v1.0.0` and `v1`.

## License

[MIT No Attribution](LICENSE): anyone can use, copy, change and share this, for any purpose, with no conditions. You don't even have to keep the copyright notice.
