#!/usr/bin/env bash
# Starts jmeter-server with fixed ports so it works through firewalls.
#   RMI_HOSTNAME        address the controller uses to reach this worker (required)
#   SERVER_PORT         RMI registry port (default 1099)
#   RMI_LOCALPORT       port for the server object (default 50000)
#   KEYSTORE_PASSWORD   password for /keystore/rmi_keystore.jks (required with it)
#   ALLOW_INSECURE_RMI  set to 1 to run without RMI SSL (trusted networks only)
#
# A jmeter-server runs whatever test plan it is sent, and a test plan can run any
# command. RMI SSL is what limits that to controllers holding the keystore, so the
# worker refuses to start without it unless ALLOW_INSECURE_RMI=1.
set -euo pipefail

: "${RMI_HOSTNAME:?Set RMI_HOSTNAME to the LAN IP or hostname of this worker}"
SERVER_PORT="${SERVER_PORT:-1099}"
RMI_LOCALPORT="${RMI_LOCALPORT:-50000}"
export SERVER_PORT

# -L first: JMeter's own startup lines (this machine's IP, hostname and folders, and
# every property it's given) are logged under jmeter.JMeter, so keep that at WARN.
args=(-Ljmeter.JMeter=WARN -Dserver_port="$SERVER_PORT" -Jserver.rmi.localport="$RMI_LOCALPORT")

if [[ -f /keystore/rmi_keystore.jks ]]; then
  if [[ -z "${KEYSTORE_PASSWORD:-}" ]]; then
    echo "Set KEYSTORE_PASSWORD in .env to the password of keystore/rmi_keystore.jks" >&2
    exit 1
  fi
  # Passed with -q, not -J: JMeter logs every -J value (to stdout here, so to
  # `docker logs`), but not the contents of a -q file.
  props="$(mktemp /tmp/rmi-ssl.XXXXXX)"
  chmod 600 "$props"
  pw="${KEYSTORE_PASSWORD//\\/\\\\}"   # .properties files treat \ as an escape
  {
    echo "server.rmi.ssl.keystore.file=/keystore/rmi_keystore.jks"
    echo "server.rmi.ssl.truststore.file=/keystore/rmi_keystore.jks"
    printf 'server.rmi.ssl.keystore.password=%s\n' "$pw"
    printf 'server.rmi.ssl.truststore.password=%s\n' "$pw"
  } > "$props"
  unset KEYSTORE_PASSWORD pw
  args+=(-q "$props")
  echo "RMI SSL: on"
elif [[ "${ALLOW_INSECURE_RMI:-0}" == "1" ]]; then
  args+=(-Jserver.rmi.ssl.disable=true)
  echo "RMI SSL: OFF (ALLOW_INSECURE_RMI=1). Anyone who can reach ports $SERVER_PORT and $RMI_LOCALPORT can run code in this container." >&2
else
  echo "No keystore/rmi_keystore.jks, so not starting: without RMI SSL anyone who can reach" >&2
  echo "this worker can run code on it. Add the keystore and KEYSTORE_PASSWORD (see README)," >&2
  echo "or set ALLOW_INSECURE_RMI=1 on a network you fully control." >&2
  exit 1
fi

export JVM_ARGS="${JVM_ARGS:-} -Djava.rmi.server.hostname=$RMI_HOSTNAME"
echo "jmeter-server on $RMI_HOSTNAME:$SERVER_PORT (object port $RMI_LOCALPORT)"
# Call jmeter -s directly: the jmeter-server wrapper adds its own -j option, and JMeter
# refuses to start with two of them. This logs to the container's output instead.
exec jmeter -s "${args[@]}" -j /dev/stdout
