# HomeCloud

A self-hosted home cloud for your home network. A Linux laptop (here: a Dell on Ubuntu Server) runs a web dashboard where you upload, browse, preview and download files, and browse an existing external hard disk **read-only**. Spare Android phones, plugged into the laptop over USB, keep an extra copy of every uploaded file.

```
 Browser ──HTTP──▶ Caddy :80 ──▶ frontend (Next.js dashboard)
                        └──/api──▶ backend (FastAPI) ──▶ PostgreSQL  (catalogue: names, folders, copies, users)
                                     │        └───────▶ SeaweedFS   (main copy of every uploaded file, on the SSD)
                                     │        └───────▶ /mnt/hdd    (existing hard disk, read-only)
                    worker ──────────┴──USB/ADB──▶ node agent on each phone (extra copies)
```

- Every upload is stored on the server's SSD and copied to the phones. The worker copies, verifies (SHA-256), repairs and deletes those copies. If the main copy is lost, downloads come from a phone.
- The existing hard disk is mounted read-only. HomeCloud never writes to it, and its files are **not** copied to the phones.
- Home network only: plain HTTP, no ports opened on the router.

| Path | What |
|---|---|
| `backend/` | API and replication worker (Python 3.13, FastAPI, SQLAlchemy, Alembic) |
| `frontend/` | Dashboard: Overview, Files, HDD, Nodes, Trash (Next.js) |
| `node-agent/` | Storage node agent (Python 3.11+, standard library only), Termux and systemd launchers |
| `deploy/` | Docker Compose stack, server scripts, `adb-bridge/` (USB link to the phones), `phones/` (phone prep) |
| `infra/multipass/` | Optional rehearsal on a Mac with three VMs |
| `tests/e2e/` | End-to-end tests against a running server |

