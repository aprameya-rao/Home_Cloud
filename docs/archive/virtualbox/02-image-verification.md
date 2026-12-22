# Phase 0 — Ubuntu ARM64 Image Verification

**Status:** Draft — image not yet downloaded or verified in this repository.
**Date:** 2026-11-25
**Selected image:** Ubuntu Server 26.04.1 LTS, ARM64
**Filename:** `ubuntu-26.04.1-live-server-arm64.iso`
**Expected size:** approximately 2.9 GB
**Source:** `https://cdimage.ubuntu.com/ubuntu/releases/26.04/release/`

## Why this image

- Owner-selected current LTS release.
- ARM64/AArch64 server image, suitable for Apple Silicon guests.
- Live-server installer; no desktop environment.
- Standard 4 KB page size, not the `+largemem` 64 KB-page variant.

## Support caveat

Oracle VirtualBox 7.2's documented guest list includes Ubuntu 24.04 LTS, not Ubuntu 26.04. The image is therefore being adopted on the basis of owner preference and must be validated on the probe VM before the primary install.

**Fallback:** `ubuntu-24.04.5-live-server-arm64.iso` (September 2026 point release). Use it if Ubuntu 26.04.1 fails to boot, install, or network correctly under VirtualBox 7.2 on macOS 27.

## Rejected images

- Any `amd64`/`x86_64` ISO. ARM hosts cannot run x86 guests.
- Ubuntu Desktop images. The development VMs are servers.
- `+largemem` 64 KB-page-size images. Not appropriate for this VM workload.
- Raspberry Pi preinstalled images. They target different firmware and storage layouts.
- Cloud images for the first install. Cloud-init seed media adds avoidable complexity.
- Ubuntu 26.10 non-LTS. Not appropriate for the infrastructure baseline.

## Verification record

| Check | Expected | Result | Evidence |
|---|---|---|---|
| Filename architecture | Contains `arm64` | Pending | |
| File size | Approximately 2.9 GB | Pending | |
| SHA-256 | Matches official `SHA256SUMS` | Pending | |
| GPG signature | Valid Canonical signature for `SHA256SUMS` | Pending | |
| ISO structure | Contains `EFI/BOOT/BOOTAA64.EFI` | Pending | |
| Probe boot | GRUB and Ubuntu installer appear under EFI | Pending | |
| Guest architecture | `uname -m` reports `aarch64` | Pending | |
| Installer network | DHCP and DNS work under NAT | Pending | |
| Installed system boot | Boots from disk after ISO removal | Pending | |
| Reboot persistence | Network and login survive reboot | Pending | |

## Verification commands

Run only after the download is authorized. These commands do not modify the host.

```bash
mkdir -p "$HOME/Downloads/homecloud-isos"
cd "$HOME/Downloads/homecloud-isos"

# Download the ISO, SHA256SUMS and SHA256SUMS.gpg from the official release directory.
# Then:

grep 'live-server-arm64.iso' SHA256SUMS | shasum -a 256 -c -
gpg --verify SHA256SUMS.gpg SHA256SUMS

hdiutil attach -readonly ubuntu-26.04.1-live-server-arm64.iso
ls /Volumes/Ubuntu-Server*/EFI/BOOT/BOOTAA64.EFI
hdiutil detach /Volumes/Ubuntu-Server*
```

If `gpg` is not installed, do not install it silently. Record that GPG verification is pending and confirm the SHA-256 against the official checksum page.

## Recorded checksums

| File | SHA-256 | Verified on |
|---|---|---|
| `ubuntu-26.04.1-live-server-arm64.iso` | TBD | TBD |
| `SHA256SUMS` | TBD | TBD |

## Acceptance

The image is accepted only when:

1. The filename and ISO inspection confirm ARM64.
2. The SHA-256 matches the official value.
3. GPG verification passes, or the deviation is documented and accepted.
4. The probe VM boots the installer under EFI and reports `aarch64`.
5. The installer can complete using the selected network mode.
6. The installed system reboots from disk.

If any check fails, do not proceed to the primary install. Test the 24.04.5 LTS fallback.
