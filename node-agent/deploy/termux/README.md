# Running the node agent on an Android phone (Termux)

Documentation for Phase 12 (ADR-0003, Option 2: debloated stock Android + Termux, no root).
Applies to the Galaxy M31 and the vivo V50. Nothing here has been executed on a phone yet.

Prerequisites from ADR-0003: phone backed up, factory reset, debloated over ADB, **no other apps
installed** (the data lives on shared storage, readable by any app with storage permission).

## 1. Install Termux and Termux:Boot

Install both from **F-Droid or the Termux GitHub releases** (the Play Store builds are outdated and
cannot be mixed with F-Droid add-ons). Open Termux:Boot once after installing it, so Android lets it
receive the boot broadcast.

```sh
pkg update && pkg upgrade
pkg install python termux-api   # termux-api is optional (battery status etc.)
python --version                # needs 3.11+
termux-setup-storage            # grant "Files and media"; creates ~/storage -> /sdcard
```

## 2. Copy the agent

Copy the `node-agent/` directory to `~/hc-node-agent` (e.g. `adb push node-agent /sdcard/Download/`
then `cp -r /sdcard/Download/node-agent ~/hc-node-agent` inside Termux). The code lives in the Termux
home, the data on shared storage.

## 3. Configure

```sh
mkdir -p ~/.config/hc-node-agent
cp ~/hc-node-agent/deploy/agent.env.example ~/.config/hc-node-agent/agent.env
chmod 600 ~/.config/hc-node-agent/agent.env
```

Edit it (`nano`, `pkg install nano`):

```
HC_NODE_NAME=hc-phone-m31            # or hc-phone-v50
HC_PRIMARY_URL=http://<dell-ip>      # see "USB transport" below
HC_NODE_ENROLL_TOKEN=<from the Dell>
HC_NODE_DATA_DIR=/sdcard/HomeCloud   # owner decision: shared storage, survives a Termux reinstall
HC_NODE_STATE_FILE=/data/data/com.termux/files/home/.local/state/homecloud-node/state.json
HC_NODE_QUOTA_BYTES=80G              # leave room for Android itself
HC_NODE_RESERVE_BYTES=2G
HC_NODE_LISTEN=127.0.0.1:8700        # REQUIRED choice, see below; never 0.0.0.0 on a phone
```

**Listen address.** On the phone the agent must listen only on loopback or the USB link, never on
Wi-Fi or mobile data (Project Context §5). The agent refuses a wildcard address (`0.0.0.0`, `::`,
`:8700`) when it runs under Termux, and the boot script refuses it too (it falls back to
`127.0.0.1:8700` if `HC_NODE_LISTEN` is missing from the env file). Pick one:

- `HC_NODE_LISTEN=127.0.0.1:8700` with ADB forwarding (section 6 B), or
- `HC_NODE_LISTEN=<phone's USB-tethering IP>:8700` with USB tethering (section 6 A).

`HC_NODE_DATA_DIR` must be a new or empty directory (or an existing node data dir): the agent
writes a `.homecloud-node` marker there and refuses (exit code 2) a non-empty directory without
one, so a typo cannot make it clean up someone else's files.

The state file (node token) stays in the Termux home: it must **not** be on shared storage. If
Termux is reinstalled the token is lost, the agent simply registers again with the enrollment token,
and the blobs on `/sdcard/HomeCloud` are rescanned. The agent writes `/sdcard/HomeCloud/.nomedia` so
the gallery does not index blobs.

Test it in the foreground first:

```sh
cd ~/hc-node-agent && python -m hc_node_agent --env-file ~/.config/hc-node-agent/agent.env
```

## 4. Start on boot

```sh
mkdir -p ~/.termux/boot
cp ~/hc-node-agent/deploy/termux/start-hc-node-agent.sh ~/.termux/boot/
chmod 700 ~/.termux/boot/start-hc-node-agent.sh
```

