#!/usr/bin/env bash
# Nightly HomeCloud database backup (run as root by hc-db-backup.timer).
#  1. dumps the database to /var/backups/homecloud (keeps 14), via backup-db.sh
#  2. copies the newest dump to every connected phone in /etc/homecloud/phones.conf,
#     under /sdcard/HomeCloud-db-backups (keeps 7 there), so a copy survives the Dell's SSD.
# A phone that is unplugged is skipped with a warning; the run still succeeds.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
dest=${HC_BACKUP_DIR:-/var/backups/homecloud}
conf=${HC_PHONES_CONF:-/etc/homecloud/phones.conf}
phone_dir=/sdcard/HomeCloud-db-backups
keep_on_phone=7

"$here/backup-db.sh" "$dest"
latest=$(find "$dest" -maxdepth 1 -name 'homecloud-db-*.sql.gz' | sort | tail -n 1)
[[ -n "$latest" ]] || { echo "no dump found in $dest" >&2; exit 1; }

if ! id hcadb >/dev/null 2>&1 || [[ ! -r "$conf" ]]; then
  echo "no ADB bridge / phones.conf: skipping phone copies"
  exit 0
fi

# hcadb runs adb and must read the dump: hand it a private copy, removed afterwards.
stage=$(mktemp -d /tmp/hc-backup.XXXXXX)
trap 'rm -rf "$stage"' EXIT
chgrp hcadb "$stage" && chmod 750 "$stage"
install -m 640 -g hcadb "$latest" "$stage/"
file="$stage/$(basename "$latest")"

# Same HOME as the bridge service, so a (re)started ADB server uses the phones' authorised key.
# setpriv, not runuser: no PAM session lines flooding the journal on every adb call.
adb() { setpriv --reuid=hcadb --regid=hcadb --init-groups env HOME=/var/lib/hcadb "${HC_ADB:-adb}" "$@" </dev/null; }
devices=$(adb devices 2>/dev/null | tail -n +2 || true)
copied=0
# The list is read on fd 3: `adb shell` reads stdin and would swallow the remaining phones.
while read -r serial _ <&3; do
  [[ "$serial" =~ ^[A-Za-z0-9._:-]+$ ]] || continue
  state=$(awk -v s="$serial" '$1 == s { print $2 }' <<<"$devices")
  if [[ "$state" != device ]]; then
    echo "WARNING: phone $serial is '${state:-not connected}': no copy tonight"
    continue
  fi
  if adb -s "$serial" shell mkdir -p "$phone_dir" &&
     adb -s "$serial" push "$file" "$phone_dir/" >/dev/null &&
     adb -s "$serial" shell "cd $phone_dir && n=0; for f in \$(ls -1r homecloud-db-*.sql.gz); do n=\$((n+1)); [ \$n -gt $keep_on_phone ] && rm -f \"\$f\"; done; true"; then
    echo "copied $(basename "$latest") to phone $serial"
    copied=$((copied + 1))
  else
    echo "WARNING: copy to phone $serial failed"
  fi
done 3< <(sed -e 's/#.*//' "$conf" | awk 'NF >= 2')
echo "phone copies: $copied"
