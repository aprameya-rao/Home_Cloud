# Dell Deployment Guide (Phase 10 + 13)

**Status:** Draft runbook, not yet executed. It reproduces the tested Multipass deployment on the real Dell, with the real 1 TB HDD.
**Rule:** nothing here formats, repartitions or writes into the HDD's existing data. Every step that touches the disk is read-only until step 4, and the owner must confirm before then.

## 0. Before you start
- The Multipass rehearsal passes `tests/e2e/run_e2e.py`.
- The HDD's important data is backed up somewhere else if at all possible. A single disk is a single point of failure, with or without HomeCloud.
- Ethernet cable to the router if possible; a powered USB hub for the HDD and phones.

## 1. Install Ubuntu Server on the Dell
1. Ubuntu Server 26.04 LTS **amd64** (check the CPU: almost certainly x86-64) on the **internal SSD only**. **Unplug the HDD during installation** so the installer cannot touch it.
2. During install: hostname `hc-primary`, user `hcadmin`, enable OpenSSH, import your public key (`~/.ssh/homecloud_ed25519.pub`).
3. After first boot:
   ```bash
   sudo apt update && sudo apt full-upgrade -y
   sudo apt install -y ufw avahi-daemon libnss-mdns unattended-upgrades
   # SSH: key-only (same as cloud-init)
   printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n' | sudo tee /etc/ssh/sshd_config.d/60-homecloud.conf
   sudo systemctl restart ssh
   # Firewall: LAN subnet, e.g. 192.168.1.0/24 (check yours with `ip -4 a`)
   sudo ufw default deny incoming && sudo ufw allow from <LAN-SUBNET> to any port 22,80,443 proto tcp && sudo ufw --force enable   # && : never enable if the allow rule failed
   # Keep running with the lid closed
   sudo sed -i 's/^#\?HandleLidSwitch=.*/HandleLidSwitch=ignore/; s/^#\?HandleLidSwitchExternalPower=.*/HandleLidSwitchExternalPower=ignore/' /etc/systemd/logind.conf
   sudo systemctl restart systemd-logind
   ```
4. Set a BIOS battery charge limit if the Dell supports it ("Primarily AC use" / custom 50–80 %).
5. Router: give the Dell a DHCP reservation so `http://<dell-ip>` stays stable (`http://hc-primary.local` also works on most devices).

## 2. Inspect the HDD (read-only, Phase 10)
Plug in the HDD. **Do not mount it yet** (some desktop setups auto-mount; Server does not).
```bash
lsblk -o NAME,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINTS
sudo blkid
```
Record the filesystem type in `docs/operations/hdd-inventory.md` (create it):
- **ext4**: best case; full Linux permissions.
- **NTFS**: supported by the kernel `ntfs3` driver. Mount read-only first. If Windows wasn't shut down cleanly ("dirty" volume), fix it in Windows; **never** run `ntfsfix` blindly.
- **exFAT**: supported; no Unix permissions.

Mount **read-only** and look around:
```bash
sudo mkdir -p /mnt/hdd
sudo mount -o ro UUID=<uuid> /mnt/hdd
df -h /mnt/hdd; sudo du -sh /mnt/hdd/* 2>/dev/null | sort -h | tail
```

## 3. Decide where new managed data goes (owner decision)
| Option | Effect |
|---|---|
| **A. SSD** (`HC_SEAWEED_DATA=seaweed_data` named volume) | HDD stays strictly read-only forever. Managed data is limited by SSD free space (~350 GB). Simplest and safest. |
| **B. HDD folder** (`/mnt/hdd/homecloud/seaweedfs`) | Uses the HDD's free space. The HDD must then be mounted **read-write** on the host. The container's view of the existing data stays read-only (`/hdd:ro`), but the host mount is writable. Requires ext4 or NTFS (avoid exFAT for SeaweedFS). |

Recommendation: start with **A**; move to **B** only when the SSD fills, after the filesystem check above.

## 4. Permanent mount (after the owner confirms)
`/etc/fstab` (option A: read-only; option B: replace `ro` with `rw`):
```text
UUID=<uuid>  /mnt/hdd  <ext4|ntfs3|exfat>  ro,nofail,noatime,x-systemd.device-timeout=10  0  2
```
`nofail` lets the Dell boot without the HDD.

