#!/bin/bash
# HAGate Step 10 - the "visitor": every second, ask DNS A (then DNS B if A is dead),
# load www.hagate.lab and print which site answered.
# Run:  bash visitor.sh | tee ~/drill-http.log      Stop: Ctrl+C
while true; do
  IP=$(dig +short +time=1 +tries=1 @192.168.1.11 www.hagate.lab 2>/dev/null | grep -E '^[0-9.]+$' \
    || dig +short +time=1 +tries=1 @192.168.1.50 www.hagate.lab 2>/dev/null | grep -E '^[0-9.]+$')
  R=$(curl -s -m 2 --resolve www.hagate.lab:80:${IP:-0.0.0.0} http://www.hagate.lab -w ' %{http_code}' | grep -oiE 'Site [AB]|site[ab]|[0-9]{3}$' | uniq | tr '\n' ' ')
  echo "$(date -u +%T) dns=${IP:-none} $R"
  sleep 1
done
