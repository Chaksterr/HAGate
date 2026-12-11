#!/usr/bin/env bash
# HAGate Step 10 visitor probe.
# Asks DNS A first, falls back to DNS B, then loads www.hagate.lab.
# Output: "<UTC time> dns=<ip> Site A|Site B|unknown <http code>"
# This is the line shape the Step 10 RTA greps expect.
set -uo pipefail

DNS_A="${DNS_A:-192.168.1.11}"
DNS_B="${DNS_B:-192.168.1.50}"
NAME="${NAME:-www.hagate.lab}"
# Test override only: FORCE_IP=192.168.1.50 ./scripts/visitor.sh
FORCE_IP="${FORCE_IP:-}"

while true; do
  if [ -n "$FORCE_IP" ]; then
    IP="$FORCE_IP"
  else
    IP="$(dig +short +time=1 +tries=1 @"$DNS_A" "$NAME" 2>/dev/null \
      | grep -E '^[0-9.]+$' | head -1)"
  fi

  if [ -z "$IP" ]; then
    IP="$(dig +short +time=1 +tries=1 @"$DNS_B" "$NAME" 2>/dev/null \
      | grep -E '^[0-9.]+$' | head -1)"
  fi

  if [ -z "$IP" ]; then
    printf '%s dns=none 000\n' "$(date -u +%T)"
    sleep 1
    continue
  fi

  BODY_FILE="$(mktemp)"
  CODE="$(curl -s -m 2 --resolve "$NAME:80:$IP" "http://$NAME/" \
    -o "$BODY_FILE" -w '%{http_code}' || true)"
  CODE="${CODE:-000}"

  SITE="$(grep -oiE 'site ?[ab]' "$BODY_FILE" 2>/dev/null | head -1 \
    | tr '[:lower:]' '[:upper:]' \
    | sed -E 's/^SITE ?([AB])$/Site \1/')"
  rm -f "$BODY_FILE"

  printf '%s dns=%s %s %s\n' \
    "$(date -u +%T)" "$IP" "${SITE:-unknown}" "$CODE"
  sleep 1
done
