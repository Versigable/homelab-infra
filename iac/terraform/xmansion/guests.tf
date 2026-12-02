locals {
  # Every operator's public key (iac/keys/*.pub); new guests accept all of them. Ansible's base
  # role keeps the same list on existing guests.
  operator_keys = [for f in sort(fileset("${path.module}/../../keys", "*.pub")) : trimspace(file("${path.module}/../../keys/${f}"))]

  # Every Terraform-managed LXC on X-Mansion. Ansible's guest inventory is generated
  # from the `guests` output (iac.sh inventory), so this is the only list to edit.
  # groups: Ansible groups the guest joins, which pick its playbook roles.
  # tags: Proxmox tags ("iac" is always added); applied by Ansible, see modules/lxc.
  lxc_guests = {
    # 110 was Nextcloud's LXC, retired 2026-10-28 after the move to VM 116 (nextcloud-vm).
    # 112 was the X-Mansion Home Assistant LXC, retired 2026-12-01 (Firekube's real
    # HA runs on storm). Final backup: PBS ct/112/2026-12-02T04:19:22Z (protected).
    # On phoenix, next to TrueNAS, so the music never leaves the host. 111 is reserved
    # for mail-relay; 114 keeps the VMID matching the last octet.
    navidrome = {
      vmid        = 114
      node        = "phoenix"
      ip          = "10.0.1.14"
      cores       = 1
      memory      = 1024
      swap        = 512
      disk        = 16
      tags        = ["navidrome"]
      groups      = ["docker_hosts", "navidrome"]
      description = "Navidrome (private music, 3 accounts). App: homelab-infra hosts/navidrome (GitOps). Vault: 1-Projects/navidrome-music."
    }
    # On phoenix next to TrueNAS, like Navidrome. Its own guest, not a container on jf: jf
    # holds the GPU, the arr stack and the VPN, and public services stay off it.
    audiobookshelf = {
      vmid        = 121
      node        = "phoenix"
      ip          = "10.0.1.21"
      cores       = 1
      memory      = 1024
      swap        = 512
      disk        = 16
      tags        = ["audiobookshelf"]
      groups      = ["docker_hosts", "audiobookshelf"]
      description = "Audiobookshelf (audiobooks, per-user progress). App: homelab-infra hosts/audiobookshelf (GitOps). Vault: 1-Projects/audiobookshelf."
    }
    # Renovate (weekly image-update MRs on homelab-infra) on its own guest: it runs a
    # third-party container with a GitLab token, so not on the IaC runner (studio key) or the
    # agent box (lab-admin credentials). Vault: 1-Projects/update-cadence.
    renovate = {
      vmid        = 122
      node        = "phoenix"
      ip          = "10.0.1.22"
      cores       = 1
      memory      = 2048
      swap        = 512
      disk        = 16
      tags        = ["renovate"]
      groups      = ["docker_hosts", "renovate"]
      description = "Renovate: weekly image-update MRs on homelab-infra (CI schedule, runner tag renovate). Vault: 1-Projects/update-cadence."
    }
    # One per node, each running a replica of both cloudflared tunnels (main + tunnel B), so
    # WARP and breakglass survive either node going down. Vault: 1-Projects/tunnel-redundancy.
    "cf-tunnel-1" = {
      vmid        = 117
      node        = "phoenix"
      ip          = "10.0.1.17"
      cores       = 1
      memory      = 512
      swap        = 256
      disk        = 8
      tags        = ["cloudflared"]
      groups      = ["docker_hosts", "cf_tunnel"]
      description = "cloudflared replicas of ninjaprivacy_org and ninjaprivacy_us (phoenix). App: homelab-infra hosts/cf-tunnel (GitOps). Vault: 1-Projects/tunnel-redundancy."
    }
    "cf-tunnel-2" = {
      vmid        = 118
      node        = "rogue"
      ip          = "10.0.1.18"
      cores       = 1
      memory      = 512
      swap        = 256
      disk        = 8
      tags        = ["cloudflared"]
      groups      = ["docker_hosts", "cf_tunnel"]
      description = "cloudflared replicas of ninjaprivacy_org and ninjaprivacy_us (rogue). App: homelab-infra hosts/cf-tunnel (GitOps). Vault: 1-Projects/tunnel-redundancy."
    }
    # Applies the studio's Ansible from homelab-infra CI when a merge touches it: a protected
    # project runner (tag iac-studio) with a key that only the studio's hosts accept
    # (iac/keys/studio), role iac_runner. On the LAN, outside the studio, so it reaches in
    # through studio-gw like the other control nodes and the studio holds no production
    # credential. On phoenix: rogue's memory goes to the studio cells.
    "iac-runner" = {
      vmid        = 119
      node        = "phoenix"
      ip          = "10.0.1.19"
      cores       = 1
      memory      = 1024
      swap        = 512
      disk        = 8
      tags        = ["iac-runner"]
      groups      = ["iac_runners"]
      description = "Applies the studio's Ansible from homelab-infra CI (runner tag iac-studio, key iac/keys/studio). Vault: 5-Decisions/2026-11-16_studio-applies-from-ci."
    }
    # Wintermute, Firekube's Claude Code agent, reachable from any device: Remote Control (the
    # Claude app / claude.ai), a browser terminal behind Traefik + Authentik, and SSH. Its own
    # guest, not a shared agent box: the agent holds lab-admin credentials, and only a guest
    # boundary keeps another agent from reading them. On rogue (most free RAM after jf's trim).
    "wintermute" = {
      vmid        = 120
      node        = "rogue"
      ip          = "10.0.1.20"
      cores       = 2
      memory      = 4096
      swap        = 512
      disk        = 32
      tags        = ["agent", "wintermute"]
      groups      = ["agent_hosts"]
      description = "Wintermute: Firekube's Claude Code agent (tmux + Remote Control, ttyd, SSH). Role agent_host. Vault: 1-Projects/wintermute."
    }
  }

  # Every Terraform-managed VM on X-Mansion, cloned from the cloud-init template
  # (var.vm_template_vmids, one per node, built by pve-templates.yml). Same fields as lxc_guests, minus swap.
  # Guests that write to TrueNAS over NFS are VMs (vault: 5-Decisions/2026-10-23_nextcloud-vm-instead-of-lxc).
  # memory_min (optional): balloon floor in MiB, so phoenix can reclaim RAM the guest isn't
  # using; without it the VM keeps everything it has ever touched.
  vm_guests = {
    # Replaces LXC 110 (vault: 1-Projects/nextcloud/notes/vm-migration-plan). Mounts the
    # TrueNAS nextcloud share itself; phoenix never mounts it once the cutover is done.
    "nextcloud-vm" = {
      vmid        = 116
      node        = "phoenix"
      ip          = "10.0.1.16"
      cores       = 4
      memory      = 6144
      # Balloon floor (2026-12-01): ~0.9 GiB used in the guest, Collabora spikes when editing.
      memory_min  = 3072
      disk        = 40
      tags        = ["nextcloud"]
      groups      = ["docker_hosts", "nextcloud_hosts"]
      guest_agent = true
      description = "Nextcloud + Collabora (VM, replaces LXC 110). App: homelab-infra hosts/nextcloud (GitOps). Vault: 1-Projects/nextcloud."
    }
    # Ente Photos: every photo is written to TrueNAS (via Garage), so a VM that mounts its
    # own share, not an LXC on a phoenix mount. 113 is skipped because .13 is GitLab.
    ente = {
      vmid        = 115
      node        = "phoenix"
      ip          = "10.0.1.15"
      cores       = 2
      memory      = 4096
      # Balloon floor (2026-12-01): ~0.6 GiB used in the guest.
      memory_min  = 2048
      disk        = 24
      tags        = ["ente"]
      groups      = ["docker_hosts", "ente"]
      guest_agent = true
      description = "Ente Photos (E2EE photos: museum, web, Postgres, Garage). App: homelab-infra hosts/ente (GitOps). Vault: 1-Projects/ente-photos."
    }
  }
}

module "lxc" {
  source   = "../modules/lxc"
  for_each = local.lxc_guests

  hostname        = each.key
  node            = each.value.node
  vmid            = each.value.vmid
  description     = each.value.description
  cores           = each.value.cores
  memory          = each.value.memory
  swap            = each.value.swap
  disk            = each.value.disk
  ip              = each.value.ip
  template        = var.lxc_template
  gateway         = var.gateway
  dns_servers     = var.dns_servers
  ssh_public_keys = local.operator_keys
}

module "vm" {
  source   = "../modules/vm"
  for_each = local.vm_guests

  hostname        = each.key
  node            = each.value.node
  vmid            = each.value.vmid
  template_vmid   = var.vm_template_vmids[each.value.node]
  description     = each.value.description
  cores           = each.value.cores
  memory          = each.value.memory
  memory_min      = try(each.value.memory_min, 0)
  disk            = each.value.disk
  ip              = each.value.ip
  gateway         = var.gateway
  dns_servers     = var.dns_servers
  ssh_public_keys = local.operator_keys
  guest_agent     = try(each.value.guest_agent, false)
}
