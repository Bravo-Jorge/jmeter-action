#!/usr/bin/env bash
# Finds k6 and exports K6 (path to the binary) for later steps.
# Order: the k6-path input, a k6 already on the PATH when version is "installed",
# then the runner's tool cache (downloading the requested version there once).
set -euo pipefail

if [ -n "${IN_PATH:-}" ]; then
  [ -x "$IN_PATH" ] || { echo "::error::k6-path is $IN_PATH but that isn't an executable file"; exit 1; }
  bin="$IN_PATH"
  echo "Using the runner's k6 at $bin"
elif [ "$VERSION" = "installed" ]; then
  bin="$(command -v k6 || true)"
  [ -n "$bin" ] || { echo "::error::k6-version is 'installed' but k6 isn't on the PATH"; exit 1; }
  echo "Using the runner's k6 at $bin"
else
  VERSION="${VERSION#v}"
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64)          plat=linux-amd64; ext=tar.gz ;;
    Linux-aarch64|Linux-arm64) plat=linux-arm64; ext=tar.gz ;;
    Darwin-x86_64)         plat=macos-amd64; ext=zip ;;
    Darwin-arm64)          plat=macos-arm64; ext=zip ;;
    *) echo "::error::No k6 download for $(uname -s) $(uname -m). Install k6 on the runner and set k6-version: installed"; exit 1 ;;
  esac
  dir="${RUNNER_TOOL_CACHE:-$HOME/.cache}/k6/$VERSION/$plat"
  bin="$dir/k6"
  if [ ! -x "$bin" ]; then
    echo "Installing k6 $VERSION into $dir"
    tmp="$(mktemp -d)"
    name="k6-v${VERSION}-${plat}"
    base="https://github.com/grafana/k6/releases/download/v${VERSION}"
    curl -fsSL --retry 3 -o "$tmp/$name.$ext" "$base/$name.$ext"
    curl -fsSL --retry 3 -o "$tmp/sums.txt" "$base/k6-v${VERSION}-checksums.txt"
    want="$(awk -v f="$name.$ext" '$2 == f {print $1}' "$tmp/sums.txt")"
    # The default version's hash is pinned here too, so a tampered release can't
    # ship a matching checksums file alongside it.
    case "$name.$ext" in
      k6-v2.4.0-linux-amd64.tar.gz) pinned=5a5ecf23529ccf93135bc7e5b0c1cd5126ecf5f2672e22eed1556a0ab74abb87 ;;
      k6-v2.4.0-linux-arm64.tar.gz) pinned=7bb415f59d81ad649a86f6da6b3e1bd2e4e64e84909deef13e9bca70608abccb ;;
      k6-v2.4.0-macos-amd64.zip)    pinned=e4ab42bf4546fb13d54008dee1d018a37ff74f74536da27496c12cc1dfedfd59 ;;
      k6-v2.4.0-macos-arm64.zip)    pinned=5715745adf4e5ebc92965b26b7785e54e685a370466448cb587b383330a24f20 ;;
      *) pinned="" ;;
    esac
    if [ -n "$pinned" ] && [ "$want" != "$pinned" ]; then
      echo "::error::The k6 $VERSION checksums file doesn't match the hash pinned in this action"; exit 1
    fi
    [ -n "$want" ] || { echo "::error::No checksum for $name.$ext in the k6 $VERSION release"; exit 1; }
    if command -v sha256sum > /dev/null; then got="$(sha256sum "$tmp/$name.$ext" | awk '{print $1}')"
    else got="$(shasum -a 256 "$tmp/$name.$ext" | awk '{print $1}')"; fi
    [ "$got" = "$want" ] || { echo "::error::Checksum mismatch for $name.$ext"; exit 1; }
    rm -rf "$dir" && mkdir -p "$dir"
    if [ "$ext" = zip ]; then
      (cd "$tmp" && unzip -q "$name.$ext")
    else
      tar -xzf "$tmp/$name.$ext" -C "$tmp"
    fi
    mv "$tmp/$name/k6" "$bin"
    rm -rf "$tmp"
  fi
fi

"$bin" version
echo "K6=$bin" >> "$GITHUB_ENV"
