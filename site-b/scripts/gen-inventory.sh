#!/usr/bin/env bash
# Refresh ansible_port for every Vagrant VM in ansible/inventory.ini.
# Run after `vagrant up` (or a rebuild) when Vagrant has (re)allocated ports.
# Requires the VMs to be running: `vagrant ssh-config` only answers then.
set -euo pipefail
cd "$(dirname "$0")/.."

hosts=(
  siteb-mysql
  siteb-web
  siteb-haproxy-master
  siteb-haproxy-backup
  siteb-k3s-server
  siteb-k3s-agent
)

for vm in "${hosts[@]}"; do
  if [ ! -f ".vagrant/machines/$vm/virtualbox/id" ]; then
    echo "skip $vm (not created)"
    continue
  fi
  # `vagrant ssh-config` fails for a powered-off VM; treat that as "skip".
  if ! cfg="$(vagrant ssh-config "$vm" 2>/dev/null)"; then
    echo "skip $vm (not running)"
    continue
  fi
  port="$(awk '/^[[:space:]]*Port /{print $2; exit}' <<<"$cfg")"
  if [ -z "${port:-}" ]; then
    echo "skip $vm (no SSH port)"
    continue
  fi
  sed -i -E "s#(^$vm .*ansible_port=)[0-9]+#\\1$port#" ansible/inventory.ini
  echo "$vm -> $port"
done
