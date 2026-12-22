# HomeCloud Documentation

Start with [`../HomeCloud_Project_Context.md`](../HomeCloud_Project_Context.md) (vision, architecture, roadmap, open decisions).

## Decisions (`decisions/`)

| ADR | Title | Status |
|---|---|---|
| [0001](decisions/ADR-0001-development-network-topology.md) | VirtualBox development network topology | Superseded by 0002 |
| [0002](decisions/ADR-0002-multipass-development-environment.md) | Move the development environment to Multipass | Accepted |
| [0003](decisions/ADR-0003-phone-node-os-strategy.md) | Phone node OS strategy (Galaxy M31, vivo V50) | Accepted |
| [0004](decisions/ADR-0004-storage-roles-and-replication.md) | Storage roles and replication ownership | Accepted |
| [0005](decisions/ADR-0005-prototype-application-architecture.md) | Prototype application architecture | Accepted |

## Architecture (`architecture/`)

- [System overview — how HomeCloud works](architecture/01-system-overview.md)
- [API contracts (v1.1)](architecture/02-api-contracts.md)

## Operations (`operations/`)

- [Dell deployment guide](operations/dell-deployment.md)
- [Review log](operations/review-log.md)

## Development environment (`environment/`) — Multipass

1. [Host inventory](environment/01-host-inventory.md)
2. [Ubuntu image selection](environment/02-ubuntu-image.md)
3. [Network topology](environment/03-network-topology.md)
4. [Instance specifications](environment/04-vm-specifications.md)
5. [Phase 0 validation checklist](environment/05-phase-0-validation.md)
6. [Setup and verification runbook](environment/06-multipass-setup-and-verification.md)

Infrastructure files: [`../infra/multipass/`](../infra/multipass/README.md)

## Hardware (`hardware/`)

- [Phone node compatibility (Galaxy M31, vivo V50)](hardware/01-phone-node-compatibility.md)

## Archive (`archive/`)

- [VirtualBox Phase 0 environment](archive/virtualbox/README.md): retired 2026-12-22
