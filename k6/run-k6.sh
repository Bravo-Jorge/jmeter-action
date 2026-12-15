#!/usr/bin/env bash
# Runs a k6 script on this runner and converts the results for the report action.
set -euo pipefail

out() { echo "$1=$2" >> "$GITHUB_OUTPUT"; }

rm -rf "$RESULTS_DIR"
mkdir -p "$RESULTS_DIR"
raw="$RESULTS_DIR/k6-results.csv"
jtl="$RESULTS_DIR/results.jtl"
summary="$RESULTS_DIR/summary.json"
log="$RESULTS_DIR/k6.log"

[ -f "$SCRIPT" ] || { echo "::error::k6 script $SCRIPT not found"; exit 1; }

args=(run --out "csv=$raw" --summary-export "$summary")

# key=value lines -> -e key=value (read in the script as __ENV.key)
while IFS= read -r line; do
  line="${line%$'\r'}"
  [[ -z "${line// /}" || "$line" =~ ^[[:space:]]*# ]] && continue
  if [[ "$line" != *=* ]]; then
    echo "::error::Variable '$line' isn't in key=value form"
    exit 1
  fi
  args+=(-e "$(echo "$line" | sed 's/^[[:space:]]*//')")
done <<< "$VARIABLES"

[ -n "$VUS" ] && args+=(--vus "$VUS")
[ -n "$DURATION" ] && args+=(--duration "$DURATION")

while IFS= read -r line; do
  line="${line%$'\r'}"
  [ -n "${line// /}" ] && args+=("$line")
done <<< "$EXTRA_ARGS"

# Millisecond timestamps (the report needs them), and no usage stats sent to Grafana.
export K6_CSV_TIME_FORMAT=unix_milli K6_NO_USAGE_REPORT=true

set +e
"$K6" "${args[@]}" "$SCRIPT" 2>&1 | tee "$log"
code=${PIPESTATUS[0]}
set -e

out results_dir "$RESULTS_DIR"
out log "$log"
out summary "$summary"
out exit_code "$code"
# 99 means the script's own thresholds failed; the test itself ran fine.
if [ "$code" = 99 ]; then out thresholds fail; else out thresholds pass; fi

if [ ! -s "$raw" ]; then
  echo "::error::k6 produced no results (exit code $code). See $log."
  exit 1
fi

python3 -I "$GITHUB_ACTION_PATH/k6_to_jtl.py" "$raw" "$jtl"
out jtl "$jtl"

case "$code" in
  0) echo "k6 finished" ;;
  99) echo "::warning::k6 finished, but the script's thresholds failed (see the summary above)." ;;
  *) echo "::error::k6 exited with code $code. See $log."; exit 1 ;;
esac
if [ "${FAIL_ON_THRESHOLDS:-false}" = "true" ] && [ "$code" = 99 ]; then
  echo "::error::Failing this step because fail-on-thresholds is true. Run the report step with if: always() to still publish."
  exit 1
fi
