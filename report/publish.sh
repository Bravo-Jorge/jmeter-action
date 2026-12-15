#!/usr/bin/env bash
# Builds this run's report and adds it to the history on the pages branch.
#
# Several runs can finish at the same moment. If our push is rejected because another
# run's report landed first, we start again from the newest pages branch and rebuild,
# so no run is ever lost or overwritten.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Find Python 3.8+. Linux has python3; Windows installs usually only have python or py,
# and the "python3" there can be the Microsoft Store stub, which runs nothing. So try
# each one and keep the first that really runs.
py=()
for cand in "python3" "python" "py -3"; do
  read -ra c <<< "$cand"
  if command -v "${c[0]}" > /dev/null 2>&1 \
     && "${c[@]}" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' > /dev/null 2>&1; then
    py=("${c[@]}"); break
  fi
done
if [ ${#py[@]} -eq 0 ]; then
  echo "::error::The report needs Python 3.8 or newer, and none was found (tried python3, python and py -3). Install it, or add actions/setup-python before this step."
  exit 1
fi
# Test names and notes can hold any character; don't let a Windows code page choke on them.
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
tmp="$(mktemp -d "${RUNNER_TEMP:-/tmp}/jmeter-report.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT

run_id="${IN_RUN_ID:-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-1}}"
run_id="$(echo "$run_id" | tr -c 'A-Za-z0-9._-' '-' | sed 's/-*$//')"

# "Start a test" button: the workflow file this step runs in, unless told otherwise.
start="$START_WORKFLOW"
if [ -z "$start" ] && [ -n "${GITHUB_WORKFLOW_REF:-}" ]; then
  start="$(basename "${GITHUB_WORKFLOW_REF%%@*}")"
fi
[ "$start" = "none" ] && start=""

# report-dir is emptied before the report is copied in, so make sure it can't point at
# something that matters: not the workspace, the home folder or any folder above them,
# and not a folder that already holds something other than an earlier report.
check_report_dir() {
  local d="$1" abs top
  if [ -z "$d" ]; then
    echo "::error::report-dir is empty. Set it to a folder of its own, such as jmeter-report."; exit 1
  fi
  abs="$(realpath -m -- "$d")"
  for top in / "$HOME" "${GITHUB_WORKSPACE:-}" "${RUNNER_TEMP:-}" "$PWD"; do
    [ -n "$top" ] || continue
    top="$(realpath -m -- "$top")"
    if [ "$abs" = "$top" ] || [[ "$top/" == "$abs/"* ]]; then
      echo "::error::report-dir ($d) is $top or a folder above it, and would be wiped. Use a folder of its own, such as jmeter-report."; exit 1
    fi
  done
  if [ -d "$abs" ] && [ -n "$(ls -A -- "$abs")" ] && [ ! -f "$abs/index.html" ]; then
    echo "::error::report-dir ($d) already holds files that aren't a report, and would be wiped. Use an empty or new folder."; exit 1
  fi
}
check_report_dir "$REPORT_DIR"

args=(--jtl "$JTL" --site "$tmp/site" --run-id "$run_id" --keep "${KEEP:-0}" --title "$TITLE")
[ -n "$PLAN" ] && args+=(--plan "$PLAN")
[ -n "$NAME" ] && args+=(--name "$NAME")
[ -n "$ENVIRONMENT" ] && args+=(--environment "$ENVIRONMENT")
wc="${WORKER_COUNT:-0}"
[[ "$wc" =~ ^[0-9]+$ ]] || wc=0
if [ "$wc" -gt 0 ]; then
  if [[ "$THREADS" =~ ^[0-9]+$ ]]; then
    args+=(--threads "$((THREADS * wc))" --param "mode=distributed, $wc workers × $THREADS threads")
  else
    args+=(--param "mode=distributed, $wc workers")
  fi
else
  [ -n "$THREADS" ] && args+=(--threads "$THREADS")
  args+=(--param "mode=local")
fi
[ -n "$NOTES" ] && args+=(--notes "$NOTES")
[ -n "$MAX_ERR" ] && args+=(--max-error-pct "$MAX_ERR")
[ -n "$MAX_P95" ] && args+=(--max-p95-ms "$MAX_P95")
[ -n "$start" ] && args+=(--workflow-file "$start")
while IFS= read -r line; do
  line="${line%$'\r'}"
  [[ "$line" == *=* ]] && args+=(--param "$(echo "$line" | sed 's/^[[:space:]]*//')")
done <<< "$PARAMETERS"

build() {
  : > "$tmp/outputs"
  : > "$tmp/summary"
  GITHUB_OUTPUT="$tmp/outputs" GITHUB_STEP_SUMMARY="$tmp/summary" "${py[@]}" "$here/build_report.py" "${args[@]}"
}

finish() {
  # Hand this attempt's outputs and summary to the job, and keep a local copy of the report.
  cat "$tmp/outputs" >> "${GITHUB_OUTPUT:-/dev/null}"
  cat "$tmp/summary" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
  rm -rf "$REPORT_DIR"
  mkdir -p "$(dirname "$REPORT_DIR")"
  cp -r "$tmp/site/runs/$run_id" "$REPORT_DIR"
  mkdir -p "$REPORT_DIR/assets" && cp "$here"/assets/* "$REPORT_DIR/assets/"
  # The copied page points at ../../assets; make it work when opened on its own.
  sed -i 's#\.\./\.\./assets/#assets/#g; s#<a href="\.\./\.\./">← All runs</a>##' "$REPORT_DIR/index.html"
  echo "report_dir=$REPORT_DIR" >> "${GITHUB_OUTPUT:-/dev/null}"
  status="$(sed -n 's/^status=//p' "$tmp/outputs")"
  if [ "$status" = "fail" ] && [ "$FAIL_ON_LIMITS" = "true" ]; then
    where="the history"; [ "$PUBLISH" = "true" ] || where="$REPORT_DIR"
    echo "::error::The load test broke its limits. Its report is in $where."
    exit 1
  fi
  exit 0
}

if [ "$PUBLISH" != "true" ]; then
  build
  finish
fi

server="${GITHUB_SERVER_URL:-https://github.com}"
url="$server/$REPO.git"
basic="$(printf 'x-access-token:%s' "$TOKEN" | base64 | tr -d '\n')"
echo "::add-mask::$basic"
# The token goes to git through the environment, not the command line, so other
# processes on a shared runner can't read it from the process list. It's never written
# to a git config file either. Git older than 2.31 can't read config from the
# environment, so there it falls back to passing it on the command line.
if [ "$(GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=jmeter.probe GIT_CONFIG_VALUE_0=yes git config --get jmeter.probe 2>/dev/null)" = "yes" ]; then
  g() {
    GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.extraheader \
      GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $basic" git "$@"
  }
else
  echo "::warning::git $(git --version | cut -d' ' -f3) is older than 2.31; the token is passed on git's command line. Update git to avoid that."
  g() { git -c http.extraheader="AUTHORIZATION: basic $basic" "$@"; }
fi

for attempt in 1 2 3 4 5 6; do
  rm -rf "$tmp/site"
  if g ls-remote --exit-code --heads "$url" "$BRANCH" > /dev/null 2>&1; then
    g clone -q --depth 1 --single-branch --branch "$BRANCH" "$url" "$tmp/site"
  else
    git init -q "$tmp/site"
    git -C "$tmp/site" checkout -q --orphan "$BRANCH"
    git -C "$tmp/site" remote add origin "$url"
  fi

  build

  git -C "$tmp/site" add -A
  git -C "$tmp/site" -c user.name="github-actions[bot]" \
      -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
      commit -qm "Load test report $run_id${PLAN:+ ($PLAN)}"
  if g -C "$tmp/site" push -q origin "HEAD:refs/heads/$BRANCH"; then
    echo "Published to $BRANCH"
    finish
  fi
  wait=$((attempt * 3 + RANDOM % 5))
  echo "Another run's report was published at the same time; retrying in ${wait}s (attempt $attempt of 6)"
  sleep "$wait"
done

echo "::error::Couldn't publish the report after 6 attempts. The results are still in the jtl."
exit 1
