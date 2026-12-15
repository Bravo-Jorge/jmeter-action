# Maintaining jmeter-action

For whoever looks after the actions: checks, releases and the rules that keep teams from breaking.

## Checks

| Check | Where | When |
|---|---|---|
| [`ci.yml`](../.github/workflows/ci.yml): unit tests, shellcheck, actionlint, and a real local JMeter run | GitHub-hosted runners | Every push and PR |
| [`validate.yml`](../.github/workflows/validate.yml): local **and** distributed runs on real hardware, publishing to this repo's history | A self-hosted runner (label `jmeter`) | Before every release |

`validate.yml` starts its own test target on the runner, so it never sends load anywhere else. By default it also starts two workers as Docker containers on the runner, with a throwaway RMI keystore made for that run (that needs Docker and the JDK's `keytool`). Real workers use the `JMETER_RMI_KEYSTORE` and `JMETER_RMI_KEYSTORE_PASSWORD` secrets. The reports are published by a separate job on a GitHub-hosted runner, so the runner itself only ever gets read access. To test across the network and through firewalls, pass real workers in its `workers` input, plus `target_host` set to the runner's IP so the workers can reach the target.

Run the unit tests locally with `python3 -m unittest discover -s tests -v`.

## Setting up a validation runner

Any Linux machine with Docker works. The reference machine has 4 GB of RAM, and the validation's default heap sizes are chosen to fit it.

1. Make a user for the runner and add it to the `docker` group. Rootless Docker won't work, because the worker containers need to share the machine's own network.
2. Install `git`, `curl`, `python3` and Java 17 (`openjdk-17-jre-headless` on Ubuntu).
3. Register the runner with the label `jmeter` (Settings → Actions → Runners → New self-hosted runner), then install it as a service: `sudo ./svc.sh install <user>`.
4. Make sure the repo's **Fork pull request workflows** setting requires approval for all external contributors. Otherwise a stranger's pull request could run code on the machine.

## Releasing

1. Run **Validate on self-hosted** and check that it passes and both reports appear in the history.
2. Move the changes under `## [Unreleased]` in [`CHANGELOG.md`](../CHANGELOG.md) into a new version section.
3. Tag the release and move the major tag:
   ```bash
   git tag -a v1.2.0 -m "v1.2.0"
   git tag -f v1 v1.2.0
   git push origin v1.2.0
   git push -f origin v1
   ```

## What counts as breaking

Teams pin `@v1`, so anything inside `v1` must keep working for them. These changes need a new major version (`v2`):

- removing or renaming an input or output
- changing what an input's default does
- changing the `history.json` format so that older runs stop showing up
- changing the default `jmeter-version`, because distributed workers must run the same JMeter version

Adding an input with a default, adding an output, and fixing a bug are fine within `v1`.
