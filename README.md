# HomeCloud

A self-hosted home cloud. A Linux server (a Dell laptop running Ubuntu Server) hosts a web dashboard and API. It stores your files, lets you browse an existing external hard disk **read-only**, and keeps an extra copy of every uploaded file on spare Android phones acting as storage nodes. LAN-only.

```
 Browser ──HTTP──▶ Caddy :80 ──▶ frontend (Next.js dashboard)
                        └──/api──▶ backend (FastAPI) ──▶ PostgreSQL (catalogue, users, sessions)
                                     │        └───────▶ SeaweedFS  (primary copy of every file)
                                     │        └───────▶ /hdd       (existing HDD, read-only)
                    worker ──────────┴──HTTP──▶ node agents on phones (replica copies)
```

- **Primary copy** of each uploaded file lives in SeaweedFS on the server.
- **Replicas** go to node agents (phones). The worker copies, verifies (SHA-256), repairs and deletes them. If the primary copy is lost, downloads are served from a replica.
- **Existing HDD** is mounted read-only and only browsed and downloaded; HomeCloud never modifies it.

## Repository layout

| Path | What |
|---|---|
| `backend/` | FastAPI API and replication worker (Python 3.13, uv, SQLAlchemy, Alembic) |
| `frontend/` | Next.js dashboard: Overview, Files, HDD, Nodes, Trash |
| `node-agent/` | Storage node agent (stdlib-only Python 3.11+); systemd and Termux launchers in `node-agent/deploy/` |
| `deploy/` | Docker Compose stack (Caddy, frontend, backend, worker, PostgreSQL, SeaweedFS), scripts, `adb-bridge/` (Dell service linking the phones over USB) and `phones/` (phone check, debloat, background settings) |
| `infra/multipass/` | cloud-init and scripts for a local rehearsal on a Mac (3 Ubuntu VMs) |
| `tests/e2e/` | End-to-end test against a running deployment |

---

## 1. Local rehearsal on a Mac (Multipass)

Three Ubuntu VMs: `hc-primary` (the server) and `hc-node1` / `hc-node2` (simulated phones).

