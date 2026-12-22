# Phase 0 — Ubuntu Image Selection

**Status:** Selected; boot validation pending (probe instance).
**Date:** 2026-12-22

## Selection

| Item | Value |
|---|---|
| Image | Multipass alias `26.04` (also `resolute`, `lts`) |
| Release | Ubuntu 26.04 LTS, ARM64 cloud image |
| Version seen | `20261212` (`multipass find`, 2026-12-22) |
| Fallback | `24.04` (noble), Ubuntu 24.04 LTS |

## Why a cloud image instead of the ISO

The VirtualBox plan needed a manual ISO download, SHA-256 and GPG checks, and an interactive installer. None of that was ever completed (see `docs/archive/virtualbox/02-image-verification.md`).

Multipass fetches official Ubuntu cloud images over HTTPS from Canonical's image streams and **checks each download against the hash published in that stream**. Provisioning happens through cloud-init, so there is no installer.

## Version pinning

`multipass launch 26.04` always picks the latest daily build of the image. That is fine for development. For reproducibility, record the image version of each instance:

```bash
multipass info hc-primary | grep -E 'Release|Image hash'
```

If a later image breaks something, the record shows which version worked.

## Rejected

- Non-LTS releases (`26.10`, daily `27.04`): not appropriate for the infrastructure baseline.
- Ubuntu Core (`core:core26`): snap-only and immutable; unsuitable for a Docker/Compose host during development.
- Debian/Fedora images: the target Dell runs Ubuntu Server.

## Acceptance

| Check | Expected | Result |
|---|---|---|
| `hc-probe` launches from `26.04` | Instance `Running` | Pending |
| Guest architecture | `uname -m` → `aarch64` | Pending |
| Release | `/etc/os-release` → 26.04 | Pending |
| cloud-init completes | `cloud-init status` → `done` | Pending |
| Survives restart | `multipass restart` → `Running`, same release | Pending |

If any check fails, retry with `24.04` and record the reason here.
