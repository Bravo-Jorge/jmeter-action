# Reference

Every input and output of the two actions. For a quick start, see the [README](../README.md).

## `run`

Runs a `.jmx` plan, either locally on the runner or as the controller for distributed `jmeter-server` workers.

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
| `rmi-keystore`, `rmi-keystore-password` | | RMI SSL for distributed mode: the keystore as base64, and its password (use secrets). **Required in distributed mode** unless `insecure-rmi` is `true`. |
| `rmi-keystore-file` | | Path to a keystore on the runner, instead of `rmi-keystore`. |
| `insecure-rmi` | `false` | `true` runs distributed mode without RMI SSL. Then anyone who can reach the workers can run code on them, so only use it on a network you fully control. |
| `hide-hosts` | `true` | Masks worker and runner addresses in the job log, and renames hostnames in the `.jtl` to `generator-1`, `generator-2`... `false` keeps the real ones. |

Outputs: `jtl`, `log`, `results-dir`, `exit-code`, `mode` (`local`/`distributed`), `worker-count`, `workers`.

## `report`

Builds the report page and adds it to the history on `gh-pages`.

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
| `test-plan`, `name` | | The test's name in the history (default: the plan's file name). Runs with the same name and environment are compared. |
| `environment` | | Shown in the history. Runs are only compared within one environment, and each environment of a test gets its own card and trend line. |
| `notes` | | Shown in the history table. |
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
| `report-dir` | `jmeter-report` | Local copy of this run's report, for `upload-artifact`. Emptied first, so it must be a folder of its own; the step refuses the workspace, the home folder, folders above them, and a folder holding anything but an earlier report. |
| `token`, `repository` | `github.token`, this repo | Where to publish. The token needs `contents: write`, and is used only to push to `pages-branch` (see [What the token can do](getting-started.md#what-the-token-can-do-and-a-safe-first-publish)). |

Outputs: `status` (`pass`/`fail`), `error-pct`, `p95-ms`, `throughput`, `samples`, `report-path`, `report-dir`.

Needs `bash`, `git` and Python 3.8+ (`python3`, `python` or `py -3`). On Windows runners that means Git for Windows and Python.


## The history site

What the `report` action writes to the pages branch:

```
index.html                 the history page (trend charts, every run in a table)
history.json               one entry per run; the history page is rebuilt from it
assets/                    shared CSS and chart script
runs/<run-id>/index.html   one report page per run
runs/<run-id>/summary.json every number from that run, for your own scripts
```

Inside `v1`, every `history.json` written by an older 1.x release keeps working.

## Reading properties in a test plan

The `run` action passes each `properties` line to JMeter as `-Jkey=value`, and in distributed mode as `-Gkey=value` too, so the workers get them. In the plan, read them with `${__P(key,default)}`:

| Where in JMeter | Value |
|---|---|
| Thread Group → Number of Threads | `${__P(threads,10)}` |
| Thread Group → Ramp-up period | `${__P(rampup,10)}` |
| Thread Group → Duration (with "Specify thread lifetime" ticked) | `${__P(duration,60)}` |
| HTTP Request Defaults → Server name | `${__P(host,example.com)}` |

[`examples/starter-plan.jmx`](../examples/starter-plan.jmx) is a complete working example. The [getting-started guide](getting-started.md#4-write-a-test-plan-property-bindings) has the full table, the XML, and the rules that trip people up.
