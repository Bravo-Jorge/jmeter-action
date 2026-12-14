#!/usr/bin/env bash
# Runs the plan in non-GUI mode, locally or as the controller of distributed workers.
set -euo pipefail

out() { echo "$1=$2" >> "$GITHUB_OUTPUT"; }

rm -rf "$RESULTS_DIR"
mkdir -p "$RESULTS_DIR"
jtl="$RESULTS_DIR/results.jtl"
log="$RESULTS_DIR/jmeter.log"

args=(-n -t "$PLAN" -l "$jtl" -j "$log"
      -Jjmeter.save.saveservice.output_format=csv
      -Jjmeter.save.saveservice.print_field_names=true
      -Jjmeter.save.saveservice.hostname=true)

# key=value lines -> -Jkey=value (and -Gkey=value for workers below)
props=()
while IFS= read -r line; do
  line="${line%$'\r'}"
  [[ -z "${line// /}" || "$line" =~ ^[[:space:]]*# ]] && continue
  if [[ "$line" != *=* ]]; then
    echo "::error::Property '$line' isn't in key=value form"
    exit 1
  fi
  props+=("$(echo "$line" | sed 's/^[[:space:]]*//')")
done <<< "$PROPERTIES"
for p in "${props[@]+"${props[@]}"}"; do args+=("-J$p"); done

workers="$(printf '%s\n' "$WORKERS" | tr ',' '\n' | tr -d ' \r\t' | grep -v '^$' | paste -sd, - || true)"
count=0
ks=""
if [ -n "$workers" ]; then
  count="$(echo "$workers" | tr ',' '\n' | grep -c .)"
  # Workers run the plan, so they need the properties too.
  for p in "${props[@]+"${props[@]}"}"; do args+=("-G$p"); done
  # Workers send results back to this runner: fix the address and port they use.
  controller="${IN_CONTROLLER_HOST:-${JMETER_CONTROLLER_HOST:-$(hostname -I 2> /dev/null | awk '{print $1}')}}"
  port="${IN_CLIENT_RMI_PORT:-${JMETER_CLIENT_RMI_PORT:-60000}}"
  args+=(-R "$workers" -Jclient.rmi.localport="$port")
  export JVM_ARGS="${JVM_ARGS:-} -Djava.rmi.server.hostname=$controller"
  if [ -n "$RMI_KEYSTORE_B64" ]; then
    ks="${RUNNER_TEMP:-/tmp}/rmi_keystore.$$.jks"
    echo "$RMI_KEYSTORE_B64" | base64 -d > "$ks"
    pw="${RMI_KEYSTORE_PASSWORD:-changeit}"
    args+=(-Jserver.rmi.ssl.keystore.file="$ks" -Jserver.rmi.ssl.keystore.password="$pw"
           -Jserver.rmi.ssl.truststore.file="$ks" -Jserver.rmi.ssl.truststore.password="$pw")
    ssl=on
  else
    args+=(-Jserver.rmi.ssl.disable=true)
    ssl=off
  fi
  echo "Distributed run: controller $controller (results port $port+), $count workers: $workers, RMI SSL $ssl"
  out mode distributed
else
  echo "Local run on $(hostname)"
  out mode local
fi
out worker_count "$count"
out workers "$workers"

while IFS= read -r line; do
  line="${line%$'\r'}"
  [ -n "${line// /}" ] && args+=("$line")
done <<< "$EXTRA_ARGS"

export HEAP
set +e
"$JMETER" "${args[@]}"
code=$?
set -e
[ -n "$ks" ] && rm -f "$ks"

out jtl "$jtl"
out log "$log"
out results_dir "$RESULTS_DIR"
out exit_code "$code"

if [ ! -s "$jtl" ] || [ "$(wc -l < "$jtl")" -lt 2 ]; then
  echo "::error::JMeter produced no results (exit code $code). See $log."
  [ -f "$log" ] && tail -n 30 "$log"
  exit 1
fi
if [ -n "$workers" ] && grep -q "Engine is busy" "$log" 2> /dev/null; then
  echo "::warning::At least one worker was busy with another test, so this run had less load than asked for. See $log."
fi
echo "JMeter finished (exit code $code): $(($(wc -l < "$jtl") - 1)) samples"
