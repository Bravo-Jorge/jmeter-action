#!/usr/bin/env bash
# Starts jmeter-server with fixed ports so it works through firewalls.
#   RMI_HOSTNAME   address the controller uses to reach this worker (required)
#   SERVER_PORT    RMI registry port (default 1099)
#   RMI_LOCALPORT  port for the server object (default 50000)
#   KEYSTORE_PASSWORD  password for /keystore/rmi_keystore.jks (default changeit)
# If /keystore/rmi_keystore.jks exists, RMI SSL is on; otherwise it's off.
set -euo pipefail

: "${RMI_HOSTNAME:?Set RMI_HOSTNAME to the LAN IP or hostname of this worker}"
SERVER_PORT="${SERVER_PORT:-1099}"
RMI_LOCALPORT="${RMI_LOCALPORT:-50000}"

args=(-Dserver_port="$SERVER_PORT" -Jserver.rmi.localport="$RMI_LOCALPORT")

if [[ -f /keystore/rmi_keystore.jks ]]; then
  pw="${KEYSTORE_PASSWORD:-changeit}"
  args+=(-Jserver.rmi.ssl.keystore.file=/keystore/rmi_keystore.jks
         -Jserver.rmi.ssl.keystore.password="$pw"
         -Jserver.rmi.ssl.truststore.file=/keystore/rmi_keystore.jks
         -Jserver.rmi.ssl.truststore.password="$pw")
  echo "RMI SSL: on"
else
  args+=(-Jserver.rmi.ssl.disable=true)
  echo "RMI SSL: off (no /keystore/rmi_keystore.jks)"
fi

export JVM_ARGS="${JVM_ARGS:-} -Djava.rmi.server.hostname=$RMI_HOSTNAME"
echo "jmeter-server on $RMI_HOSTNAME:$SERVER_PORT (object port $RMI_LOCALPORT)"
# Call jmeter -s directly: the jmeter-server wrapper adds its own -j option, and JMeter
# refuses to start with two of them. This logs to the container's output instead.
exec jmeter -s "${args[@]}" -j /dev/stdout
