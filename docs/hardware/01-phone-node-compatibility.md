# Phone Node Compatibility Assessment

**Status:** Desk research complete; **nothing has been done to the phones.** Exact model numbers are pending from the owner.
**Date:** 2026-12-22
**Decision record:** `docs/decisions/ADR-0003-phone-node-os-strategy.md` (accepted: debloated stock Android + Termux; data in shared storage `/sdcard/HomeCloud`; factory reset before setup)

## Devices

| | Phone 1 | Phone 2 |
|---|---|---|
| Model | Samsung Galaxy M31 | vivo V50 |
| Model number | Expected `SM-M315F` (confirm) | TBD (confirm) |
| SoC | Samsung Exynos 9611 | Qualcomm Snapdragon 7 Gen 3 |
| RAM / storage | 8 GB / 128 GB (owner-reported) | 8 GB / 128 GB (owner-reported) |
| Released | 2020 | 2025 |
| Stock OS | Samsung One UI (no longer receiving major Android upgrades; verify current patch level on device) | vivo Funtouch OS (Android 15 at launch) |

## Requirement being tested

The owner wants each phone to be a **minimal storage appliance**: no consumer bloatware, always on, attached to the Dell (USB preferred), storing data on the Dell's behalf. Ubuntu Touch was the original means to that end.

A phone qualifies as a node if it can:
1. run a long-lived node agent process that survives reboots;
2. expose it to the Dell over an IP link (USB tethering, ADB forwarding or Wi-Fi);
3. dedicate a bounded storage area of ~100+ GB;
4. stay up 24/7 on charge.

## Samsung Galaxy M31

### Ubuntu Touch
- **Not on the official UBports device list** (devices.ubuntu-touch.io). A UBports forum user reported that the official installer failed for the M31.
- An **unofficial Ubuntu Touch 20.04 alpha** by ParadoxInfinite exists (XDA thread, SourceForge downloads, registered March 2025). The author describes it as an alpha with "a lot of basic things not working" and advises against using it on a primary device. The images do not include firmware.
- **Verdict:** technically flashable, but unsupported and of unknown reliability. Not suitable as the storage baseline. It is acceptable only as an experiment.

### postmarketOS
- No M31 port.
- The **Galaxy A51 (samsung-a51)** uses the same Exynos 9611 and has a postmarketOS port in the `testing` category, on a downstream 4.14 kernel. A December 2024 commit reports it booting from internal storage. Mainline Exynos 9611 work is in progress upstream.
- **Verdict:** porting the M31 from the A51 is feasible for someone willing to do kernel and device bring-up. That is a project in itself; not for the storage baseline.

### Custom Android ROMs
- Active **unofficial** builds cover the Exynos 9611 family (A51/M21/M31/M31s/F41): /e/OS unofficial builds up to Android 16 alpha (mid-2026), and DragonFox ROMs (which require a specific stock firmware first).
- **Verdict:** a realistic route to a lean, de-Googled Android with newer security patches than stock.

### Bootloader
- Samsung Exynos models sold outside the US allow OEM unlock. Unlocking **permanently trips Knox** (Samsung Pay, Secure Folder and some Samsung features stop working forever) and wipes the phone. Flashing uses Odin/Heimdall in Download Mode.

### Stock Android + debloat
- Works without unlocking: ADB `pm uninstall --user 0` / `pm disable-user`. It is reversible and does not trip Knox.

**M31 summary:** compatible as a node via debloated stock Android or a minimal custom ROM. Ubuntu Touch exists only as an unofficial alpha.

## vivo V50

### Bootloader
- **vivo provides no official bootloader unlock** and has stated it does not support unlocking. Community reports say Snapdragon vivo devices with security patches after April 2022 cannot be unlocked, and that known bypasses were closed by 2024 firmware. The remaining "unlock tools" are paid, unofficial, and carry a brick risk. No V50-specific method was found.
- **Verdict:** treat as **permanently locked**.

### Ubuntu Touch / postmarketOS / custom ROMs
- None exist, and none can be installed without an unlocked bootloader.