**Requirements:** Apple Silicon Mac with ~8 GB RAM and ~100 GB disk free, [Multipass](https://canonical.com/multipass), `jq`, `rsync`, Python 3.11+.

```bash
# 1. SSH key used for the VMs
ssh-keygen -t ed25519 -f ~/.ssh/homecloud_ed25519 -C homecloud-dev

# 2. Settings. Find your Multipass subnet first: launch a throwaway VM and look at its IPv4.
multipass launch 26.04 --name hc-probe && multipass info hc-probe | grep IPv4 && multipass delete --purge hc-probe
cp infra/multipass/vars.env.example infra/multipass/vars.env   # set HC_VM_SUBNET (e.g. 192.168.252.0/24)
infra/multipass/render.sh                                       # → infra/multipass/rendered/*.yaml

# 3. Launch the VMs
source infra/multipass/vars.env
multipass launch "$HC_IMAGE" --name hc-primary --cpus "$HC_PRIMARY_CPUS" --memory "$HC_PRIMARY_MEMORY" \
  --disk "$HC_PRIMARY_DISK" --cloud-init infra/multipass/rendered/hc-primary.yaml --timeout 900
for n in hc-node1 hc-node2; do
  multipass launch "$HC_IMAGE" --name "$n" --cpus "$HC_NODE_CPUS" --memory "$HC_NODE_MEMORY" \
    --disk "$HC_NODE_DISK" --cloud-init "infra/multipass/rendered/$n.yaml" --timeout 900
done
infra/multipass/ssh-config.sh            # writes infra/multipass/rendered/ssh_config (re-run if IPs change)

# 4. Docker on the server, plus a sample folder standing in for the HDD
S="ssh -F infra/multipass/rendered/ssh_config hc-primary"
rsync -az -e "ssh -F infra/multipass/rendered/ssh_config" deploy hc-primary:homecloud/
$S 'sudo bash ~/homecloud/deploy/scripts/install-docker.sh'
$S 'sudo mkdir -p /srv/hc-hdd-sim/Documents && echo hello | sudo tee /srv/hc-hdd-sim/Documents/notes.txt'

# 5. Deploy the stack and the node agents
deploy/scripts/deploy-dev.sh             # sync, create deploy/.env (prints admin password once), build, start
deploy/scripts/deploy-nodes-dev.sh       # install/upgrade node agents on hc-node1/2

# 6. Check it
python3 tests/e2e/run_e2e.py             # end-to-end checks (creates and cleans up test data)
```

Dashboard: `http://<hc-primary-ip>`. The admin password is in `~/homecloud/deploy/.env` on `hc-primary`.
Re-run `deploy-dev.sh` / `deploy-nodes-dev.sh` after code changes. `multipass delete --purge <name>` removes a VM permanently.

Notes:
- cloud-init creates the user `hcadmin` (SSH key only, no password login) and enables UFW (SSH rate-limited from private ranges; 80/443 and node port 8700 from `HC_VM_SUBNET` only). A wrong `HC_VM_SUBNET` locks you out of the VMs.
- The SSH config reuses one connection per host so scripts stay under the firewall's SSH rate limit.
- Don't run other hypervisors' VMs (VirtualBox etc.) at the same time.

---

## 2. Production: the Dell server

> **The existing HDD is never formatted, repartitioned or written to by HomeCloud.** Unplug it while installing the OS. Back up its important data elsewhere if at all possible.

### 2.1 Install Ubuntu Server
1. Ubuntu Server 26.04 LTS **amd64** on the internal SSD (HDD unplugged). Hostname `hc-primary`, user `hcadmin`, enable OpenSSH and import your public key.
2. After first boot:
   ```bash
   sudo apt update && sudo apt full-upgrade -y
   sudo apt install -y ufw avahi-daemon libnss-mdns unattended-upgrades
   # Optional: key-only SSH (after `ssh-copy-id` works). Name it 10-…: sshd uses the FIRST value it
   # reads, and the installer's 50-cloud-init.conf may allow passwords.
   #   printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n' | sudo tee /etc/ssh/sshd_config.d/10-homecloud.conf
   #   sudo sshd -t && sudo systemctl restart ssh
   # Firewall: your LAN subnet (see `ip -4 a`). Add the rule, check it, then enable.
   sudo ufw default deny incoming && sudo ufw allow from <LAN-SUBNET> to any port 22,80,443 proto tcp
   sudo ufw show added && sudo ufw --force enable
   # Keep running with the lid closed
   sudo sed -i 's/^#\?HandleLidSwitch=.*/HandleLidSwitch=ignore/; s/^#\?HandleLidSwitchExternalPower=.*/HandleLidSwitchExternalPower=ignore/' /etc/systemd/logind.conf
   sudo systemctl restart systemd-logind
   ```
3. Set a BIOS battery charge limit if available; give the Dell a DHCP reservation on the router. Prefer Ethernet; use a powered USB hub for the HDD and phones.

### 2.2 Inspect and mount the HDD (read-only first)
```bash
lsblk -o NAME,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINTS      # note the filesystem (ext4 / ntfs / exfat) and UUID
sudo mkdir -p /mnt/hdd && sudo mount -o ro UUID=<uuid> /mnt/hdd && df -h /mnt/hdd
```
NTFS: if Windows wasn't shut down cleanly, fix it in Windows; never run `ntfsfix` blindly.

Decide where **new** uploaded files live:
- **Option A (recommended): SSD.** The HDD stays read-only forever. Managed data is limited by SSD free space.
- **Option B: HDD folder** `/mnt/hdd/homecloud/`. Uses HDD space; the host mount becomes read-write (the backend's view of existing data stays read-only). ext4 or NTFS only.

Permanent mount in `/etc/fstab` (option B: `rw` instead of `ro`). The backend runs as uid 10001; for NTFS/exFAT add `uid=0,gid=10001,dmask=0027,fmask=0137` so it can read:
```text
UUID=<uuid>  /mnt/hdd  <ext4|ntfs3|exfat>  ro,nofail,noatime,x-systemd.device-timeout=10  0  2
```
Make Docker wait for the disk:
```bash
sudo mkdir -p /etc/systemd/system/docker.service.d
printf '[Unit]\nRequiresMountsFor=/mnt/hdd\n' | sudo tee /etc/systemd/system/docker.service.d/hdd.conf
sudo systemctl daemon-reload
```
If the HDD is missing the backend refuses to start rather than silently using an empty folder. After replugging: `docker compose ... restart backend`.

### 2.3 Deploy
```bash
git clone <this repo> ~/homecloud && cd ~/homecloud
sudo bash deploy/scripts/install-docker.sh && newgrp docker
HC_HDD_HOST_PATH=/mnt/hdd HC_NODE_ALLOWED_NETWORKS=172.31.250.1/32 \
  bash deploy/scripts/gen-env.sh                 # creates deploy/.env (mode 600), prints the admin password once

# Option A
docker compose -f deploy/compose.yaml --env-file deploy/.env up -d --build

# Option B
sudo install -d -o 10001 -g 10001 -m 0700 /mnt/hdd/homecloud/spool
sudo install -d -m 0755 /mnt/hdd/homecloud/seaweedfs
printf 'HC_SEAWEED_HOST_DIR=/mnt/hdd/homecloud/seaweedfs\nHC_UPLOAD_SPOOL_HOST_DIR=/mnt/hdd/homecloud/spool\n' >> deploy/.env
docker compose -f deploy/compose.yaml -f deploy/compose.dell-hdd.yaml --env-file deploy/.env up -d --build
```
Open `http://<dell-ip>` (or `http://hc-primary.local`) and log in as `admin`.

**Important**
- **Never run `docker compose down -v`.** It deletes the volumes holding the database (and, in option A, every stored file). Don't change `POSTGRES_PASSWORD` after the first start.
- `HC_NODE_ALLOWED_NETWORKS=172.31.250.1/32` accepts only phones that come through the ADB bridge (section 3); it stops a registered node from pointing the server at other internal addresses.
- Then check it from your Mac: `python3 tests/e2e/smoke_prod.py --base http://<dell-ip> --no-upload` (asks for the admin password; read-only). Once a phone is connected, run it without `--no-upload`: it uploads one test file, checks the phone copy and removes it again.
- Database migrations run automatically when the backend starts.
- To update: `git pull` and rerun the same `docker compose ... up -d --build`.

---

## 3. Phones as storage nodes (USB + ADB)

Target phones: **Samsung Galaxy M31 (SM-M315F**, Exynos 9611, Android 12) and **vivo V25 5G (V2202**, Dimensity 900, Android 12 → 15), on **stock Android, debloated, no root**. vivo bootloaders can't be unlocked and Ubuntu Touch on the M31 is only an unofficial alpha, so both stay on Android. Each phone stays plugged into the Dell (powered USB hub). All HomeCloud traffic goes through the USB cable via ADB; the phones only need Wi-Fi once, to install Termux packages.

Security note: the ADB server on the Dell (localhost:5037) gives any local user a shell on the phones, and `adb reverse` exposes the Dell's port 80 to apps on the phone. Fine for a single-admin Dell and debloated phones with no other apps.

```
 phone  agent 127.0.0.1:8700  <── adb forward ──  Dell 127.0.0.1:18701 <── socat ── 172.31.250.1:8701 <── backend/worker
 phone  127.0.0.1:8080  ── adb reverse ──>  Dell :80 (Caddy)  ──> backend           (registration, heartbeats)
```
The Dell service `hc-adb-bridge` keeps these links alive and re-creates them within seconds after a replug or a phone reboot. (USB tethering is not used: Android 11+ picks a new random address range for it after reconnects.)

### 3.1 Install the ADB bridge on the Dell (once)
```bash
cd ~/homecloud && sudo bash deploy/adb-bridge/install-adb-bridge.sh
```
It installs `adb` and `socat`, creates the service user `hcadb`, the service `hc-adb-bridge`, the config `/etc/homecloud/phones.conf`, and a UFW rule that lets the containers reach the relays on the `hc-nodes` Docker bridge. Use `sudo -u hcadb adb ...` for manual ADB commands on the Dell (one ADB server, one authorised key).

### 3.2 Prepare each phone (one at a time)
1. **Back up** anything personal, then **factory reset**. Skip Google/Samsung account sign-in where possible. Then: **Screen lock = None** (Termux:Boot only starts the agent after the first unlock, so a locked phone that rebooted would stay offline), and turn off automatic system updates / scheduled auto-restart.
2. **Developer options:** Samsung: Settings → About phone → Software information → tap *Build number* 7 times. vivo: Settings → About phone → tap *Software version* 7 times. Then in Developer options: **USB debugging** on, **Disable adb authorization timeout** on (if present). On Android 14+ (the V25 after updates): also **Disable child process restrictions** on.
3. Plug the phone into the Dell, unlock it, tap **"Always allow from this computer"**, then on the Dell:
   ```bash
   sudo -u hcadb adb devices          # shows SERIAL  device
   ```
4. **Check and debloat** with `deploy/phones/prepare-phone.sh` (run on the Dell, from `~/homecloud`):
   ```bash
   deploy/phones/prepare-phone.sh SERIAL info               # model, Android version, battery, storage
   deploy/phones/prepare-phone.sh SERIAL save-packages      # full app list → file (send it for review to extend the lists)
   deploy/phones/prepare-phone.sh SERIAL debloat            # dry run: what would be removed
   deploy/phones/prepare-phone.sh SERIAL debloat --apply    # remove (falls back to "disable" where vivo refuses); writes a log
   deploy/phones/prepare-phone.sh SERIAL restore phone-SERIAL-debloat-<time>.log   # undo
   ```
   The lists (`deploy/phones/lists/`) are conservative: Google/third-party apps plus optional Samsung/vivo apps only; launcher, settings, phone, SMS, camera, Play services and vivo iManager are never touched. Removal is for the phone's user only (a factory reset or `restore` brings everything back). Install no other apps: node data lives on shared storage.
5. **Termux:** install **Termux** and **Termux:Boot** from F-Droid (not the Play Store), e.g. download the two APKs into `/tmp` on the Dell and `sudo -u hcadb adb -s SERIAL install /tmp/<file>.apk` (confirm on the phone screen if asked). Open Termux:Boot once. Connect Wi-Fi temporarily, then in Termux:
   ```sh
   pkg update && pkg upgrade && pkg install python nano
   termux-setup-storage
   ```
   Afterwards forget the Wi-Fi network (Settings → Wi-Fi) and leave mobile data off.
6. **Agent:** on the Dell, push the agent with a filled-in config (name, port and the enrollment token from `deploy/.env`, never printed):
   ```bash
   deploy/phones/push-agent.sh SERIAL hc-phone-m31 8701       # second phone: hc-phone-v25 8702
   ```
   Then in Termux: `sh /sdcard/Download/hc-setup/setup.sh`. It installs the agent in `~/hc-node-agent`, the config in `~/.config/hc-node-agent/agent.env` (mode 600) and the Termux:Boot script, then deletes the pushed copy. Re-run both to update the agent later.
7. **Register the phone on the Dell** with the same port:
   ```bash
   echo "SERIAL 8701" | sudo tee -a /etc/homecloud/phones.conf     # second phone: 8702 (ports 8701-8799, unique)
   journalctl -u hc-adb-bridge -f                                  # "reverse", "forward" and "relay" lines appear
   ```
   If the log says `unauthorized`, accept the prompt on the phone; `no permissions`, replug the cable; `not connected`, check the cable and that USB debugging is on.
8. **Test, then start on boot** (in Termux):
   ```sh
   cd ~/hc-node-agent && python -m hc_node_agent --env-file ~/.config/hc-node-agent/agent.env   # foreground test; Ctrl-C when the node shows online
   ~/.termux/boot/start-hc-node-agent.sh                       # start in the background (setup.sh installed it)
   ```
9. **Keep Android from killing it** (after Termux is installed), on the Dell:
   ```bash
   deploy/phones/prepare-phone.sh SERIAL background
   ```
   It turns off battery optimisation for Termux and Termux:Boot, allows background running, lifts Android 12/13's "phantom process" limit (Android 14+: it tells you to use the Developer option from step 2), and prints the remaining Samsung/vivo settings to tap: Samsung: remove Termux from Sleeping / Deep sleeping apps. vivo: Background power consumption → Allow, iManager → Auto-start on. Set a charge limit if offered (Samsung *Protect battery* 85%).

The phone appears on the dashboard's **Nodes** page; it is marked offline after ~30 s without heartbeats. Then run `tests/e2e/smoke_prod.py` (section 2.3). To update the agent: push the new `node-agent/`, replace `~/hc-node-agent`, and run `pkill -f hc_node_agent` (the boot script restarts it).

Ubuntu/Debian nodes (as in the rehearsal) use `node-agent/deploy/install-ubuntu.sh`:
```bash
sudo HC_NODE_NAME=hc-node1 HC_PRIMARY_URL=http://hc-primary.local ./deploy/install-ubuntu.sh --token-stdin <<<"$TOKEN"
```

---

## 4. Configuration

All server settings are `HC_*` environment variables in `deploy/.env` (secrets; created by `gen-env.sh`) and optionally `deploy/tuning.env` (non-secret tuning shared with the worker; see `deploy/tuning.env.example`). Both files are gitignored. Most useful:

| Variable | Default | Purpose |
|---|---|---|
| `HC_ADMIN_USERNAME` / `HC_ADMIN_PASSWORD` | `admin` / generated | First admin account (created when no users exist) |
| `HC_NODE_ENROLL_TOKEN` | generated | Shared secret phones use to register |
| `HC_HDD_HOST_PATH` | `/srv/hc-hdd-sim` | Host path of the HDD, mounted read-only |
| `HC_NODE_ALLOWED_NETWORKS` | empty | CIDRs node addresses must be in (Dell with ADB phones: `172.31.250.1/32`) |
| `HC_NODES_SUBNET` / `HC_NODES_GATEWAY` | `172.31.250.0/24` / `.1` | Docker network to the nodes; the gateway is where ADB relays listen. Change only on a clash with your LAN (and in `/etc/homecloud/adb-bridge.env`) |
| `HC_REPLICATION_TARGET` | `1` | Phone copies per file |
| `HC_MAX_UPLOAD_BYTES` | 2 GiB | Upload size limit |
| `HC_NODE_TIMEOUT_SECONDS` | `30` | Base node timeout; transfers and verification add time per MiB |
| `HC_ENABLE_API_DOCS` | `false` | Serve `/api/docs` |

The complete list, with defaults, is `Settings` in `backend/app/config.py` (server) and `Config` in `node-agent/hc_node_agent/config.py` (node agent); `node-agent/deploy/agent.env.example` documents the node settings.

## 5. Operations

- **Nightly database backup:** the database is the catalogue (names, folders, which phone holds which copy); without it the stored blobs are unnamed. Install once on the Dell:
  ```bash
  sudo bash deploy/scripts/install-backup-timer.sh
  sudo systemctl start hc-db-backup && sudo journalctl -u hc-db-backup -n 20 --no-pager   # test run
  ```
  Every night at ~03:00 (or at the next boot if the Dell was off) it writes `/var/backups/homecloud/homecloud-db-<UTC time>.sql.gz` (keeps 14) and copies it to each connected phone in `/sdcard/HomeCloud-db-backups` (keeps 7), so a copy survives the SSD. A missing phone only logs a warning. Check: `systemctl list-timers hc-db-backup.timer` and `sudo ls -l /var/backups/homecloud`. Also keep a copy of `deploy/.env` somewhere safe.
- **Restore the database** (replaces the current catalogue with the dump):
  ```bash
  cd ~/homecloud; DC="sudo docker compose -f deploy/compose.yaml --env-file deploy/.env"
  $DC stop backend worker
  sudo gunzip -c /var/backups/homecloud/homecloud-db-<time>.sql.gz | $DC exec -T postgres psql -q -v ON_ERROR_STOP=1 -U homecloud -d homecloud
  $DC start backend worker
  ```
  From a phone copy: `sudo -u hcadb adb -s SERIAL pull /sdcard/HomeCloud-db-backups/homecloud-db-<time>.sql.gz /tmp/` first. Files uploaded after the dump are not in it.
- **Logs:** `docker compose -f deploy/compose.yaml --env-file deploy/.env logs -f backend worker`.
- **Nodes:** *Revoke* on the Nodes page blocks a phone until an admin *Approves* it again.
- **Access:** LAN only, plain HTTP. Never port-forward on the router; use a VPN (Tailscale/WireGuard) for remote access.

## 6. Development and tests

```bash
backend/scripts/test.sh                  # backend tests (throwaway PostgreSQL in Docker)
backend/scripts/test.sh -m seaweed       # SeaweedFS integration tests
(cd backend && uv run ruff check .)
(cd node-agent && python3 -m unittest discover -s tests)
(cd frontend && npm ci && npm run lint && npx tsc --noEmit && npm run build)
python3 tests/e2e/run_e2e.py             # against the Multipass rehearsal
```

## Known limitations

No off-site backups of file contents yet (nightly database dumps go to the Dell and the phones), no monitoring or alerts, no HTTPS, a single admin account. The ADB bridge was rehearsed with SSH tunnels standing in for ADB; it has not yet run with real phones.
