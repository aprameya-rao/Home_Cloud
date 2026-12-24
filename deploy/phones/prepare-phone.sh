#!/usr/bin/env bash
# Prepare a phone for HomeCloud over ADB. Run on the Dell (as your admin user) with the phone plugged in.
#
#   deploy/phones/prepare-phone.sh SERIAL info              model, Android version, battery, storage
#   deploy/phones/prepare-phone.sh SERIAL save-packages     save the full app list to a file (to review)
#   deploy/phones/prepare-phone.sh SERIAL debloat           DRY RUN: which listed apps are installed
#   deploy/phones/prepare-phone.sh SERIAL debloat --apply   remove them for the user (fallback: disable)
#   deploy/phones/prepare-phone.sh SERIAL restore FILE      bring back everything in a debloat log
#   deploy/phones/prepare-phone.sh SERIAL background        let Termux run in the background (after Termux is installed)
#
# Lists: lists/common.txt + lists/<manufacturer>.txt. Nothing is uninstalled from the system image:
# `pm uninstall --user 0` only hides an app for the phone's user, and `restore` (or a factory reset)
# brings it back. Every change is written to a log file in the current directory.
set -euo pipefail
export LC_ALL=C   # sort and comm must agree on order (locale collation broke comm on the Dell)

here="$(cd "$(dirname "$0")" && pwd)"
serial=${1:-}; cmd=${2:-}
[[ -n "$serial" && -n "$cmd" ]] || { sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[[ "$serial" =~ ^[A-Za-z0-9._:-]+$ ]] || { echo "invalid serial: $serial" >&2; exit 2; }

# Use the ADB server of the hc-adb-bridge service (user hcadb) so the phone's authorised key is the same.
if [[ -n "${ADB:-}" ]]; then read -r -a adb <<<"$ADB"
elif id hcadb >/dev/null 2>&1 && [[ "$(id -un)" != hcadb ]]; then adb=(sudo -u hcadb adb)
else adb=(adb); fi

a() { "${adb[@]}" -s "$serial" "$@"; }
sh_() { a shell "$@" | tr -d '\r'; }
prop() { sh_ getprop "$1"; }

state=$("${adb[@]}" devices | awk -v s="$serial" '$1 == s { print $2 }')
[[ "$state" == device ]] || { echo "phone $serial is '${state:-not connected}' (need 'device': USB debugging on, prompt accepted)" >&2; exit 1; }

maker=$(prop ro.product.manufacturer | tr '[:upper:]' '[:lower:]')
model=$(prop ro.product.model)
sdk=$(prop ro.build.version.sdk)
stamp=$(date +%Y%m%d-%H%M%S)

installed_packages() { sh_ pm list packages --user 0 | sed -n 's/^package://p' | sort -u; }

listed_packages() {  # package names from the lists for this manufacturer
  local f
  for f in "$here/lists/common.txt" "$here/lists/$maker.txt"; do
    [[ -f "$f" ]] || continue
    sed -e 's/#.*//' -e 's/[[:space:]]//g' "$f" | grep -E '^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$' || true
  done | sort -u
}

case "$cmd" in
  info)
    echo "model:    $(prop ro.product.manufacturer) $model ($(prop ro.product.device))"
    echo "android:  $(prop ro.build.version.release) (SDK $sdk), build $(prop ro.build.display.id)"
    echo "battery:  $(sh_ dumpsys battery | awk -F': ' '/^  level/{l=$2} /^  temperature/{t=$2/10} END{print l"% , "t" C"}')"
    echo "storage:  $(sh_ df -h /data | awk 'NR==2{print $4" free of "$2}')"
    [[ -f "$here/lists/$maker.txt" ]] || echo "note:     no lists/$maker.txt; only common apps are covered"
    ;;
  save-packages)
    out="phone-$serial-packages-$stamp.txt"
    { echo "# $maker $model, SDK $sdk"; sh_ pm list packages -f --user 0 | sed 's/^package://' | sort; } > "$out"
    echo "saved $(($(wc -l < "$out") - 1)) packages to $out"
    ;;
  debloat)
    apply=${3:-}
    mapfile -t todo < <(comm -12 <(listed_packages) <(installed_packages))
    if [[ ${#todo[@]} -eq 0 ]]; then echo "nothing from the lists is installed"; exit 0; fi
    if [[ "$apply" != --apply ]]; then
      echo "DRY RUN on $maker $model: these ${#todo[@]} apps would be removed for the user:"
      printf '  %s\n' "${todo[@]}"
      echo "Run again with --apply to remove them (reversible with: restore <log>)."
      exit 0
    fi
    log="phone-$serial-debloat-$stamp.log"
    echo "# $maker $model SDK $sdk  $(date -u +%FT%TZ)" > "$log"
    for p in "${todo[@]}"; do
      if out=$(sh_ pm uninstall --user 0 "$p" 2>&1) && [[ "$out" == *Success* ]]; then
        echo "removed $p" | tee -a "$log"
      elif out=$(sh_ pm disable-user --user 0 "$p" 2>&1) && [[ "$out" == *disabled* ]]; then
        echo "disabled $p" | tee -a "$log"
      else
        reason=${out%%$'\n'*}; reason=${reason%%     at *}   # first line only, no Java stack trace
        echo "FAILED $p: ${reason:0:160}" | tee -a "$log"
      fi
    done
    echo "log: $log  (undo: $0 $serial restore $log)"
    ;;
  restore)
    log=${3:?usage: restore LOGFILE}
    while read -r action p; do
      [[ "$p" =~ ^[A-Za-z][A-Za-z0-9_.]+$ ]] || continue
      case "$action" in
        removed)  sh_ cmd package install-existing --user 0 "$p" | sed "s/^/$p: /" ;;
        disabled) sh_ pm enable --user 0 "$p" | sed "s/^/$p: /" ;;
      esac
    done < "$log"
    ;;
  background)
    for p in com.termux com.termux.boot; do
      grep -qx "$p" <<<"$(installed_packages)" || { echo "install $p first" >&2; exit 1; }
      sh_ dumpsys deviceidle whitelist +"$p" >/dev/null && echo "$p: battery optimisation off"
      sh_ cmd appops set "$p" RUN_ANY_IN_BACKGROUND allow && echo "$p: background running allowed"
    done
    if (( sdk >= 31 && sdk <= 33 )); then   # Android 12-13: phantom process killer
      sh_ device_config set_sync_disabled_for_tests persistent
      sh_ device_config put activity_manager max_phantom_processes 2147483647
      sh_ settings put global settings_enable_monitor_phantom_procs false
      echo "Android $(prop ro.build.version.release): phantom process limit lifted"
    elif (( sdk >= 34 )); then
      sh_ settings put global settings_enable_monitor_phantom_procs false || true
      echo "Android $(prop ro.build.version.release): also turn ON  Developer options -> 'Disable child process restrictions'"
    fi
    case "$maker" in
      samsung) echo "Samsung: Settings -> Battery -> Background usage limits: remove Termux from Sleeping / Deep sleeping apps." ;;
      vivo)    echo "vivo: Settings -> Battery -> Background power consumption -> Termux and Termux:Boot: Allow; iManager -> App manager -> Auto-start: on for both." ;;
    esac
    ;;
  *) echo "unknown command: $cmd" >&2; exit 2 ;;
esac