The script takes a wake-lock (`termux-wake-lock`), runs the agent in a restart loop and logs to
`~/.local/state/homecloud-node/agent.log` (rotated at 5 MB). Running it by hand while the agent is
already running does nothing. "Running" means the PID in `supervisor.pid` is alive **and** its
`/proc/<pid>/cmdline` is this script's supervisor (`--hc-node-agent-supervise`), so a stale PID file
left by a reboot, whose PID now belongs to another process, does not stop the agent from starting.

## 5. Keep Android from killing it

- Settings → Apps → Termux (and Termux:Boot) → Battery → **Unrestricted** / "Don't optimise".
- Samsung (M31): Settings → Battery → Background usage limits → remove Termux from "Sleeping apps"
  and "Deep sleeping apps"; turn off "Put unused apps to sleep".
- vivo (V50): Settings → Battery → Background power consumption management → Termux → **Allow**;
  enable **Auto-start** for Termux and Termux:Boot; lock Termux in the recent-apps view.
- Keep the Termux notification (it holds the wake-lock).
- Set a charge limit (Samsung "Protect battery" 85%; vivo equivalent) because the phone stays plugged in.
- The primary marks the node offline after ~30 s without heartbeats, so a killed agent is visible
  on the dashboard.

## 6. USB transport to the Dell

The agent only needs TCP between the Dell and the phone. Two options:

**A. USB tethering (recommended).** Settings → Connections → Mobile Hotspot and Tethering →
USB tethering. The Dell gets a new network interface (e.g. `usb0`, typically 192.168.42.x / the
phone is the gateway). Use the Dell's address on that link as `HC_PRIMARY_URL`, and set
`HC_NODE_LISTEN` to the **phone's** address on that link (on the Dell: `ip route | grep usb0`
shows it as the gateway / `via` address; e.g. `HC_NODE_LISTEN=192.168.42.129:8700`). The agent
auto-detects the same address for `base_url`. Leave mobile data off so the phone is not routing
the Dell to the internet. Tethering usually has to be re-enabled after a reboot; until it is, the
listen address does not exist, the agent exits and the boot script retries every 10 s. If the
phone picks a different tethering address, update `HC_NODE_LISTEN` (the restart loop re-reads the
env file).

**B. ADB port forwarding** (needs USB debugging to stay on; use option A for real deployments).
`base_url` is "how the primary reaches the node", and the primary rejects loopback URLs (422), so
`HC_NODE_ADVERTISE_URL=http://127.0.0.1:...` does not work. `adb forward` only listens on the Dell's
127.0.0.1, which the backend container cannot reach anyway, so relay it to a non-loopback Dell
address the container can reach, e.g. the Docker bridge gateway (`172.17.0.1`, or the gateway of
the Compose network: `docker network inspect <net>`). On the Dell:

```sh
adb -s <serial> forward tcp:18701 tcp:8700   # Dell 127.0.0.1:18701 -> phone agent :8700
adb -s <serial> reverse tcp:8080 tcp:80      # phone:8080 -> Dell Caddy :80
socat TCP-LISTEN:8701,bind=172.17.0.1,fork,reuseaddr TCP:127.0.0.1:18701
```

Then on the phone (loopback only: nothing on Wi-Fi can reach the agent):

```
HC_NODE_LISTEN=127.0.0.1:8700
HC_PRIMARY_URL=http://127.0.0.1:8080
HC_NODE_ADVERTISE_URL=http://172.17.0.1:8701
```

If `HC_NODE_ALLOWED_NETWORKS` is set on the backend it must include that address. The forward,
reverse and `socat` must be re-created after every reconnect/reboot, and each phone needs its own
ports (8701/18701, 8702/18702, ...); this is why option A is preferred.

## 7. Updating

Replace `~/hc-node-agent` with the new code and restart: `pkill -f hc_node_agent` (the supervisor
restarts the agent within 10 s). Data and state are untouched.
