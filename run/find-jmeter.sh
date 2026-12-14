#!/usr/bin/env bash
# Finds JMeter and exports JMETER (path to bin/jmeter) for later steps.
# Order: the jmeter-home input, the runner's JMETER_HOME, then the runner's tool
# cache (downloading the requested version there once if it isn't there yet).
set -euo pipefail

home="${IN_HOME:-${JMETER_HOME:-}}"
if [ -n "$home" ]; then
  if [ ! -x "$home/bin/jmeter" ]; then
    echo "::error::JMeter home is $home but $home/bin/jmeter doesn't exist"
    exit 1
  fi
  dir="$home"
  echo "Using the runner's JMeter at $dir"
else
  cache="${RUNNER_TOOL_CACHE:-$HOME/.cache}/jmeter"
  dir="$cache/$VERSION"
  if [ ! -x "$dir/bin/jmeter" ]; then
    echo "Installing JMeter $VERSION into $dir"
    tmp="$(mktemp -d)"
    base="https://archive.apache.org/dist/jmeter/binaries"
    tgz="apache-jmeter-${VERSION}.tgz"
    curl -fsSL --retry 3 -o "$tmp/$tgz" "$base/$tgz"
    curl -fsSL --retry 3 -o "$tmp/$tgz.sha512" "$base/$tgz.sha512"
    (cd "$tmp" && echo "$(awk '{print $1}' "$tgz.sha512")  $tgz" | sha512sum -c - > /dev/null)
    rm -rf "$dir" && mkdir -p "$dir"
    tar -xzf "$tmp/$tgz" -C "$dir" --strip-components=1
    rm -rf "$tmp"
  fi
fi

echo "JMETER=$dir/bin/jmeter" >> "$GITHUB_ENV"
echo "JMETER_RESOLVED_HOME=$dir" >> "$GITHUB_ENV"
