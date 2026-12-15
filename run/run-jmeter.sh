#!/usr/bin/env bash
# Runs the plan in non-GUI mode, locally or as the controller of distributed workers.
set -euo pipefail

out() { echo "$1=$2" >> "$GITHUB_OUTPUT"; }

rm -rf "$RESULTS_DIR"
mkdir -p "$RESULTS_DIR"
jtl="$RESULTS_DIR/results.jtl"
log="$RESULTS_DIR/jmeter.log"

# -Ljmeter.JMeter=WARN goes first: JMeter's startup lines (this machine's IP, hostname,
# folders and every -J property) are all logged under jmeter.JMeter. Without them,
# jmeter.log is safe to upload from a public repo.
args=(-Ljmeter.JMeter=WARN -n -t "$PLAN" -l "$jtl" -j "$log"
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
if [ -n "$workers" ]; then
  count="$(echo "$workers" | tr ',' '\n' | grep -c .)"
  # Workers run the plan, so they need the properties too.
  for p in "${props[@]+"${props[@]}"}"; do args+=("-G$p"); done
  # Workers send results back to this runner: fix the address and port they use.
  controller="${IN_CONTROLLER_HOST:-${JMETER_CONTROLLER_HOST:-$(hostname -I 2> /dev/null | awk '{print $1}')}}"
  port="${IN_CLIENT_RMI_PORT:-${JMETER_CLIENT_RMI_PORT:-60000}}"
  args+=(-R "$workers" -Jclient.rmi.localport="$port")
  # JMeter prints every worker's address; mask them (and this runner's) in the public log.
  if [ "${HIDE_HOSTS:-true}" = "true" ]; then
    for h in $(echo "$workers,$controller" | tr ',' '\n' | sed 's/:[0-9]*$//' | sort -u); do
      case "$h" in ""|127.0.0.1|localhost|::1) ;; *) echo "::add-mask::$h" ;; esac
    done
  fi
  export JVM_ARGS="${JVM_ARGS:-} -Djava.rmi.server.hostname=$controller"
  # RMI SSL is the only thing stopping anyone who can reach a worker from running code
  # on it, so it's required unless the caller explicitly opts out.
  if [ -n "$RMI_KEYSTORE_B64" ] || [ -n "${RMI_KEYSTORE_FILE:-}" ]; then
    if [ -z "${RMI_KEYSTORE_PASSWORD:-}" ]; then
      echo "::error::rmi-keystore-password is required with an RMI keystore"
      exit 1
    fi
    # The keystore and its password go in files only this user can read, and the
    # password is passed with -q: JMeter writes every -J value to jmeter.log, but not
    # the contents of a -q file.
    secrets_dir="$(mktemp -d "${RUNNER_TEMP:-/tmp}/jmeter-rmi.XXXXXX")"
    trap 'rm -rf "$secrets_dir"' EXIT
    if [ -n "$RMI_KEYSTORE_B64" ]; then
      ks="$secrets_dir/rmi_keystore.jks"
      (umask 077 && printf '%s' "$RMI_KEYSTORE_B64" | base64 -d > "$ks")
    else
      ks="${RMI_KEYSTORE_FILE:-}"
      [ -r "$ks" ] || { echo "::error::Can't read the RMI keystore at $ks"; exit 1; }
    fi
    ssl_props="$secrets_dir/rmi-ssl.properties"
    pw="${RMI_KEYSTORE_PASSWORD//\\/\\\\}"   # .properties files treat \ as an escape
    (umask 077 && {
      printf 'server.rmi.ssl.keystore.file=%s\n' "$ks"
      printf 'server.rmi.ssl.truststore.file=%s\n' "$ks"
      printf 'server.rmi.ssl.keystore.password=%s\n' "$pw"
      printf 'server.rmi.ssl.truststore.password=%s\n' "$pw"
    } > "$ssl_props")
    args+=(-q "$ssl_props")
    ssl=on
  elif [ "${INSECURE_RMI:-false}" = "true" ]; then
    echo "::warning::RMI SSL is off (insecure-rmi: true). Anyone who can reach the workers' ports can run code on them; only do this on a network you fully control."
    args+=(-Jserver.rmi.ssl.disable=true)
    ssl=off
  else
    echo "::error::Distributed mode needs RMI SSL: pass rmi-keystore (or rmi-keystore-file) and rmi-keystore-password. To run without it on a network you fully control, set insecure-rmi: true."
    exit 1
  fi
  echo "Distributed run: controller $controller (results port $port+), $count workers: $workers, RMI SSL $ssl"
  out mode distributed
else
  echo "Local run on this runner"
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

# The .jtl records each load generator's hostname. Swap them for "generator-1", "-2"...
# so neither the uploaded results nor the public report show machine names.
if [ "${HIDE_HOSTS:-true}" = "true" ] && [ -s "$jtl" ]; then
  python3 -I - "$jtl" <<'PY'
import csv, os, sys
path = sys.argv[1]
tmp = path + ".tmp"
names = {}
with open(path, newline="", encoding="utf-8") as src, open(tmp, "w", newline="", encoding="utf-8") as dst:
    rows = csv.reader(src)
    out = csv.writer(dst, lineterminator="\n")
    header = next(rows, None)
    if header is None or "hostname" not in header:
        sys.exit(0)
    col = header.index("hostname")
    out.writerow(header)
    for row in rows:
        if len(row) > col:
            row[col] = names.setdefault(row[col], f"generator-{len(names) + 1}")
        out.writerow(row)
os.replace(tmp, path)
PY
  rm -f "$jtl.tmp"
fi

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
