# Phase 0 — Network Setup and Verification Runbook

**Status:** As built and validated on 2026-11-25.
**Scope:** MacBook + VirtualBox NAT Network. No Dell, phone, or external HDD changes.
**Related:** `03-network-topology.md`, `05-phase-0-validation.md`, `infra/virtualbox/README.md`.

## As-built summary

| Item | Value |
|---|---|
| Host | Apple M5 MacBook, 16 GB RAM, macOS 27, VirtualBox 7.2.22 |
| VirtualBox VMs | `Server`, `MobileNode1`, `MobileNode2` |
| NAT Network | `hc-natnet` |
| IPv4 subnet | `172.30.40.0/24` |
| Gateway | `172.30.40.1` |
| DHCP server | Enabled on `hc-natnet`; all three VMs use static addresses |
| IPv6 | Disabled |
| Adapter | Adapter 1 only: NAT Network `hc-natnet` |
| Host access | Loopback port forwards bound to `127.0.0.1` |
| LAN access | Not available; deferred to Phase 13 |

> The planned VM names in other documents are `HomeCloud-Primary`, `HomeCloud-Node1`, and `HomeCloud-Node2`. The current environment uses `Server`, `MobileNode1`, and `MobileNode2`. Use the current names in VirtualBox commands, or rename the VMs later.

## Address plan

| Role | VirtualBox name | Hostname (planned) | `hc-natnet` address | Mac access |
|---|---|---|---|---|
| Primary | `Server` | `hc-primary` | `172.30.40.10/24` | `ssh -p 2222`; `http://127.0.0.1:8080`; `https://127.0.0.1:8443` |
| Node 1 | `MobileNode1` | `hc-node1` | `172.30.40.11/24` | `ssh -p 2223` |
| Node 2 | `MobileNode2` | `hc-node2` | `172.30.40.12/24` | `ssh -p 2234` |

Node 2 uses host port **2234** as built. The earlier plan used 2224. Keep 2234 or change the rule and every reference together.

## VirtualBox adapter state

| VM | Adapter | Attached to | Adapter type | Cable |
|---|---|---|---|---|
| `Server` | 1 | NAT Network `hc-natnet` | `82540EM` | Connected |
| `MobileNode1` | 1 | NAT Network `hc-natnet` | `virtio` | Connected |
| `MobileNode2` | 1 | NAT Network `hc-natnet` | `82540EM` | Connected |

No host-only adapter is required. Do not add a second NIC unless you deliberately switch to the optional host-only topology.

## Port forwarding

| Rule | Protocol | Host address | Guest address | Purpose |
|---|---|---|---|---|
| `ssh-server` | TCP | `127.0.0.1:2222` | `172.30.40.10:22` | Server SSH |
| `http-server` | TCP | `127.0.0.1:8080` | `172.30.40.10:80` | Dashboard HTTP |
| `https-server` | TCP | `127.0.0.1:8443` | `172.30.40.10:443` | Dashboard HTTPS |
| `ssh-node1` | TCP | `127.0.0.1:2223` | `172.30.40.11:22` | Node 1 SSH |
| `ssh-node2` | TCP | `127.0.0.1:2234` | `172.30.40.12:22` | Node 2 SSH |

All forwards are bound to loopback. Do not change them to `0.0.0.0` unless you deliberately want LAN exposure.

## Reproduce the setup

### 1. Create or verify the NAT Network

```bash
VBoxManage natnetwork add \
  --netname "hc-natnet" \
  --network "172.30.40.0/24" \
  --enable \
  --dhcp on \
  --ipv6 off
```

If `hc-natnet` already exists:

```bash
VBoxManage natnetwork modify \
  --netname "hc-natnet" \
  --network "172.30.40.0/24" \
  --enable \
  --dhcp on \
  --ipv6 off
```

Verify:

```bash
VBoxManage list --long natnets
```

Expected:

- `Name: hc-natnet`
- `Enabled: Yes`
- `Network: 172.30.40.0/24`
- `Gateway: 172.30.40.1`
- `IPv6: No`
- The five port-forward rules in the table above.

The DHCP server is currently enabled, but all three VMs are static. Once no VM uses DHCP, it can be disabled to avoid duplicate leases:

```bash
VBoxManage natnetwork modify \
  --netname "hc-natnet" \
  --network "172.30.40.0/24" \
  --dhcp off
```

### 2. Attach existing VMs

Power off each VM first. Then:

```bash
VBoxManage modifyvm "Server" \
  --nic1 natnetwork \
  --nat-network1 "hc-natnet" \
  --nic-type1 82540EM \
  --cableconnected1 on

VBoxManage modifyvm "MobileNode1" \
  --nic1 natnetwork \
  --nat-network1 "hc-natnet" \
  --nic-type1 virtio \
  --cableconnected1 on

VBoxManage modifyvm "MobileNode2" \
  --nic1 natnetwork \
  --nat-network1 "hc-natnet" \
  --nic-type1 82540EM \
  --cableconnected1 on
```

Verify each adapter:

```bash
VBoxManage showvminfo "Server" --machinereadable | grep -E 'nic1|nat-network1|nic-type1|cableconnected1'
VBoxManage showvminfo "MobileNode1" --machinereadable | grep -E 'nic1|nat-network1|nic-type1|cableconnected1'
VBoxManage showvminfo "MobileNode2" --machinereadable | grep -E 'nic1|nat-network1|nic-type1|cableconnected1'
```

### 3. Configure static netplan addresses

Confirm the interface name on each VM:

```bash
ip -br link
```

Edit the existing netplan file, usually `/etc/netplan/50-cloud-init.yaml`. Do not add a second file that also configures the same interface.

