# Getting started

This guide takes you from nothing to a load test you can start with a button, and a report you can read. Plan on about an hour the first time.

1. [How the pieces fit](#1-how-the-pieces-fit)
2. [Fork the actions](#2-fork-the-actions)
3. [Set up a runner](#3-set-up-a-runner)
4. [Write a test plan: property bindings](#4-write-a-test-plan-property-bindings)
5. [Add the workflow](#5-add-the-workflow)
6. [Run it and turn on the site](#6-run-it-and-turn-on-the-site)
7. [Read the report](#7-read-the-report)
8. [More than one test plan](#8-more-than-one-test-plan)
9. [Troubleshooting](#9-troubleshooting)
10. [Already running JMeter? Use only the report](#10-already-running-jmeter-use-only-the-report)

Every input and output is listed in the [reference](reference.md). Distributed mode (more than one load generator) is in the [README](../README.md#distributed-mode).

## 1. How the pieces fit

There are three things, and they can live in up to three places:

| What | Where it lives | Who owns it |
|---|---|---|
| **The actions** (`run/` and `report/`) | This repo, or your company's fork of it | Whoever maintains the fork |
| **Your test plans** (`.jmx`) and **the workflow** (`load-test.yml`) | Your team's repo: your service's repo, or a separate `load-tests` repo | Your team |
| **The runner** that generates the load | A Linux machine on your network | Your team, or a shared company runner |

When someone presses **Run workflow**, the example workflow runs two jobs:

1. **`load-test`** runs on your runner with the `jmeter` label. The `run` action runs your plan there and uploads the results as an artifact. This job can only read the repo.
2. **`report`** runs on a GitHub-hosted runner (`ubuntu-latest`). It downloads the results, and the `report` action builds a report page and pushes it to the `gh-pages` branch of **the repo the workflow is in**. GitHub Pages turns that branch into the history site.

They're split for safety: a test plan can run any code, so the job that runs it never gets a token that can push to your repo.

So each team repo gets its own history site, and the fork of the actions doesn't hold anyone's results.

> **Your org must allow GitHub-hosted runners** for the `report` job. On a private repo, that job uses a minute or two of your Actions minutes per run. If hosted runners are turned off at your company, point `report`'s `runs-on` at a self-hosted runner instead, ideally a different machine from the one that runs the tests.

> **Already have JMeter running in CI, or only Windows runners?** You can skip the `run` action and the runner setup, and use only the report. See [section 10](#10-already-running-jmeter-use-only-the-report).

> **Trying it for the first time?** You can do everything in the fork itself: put the workflow and a plan in the fork, and its `gh-pages` branch holds the history. Move to a team repo once it works.

## 2. Fork the actions

1. Open [Bravo-Jorge/jmeter-action](https://github.com/Bravo-Jorge/jmeter-action) and press **Fork**. Choose your company's organization as the owner. Leaving **Copy the main branch only** ticked is fine.
2. **Turn Actions on in the fork.** GitHub turns workflows off in new forks. Open the fork's **Actions** tab and press the button to enable them.
3. **Check the tags.** Open the fork's **Tags** page (`/tags`). You need `v1` there, because workflows refer to `…/run@v1`. If it's missing, copy it over:

   ```bash
   git clone https://github.com/<your-org>/jmeter-action && cd jmeter-action
   git fetch https://github.com/Bravo-Jorge/jmeter-action 'refs/tags/*:refs/tags/*'
   git push origin v1 v1.0.0
   ```

4. **Use the fork's path everywhere.** In workflows, write `<your-org>/jmeter-action/run@v1` and `<your-org>/jmeter-action/report@v1` instead of `Bravo-Jorge/jmeter-action/...`.

Things to know about the fork:

- **A fork of a public repo stays public.** That's fine for the actions, since there's nothing secret in them. If your company wants a private copy, use **Import repository** (or `git clone --mirror` and push) instead of **Fork**. Then, in the copy, go to **Settings → Actions → General → Access** and allow other repos in the org to use it.
- **GitHub Enterprise Server** (your own GitHub at a company URL) can't fork from github.com. Import the repo instead, as above.
- The fork comes with this repo's CI (`ci.yml`), which runs on GitHub's hosted runners on every push, and `validate.yml`, which only runs when started by hand.

## 3. Set up a runner

The runner is the machine that generates the load. It must be able to reach the system you're testing, so it usually sits inside your network.

### What the machine needs

- **Linux**, with `git`, `curl`, `python3` (3.8 or newer) and Java 17. On Ubuntu or Debian:

  ```bash
  sudo apt-get update
  sudo apt-get install -y git curl python3 openjdk-17-jre-headless
  ```

  If Java is missing, the action downloads it on every run, which is slow. Install it once instead.
- **Outbound HTTPS to GitHub.** On the first run, it also downloads JMeter from `archive.apache.org` and keeps it for later runs. If that site is blocked, see [Locked-down networks](#locked-down-networks).
- **Network access to the system you're testing.**
- **Enough CPU and memory.** 2 CPUs and 4 GB of memory is a good start for a few hundred users. JMeter's memory is set by the `heap` input (2 GB by default).

### Register it with GitHub

Choose where to register it:

- **On one repo** (simplest): that repo's **Settings → Actions → Runners → New self-hosted runner**.
- **On the organization**, so several teams can share it: **Org settings → Actions → Runners → New runner**. Then open **Runner groups**, and make sure the group allows the repos that will use it. **If those repos are public, tick "Allow public repositories".** It's off by default, and jobs from public repos wait forever without it.

Pick **Linux** and run the commands GitHub shows you on the machine. When `./config.sh` asks:

- **Enter the name of runner group:** press Enter for the default, or type your group.
- **Enter any additional labels:** type `jmeter`. The workflow looks for a runner with the labels `self-hosted`, `linux` and `jmeter`.

Then install it as a service, so it starts with the machine:

```bash
sudo ./svc.sh install
sudo ./svc.sh start
```

The runner shows up as **Idle** on the Runners page when it's ready.

### Runner settings (optional)

The runner reads environment variables from the `.env` file in its folder (the one with `config.sh`). After you change it, run `sudo ./svc.sh stop && sudo ./svc.sh start`.

| Variable | What it does |
|---|---|
| `JMETER_HOME=/opt/apache-jmeter-5.6.3` | Use this JMeter instead of downloading one. |
| `JMETER_CONTROLLER_HOST=10.0.4.10` | Distributed mode: the address workers use to reach this runner, if its first IP isn't the right one. |
| `JMETER_CLIENT_RMI_PORT=60000` | Distributed mode: first port workers connect back to. |

### Locked-down networks

If the runner can't download, install JMeter yourself and point the runner at it:

```bash
# copy apache-jmeter-5.6.3.tgz onto the machine first
sudo tar -xzf apache-jmeter-5.6.3.tgz -C /opt
echo "JMETER_HOME=/opt/apache-jmeter-5.6.3" >> ~/actions-runner/.env
```

Put any JMeter plugins your plans use into `/opt/apache-jmeter-5.6.3/lib/ext`.

### One runner, one test

A runner takes one job at a time, so two tests never share a machine and skew each other's numbers. A second run waits in line until the first finishes; nothing is cancelled.

## 4. Write a test plan: property bindings

A plan for this action has to read its settings from **properties** instead of having them typed in. That way the same `.jmx` can run against any host, at any size, from the Run form, without anyone opening JMeter.

### How a value gets from the form into the plan

Take the number of users as an example. It goes through four places, and the **name must match** between steps 2 and 3:

```
1. Run form              threads: 50
        │  (workflow_dispatch input)
        ▼
2. Workflow              properties: |
   (load-test.yml)         threads=${{ inputs.threads }}
        │  (the run action turns each line into -Jthreads=50,
        │   and -Gthreads=50 for workers in distributed mode)
        ▼
3. Test plan (.jmx)      Number of Threads: ${__P(threads,10)}
        │
        ▼
4. JMeter                runs 50 users  (10 if no property was passed)
```

`${__P(name,default)}` reads the property `name`, and uses `default` when it isn't set. The default is what you get when you open the plan in JMeter on your laptop, so make it something small and safe.

### What goes where

[`examples/starter-plan.jmx`](../examples/starter-plan.jmx) is a complete plan with all of these filled in. Copy it into your repo as a starting point.

| Property | In the JMeter GUI | In the `.jmx` file | Starter value | Form input in `load-test.yml` |
|---|---|---|---|---|
| `threads` | Thread Group → **Number of Threads (users)** | `ThreadGroup.num_threads` | `${__P(threads,10)}` | `threads` |
| `rampup` | Thread Group → **Ramp-up period (seconds)** | `ThreadGroup.ramp_time` | `${__P(rampup,10)}` | `ramp_up` |
| `duration` | Thread Group → **Duration (seconds)** | `ThreadGroup.duration` | `${__P(duration,60)}` | `duration` |
| `host` | HTTP Request Defaults → **Server Name or IP** | `HTTPSampler.domain` | `${__P(host,example.com)}` | `host` |
| `protocol` | HTTP Request Defaults → **Protocol** | `HTTPSampler.protocol` | `${__P(protocol,https)}` | not in the form (add it, or put it in `properties`) |
| `port` | HTTP Request Defaults → **Port Number** | `HTTPSampler.port` | `${__P(port,)}` | not in the form |
| `connect_timeout` | HTTP Request Defaults → Advanced → **Timeouts: Connect** | `HTTPSampler.connect_timeout` | `${__P(connect_timeout,5000)}` | not in the form |
| `response_timeout` | HTTP Request Defaults → Advanced → **Timeouts: Response** | `HTTPSampler.response_timeout` | `${__P(response_timeout,30000)}` | not in the form |
| `path` | HTTP Request "Home page" → **Path** | `HTTPSampler.path` | `${__P(path,/)}` | not in the form |
| `think` | Constant Timer "Think time" → **Thread Delay (milliseconds)** | `ConstantTimer.delay` | `${__P(think,1000)}` | not in the form |

In the `.jmx` file, each of these is a `stringProp` inside its element. For example, the Thread Group:

```xml
<ThreadGroup guiclass="ThreadGroupGui" testclass="ThreadGroup" testname="Users">
  <stringProp name="ThreadGroup.num_threads">${__P(threads,10)}</stringProp>
  <stringProp name="ThreadGroup.ramp_time">${__P(rampup,10)}</stringProp>
  <elementProp name="ThreadGroup.main_controller" elementType="LoopController" ...>
    <intProp name="LoopController.loops">-1</intProp>          <!-- Loop Count: Infinite -->
  </elementProp>
  <boolProp name="ThreadGroup.scheduler">true</boolProp>         <!-- Specify Thread lifetime: ticked -->
  <stringProp name="ThreadGroup.duration">${__P(duration,60)}</stringProp>
</ThreadGroup>
```

and HTTP Request Defaults:

```xml
<ConfigTestElement guiclass="HttpDefaultsGui" testclass="ConfigTestElement" testname="HTTP Request Defaults">
  <stringProp name="HTTPSampler.domain">${__P(host,example.com)}</stringProp>
  <stringProp name="HTTPSampler.protocol">${__P(protocol,https)}</stringProp>
  <stringProp name="HTTPSampler.port">${__P(port,)}</stringProp>
</ConfigTestElement>
```

You don't need to edit XML by hand. Type the `${__P(...)}` text into the GUI fields and save; JMeter writes the XML above.

### Rules that trip people up

- **Duration only works with an infinite loop.** In the Thread Group, set **Loop Count** to **Infinite** and tick **Specify Thread lifetime**. Otherwise each user runs the plan once and stops, and `duration` does nothing.
- **Leave Server Name, Protocol and Port empty in each HTTP Request.** Then they come from HTTP Request Defaults, and `host` changes every request at once. A request with its own server name ignores the defaults.
- **Always give a default.** `${__P(port,)}` (empty default) is fine. But `${__P(port)}` with no comma at all gives you `1` when the property isn't set, not an empty value.
- **Names are case-sensitive** and must match exactly between the workflow's `properties` and the plan. A typo doesn't cause an error; the plan quietly uses its default. If a run looks like it ignored a setting, compare the names first.
- **`threads` is per load generator.** With 3 distributed workers and `threads=50`, you get 150 users. The report shows the total.

### Adding your own property

Say you want to choose the API version from the form. Make the same name appear in all three places:

1. **The plan:** use `${__P(api_version,v2)}` where you need it, for example in a request's Path: `/api/${__P(api_version,v2)}/orders`.
2. **The workflow's `properties`:** add the line `api_version=${{ inputs.api_version }}`.
3. **The form**, under `workflow_dispatch: inputs:`

   ```yaml
   api_version:
     description: API version to test
     default: v2
   ```

To show it on the report too, add `api-version=${{ inputs.api_version }}` to the report action's `parameters`.

A setting that rarely changes doesn't need a form field. Put a fixed line in `properties` (for example `think=500`), or just rely on the plan's default.

On github.com a manual workflow can have up to **25 form inputs** ([changelog](https://github.blog/changelog/2025-12-04-actions-workflow-dispatch-workflows-now-support-25-inputs/)). The example workflow uses 11. GitHub Enterprise Server may still allow only 10; if the workflow is rejected there, remove an input you don't need, such as `notes`.

### Using a value many times

If a value is used in lots of places, read the property once in the Test Plan's **User Defined Variables** (Name `api_version`, Value `${__P(api_version,v2)}`) and then write `${api_version}` everywhere else. `${name}` is a JMeter variable, `${__P(name)}` is a property; variables can be set from properties this way, but not the other way round.

### Test data files (CSV Data Set Config)

Read the file name from a property too, so the same plan works locally and with workers:

- **Filename:** `${__P(data_file,users.csv)}`. A relative path is relative to the `.jmx` file's folder, so keep `users.csv` next to the plan in your repo.
- In **distributed mode** the workers read the file, not the runner. Put it in `workers/data/` on each worker and pass `data_file=/data/users.csv` in `properties`.

### Secrets: tokens and passwords

Store the secret as a repo secret (**Settings → Secrets and variables → Actions**), pass it as a property, and read it in the plan like any other:

```yaml
properties: |
  host=${{ inputs.host }}
  api_token=${{ secrets.LOADTEST_API_TOKEN }}
```

In an HTTP Header Manager: Name `Authorization`, Value `Bearer ${__P(api_token,)}`.

This is safe to do: GitHub hides the value in the job log, and the `run` action keeps JMeter from writing properties into `jmeter.log`, which is uploaded as an artifact. Two limits remain. In distributed mode the property is sent to every worker, so anyone who controls a worker machine can see it. And a test plan can read any property, so only run plans you trust. Use a dedicated test account with as little access as possible.

### Name your requests well

The report has one row per request name (the sampler's **Name** field). Name them for what they do, like `Search` or `Add to cart`, not for a URL with an id in it. A name that changes per request, such as `GET /orders/${orderId}`, makes a separate row for every id.

Transaction Controllers add a row of their own on top of the requests inside them, and the report counts every row in its totals. So with them, **Requests** and **Throughput** come out higher than the number of real requests. To keep only one row per transaction, tick **Generate parent sample** on each Transaction Controller and add this to the `run` action:

```yaml
extra-args: |
  -Jjmeter.save.saveservice.subresults=false
```

### Check a plan before you push it

On your laptop, with JMeter installed:

```bash
jmeter -n -t tests/checkout.jmx -l /tmp/out.jtl \
  -Jhost=staging.example.internal -Jthreads=1 -Jduration=10
```

A short run with one user catches most mistakes: wrong host, missing data file, failing assertions.

## 5. Add the workflow

In the repo that holds your plans:

1. Copy [`examples/load-test.yml`](../examples/load-test.yml) to `.github/workflows/load-test.yml`.
2. Replace `Bravo-Jorge/jmeter-action` with your fork's path, in both `uses:` lines.
3. Change the defaults to match your service: `test_plan` (for example `tests/checkout.jmx`), `host`, and `environment`.
4. Commit and push to the default branch. A manual workflow only appears in the Actions tab once it's on the default branch.

Only the `report` job gets `permissions: contents: write` (it's already in the example), so it can push to `gh-pages`. Keep it that way: don't move that permission to the top of the file, where the job on your runner would get it too. If your org blocks write permissions, an admin can allow them under **Settings → Actions → General → Workflow permissions**.

### What the token can do, and a safe first publish

The `report` job publishes with the workflow's own `GITHUB_TOKEN`, not a personal token. That token only works on this repository, stops working when the job ends, and can do only what the job's `permissions:` block allows. With `contents: write` it can push to this repo's branches; nothing else is granted (no issues, packages, workflows or other repos). The action uses it for one thing: adding a commit to the `pages-branch` (`gh-pages` by default). It never force-pushes and never touches any other branch.

To check what the token really got, open a finished run, expand the report job's **Set up job** step, and look at **GITHUB_TOKEN Permissions**. It should list `Contents: write` and `Metadata: read`, and nothing else.

To try publishing without risk, in this order:

1. **No push at all.** Set `publish: "false"` on the report step. It builds the report and the job summary, and pushes nothing. Add an `actions/upload-artifact` step for `${{ steps.<id>.outputs.report-dir }}` to download the page and open it.
2. **A throwaway branch.** Set `pages-branch: gh-pages-test`. The first run creates that branch; check its commit, then delete the branch.
3. **The real thing.** Remove both settings.

Don't give the report job a personal access token through `token:` unless you have to publish to another repository: a personal token usually reaches every repo you can, and doesn't expire with the job. Don't run the workflow on `pull_request_target` either, which hands a write token to code from forks.

**Distributed mode needs RMI SSL**, because a worker runs whatever plan it's sent. Set up the keystore and the two repo secrets as described in the [README](../README.md#distributed-mode) before you fill in the **workers** box. Local mode needs none of this.

## 6. Run it and turn on the site

1. Go to **Actions → Load test → Run workflow**, fill in the form and press **Run workflow**. Start small: 1 or 2 users for 30 seconds.
2. The job waits for a free runner with the `jmeter` label, then runs. When it finishes, the job summary shows the headline numbers and pass or fail.
3. The first run creates the `gh-pages` branch. Turn on the site: **Settings → Pages → Build and deployment → Deploy from a branch**, then pick `gh-pages` and `/ (root)`.
4. After a minute or two, the site is at `https://<owner>.github.io/<repo>/` (the Pages settings show the exact address). Its **▶ Start a test** button opens the Run form.

GitHub Pages from a private repo needs a paid plan, and the site is public unless your company is on Enterprise Cloud, which can limit it to people with access to the repo. Without Pages, the report is still in each run's `jmeter-report-<run number>` artifact: download it and open `index.html`.

## 7. Read the report

Each run gets its own page, and the history page shows every test and every run.

### A run's page

**The header** has the test name, run number and a **Passed** or **Failed** badge. Below it: when it started, how long it ran, the peak number of users, the environment, branch and commit, who started it, a link to the Actions log, and the parameters you passed.

**The verdict** comes next, if you set limits. A green **Passed its limits** banner lists the limits it was held to. A red **Failed its limits** banner lists exactly which limit broke and by how much, for example `p95 0.81 s is above 0.50 s`. With no limits set, there's no banner.

**The headline numbers** compare this run with the previous run of the same test:

| Number | What it means | Good direction |
|---|---|---|
| **p95 response time** | 95% of requests were this fast or faster. The best single number for "how slow does it feel". | lower |
| **Error rate** | Share of requests that failed. | lower |
| **Throughput** | Requests per second over the whole run. | higher |
| **Average response time** | The mean. Easy to skew with a few very slow requests, so read it next to p95. | lower |
| **Requests** | Total requests sent, and how many failed. | |

A green ▼ or ▲ is better than last time; red is worse. "First run of this test" means there's nothing to compare yet. If you set a limit, its tile shows the limit too, and is highlighted when the run broke it.

**The charts** show the run over time, in short windows. Response times are displayed in seconds with two decimal places:

- **Response time:** p95 and average, with the p95 limit as a dashed line if you set one. A line that keeps rising means the system is slowing down under load.
- **Throughput and errors:** requests and errors per second. Throughput should rise during ramp-up and then stay flat. If it stays flat while you add users and response time climbs, the system has hit its limit.
- **Active threads:** how many users were running. Use it to line up the other charts with the ramp-up.

**Requests** has one row per request name, **slowest p95 first**, plus an **All requests** row. Each row has its p95 with a bar, and **p95 change** against the same request in the previous run: ▲ slower, ▼ faster, "≈ same" for a change under 5% (or 5 ms), and "new" for a request that wasn't in the last run. Then come the number of samples and errors, requests per second, and response times in seconds: average, minimum, p50 (median), p90, p99 and maximum, each shown to two decimal places, and KB/s received. The top rows are where to start looking.

**Errors** (only when there were errors) groups failures by response code and message, with the request where each one was first seen and its share of all errors. A failed assertion shows up here with its message, for example `Test failed: code expected to match /2\d\d/`. When the run failed, this table moves up above Requests.

**Load generators** (only in distributed mode) has the same columns per worker. One worker much worse than the others was probably overloaded itself; that's a problem with the test setup, not with your system. Workers are shown as `generator-1`, `generator-2` and so on, so machine names don't end up on a public site. In a private repo, set `hide-hosts: "false"` on `run` to see their real names.

### Passed or failed

A run fails only if it breaks a limit you set: `max-error-pct` (error rate in %) or `max-p95-ms` (p95 in ms, over all requests). With no limits set, every run passes. A failed run is still published to the history, and then the workflow step fails so the run shows red in Actions.

If JMeter produces no results at all (wrong host, a broken plan), the run step fails, and no report is made. Check `jmeter.log` in the run's artifact.

### The history page

- **Tests:** one card per test, with its latest p95, average, throughput and error rate, the change since its previous run, and a small p95 line over its recent runs. Click a card to focus the page on that test; click it again to see all tests.
- **Test** and **Chart range** menus: the same choice as the cards, and how many recent runs the charts show.
- **Headline tiles** for the chosen test's latest run (only when one test is chosen).
- **Trend charts** for p95, average, throughput and error rate, one point per run. With **All tests**, each test gets its own colored line, so different plans are never mixed. With one test chosen, its limits show as dashed lines. A ✕ marks a run that broke its limits, and clicking a point opens that run.
- **All runs:** one row per run with its result, users, duration, numbers, commit, who started it and notes. Click a run to open its page.

Numbers are only comparable between runs with the same load. If you ran 10 users last time and 100 this time, the p95 going up tells you about the load, not about your code. Keep one standard load per test, and use a different test name (see below) for a different load shape.

### Raw data

Each run in Actions keeps two artifacts for 30 days: `jmeter-results-<run number>` with `results.jtl` (every request) and `jmeter.log`, and `jmeter-report-<run number>` with the report. On the site, `runs/<run-id>/summary.json` holds every number from a run, for your own scripts.

## 8. More than one test plan

Results are kept apart by **test name**. By default that's the plan's file name without `.jmx`: `tests/checkout.jmx` is `checkout`, and `tests/search.jmx` is `search`.

- Each run's page compares it only with the previous run of the **same test name in the same environment**, including the per-request p95 change. A staging run is never compared with a production run.
- On the history page, each test has its own card, and in the trend charts its own line. When `environment` is set, each environment of a test counts as its own test there too, shown as `checkout · staging`. Click a card (or use the **Test** menu) to see one test's runs, limits and headline numbers. The page remembers your choice.
- All tests share one history site per repo.

**Only the file name counts, not the folder.** `api/smoke.jmx` and `web/smoke.jmx` would both be `smoke`, and their runs would be compared with each other. Rename one, or set the report action's `name` input.

Different environments are already kept apart by the `environment` input. Set `name` yourself when the same plan runs in other shapes that shouldn't be compared, for example a smoke run and a full run:

```yaml
- uses: <your-org>/jmeter-action/report@v1
  with:
    name: checkout-${{ inputs.shape }}           # checkout-smoke, checkout-soak
    ...
```

The example workflow's form has a `test_plan` box, so one workflow can run any plan in the repo. To run two plans in one workflow run, give each its own `run` and `report` steps, with a different `results-dir` and `report-dir` each, and set `run-id` on the reports (for example `${{ github.run_id }}-checkout`) so they don't overwrite each other.

## 9. Troubleshooting

| What you see | Likely cause and fix |
|---|---|
| The job says "Waiting for a runner" forever | No online runner has all three labels `self-hosted`, `linux`, `jmeter`, or the runner group doesn't allow this repo (or public repos). Check **Settings → Actions → Runners**. |
| "Load test" isn't in the Actions tab | The workflow file isn't on the default branch yet, or Actions is turned off for the repo or fork. |
| `Unable to resolve action …@v1` | The fork has no `v1` tag ([step 2](#2-fork-the-actions)), or a private fork doesn't allow other repos to use it. |
| `JMeter produced no results` | The plan didn't run. The step prints the end of `jmeter.log`; common causes are a bad path in `test_plan`, a missing plugin, or a missing data file. |
| A setting from the form had no effect | The property name in `properties` and in `${__P(...)}` don't match, or the field isn't using `${__P(...)}`. Run the plan on your laptop with the same `-J` values to check ([how](#check-a-plan-before-you-push-it)). |
| `Distributed mode needs RMI SSL` | The workers box was filled in, but the keystore secrets aren't set. See the [README](../README.md#distributed-mode). |
| Every request fails with `Non HTTP response code: java.net.UnknownHostException` | The runner can't resolve the host. Check `host`, and try `curl` from the runner. |
| The test stops after a few seconds | The Thread Group's Loop Count isn't Infinite, or Specify Thread lifetime isn't ticked. |
| The `report` job fails with a push error | The `report` job has no `contents: write` permission, or the org blocks it. |
| The `report` job waits forever | Your org doesn't allow GitHub-hosted runners. Point `report`'s `runs-on` at a self-hosted runner. |
| The site shows 404 | Pages isn't turned on for `gh-pages`, or the first deploy hasn't finished. Check **Settings → Pages**. |
| Throughput stops rising, but the system looks fine | The runner is the bottleneck. Use a bigger machine, raise `heap`, or use distributed mode. |

## 10. Already running JMeter? Use only the report

The `report` action doesn't care how the test ran. It only needs the results file (`.jtl`). So if you already run JMeter some other way, such as another action, a script or a Windows runner, keep that, and add the report on the end.

You don't need sections 2 to 4 for this: no fork (you can use `Bravo-Jorge/jmeter-action/report@v1` directly, or your fork's path), no Linux runner, and no changes to your plans.

### What the results file must look like

The report reads **CSV with a header row**, whose first line starts with `timeStamp`. That's JMeter's default, so most `.jtl` files already work. Open yours and check the first line:

```
timeStamp,elapsed,label,responseCode,responseMessage,threadName,dataType,success,...
```

If it starts with `<?xml` instead, or has no header, add these to the JMeter command line (or to `user.properties`) in your existing setup:

```
-Jjmeter.save.saveservice.output_format=csv
-Jjmeter.save.saveservice.print_field_names=true
```

Add `-Jjmeter.save.saveservice.hostname=true` too if you use several load generators and want the per-generator table. Windows line endings are fine.

### Finding where your setup writes it

Look for JMeter's `-l` option in the action or script you use now: `-l results/results.jtl` means the file is at `results/results.jtl`, relative to the folder JMeter was started in. If you can't tell, add this step after the test on a Windows runner, and it lists every `.jtl` under the workspace:

```yaml
- name: Find the results file
  shell: pwsh
  run: Get-ChildItem -Recurse -Filter *.jtl | Select-Object FullName, Length
```

### The workflow

Two jobs, like the example workflow: your existing test job, which uploads the results, and a report job on GitHub's Ubuntu runner, which publishes them. Add to your existing workflow:

```yaml
permissions:
  contents: read

jobs:
  load-test:
    runs-on: [self-hosted, windows]           # whatever you use now
    steps:
      - uses: actions/checkout@v7
      # ... your existing JMeter step(s) ...
      - name: Hand the results to the report job
        if: always()
        uses: actions/upload-artifact@v7
        with:
          name: jmeter-results-${{ github.run_number }}
          path: results/results.jtl           # where your setup writes it
          retention-days: 30

  report:
    needs: load-test
    if: always()                              # report failed runs too
    runs-on: ubuntu-latest
    permissions:
      contents: write                         # pushes the report to gh-pages
    steps:
      - uses: actions/download-artifact@v8
        with:
          name: jmeter-results-${{ github.run_number }}
          path: jmeter-results
      - uses: Bravo-Jorge/jmeter-action/report@v1
        with:
          jtl: jmeter-results/results.jtl     # the file name, inside the downloaded folder
          test-plan: tests/checkout.jmx       # only its file name is used, as the test name
          environment: staging
          threads: "50"                       # shown in the history; match your test
          max-error-pct: "5"
          max-p95-ms: "800"
```

Notes:

- **`jtl` is the file's name inside `jmeter-results/`.** `upload-artifact` keeps only the file name for a single file, so `results/results.jtl` downloads as `jmeter-results/results.jtl`.
- **`test-plan` or `name`** decides which test the run belongs to in the history ([section 8](#8-more-than-one-test-plan)). If your workflow runs several plans, give each its own name.
- **`threads`** and **`parameters`** are only labels on the report. The report can't know them from the `.jtl`, so pass what your test used. If your workflow has inputs for them, use those: `threads: ${{ inputs.threads }}`.
- **The report job runs on GitHub's Ubuntu runner**, which your organization must allow. It needs no access to your network, only to GitHub.
- **If your organization doesn't allow GitHub's runners**, the report can run on your Windows runner instead: `runs-on: [self-hosted, windows]`. It needs Git for Windows (the action's steps run in its Git Bash) and Python 3.8 or newer. The action looks for `python3`, then `python`, then `py -3`, and skips the `python3` stub that Windows ships for the Microsoft Store. To check the runner, run `bash -lc "python --version"` in CMD (`python3` usually isn't there on Windows, which is fine). If that prints a WSL or Linux message instead, `bash` is finding Windows' WSL bash first: put Git's `bin` folder (usually `C:\Program Files\Git\bin`) ahead of `System32` in the runner's PATH and restart the runner service. This hasn't been tried on a real Windows runner yet, so read the first run's log closely.
- **`if: always()`** on the report job means a run with errors still gets a report. If the test job produced no `.jtl` at all, the download fails and there's no report, which is what you want.

Then carry on from [section 6](#6-run-it-and-turn-on-the-site): run it once, turn on Pages, and read the report.