**Contents:** [1. Server](#1-server-laptop) · [2. Phones](#2-phones-as-storage-nodes) · [3. Daily operations](#3-daily-operations) · [4. Troubleshooting](#4-troubleshooting) · [5. Configuration](#5-configuration) · [6. Rehearsal on a Mac](#6-optional-rehearsal-on-a-mac-multipass) · [7. Development](#7-development-and-tests)

---

## 1. Server (laptop)

> **The existing hard disk is never formatted, repartitioned or written to.** Keep it unplugged until step 1.4. Its files have no second copy unless you make one, so back up anything irreplaceable elsewhere.

**You need:** an x86-64 laptop with an SSD (~100 GB+ free for uploads), Ubuntu Server 26.04 LTS amd64 on a USB stick, your home Wi-Fi or Ethernet, and another computer for the browser. Commands below run on the laptop unless marked *(on your computer)*.

### 1.1 Install Ubuntu Server
Install on the internal SSD with **OpenSSH server** enabled. Then from your computer: `ssh <user>@<laptop-ip>`.

### 1.2 Fixed IP address
The phones' traffic and your bookmarks depend on a stable address. Either reserve one for the laptop in your router (DHCP reservation), or set it on the laptop:

```bash
ip -br addr                                   # interface name, e.g. wlp0s20f3 (Wi-Fi) or enp1s0 (Ethernet)
ip route | grep default                       # your router's address
echo 'network: {config: disabled}' | sudo tee /etc/cloud/cloud.cfg.d/99-disable-network-config.cfg
sudo nano /etc/netplan/50-cloud-init.yaml     # or the file listed in /etc/netplan/
```
Example for Wi-Fi (spaces only, no tabs; for Ethernet use `ethernets:` and drop `access-points`):
```yaml
network:
  version: 2
  renderer: networkd
  wifis:
    wlp0s20f3:
      dhcp4: false
      addresses: [192.168.1.200/24]
      routes:
        - to: default
          via: 192.168.1.254
      nameservers:
        addresses: [192.168.1.254, 1.1.1.1]
      access-points:
        "YOUR-WIFI-NAME":
          password: "YOUR-WIFI-PASSWORD"
```
```bash
sudo chmod 600 /etc/netplan/*.yaml
sudo netplan try        # applies, and reverts after 120 s unless you press Enter: ping the new IP first
```
Pick an address outside the router's DHCP pool. Run `netplan try` at the laptop's keyboard, since SSH drops while the address changes.

### 1.3 Base setup
```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y git ufw avahi-daemon libnss-mdns unattended-upgrades iw smartmontools

# Firewall: only your home network (your subnet from `ip -br addr`). Add the rule, check it, then enable.
sudo ufw default deny incoming && sudo ufw default allow outgoing
sudo ufw allow from 192.168.1.0/24 to any port 22,80,443 proto tcp
sudo ufw show added && sudo ufw --force enable

# Never sleep; keep running with the lid closed
sudo sed -i 's/^#\?HandleLidSwitch=.*/HandleLidSwitch=ignore/; s/^#\?HandleLidSwitchExternalPower=.*/HandleLidSwitchExternalPower=ignore/; s/^#\?HandleLidSwitchDocked=.*/HandleLidSwitchDocked=ignore/' /etc/systemd/logind.conf
sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
sudo systemctl restart systemd-logind
sudo timedatectl set-timezone Asia/Kolkata    # your time zone
```
**On Wi-Fi, turn off Wi-Fi power saving.** Otherwise the laptop answers slowly (150 ms+ instead of a few ms):
```bash
IF=wlp0s20f3   # your Wi-Fi interface
sudo tee /etc/systemd/system/wifi-powersave-off.service >/dev/null <<EOF
[Unit]
Description=Disable Wi-Fi power saving
After=sys-subsystem-net-devices-$IF.device
BindsTo=sys-subsystem-net-devices-$IF.device
[Service]
Type=oneshot
ExecStart=/usr/sbin/iw dev $IF set power_save off
[Install]
WantedBy=sys-subsystem-net-devices-$IF.device
EOF
sudo systemctl daemon-reload && sudo systemctl enable --now wifi-powersave-off.service
iw dev $IF get power_save                     # Power save: off
```
Optional:
- **SSH keys:** run `ssh-copy-id <user>@<laptop-ip>` *(on your computer)*. To go key-only, name the drop-in `10-…`: sshd uses the first value it reads, and the installer's `50-cloud-init.conf` may allow passwords. `printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\n' | sudo tee /etc/ssh/sshd_config.d/10-homecloud.conf && sudo sshd -t && sudo systemctl restart ssh`.
- **Battery:** set a charge limit in the BIOS ("Primarily AC use") if offered.

Reboot once (`sudo reboot`) and check that the IP, firewall (`sudo ufw status`) and Wi-Fi power saving survived.

### 1.4 Hard disk, read-only
Plug the disk in. Plugging in mounts nothing on Ubuntu Server.
```bash
lsblk -f                                      # find it, e.g. sda1, with its FSTYPE and UUID
sudo blkid /dev/sda1
sudo mkdir -p /mnt/hdd
sudo mount -o ro,noatime /dev/sda1 /mnt/hdd && ls /mnt/hdd && sudo umount /mnt/hdd   # look first
```
Make it permanent, read-only, by UUID (the `sdX` name can change), and `nofail` so the laptop still boots without it. Use `ntfs3` for NTFS, `exfat` for exFAT, or `ext4`:
```bash
echo 'UUID=<uuid>  /mnt/hdd  ntfs3  ro,noatime,nofail,x-systemd.device-timeout=10  0  0' | sudo tee -a /etc/fstab
sudo systemctl daemon-reload && sudo mount /mnt/hdd
findmnt -no OPTIONS /mnt/hdd | cut -d, -f1    # ro
```
Let Docker wait for the disk at boot, without refusing to start if it's missing:
```bash
sudo mkdir -p /etc/systemd/system/docker.service.d
printf '[Unit]\nWants=mnt-hdd.mount\nAfter=mnt-hdd.mount\n' | sudo tee /etc/systemd/system/docker.service.d/hdd.conf
sudo systemctl daemon-reload
```
- **NTFS "It is recommended to use chkdsk":** Windows didn't close the disk cleanly. Reading is fine. Never run Linux repair tools on it; use `chkdsk` on Windows if you want the flag cleared.
- **Disk health:** run `sudo smartctl -d sat -H /dev/sda`. Many USB enclosures block this; that's not a disk fault.

### 1.5 Install HomeCloud
```bash
git clone https://github.com/aprameya-rao/Home_Cloud.git ~/homecloud && cd ~/homecloud
sudo bash deploy/scripts/install-docker.sh    # then log out and back in so `docker` works without sudo
HC_HDD_HOST_PATH=/mnt/hdd HC_NODE_ALLOWED_NETWORKS=172.31.250.1/32 bash deploy/scripts/gen-env.sh
```
`gen-env.sh` creates `deploy/.env` (mode 600) with generated secrets, and prints the admin password once.

**To choose your own admin login, do it now, before the first start.** Edit `HC_ADMIN_USERNAME` and `HC_ADMIN_PASSWORD` in `deploy/.env`:
- the password needs at least 12 characters;
- avoid `$`, quotes, backslashes, `#` and spaces (letters, digits and `@ ! % & * - _ . +` are fine).

The account is created on the first start only. Changing these lines later has no effect.

```bash
docker compose -f deploy/compose.yaml --env-file deploy/.env up -d --build     # first build: ~5–10 min
docker compose -f deploy/compose.yaml --env-file deploy/.env ps                # all Up; backend, frontend, postgres (healthy)
```
Open `http://<laptop-ip>` (or `http://<hostname>.local`) and log in. Check from your computer (read-only; asks for the password):
```bash
python3 tests/e2e/smoke_prod.py --base http://<laptop-ip> --user <admin-username> --no-upload
```

> **Never run `docker compose down -v`.** It deletes the database and every uploaded file. Never change `POSTGRES_PASSWORD` after the first start. `stop`, `start`, `restart` and `up -d` are safe.

### 1.6 Nightly database backup
The database is the catalogue: names, folders, and which phone holds which copy. Without it, the stored files are unnamed pieces.
```bash
sudo bash deploy/scripts/install-backup-timer.sh
sudo systemctl start hc-db-backup && sudo journalctl -u hc-db-backup -n 10 --no-pager -o cat   # test run
```
Every night at ~03:00 (or at the next boot if the laptop was off), it writes `/var/backups/homecloud/homecloud-db-<UTC time>.sql.gz`, keeping 14. It also copies that file to every connected phone in `/sdcard/HomeCloud-db-backups`, keeping 7, so a copy survives the SSD. Keep a copy of `deploy/.env` somewhere safe too.

---

## 2. Phones as storage nodes

Any Android phone (8+) works on **stock Android, factory reset, debloated, no root**. Each phone stays plugged into the laptop; all HomeCloud traffic goes through the USB cable via ADB, and the phones stay offline. Tested with a Samsung Galaxy M31 (Android 12) and a vivo V25 5G (Android 15). Add as many phones as you have USB ports: each gets its own name and port.

```
 phone agent 127.0.0.1:8700 ◀── adb forward ── laptop 127.0.0.1:18701 ◀── socat ── 172.31.250.1:8701 ◀── backend/worker
 phone 127.0.0.1:8080 ── adb reverse ──▶ laptop :80 (Caddy) ──▶ backend                   (registration, heartbeats)
```
The laptop service `hc-adb-bridge` keeps these links up. It recognises phones by serial number, so after a replug, a different port or a phone reboot it reconnects within seconds. (USB tethering isn't used: Android 11+ changes its address range after reconnects.)

| Phone | Name | Port |
|---|---|---|
| 1st | `hc-phone-1` (e.g. `hc-phone-m31`) | `8701` |
| 2nd | `hc-phone-2` (e.g. `hc-phone-v25`) | `8702` |
| … | unique, lowercase | up to `8799`, unique |

> **Use short, good data cables** (≤1 m), straight into the laptop's ports or a **powered** hub (2.4 A per port). Every phone drop-out during the test install was a bad cable.

### 2.1 ADB bridge on the laptop (once)
```bash
cd ~/homecloud && sudo bash deploy/adb-bridge/install-adb-bridge.sh
systemctl is-active hc-adb-bridge             # active
```
It installs `adb` and `socat`, creates the service user `hcadb`, the service, `/etc/homecloud/phones.conf`, and a firewall rule for ports 8701–8799 on the `hc-nodes` Docker bridge. Always use `sudo -u hcadb adb …` for manual ADB commands, so there's one ADB server with one authorised key.

### 2.2 Prepare each phone (one at a time)
Set these once per phone:
```bash
S=<SERIAL>; NAME=hc-phone-1; PORT=8701         # from `sudo -u hcadb adb devices` in step 4
P=~/homecloud/deploy/phones/prepare-phone.sh
mkdir -p ~/phone-prep && cd ~/phone-prep       # logs land here (needed to undo a debloat)
```

1. **Factory reset** (back up first): Settings → Reset → Factory data reset (Samsung: General management → Reset; vivo: System management → Backup & reset → Erase all data). In setup, skip account sign-ins and say no to all extras.
2. **On the phone:**
   - **Screen lock = None.** After a reboot, Termux:Boot only starts once the phone is unlocked.
   - Automatic system updates and scheduled restarts off.
3. **Developer options:** tap *Build number* 7 times (Samsung: About phone → Software information; vivo: About phone → *Software version*). Then in Developer options:
   - **USB debugging** on;
   - **Disable adb authorization timeout** on, if present;
   - vivo: **Install via USB** on;
   - Android 14+: **Disable child process restrictions** on.
4. **Plug it in** and unlock it. Tick **Always allow from this computer** and tap Allow. `sudo -u hcadb adb devices` should show `SERIAL device`.
5. **Check and debloat:**
   ```bash
   $P $S info                    # model, Android version, battery, storage
   $P $S save-packages           # full app list → file, to review for more bloat
   $P $S debloat                 # dry run: what would be removed
   $P $S debloat --apply         # remove for the phone's user; falls back to "disable"; writes a log
   $P $S restore phone-$S-debloat-<time>.log    # undo, if ever needed
   ```
   The lists in `deploy/phones/lists/` (`common.txt`, plus `samsung.txt`, `vivo.txt`, or a new `<manufacturer>.txt`) are conservative: Google and third-party apps, plus optional vendor apps. Launcher, settings, phone, SMS, camera, Play services, Chrome/WebView and vendor power managers are never touched. Some vendor apps are protected and show `FAILED`, which is harmless.
6. **Termux and Termux:Boot**, from F-Droid (not the Play Store):
   ```bash
   mkdir -p /tmp/apk && cd /tmp/apk
   for p in com.termux com.termux.boot; do
     v=$(curl -s https://f-droid.org/api/v1/packages/$p | python3 -c 'import sys,json;print(json.load(sys.stdin)["suggestedVersionCode"])')
     curl -fL -o $p.apk "https://f-droid.org/repo/${p}_$v.apk"
   done
   sudo -u hcadb adb -s $S install com.termux.apk && sudo -u hcadb adb -s $S install com.termux.boot.apk && cd ~/phone-prep && rm -rf /tmp/apk
   ```
   Confirm the install prompts on the phone (Play Protect: *Install anyway*). If it hangs on "Performing Streamed Install", look at the phone. If the phone drops off USB, change the cable.
7. **On the phone:** open **Termux:Boot** once. Turn Wi-Fi on temporarily, open **Termux**, and run:
   ```sh
   pkg update && pkg upgrade -y && pkg install -y python     # config-file questions: answer Y
   termux-setup-storage                                      # tap Allow
   ```
8. **Install the agent** with a filled-in config. The enrollment token is read from `deploy/.env` and never printed:
   ```bash
   ~/homecloud/deploy/phones/push-agent.sh $S $NAME $PORT
   echo "$S $PORT" | sudo tee -a /etc/homecloud/phones.conf
   sleep 10; journalctl -u hc-adb-bridge -n 6 --no-pager      # reverse / forward / relay lines for $S
   ```
   In Termux: `sh /sdcard/Download/hc-setup/setup.sh`. Then test in the foreground:
   ```sh
   cd ~/hc-node-agent && python -m hc_node_agent --env-file ~/.config/hc-node-agent/agent.env
   ```
   The phone appears **Online** on the dashboard's Nodes page within ~30 s. Stop the test with Ctrl+C, then start it in the background: `~/.termux/boot/start-hc-node-agent.sh` (a "wake lock held" notification appears).
9. **Keep Android from killing it:**
   ```bash
   $P $S background
   ```
   This turns off battery optimisation, allows background running, and lifts Android 12/13's phantom-process limit. Then tap what it prints on the phone:
   - **Samsung:** Battery → Background usage limits: Termux and Termux:Boot not in *Sleeping* / *Deep sleeping*; *Put unused apps to sleep* off; *Protect battery* (85 %) on.
   - **vivo:** Battery → Background power consumption → Allow for both; iManager → Auto-start on for both; lock Termux in recent apps.
   - **Android 14+:** check that `sudo -u hcadb adb -s $S shell settings get global settings_enable_monitor_phantom_procs` prints `false`.
10. **Go offline and test:**
    - On the phone, forget the Wi-Fi network and switch Wi-Fi and mobile data off.
    - Reboot from the laptop: `sudo -u hcadb adb -s $S reboot`. Don't touch the phone; it must come back **Online** by itself within ~2 min.
    - From your computer: `python3 tests/e2e/smoke_prod.py --base http://<laptop-ip> --user <admin-username>`. It uploads a test file, waits for a verified phone copy, checks the download and removes the file again.

Repeat for the next phone with the next name and port. **To update the agent later:** `git pull`, re-run `push-agent.sh` with the same name and port, then `sh /sdcard/Download/hc-setup/setup.sh` in Termux.

**Security note:** the ADB server on the laptop gives any local user a shell on the phones, and `adb reverse` exposes the laptop's port 80 to apps on the phone. That's fine for a single-admin laptop and phones with no other apps installed.

---

## 3. Daily operations

All `docker compose` commands below run in `~/homecloud`. Here `DC` is short for `docker compose -f deploy/compose.yaml --env-file deploy/.env`.

| Task | Command |
|---|---|
| Status | `$DC ps` · Nodes page · `sudo -u hcadb adb devices` |
| Logs | `$DC logs -f --tail 50 backend worker` · `journalctl -u hc-adb-bridge -f` · `sudo journalctl -u hc-db-backup -o cat` |
| Update HomeCloud | `git pull && $DC up -d --build` (migrations run automatically) |
| Restart | `$DC restart` (or one service: `$DC restart backend`) |
| Unplug the hard disk | `sudo umount /mnt/hdd` first (if busy: `$DC stop backend`, umount, then `$DC start backend` later) |
| Hard disk plugged back in | `sudo umount -l /mnt/hdd` if a stale mount remains, then `sudo mount /mnt/hdd && $DC restart backend` |
| Check USB drop-outs | `sudo dmesg \| grep -c "USB disconnect"`. A count that climbs untouched means a bad cable or port. |
| Revoke a phone | *Revoke* on the Nodes page; *Approve* lets it re-register |
| Next backup | `systemctl list-timers hc-db-backup.timer` |

**Restore the database** (replaces the current catalogue with a backup; files uploaded after it aren't in it):
```bash
DC="docker compose -f deploy/compose.yaml --env-file deploy/.env"
$DC stop backend worker
sudo gunzip -c /var/backups/homecloud/homecloud-db-<time>.sql.gz | $DC exec -T postgres psql -q -v ON_ERROR_STOP=1 -U homecloud -d homecloud
$DC start backend worker
```
From a phone copy, first run `sudo -u hcadb adb -s <SERIAL> pull /sdcard/HomeCloud-db-backups/homecloud-db-<time>.sql.gz /tmp/`.

**Remote access:** never port-forward on the router. Use a VPN such as Tailscale or WireGuard.

---

## 4. Troubleshooting

| Symptom | Fix |
|---|---|
| `permission denied … docker.sock` | Log out and back in after `install-docker.sh`, or prefix `sudo` |
| Login fails in `smoke_prod.py` | Pass `--user <admin-username>`; the default is `admin` |
| HDD page empty | `findmnt /mnt/hdd`; if not mounted: `sudo mount /mnt/hdd && $DC restart backend` |
| Phone **Offline** | Check the cable first; then `sudo -u hcadb adb devices`. Bridge log states: `not connected` → cable/port, or the phone is set to "charge only" (choose *File transfer*); `unauthorized` → unlock and Allow; `no permissions` → replug |
| Phone `device` but still offline | On the phone: is the "wake lock held" notification there? If not, run `~/.termux/boot/start-hc-node-agent.sh` in Termux; log: `~/.local/state/homecloud-node/agent.log` |
| Phone offline after a reboot | Screen lock must be None; open Termux:Boot once; recheck step 2.2.9 |
| `dmesg` shows no new device after plugging a phone in | Physical: cable, port, or a charge-only cable |
| Termux `pkg upgrade` sits at a `?` prompt | It's waiting for an answer: type `Y` and Enter |
| A backup reached fewer phones than expected | `sudo journalctl -u hc-db-backup -o cat` names each skipped phone and why |
| Slow dashboard over Wi-Fi | `iw dev <if> get power_save` must say `off` (step 1.3) |

---

## 5. Configuration

Server settings are `HC_*` variables in `deploy/.env` (secrets, created by `gen-env.sh`), plus an optional `deploy/tuning.env` for non-secret tuning shared with the worker (see `deploy/tuning.env.example`). Both are gitignored.

| Variable | Default | Purpose |
|---|---|---|
| `HC_ADMIN_USERNAME` / `HC_ADMIN_PASSWORD` | `admin` / generated | First admin account (created only when no users exist) |
| `HC_NODE_ENROLL_TOKEN` | generated | Shared secret phones use to register |
| `HC_HDD_HOST_PATH` | `/srv/hc-hdd-sim` | Host path of the hard disk, mounted read-only (`/mnt/hdd`) |
| `HC_NODE_ALLOWED_NETWORKS` | empty | Addresses nodes may use. With ADB phones: `172.31.250.1/32` |
| `HC_NODES_SUBNET` / `HC_NODES_GATEWAY` | `172.31.250.0/24` / `.1` | Docker network to the nodes; ADB relays listen on the gateway. Change only on a clash with your LAN (also in `/etc/homecloud/adb-bridge.env`) |
| `HC_REPLICATION_TARGET` | `1` | Phone copies per file |
| `HC_MAX_UPLOAD_BYTES` | 2 GiB | Upload size limit |
| `HC_HDD_HIDDEN` | system folders | Hard-disk root entries hidden from the dashboard |
| `HC_ENABLE_API_DOCS` | `false` | Serve `/api/docs` |

Phone agent settings (`~/.config/hc-node-agent/agent.env`, written by `push-agent.sh` from `node-agent/deploy/termux/agent.env.phone`): name, enrollment token, port, `HC_NODE_QUOTA_BYTES` (default 80G; lower it on phones with less storage) and `HC_NODE_RESERVE_BYTES` (2G). Full lists: `backend/app/config.py` and `node-agent/hc_node_agent/config.py`.

---

## 6. Optional: rehearsal on a Mac (Multipass)

Three Ubuntu VMs: `hc-primary` (the server) and `hc-node1` / `hc-node2` (simulated phones on the network instead of USB). Use this to try changes before deploying them to the laptop.

**Needs:** an Apple Silicon Mac with ~8 GB RAM and ~100 GB free, [Multipass](https://canonical.com/multipass), `jq`, `rsync`, Python 3.11+.
```bash
ssh-keygen -t ed25519 -f ~/.ssh/homecloud_ed25519 -C homecloud-dev
multipass launch 26.04 --name hc-probe && multipass info hc-probe | grep IPv4 && multipass delete --purge hc-probe
cp infra/multipass/vars.env.example infra/multipass/vars.env   # set HC_VM_SUBNET from the probe's IPv4, e.g. 192.168.252.0/24
infra/multipass/render.sh

source infra/multipass/vars.env
multipass launch "$HC_IMAGE" --name hc-primary --cpus "$HC_PRIMARY_CPUS" --memory "$HC_PRIMARY_MEMORY" \
  --disk "$HC_PRIMARY_DISK" --cloud-init infra/multipass/rendered/hc-primary.yaml --timeout 900
for n in hc-node1 hc-node2; do
  multipass launch "$HC_IMAGE" --name "$n" --cpus "$HC_NODE_CPUS" --memory "$HC_NODE_MEMORY" \
    --disk "$HC_NODE_DISK" --cloud-init "infra/multipass/rendered/$n.yaml" --timeout 900
done
infra/multipass/ssh-config.sh                                  # re-run if the VM IPs change

S="ssh -F infra/multipass/rendered/ssh_config hc-primary"
rsync -az -e "ssh -F infra/multipass/rendered/ssh_config" deploy hc-primary:homecloud/
$S 'sudo bash ~/homecloud/deploy/scripts/install-docker.sh'
$S 'sudo mkdir -p /srv/hc-hdd-sim/Documents && echo hello | sudo tee /srv/hc-hdd-sim/Documents/notes.txt'
deploy/scripts/deploy-dev.sh          # sync, create .env (prints the admin password once), build, start
deploy/scripts/deploy-nodes-dev.sh    # node agents on hc-node1/2
python3 tests/e2e/run_e2e.py          # 51 end-to-end checks
```
Dashboard: `http://<hc-primary-ip>`. Re-run the two deploy scripts after changes. A wrong `HC_VM_SUBNET` locks you out of the VMs (the firewall only allows that subnet). Don't run other hypervisors at the same time.

---

## 7. Development and tests

```bash
backend/scripts/test.sh                  # backend tests (throwaway PostgreSQL in Docker)
backend/scripts/test.sh -m seaweed       # SeaweedFS integration tests
(cd backend && uv run ruff check .)
(cd node-agent && python3 -m unittest discover -s tests)
(cd frontend && npm ci && npm run lint && npm run typecheck && npm run build)
python3 tests/e2e/run_e2e.py             # against the Multipass rehearsal
python3 tests/e2e/smoke_prod.py --base http://<laptop-ip> --user <admin>   # safe on the real server
```

**Limitations:**
- Plain HTTP and a single admin account.
- No monitoring or alerts.
- File contents have no off-site backup: their copies are the laptop's SSD and the phones.
- The existing hard disk's files have no second copy at all.