### Stock Android + debloat
- Works: ADB debloat of Funtouch OS packages, then Termux and the node agent.
- Funtouch OS kills background apps aggressively. You must turn off battery optimisation for Termux, allow auto-start and background activity, and pin the app or hold a wake-lock.

**V50 summary:** **not compatible with Ubuntu Touch or any alternative OS.** Usable as a node only via debloated stock Android.

## USB transport options (both phones, no root required)

| Transport | How | Notes |
|---|---|---|
| USB tethering | Phone shares an IP link over USB (RNDIS/NCM); the Dell gets a new network interface | The phone acts as the DHCP server and default gateway. Give the Dell's USB interface a high route metric so internet traffic doesn't leave through the phone. |
| ADB forwarding | `adb forward tcp:N tcp:M` / `adb reverse` from the Dell | Needs USB debugging permanently enabled and the Dell's key authorised. Simple and point-to-point. |
| Wi-Fi | Ordinary LAN | Fallback; not the desired topology. |

All three carry HTTP, so the simulated nodes (IP over a virtual network) are representative.

## Overall verdict

| Phone | Ubuntu Touch | Any Linux OS | Lean storage node |
|---|---|---|---|
| Galaxy M31 | ⚠️ Unofficial alpha only | ⚠️ Possible with porting effort | ✅ Debloated stock or minimal ROM + Termux |
| vivo V50 | ❌ No | ❌ No (bootloader locked) | ✅ Debloated stock + Termux |

## Before touching either phone (Phase 12)

1. Confirm exact model numbers and firmware or security-patch levels.
2. Back up all personal data. Each phone **will** be factory-reset (owner decision). The reset brings back preinstalled vendor apps, so debloat afterwards.
3. Review the debloat package list per device and keep the restore commands ready.
4. Test the node agent in Termux before any irreversible step.
5. Only then decide on an M31 ROM flash (ADR-0003, Option 3a).

## Sources

- [devices.ubuntu-touch.io — official Ubuntu Touch device list](https://devices.ubuntu-touch.io/)
- [UBports forum — Ubuntu Touch on Samsung M31](https://forums.ubports.com/topic/9917/ubuntu-touch-on-samsung-m31)
- [XDA — [ROM][Focal 20.04][ALPHA] Ubuntu Touch for Galaxy M31](https://xdaforums.com/t/rom-focal-20-04-alpha-ubuntu-touch-for-galaxy-m31.4725105/)
- [SourceForge — Ubuntu Touch for Galaxy M31](https://sourceforge.net/projects/ubuntu-touch-galaxy-m31-20-04/)
- [postmarketOS wiki — Samsung Galaxy A51 (samsung-a51)](https://wiki.postmarketos.org/wiki/Samsung_Galaxy_A51_(samsung-a51))
- [postmarketOS wiki — Samsung Exynos 9611](https://wiki.postmarketos.org/wiki/Samsung_Exynos_9611)
- [pmaports — device-samsung-a51 commits](https://gitlab.postmarketos.org/postmarketOS/pmaports/-/commits/master/device/testing/device-samsung-a51)
- [/e/OS community — unofficial Exynos 9611 builds (a16)](https://community.e.foundation/t/unofficial-builds-samsung-galaxy-exynos9611-devices-a51-m21-m31-m31s-and-f41-for-e-os-a16-4-x/83646)
- [DragonFox wiki — Exynos 9611 install](https://github.com/DragonFox-Project/wiki/blob/main/exynos9611/install.md)
- [Wikipedia — vivo V50](https://en.wikipedia.org/wiki/Vivo_V50)
- [GetDroidTips — vivo bootloader unlock status](https://www.getdroidtips.com/how-to-unlock-bootloader-on-any-vivo-smartphones/)
- [Gizmochina — unofficial unlock for some Snapdragon vivo phones (2022)](https://www.gizmochina.com/2022/05/20/some-snapdragon-powered-vivo-phones-unofficial-bootloader-unlock/)
- [XDA — vivo bootloader unlock command thread](https://xdaforums.com/t/how-to-find-vivo-bootloader-unlock-lock-command-line.4223339/)
