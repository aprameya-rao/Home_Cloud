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
| `deploy/` | Docker Compose stack (Caddy, frontend, backend, worker, PostgreSQL, SeaweedFS) and scripts |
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
   printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n' | sudo tee /etc/ssh/sshd_config.d/60-homecloud.conf
   sudo systemctl restart ssh
   # Firewall: your LAN subnet (see `ip -4 a`). && = never enable if the allow rule failed.
   sudo ufw default deny incoming && sudo ufw allow from <LAN-SUBNET> to any port 22,80,443 proto tcp && sudo ufw --force enable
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
HC_HDD_HOST_PATH=/mnt/hdd HC_NODE_ALLOWED_NETWORKS=<phone USB subnets, e.g. 192.168.42.0/24> \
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
- `HC_NODE_ALLOWED_NETWORKS` must list the phones' subnets: it stops a registered node from pointing the server at other internal addresses.
- Database migrations run automatically when the backend starts.
- To update: `git pull` and rerun the same `docker compose ... up -d --build`.

---

## 3. Phones as storage nodes (Android + Termux)

Tested target: Samsung Galaxy M31 and vivo V50, on **stock Android, debloated, no root** (the V50's bootloader can't be unlocked; Ubuntu Touch on the M31 is an unofficial alpha).

1. **Prepare:** back up the phone → factory reset → enable USB debugging → remove vendor bloatware over ADB (`adb shell pm uninstall --user 0 <package>`; reversible with `cmd package install-existing <package>`). Install **no other apps**: node data lives on shared storage.
2. **Termux:** install Termux and Termux:Boot from F-Droid (not the Play Store), open Termux:Boot once, then:
   ```sh
   pkg update && pkg upgrade && pkg install python
   termux-setup-storage
   ```
3. **Agent:** copy `node-agent/` to `~/hc-node-agent` on the phone (e.g. `adb push node-agent /sdcard/Download/` then `cp -r /sdcard/Download/node-agent ~/hc-node-agent`). Create `~/.config/hc-node-agent/agent.env` (mode 600) from `node-agent/deploy/agent.env.example`:
   ```
   HC_NODE_NAME=hc-phone-m31
   HC_PRIMARY_URL=http://<dell address on the USB link>
   HC_NODE_ENROLL_TOKEN=<HC_NODE_ENROLL_TOKEN from deploy/.env on the Dell>
   HC_NODE_DATA_DIR=/sdcard/HomeCloud
   HC_NODE_STATE_FILE=/data/data/com.termux/files/home/.local/state/homecloud-node/state.json
   HC_NODE_QUOTA_BYTES=80G
   HC_NODE_RESERVE_BYTES=2G
   HC_NODE_LISTEN=<phone address on the USB link>:8700    # never 0.0.0.0 on a phone (refused)
   ```
4. **Transport: USB tethering.** Turn on USB tethering on the phone. The Dell gets a `usb0`-style interface; `ip route | grep usb0` on the Dell shows the phone's address (the gateway). Keep mobile data off. Re-enable tethering after a phone reboot.
5. **Test, then start on boot:**
   ```sh
   cd ~/hc-node-agent && python -m hc_node_agent --env-file ~/.config/hc-node-agent/agent.env   # foreground test
   mkdir -p ~/.termux/boot && cp ~/hc-node-agent/deploy/termux/start-hc-node-agent.sh ~/.termux/boot/
   chmod 700 ~/.termux/boot/start-hc-node-agent.sh
   ```
6. **Keep Android from killing it:** battery → Unrestricted for Termux and Termux:Boot. Samsung: remove Termux from sleeping apps. vivo: allow background power use and Auto-start. Set a charge limit (Samsung "Protect battery").

The node appears on the dashboard's **Nodes** page once registered; it is marked offline after ~30 s without heartbeats. Set up one phone first, then the second. To update the agent, replace `~/hc-node-agent` and run `pkill -f hc_node_agent` (the boot script restarts it).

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
| `HC_NODE_ALLOWED_NETWORKS` | empty | CIDRs node addresses must be in (set it in production) |
| `HC_REPLICATION_TARGET` | `1` | Phone copies per file |
| `HC_MAX_UPLOAD_BYTES` | 2 GiB | Upload size limit |
| `HC_NODE_TIMEOUT_SECONDS` | `30` | Base node timeout; transfers and verification add time per MiB |
| `HC_ENABLE_API_DOCS` | `false` | Serve `/api/docs` |

The complete list, with defaults, is `Settings` in `backend/app/config.py` (server) and `Config` in `node-agent/hc_node_agent/config.py` (node agent); `node-agent/deploy/agent.env.example` documents the node settings.

## 5. Operations

- **Database backup:** `deploy/scripts/backup-db.sh [dir]` writes a compressed `pg_dump` (keeps 14). Schedule it with cron and copy `deploy/.env` somewhere safe.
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

No off-site backups yet (only local database dumps), no monitoring or alerts, no HTTPS, a single admin account, and the phone (Termux) setup has not yet been run on real hardware.
