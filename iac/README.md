# iac/ — guests built from code

Since 2026-10-17 every new VM and LXC is built with Terraform + Ansible, never by hand
(vault decision `5-Decisions/2026-10-17_terraform-ansible-for-new-guests`). Nextcloud
(LXC 110, on VM 116 since 2026-10-28) is the pilot; the written standard comes out of it.

## Who owns what

| Layer | Tool | Owns |
|---|---|---|
| Guest | Terraform, `terraform/<site>/` | The VM/LXC itself: size, disk, NIC, template, pool, tags |
| Node plumbing | Ansible, `pve_*` roles on `proxmox_nodes` | Templates, NFS mounts, container settings Proxmox reserves for root |
| Guest platform | Ansible, `site.yml` on the guest | Base OS, Docker, GitLab runner, SOPS age key, service layout |
| App | GitOps CI, `hosts/<host>/` | Compose stack, secrets, config (unchanged) |

Proxmox refuses some container settings to API tokens: feature flags other than
`nesting`, and bind mounts. Ansible sets them on the node as root, and the Terraform
module ignores those attributes so the two never fight.

## Layout

```
iac/
  terraform/modules/lxc/   reusable unprivileged LXC
  terraform/modules/vm/    reusable VM, cloned from the node's cloud-init template
  terraform/xmansion/      root module for X-Mansion (phoenix + rogue); guests.tf is the guest list
  terraform/wolverine/     root module for wolverine (MetaVersig's house, LAB 10.1.0.0/16 on vmbr1)
  ansible/                 inventory (nodes.yml and legacy.yml static; guests.yml and guests-<site>.yml generated), roles, playbooks
  scripts/iac.sh           runs everything with the right credentials and settings
```

## LXC or VM

A guest that **writes to TrueNAS over NFS is a VM**. An LXC's NFS mount is the node's own NFS
client, and TrueNAS runs on that node: on 2026-10-23 a node-side writer deadlocked TrueNAS for
about 30 minutes. A VM's NFS client keeps its dirty pages in guest RAM. Everything else can be
an LXC (cheaper), including guests that only read from TrueNAS (their node mount is `ro: true`).

VMs are cloned from their node's template (Debian 13 cloud image, built by `pve-templates.yml`):
9000 on phoenix, 9001 on rogue. A template on local-lvm clones only on its own node.
cloud-init creates the `ansible` user with the operators' keys, so a VM skips `iac.sh bootstrap`.
It mounts its own shares (role `nfs_client`), and Docker waits for them (`RequiresMountsFor`).

## The studio network

The game studio's guests (`terraform/xmansion/studio.tf`, VMIDs 150-169) live on their own
network: VNet `studio0` (10.77.0.0/24) in the SDN zone `studio`, a VXLAN between phoenix,
rogue and wolverine (MTU 1370, because wolverine's leg runs over WireGuard). studio-gw and the
Forge run on phoenix; the hub and the cells run on wolverine. Nothing on it has a route to `vmbr0`. `studio-gw` (VM 150, 10.0.1.150 on the LAN)
forwards nothing outbound. Guests get out only through its Squid (10.77.0.1:3128): HTTP(S)
by exact hostname per class (`group_vars/studio_gw.yml`), with HTTPS spliced only when the
TLS SNI is on the list, and every request logged in `/var/log/squid/access.log`. Its dnsmasq
answers only `*.studio` names. Guests point apt, Docker pulls and downloads at the proxy
(`group_vars/studio_private.yml`). Ansible reaches guests on it through `studio-gw`. The Forge (VM 155)
holds the RTX 5070 Ti by PCI mapping `gpu-5070ti`. It has no GitLab runner: its lanes are
platform, so Ansible owns them. Vault: `1-Projects/game-studio-platform/design/`.

The zone, the vnet and the GPU mapping are cluster objects the IaC token can't create;
`pve-cluster.yml` makes them as root and grants the token use of them. Applying SDN reloads
networking on every node, so that playbook stops until you re-run it with
`-e pve_sdn_apply=true`.

## Access and state

- **Proxmox:** user `iac@pve`, token `infra` (privilege-separated). Role `InfraIaC` on pool
  `iac` and `local-lvm`; `PVEAuditor` on `local`, `/nodes/phoenix` and
  `/nodes/wolverine`; `PVESDNUser` on `vmbr0`, `vmbr1` (wolverine's LAB; no other node has
  one) and the studio vnet `studio0`; `PVEMappingUser` on the PCI mapping `gpu-5070ti`.
  It can't touch guests outside the `iac` pool.
- **Terraform state:** GitLab-managed, one state per site, in a state-only GitLab project.
  Writing state needs the Maintainer role, and homelab-infra's agent token is
  deliberately only a Developer, so only humans can merge to `main`.
- **Ansible:** reaches guests as `ansible` with the operator's own key (`iac/keys`, one per control node; `IAC_SSH_KEY` picks the private key, default `~/.ssh/homelab-iac`) (root SSH is off after
  bootstrap), and reaches nodes as `claude-agent` for the pilot.
- **Nothing secret lives in this directory.** The repo has a public mirror.

## Deploy runners

Most guests' platform changes are applied by an operator from a control node. The studio's
are applied by CI: `iac-runner` (LXC 119, role `iac_runner`) is a protected project runner,
tag `iac-studio`, so it runs only jobs from `main`. Its key is generated on it and accepted
only on the studio's hosts (`iac/keys/studio`, `base_admin_key_scopes`), so it can't reach
any other guest, and it reaches the studio through studio-gw like a control node.

