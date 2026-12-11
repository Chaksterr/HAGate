#!/usr/bin/env bash
# Step 8: load the newest Site A dump into a scratch database on the replica,
# print the employee count and elapsed time, then leave MySQL read-only again.
set -euo pipefail

backup_dir="${1:-/var/backups/from-site-a}"
restore_db="restore_test"
sql_file=""

cleanup() {
  if [[ -n "$sql_file" ]]; then
    rm -f "$sql_file"
  fi
  sudo mysql -e "SET GLOBAL super_read_only = ON;" >/dev/null 2>&1 || true
}
trap cleanup EXIT

latest="$(find "$backup_dir" -maxdepth 1 -type f -name 'appdb-*.sql.gz' -printf '%T@ %p\n' 2>/dev/null | sort -n | tail -1 | cut -d' ' -f2-)"
if [[ -z "$latest" ]]; then
  echo "No backup found in $backup_dir" >&2
  exit 1
fi

sql_file="$(mktemp /tmp/hagate-restore-XXXXXX.sql)"
gunzip -c "$latest" > "$sql_file"

echo "Restoring: $latest"
start="$(date +%s)"

sudo mysql <<SQL
SET GLOBAL super_read_only = OFF;
SET SESSION sql_log_bin = 0;
DROP DATABASE IF EXISTS ${restore_db};
CREATE DATABASE ${restore_db};
USE ${restore_db};
SOURCE ${sql_file};
SELECT COUNT(*) AS employees_in_backup FROM ${restore_db}.employees;
DROP DATABASE ${restore_db};
SET GLOBAL super_read_only = ON;
SQL

end="$(date +%s)"
echo "Restore time: $((end - start)) s"
sudo mysql -e "SELECT @@super_read_only AS super_read_only;"
sudo mysql -e "SHOW REPLICA STATUS\\G" | grep -E 'Replica_IO_Running|Replica_SQL_Running|Seconds_Behind_Source'