Server example:

```yaml
network:
  version: 2
  ethernets:
    enp0s3:
      dhcp4: false
      addresses: [172.30.40.10/24]
      routes:
        - to: default
          via: 172.30.40.1
      nameservers:
        addresses: [1.1.1.1, 8.8.8.8]
```

Use the same pattern with:

- Node 1: `172.30.40.11/24`
- Node 2: `172.30.40.12/24`

Apply safely:

```bash
sudo netplan try
sudo netplan apply
```

### 4. Add the port forwards

```bash
VBoxManage natnetwork modify --netname "hc-natnet" \
  --port-forward-4 "ssh-server:tcp:127.0.0.1:2222:[172.30.40.10]:22" \
  --port-forward-4 "http-server:tcp:127.0.0.1:8080:[172.30.40.10]:80" \
  --port-forward-4 "https-server:tcp:127.0.0.1:8443:[172.30.40.10]:443" \
  --port-forward-4 "ssh-node1:tcp:127.0.0.1:2223:[172.30.40.11]:22" \
  --port-forward-4 "ssh-node2:tcp:127.0.0.1:2234:[172.30.40.12]:22"
```

Verify:

```bash
VBoxManage list --long natnets
```

## Verification commands

### On each VM

```bash
ip -br a
ip -4 route
cat /etc/resolv.conf
```

Expected:

- Server: `172.30.40.10/24`
- Node 1: `172.30.40.11/24`
- Node 2: `172.30.40.12/24`
- Default route via `172.30.40.1`
- DNS servers reachable

### Server to nodes

```bash
ping -c 3 172.30.40.11
ping -c 3 172.30.40.12
ping -c 3 1.1.1.1
getent hosts ubuntu.com
```

### Node to server and peer node

On Node 1:

```bash
ping -c 3 172.30.40.10
ping -c 3 172.30.40.12
ping -c 3 1.1.1.1
getent hosts ubuntu.com
```

On Node 2:

```bash
ping -c 3 172.30.40.10
ping -c 3 172.30.40.11
ping -c 3 1.1.1.1
getent hosts ubuntu.com
```

### SSH between VMs

On the Server:

```bash
timeout 3 bash -c '</dev/tcp/172.30.40.11/22' && echo "Node 1 SSH open"
timeout 3 bash -c '</dev/tcp/172.30.40.12/22' && echo "Node 2 SSH open"
```

On Node 1:

```bash
timeout 3 bash -c '</dev/tcp/172.30.40.10/22' && echo "Server SSH open"
```

### From the Mac

Check the NAT Network and forwards:

```bash
VBoxManage list --long natnets
```

Check the forwarded TCP ports:

```bash
nc -vz 127.0.0.1 2222
nc -vz 127.0.0.1 2223
nc -vz 127.0.0.1 2234
```

Check SSH:

```bash
ssh -p 2222 hcadmin@127.0.0.1       # Server
ssh -p 2223 hcadmin@127.0.0.1       # Node 1
ssh -p 2234 hcadmin@127.0.0.1       # Node 2
```

Check that macOS is listening on the forwarded ports:

```bash
lsof -nP -iTCP:2222 -sTCP:LISTEN
lsof -nP -iTCP:2223 -sTCP:LISTEN
lsof -nP -iTCP:2234 -sTCP:LISTEN
lsof -nP -iTCP:8080 -sTCP:LISTEN
lsof -nP -iTCP:8443 -sTCP:LISTEN
```

Dashboard checks will fail until the web server exists in Phase 2:

```bash
nc -vz 127.0.0.1 8080
curl -I http://127.0.0.1:8080
```

Expected failure from the Mac:

```bash
ping -c 1 172.30.40.10
```

The Mac cannot directly route to `172.30.40.0/24` with NAT Network. Use the loopback forwards instead.

### Reboot persistence

On each VM:

```bash
sudo reboot
```

After reboot:

```bash
ip -br a
ip -4 route
```

Confirm the static addresses and default route survived.

## Troubleshooting

| Symptom | Check |
|---|---|
| A VM has no `172.30.40.x` address | Adapter is not on `hc-natnet`, or netplan interface name is wrong. Run `ip -br a` and `ip -br link`. |
| Server cannot ping a node | Confirm both VMs are on `hc-natnet`, both use `172.30.40.0/24`, and no firewall blocks ICMP. |
| Internet fails but VM-to-VM works | Check `ip -4 route`; the default route must be `via 172.30.40.1`. Check DNS in `/etc/resolv.conf`. |
| Mac SSH is refused | Confirm the VM is running, `sshd` is active, the forward targets the correct guest IP, and the host port is not already in use. |
| Node 2 SSH fails on 2224 | As built, Node 2 uses host port **2234**. Use `ssh -p 2234`. |
| `nc 127.0.0.1 8080` fails | No HTTP listener exists yet; the forward can still be correct. Test again in Phase 2. |
| Mac `ping 172.30.40.10` fails | Expected with NAT Network. Use the forwarded port. |
| Address changes after reboot | Netplan is still DHCP or the wrong file is active. Compare `ip -br a` with the intended static config. |
| Duplicate-address warning | DHCP is still enabled on `hc-natnet`. Disable it or keep `.10–.12` outside the lease pool. |

## Phase 1 follow-up

- Keep every forward bound to `127.0.0.1`.
- Enable UFW on the server and allow SSH/dashboard traffic from `172.30.40.0/24`; forwarded traffic arrives through the NAT Network gateway.
- Do not expose any VM service to the LAN or internet.
- Take a `phase1-baseline` snapshot after updates, SSH hardening, UFW, and Docker are validated.