- It has no Terraform state or Proxmox access: Terraform, and so new or resized guests, stay
  with the control nodes.
- A control node gives it what it can't make itself: the guest inventory, the studio's
  secrets (only those) and the studio hosts' SSH host keys. Rerun
  `iac.sh play site.yml --limit iac-runner` after adding a guest, rebuilding a studio host
  or adding a studio secret. A secret the control node doesn't have keeps its value there.
- **The jobs** (`.gitlab-ci.yml`, `iac-studio-*`): `site.yml` limited to one target
  (`iac-studio-gw`, `-hub`, `-forge`, `-cells`), each run when a merge to `main` changes a
  file its apply reads. A change every studio host reads, such as role `base` or `site.yml`,
  runs all four. studio-gw goes first, then the hub, and one studio apply runs at a time.
  `iac-studio-all` is a play button on every `main` pipeline that applies the whole studio.
  A role or file a studio host starts reading needs adding to its job's `changes:`.
- Not a trigger: `iac/keys/`, because who holds keys is applied to every guest from a
  control node. The next studio apply carries `main`'s keys anyway, since role `base` keeps
  the list exact.
- The runner never accepts an unknown host key (`StrictHostKeyChecking=yes`), so a studio
  host rebuilt with a new key fails its job until a control node reruns the runner's play.
- Vault: `5-Decisions/2026-11-16_studio-applies-from-ci`.

## Hand-built guests

Guests built by hand before 2026-10-17 (monitoring, GamingHub, jf, Traefik, Authentik, GitLab)
come under Ansible in place; Terraform doesn't know them. A host joins Terraform when it is
rebuilt from code, not by import: the IaC token can only touch pool `iac`, and these guests
stay outside it. Vault: `1-Projects/iac-adoption`,
`5-Decisions/2026-11-29_old-hosts-ansible-in-place-terraform-at-rebuild`.

- **Inventory:** `ansible/inventory/legacy.yml`, static. Its hosts are in no group `site.yml`
  uses, so `site.yml`, the `pve_*` roles and the studio's CI never touch them.
- **Switches:** `inventory/group_vars/legacy_guests.yml` turns off everything that would
  restart containers, move a package version or change who can log in (`base_ssh_harden`,
  `docker_manage_packages`, `docker_manage_daemon_json`, `gitlab_runner_manage_packages`,
  `service_layout_manage_dirs`). Each host's lines in `legacy.yml` describe it as it is today.
  Bringing a host to the standard is an MR that turns a switch on for that host, applied in a
  window: a Docker upgrade or a `daemon.json` change restarts every container on the host.
- **One host at a time.** Both playbooks refuse to run without `--limit`:
  ```
  iac.sh play legacy-adopt.yml --limit <host>            # once: creates the ansible user
  iac.sh play legacy.yml --limit <host> --check --diff   # the diff goes in the MR
  iac.sh play legacy.yml --limit <host>
  iac.sh play legacy.yml --limit <host>                  # again: changed=0
  ```
- **First contact** needs no root SSH: `legacy-adopt.yml` creates the `ansible` user through
  the guest's node (`pct exec`, or the guest agent for a VM), or over SSH as a login that
  already has sudo (jf).
- **Not here:** ServiceHub (rebuilt as a VM from code), TrueNAS and pfSense (appliances),
  openclaw and dangerroom (the agents' machines).

## Control node setup (once per operator)

- terraform ≥ 1.9 and an Ansible venv (`ansible-galaxy collection install -r ansible/requirements.yml`)
- `~/.config/homelab-iac/pve-token` (0600): `iac@pve!<token>=<secret>` (one token per control node: `infra` on MetaVersig's WSL, `wintermute` for Wintermute on fk-claude and LXC 120, same ACLs; `infra-fk` was revoked 2026-11-22)
- `~/.config/homelab-iac/state.env`: `GITLAB_URL=http://10.0.1.13:8081` and `IAC_STATE_PROJECT=<id>`
- `GITLAB_TOKEN_FILE` pointing at an env file with `GITLAB_TOKEN_IACSTATE=...` (and runner tokens)
- your own guest key (its `.pub` committed in `iac/keys`, then `site.yml` run once by an operator who already has access) and `~/.ssh/claude-agent` (the nodes' key)

## Building a guest

1. Add it to `terraform/<site>/guests.tf`, plus `ansible/inventory/host_vars/<name>.yml` if it
   needs root-only settings, and add its roles to `site.yml`. Open an MR with the plan output.
2. After merge:
   ```
   iac.sh play pve-templates.yml      # templates on the nodes
   iac.sh play pve-cluster.yml        # SDN zones/vnets, PCI mappings, their ACLs (no-op if unchanged)
   iac.sh tf init && iac.sh tf apply  # the guest
   iac.sh inventory                   # Ansible guest inventory from Terraform
   iac.sh bootstrap <name>            # first contact as root; creates the ansible user
   iac.sh play site.yml               # node plumbing + guest platform
   ```
3. Run it again: `iac.sh tf plan` shows no changes and `site.yml` reports `changed=0`.

For a site other than xmansion, prefix the `tf` and `inventory` steps with its name, e.g.
`IAC_SITE=wolverine iac.sh tf apply`. Each site has its own state and its own inventory file;
the playbooks run against all of them.

After a rebuild the guest has a new SOPS age key, so its `.sops.yaml` rule and secrets
files must be re-encrypted to the new public key. `site.yml` prints the key.