**Make Docker wait for the HDD** (otherwise containers can start before the disk is mounted):
```bash
sudo mkdir -p /etc/systemd/system/docker.service.d
printf '[Unit]\nRequiresMountsFor=/mnt/hdd\n' | sudo tee /etc/systemd/system/docker.service.d/hdd.conf
sudo systemctl daemon-reload
```
The compose file never auto-creates the HDD bind paths (`create_host_path: false`). If the HDD is missing, the backend (and, with option B, SeaweedFS) **refuses to start** instead of silently using an empty directory on the SSD. After unplugging and replugging the HDD, run `docker compose ... restart backend`.

## 5. Deploy HomeCloud
```bash
# from the Mac, once: copy code (or git clone on the Dell)
rsync -az --exclude node_modules --exclude .next --exclude .venv backend frontend node-agent deploy hcadmin@<dell-ip>:homecloud/
# on the Dell
cd ~/homecloud
sudo bash deploy/scripts/install-docker.sh && newgrp docker
HC_HDD_HOST_PATH=/mnt/hdd HC_NODE_ALLOWED_NETWORKS=<usb/lan subnets> bash deploy/scripts/gen-env.sh   # prints the admin password once
# Option A (managed data on the SSD, named volumes):
docker compose -f deploy/compose.yaml --env-file deploy/.env up -d --build
# Option B (managed data on the HDD): create the dirs once, then add the override
sudo install -d -o 10001 -g 10001 -m 0700 /mnt/hdd/homecloud/spool
sudo install -d -m 0755 /mnt/hdd/homecloud/seaweedfs
echo 'HC_SEAWEED_HOST_DIR=/mnt/hdd/homecloud/seaweedfs' >> deploy/.env
echo 'HC_UPLOAD_SPOOL_HOST_DIR=/mnt/hdd/homecloud/spool' >> deploy/.env
docker compose -f deploy/compose.yaml -f deploy/compose.dell-hdd.yaml --env-file deploy/.env up -d --build
```
- Images are **built on the Dell**, so they are native amd64. The pinned SeaweedFS, Caddy and Postgres digests are multi-arch indexes, so they work unchanged.
- **Never run `docker compose down -v`.** It deletes the named volumes holding the database (and, in option A, every primary copy). Do not change `POSTGRES_PASSWORD` after the first start.
- HDD permissions: the backend runs as uid 10001. If the existing data isn't world-readable, mount with options that grant read access (ext4: check modes; NTFS/exFAT: `uid=0,gid=10001,dmask=0027,fmask=0137`).
- The HDD's top-level `homecloud/` folder (HomeCloud's own store), `lost+found`, `$RECYCLE.BIN` and `System Volume Information` are hidden from the HDD browser (`HC_HDD_HIDDEN`).
- Large uploads are spooled in the backend's `/spool` before storing: a Docker volume on the SSD (option A) or `/mnt/hdd/homecloud/spool` (option B). Keep free space larger than the biggest upload.
- Set `HC_NODE_ALLOWED_NETWORKS` to the phones' USB-tethering subnets (required in production: it stops registered nodes from pointing the server at other internal addresses).
- Optional non-secret tuning (node timeouts, worker intervals) goes in `deploy/tuning.env` (see `tuning.env.example`); both backend and worker read it.
- Then run `tests/e2e/run_e2e.py --base http://<dell-ip>` from the Mac, after adapting its SSH-based steps or skipping them.

## 6. Phones (Phase 12)
Follow ADR-0003 and `node-agent/deploy/termux/README.md`: back up → factory reset → ADB debloat → Termux + node agent (`HC_NODE_DATA_DIR=/sdcard/HomeCloud`) → USB tethering → the agent registers with `http://<dell-usb-ip>`. One phone first, then the second.

## 7. After deployment
- Change nothing on the HDD by hand inside `/mnt/hdd/homecloud/` (option B).
- Back up `deploy/.env` and the database: `deploy/scripts/backup-db.sh` (daily via cron; keeps 14 dumps). Off-box copies with Restic come in Phase 8.
- LAN-only. No router port forwarding. Remote access later via Tailscale/WireGuard.
