# ADR-0003 — Phone Node OS Strategy (Galaxy M31, vivo V50)

- **Status:** **Accepted** (2026-12-22): Option 2 baseline, shared-storage data location, factory reset before setup. Exact model numbers still to come from the owner.
- **Date:** 2026-12-22
- **Deciders:** Project owner
- **Related:** `docs/hardware/01-phone-node-compatibility.md`, Project Context Sections 2, 4, 5 and 14 (D2)

## Context

The original plan was to replace Android with **Ubuntu Touch** on both phones. The owner's underlying goal is not Ubuntu Touch itself: it is a **lean, bloat-free OS whose only job is storing data for the Dell**.

The phones are a **Samsung Galaxy M31** (Exynos 9611) and a **vivo V50** (Snapdragon 7 Gen 3). Research findings (details and sources in the compatibility document):

| | Galaxy M31 | vivo V50 |
|---|---|---|
| Bootloader unlock | Yes (Samsung OEM unlock; permanently trips Knox; wipes data) | **No.** vivo provides no unlock; community bypasses are reported closed on current firmware, and unofficial tools risk bricking. |
| Ubuntu Touch | No official port. One **unofficial alpha** (20.04) exists; its author says many basic things don't work. | **Impossible** (locked bootloader, no port) |
| postmarketOS | No M31 port. The Galaxy A51 (same SoC) has a "testing" downstream-kernel port that could be adapted. | Impossible |
| Custom Android ROMs | Unofficial LineageOS-based builds exist (e.g. /e/OS unofficial, DragonFox) | Impossible |
| Stock OS support | Old; no longer receiving major Android upgrades | Current (2025 phone) |

**Conclusion: Ubuntu Touch on both phones is not achievable.** The V50 can only ever run its stock vivo Android (Funtouch OS).

## Decision drivers

1. Both nodes should run the **same node agent** with as little per-device code as possible.
2. The result must be reliable enough to hold data 24/7.
3. Avoid irreversible or brick-risk steps unless they buy something essential.
4. Meet the owner's goal: no bloat, the phone acts as a storage appliance.

## Options

### Option 1 — Ubuntu Touch on both (rejected)
Not possible on the V50. On the M31 it means an unofficial alpha with no support path.

### Option 2 — Debloated stock Android + Termux node agent on both (**recommended baseline**)
- Remove bloatware with ADB: `pm uninstall --user 0 <package>` or `pm disable-user`. **No root, no bootloader unlock, no Knox trip, and fully reversible** (`cmd package install-existing <package>`, or a factory reset).
- Install Termux (F-Droid/GitHub build) and Termux:Boot; run the HomeCloud node agent in Termux.
- Exempt Termux from battery optimisation; hold a wake-lock; enable a charge limit.
- USB transport to the Dell: **USB tethering**, which gives the Dell a network interface to the phone, or **ADB forwarding** (`adb reverse`/`adb forward`), which needs USB debugging left on. Both give TCP/HTTP, matching the simulated nodes.
- Same agent and same adapter for both phones.

### Option 3 — Mixed: M31 on a minimal OS, V50 on debloated stock
- M31 is unlocked and flashed with either (a) a minimal LineageOS-based ROM without Google apps, plus Termux (same agent as the V50; newer security patches than stock), or (b) unofficial Ubuntu Touch or a postmarketOS port, giving real Linux with SSH and systemd but alpha quality and a second adapter to maintain.
- Pros: newer patches (3a) or real Linux (3b) on the M31. Cons: Knox tripped permanently, data wiped, unofficial builds, and two node platforms to support in case (b).

## Proposed decision

1. **Adopt Option 2 for both phones** as the Phase 12 baseline.
2. Keep **Option 3a (minimal ROM on the M31)** as an optional upgrade, because the M31's stock OS is out of major updates. Do it only after Option 2 works on the M31.
3. Treat **Option 3b (Ubuntu Touch / postmarketOS on the M31)** as a learning experiment under "Future extensions", not part of the storage plan.
4. The node agent must run in Termux (Project Context D3). The `StorageNode` protocol is HTTP over whatever IP link the transport provides.

## Consequences

### Positive
- Works on both phones today, with no brick risk.
- One agent and one Android adapter serve both phones.
- Debloating meets the "no bloatware" goal in practice: only the system core, Termux and the agent remain active.
- The simulated Ubuntu nodes stay representative, because the agent and protocol are the same.

### Negative / risks
- Android is still underneath. Vendor process killers (vivo's Funtouch OS is notably aggressive; Samsung has "sleeping apps") may stop the agent. Mitigations: battery-optimisation exemption, Termux:Boot, wake-lock, and heartbeat-based offline detection on the primary.
- **Data location.** Termux's private home directory is deleted if Termux is uninstalled. Shared storage (`/sdcard/HomeCloud` via `termux-setup-storage`) survives an uninstall but is readable by other apps that have storage permission. *Decided: shared storage, with no other apps installed (see Owner decisions).* Integrity checksums and replication protect against loss either way.
- The M31 on stock firmware has outdated security patches. Keep it off the internet where possible and reachable only from the Dell.
- Debloating the wrong package can cause a boot loop. Use a reviewed package list, change one batch at a time, and remember that a factory reset restores everything.
- Phones on permanent charge risk battery swelling: use a charge limit.

## Owner decisions (2026-12-22)

- [x] **Option 2** (debloated stock Android + Termux node agent) is the baseline for both phones.
- [x] **Data location: shared phone storage** (`/sdcard/HomeCloud`, granted with `termux-setup-storage`). Node data survives a Termux reinstall.
- [x] **Each phone is factory-reset before setup.** After that, nothing is installed except the node stack (Termux, Termux:Boot, the node agent).
- [ ] Exact model numbers (Settings → About phone): to be provided by the owner.
- [ ] Option 3a (minimal ROM on the M31): not decided; revisit after Option 2 works.

### Consequences of these decisions

- **A factory reset does not remove vendor bloatware.** It removes user-installed apps and data, but every preinstalled Samsung/vivo app comes back. The ADB debloat step is still required **after** the reset. The reset gives a clean starting point; the debloat makes the phone lean.
- **Shared storage is readable by any app with storage permission.** The risk is acceptable because the phones will run only the node stack. **Rule: install no other apps on a node phone.** Signing in to a Google/Samsung/vivo account is optional; skip it unless an update needs it, and turn off cloud backup and sync of the photos/files folders so node data is not uploaded or indexed.
- Back up any personal data on both phones before the reset; the reset erases it.
- Phone setup order (Phase 12): back up → factory reset → skip accounts where possible → enable Developer options and USB debugging → ADB debloat from a reviewed list → install Termux + Termux:Boot (F-Droid/GitHub build) → `termux-setup-storage` → battery-optimisation exemption, auto-start, charge limit → node agent → USB transport test with the Dell.
