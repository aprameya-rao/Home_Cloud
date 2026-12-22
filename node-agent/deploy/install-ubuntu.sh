#!/usr/bin/env bash
# Install or upgrade the HomeCloud node agent on an Ubuntu node (systemd).
#
#   sudo ./deploy/install-ubuntu.sh [--token-stdin]
#
# Idempotent: re-running upgrades the code and unit, and keeps the env file,
# state (node token) and data. On first install the env file is created from
# agent.env.example; these optional variables pre-fill it:
#   HC_NODE_NAME, HC_PRIMARY_URL, HC_NODE_DATA_DIR, HC_NODE_QUOTA_BYTES, HC_NODE_ADVERTISE_URL
#
# Enrollment token (first match wins). Prefer the first two: a value on the sudo
# command line is visible in `ps` and in sudo's logs.
#   --token-stdin                   read the token from the first line of stdin, e.g.
#                                   printf '%s\n' "$t" | sudo HC_NODE_NAME=hc-node1 ./deploy/install-ubuntu.sh --token-stdin
#   HC_NODE_ENROLL_TOKEN_FILE=PATH  read it from a file owned by root with mode 0600 or
#                                   0400 (the caller deletes the file afterwards)
#   HC_NODE_ENROLL_TOKEN=...        legacy, still supported
# A token given with --token-stdin or HC_NODE_ENROLL_TOKEN_FILE is also written into an
# existing env file (only that key changes); the legacy variable only pre-fills a new one.
set -euo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
SRC_DIR=$(dirname -- "$SCRIPT_DIR")

INSTALL_DIR=/opt/hc-node-agent
ENV_FILE=/etc/hc-node-agent.env
STATE_DIR=/var/lib/hc-node-agent
UNIT_NAME=hc-node-agent.service
UNIT_PATH=/etc/systemd/system/$UNIT_NAME
SERVICE_USER=hcnode
DEFAULT_DATA_DIR=/srv/hc-node/data

log() { printf '[install] %s\n' "$*"; }
die() { printf '[install] ERROR: %s\n' "$*" >&2; exit 1; }

token_stdin=false
while [[ $# -gt 0 ]]; do
    case $1 in
        --token-stdin) token_stdin=true ;;
        -h | --help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { print }' "$0"; exit 0 ;;
        *) die "unknown argument: $1 (see --help)" ;;
    esac
    shift
done

[[ $EUID -eq 0 ]] || die "run as root (sudo $0)"
[[ -f $SRC_DIR/hc_node_agent/__init__.py ]] || die "agent sources not found in $SRC_DIR"
command -v systemctl >/dev/null || die "systemd is required"
[[ -x /usr/bin/python3 ]] || die "/usr/bin/python3 not found (apt-get install python3)"
/usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
    || die "Python 3.11 or newer is required"

# Last KEY=VALUE for KEY in a file, with surrounding quotes removed.
env_value() {
    local key=$1 file=$2
    sed -n "s/^[[:space:]]*\(export[[:space:]]\{1,\}\)\{0,1\}${key}[[:space:]]*=[[:space:]]*//p" "$file" \
        | tail -n 1 | sed -e 's/[[:space:]]*$//' -e "s/^\"\(.*\)\"\$/\1/" -e "s/^'\(.*\)'\$/\1/"
}

# 0. Enrollment token (never echoed)
token_explicit=false
if $token_stdin; then
    [[ -t 0 ]] && printf 'Enrollment token: ' >&2
    HC_NODE_ENROLL_TOKEN=
    IFS= read -r -s HC_NODE_ENROLL_TOKEN || [[ -n $HC_NODE_ENROLL_TOKEN ]] \
        || die "--token-stdin: no token on stdin"
    [[ -t 0 ]] && printf '\n' >&2
    token_explicit=true
elif [[ -n ${HC_NODE_ENROLL_TOKEN_FILE:-} ]]; then
    tf=$HC_NODE_ENROLL_TOKEN_FILE
    [[ -f $tf && ! -L $tf ]] || die "HC_NODE_ENROLL_TOKEN_FILE: $tf is not a regular file"
    read -r tf_uid tf_mode < <(stat -c '%u %a' -- "$tf")
    [[ $tf_uid -eq 0 && $tf_mode =~ ^[46]00$ ]] \
        || die "HC_NODE_ENROLL_TOKEN_FILE: $tf must be owned by root with mode 0600 or 0400"
    HC_NODE_ENROLL_TOKEN=
    IFS= read -r HC_NODE_ENROLL_TOKEN <"$tf" || [[ -n $HC_NODE_ENROLL_TOKEN ]] \
        || die "HC_NODE_ENROLL_TOKEN_FILE: $tf is empty"
    token_explicit=true
elif [[ -n ${HC_NODE_ENROLL_TOKEN:-} ]]; then
    log "note: HC_NODE_ENROLL_TOKEN on the command line is visible in ps/sudo logs; prefer --token-stdin"
fi
HC_NODE_ENROLL_TOKEN=${HC_NODE_ENROLL_TOKEN:-}
HC_NODE_ENROLL_TOKEN=${HC_NODE_ENROLL_TOKEN%$'\r'}
if [[ -n $HC_NODE_ENROLL_TOKEN ]]; then
    [[ $HC_NODE_ENROLL_TOKEN =~ ^[[:graph:]]+$ && $HC_NODE_ENROLL_TOKEN != *[\"\'\\\#]* ]] \
        || die "the enrollment token must be printable, without spaces, quotes, backslashes or '#'"
fi
export HC_NODE_ENROLL_TOKEN
unset HC_NODE_ENROLL_TOKEN_FILE

# 1. Service account
if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
    log "creating system user $SERVICE_USER"
    useradd --system --user-group --home-dir "$STATE_DIR" --no-create-home \
        --shell /usr/sbin/nologin "$SERVICE_USER"
fi

# 2. Code: stage next to the target, then swap
staging=$(mktemp -d "$(dirname "$INSTALL_DIR")/.hc-node-agent.XXXXXX")
trap 'rm -rf -- "$staging"' EXIT
cp -R -- "$SRC_DIR/hc_node_agent" "$staging/"
cp -- "$SRC_DIR/README.md" "$staging/" 2>/dev/null || true
find "$staging" -name '__pycache__' -type d -prune -exec rm -rf {} +
chown -R root:root "$staging"
chmod -R u=rwX,go=rX "$staging"
if [[ -d $INSTALL_DIR ]]; then
    rm -rf -- "$INSTALL_DIR.old"
    mv -- "$INSTALL_DIR" "$INSTALL_DIR.old"
fi
mv -- "$staging" "$INSTALL_DIR"
rm -rf -- "$INSTALL_DIR.old"
/usr/bin/python3 -m compileall -q "$INSTALL_DIR/hc_node_agent" >/dev/null
chmod -R u=rwX,go=rX "$INSTALL_DIR"
version=$(PYTHONPATH=$INSTALL_DIR /usr/bin/python3 -c 'import hc_node_agent; print(hc_node_agent.__version__)')
log "installed agent $version to $INSTALL_DIR"

# 3. Env file: created once, never overwritten
if [[ ! -e $ENV_FILE ]]; then
    tmp_env=$(mktemp)
    awk '
        BEGIN { split("HC_NODE_NAME HC_PRIMARY_URL HC_NODE_ENROLL_TOKEN HC_NODE_DATA_DIR HC_NODE_QUOTA_BYTES HC_NODE_ADVERTISE_URL", keys, " ") }
        {
            for (i in keys) {
                k = keys[i]
                if ((k in ENVIRON) && ENVIRON[k] != "" && ($0 ~ ("^#?" k "="))) { $0 = k "=" ENVIRON[k]; break }
            }
            print
        }' "$SCRIPT_DIR/agent.env.example" >"$tmp_env"
    install -m 0600 -o root -g root -- "$tmp_env" "$ENV_FILE"
    rm -f -- "$tmp_env"
    log "created $ENV_FILE"
else
    log "keeping existing $ENV_FILE"
    if $token_explicit && [[ -n $HC_NODE_ENROLL_TOKEN ]] \
            && [[ $(env_value HC_NODE_ENROLL_TOKEN "$ENV_FILE") != "$HC_NODE_ENROLL_TOKEN" ]]; then
        tmp_env=$(mktemp)
        awk '
            !done && $0 ~ /^[[:space:]]*#?[[:space:]]*(export[[:space:]]+)?HC_NODE_ENROLL_TOKEN[[:space:]]*=/ {
                print "HC_NODE_ENROLL_TOKEN=" ENVIRON["HC_NODE_ENROLL_TOKEN"]; done = 1; next
            }
            $0 ~ /^[[:space:]]*(export[[:space:]]+)?HC_NODE_ENROLL_TOKEN[[:space:]]*=/ { next }
            { print }
            END { if (!done) print "HC_NODE_ENROLL_TOKEN=" ENVIRON["HC_NODE_ENROLL_TOKEN"] }
        ' "$ENV_FILE" >"$tmp_env"
        install -m 0600 -o root -g root -- "$tmp_env" "$ENV_FILE"
        rm -f -- "$tmp_env"
        log "updated HC_NODE_ENROLL_TOKEN in $ENV_FILE"
    fi
fi
chown root:root "$ENV_FILE"
chmod 0600 "$ENV_FILE"

# 4. Data and state directories
data_dir=$(env_value HC_NODE_DATA_DIR "$ENV_FILE")
data_dir=${data_dir:-$DEFAULT_DATA_DIR}
[[ $data_dir =~ ^/[A-Za-z0-9._/-]+$ && $data_dir != *..* ]] \
    || die "HC_NODE_DATA_DIR must be a simple absolute path, got '$data_dir'"
data_dir=${data_dir%/}
data_parent=$(dirname "$data_dir")
if [[ $data_dir == "$DEFAULT_DATA_DIR" ]] && ! mountpoint -q "$data_parent"; then
    log "WARNING: $data_parent is not a mount point; blobs would land on the root filesystem"
fi
install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_USER" -- "$data_dir"
chown "$SERVICE_USER:$SERVICE_USER" "$data_dir"
install -d -m 0700 -o "$SERVICE_USER" -g "$SERVICE_USER" -- "$STATE_DIR"
if [[ -e $STATE_DIR/state.json ]]; then
    chown "$SERVICE_USER:$SERVICE_USER" "$STATE_DIR/state.json"
    chmod 0600 "$STATE_DIR/state.json"
fi
log "data dir $data_dir, state dir $STATE_DIR"

# 5. systemd unit (data dir substituted)
tmp_unit=$(mktemp)
sed "s|$DEFAULT_DATA_DIR|$data_dir|g" "$SCRIPT_DIR/hc-node-agent.service" >"$tmp_unit"
if ! cmp -s "$tmp_unit" "$UNIT_PATH" 2>/dev/null; then
    install -m 0644 -o root -g root -- "$tmp_unit" "$UNIT_PATH"
    log "installed $UNIT_PATH"
fi
rm -f -- "$tmp_unit"
systemctl daemon-reload
systemctl enable "$UNIT_NAME" >/dev/null 2>&1

# 6. Validate config, then (re)start
if ! env -i PATH=/usr/bin:/bin PYTHONPATH="$INSTALL_DIR" \
        /usr/bin/python3 -m hc_node_agent --env-file "$ENV_FILE" --check-config >/dev/null; then
    log "configuration incomplete: edit $ENV_FILE (HC_NODE_NAME, HC_NODE_ENROLL_TOKEN, ...)"
    log "then run: sudo systemctl restart $UNIT_NAME"
    exit 0
fi
systemctl restart "$UNIT_NAME"
sleep 2
if systemctl is-active --quiet "$UNIT_NAME"; then
    log "$UNIT_NAME is running (logs: journalctl -u $UNIT_NAME -f)"
else
    log "WARNING: $UNIT_NAME is not active; check: journalctl -u $UNIT_NAME -n 50"
    exit 1
fi
