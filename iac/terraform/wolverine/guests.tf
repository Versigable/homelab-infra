locals {
  # Every operator's public key (iac/keys/*.pub); new guests accept all of them. Ansible's base
  # role keeps the same list on existing guests.
  operator_keys = [for f in sort(fileset("${path.module}/../../keys", "*.pub")) : trimspace(file("${path.module}/../../keys/${f}"))]

  # Every Terraform-managed LXC on wolverine. Same fields as terraform/xmansion; `iac.sh
  # inventory` (IAC_SITE=wolverine) writes them to ansible/inventory/guests-wolverine.yml.
  # VMIDs are cluster-wide; wolverine's guests use the 30x series (300 pfSense, 301 openclaw,
  # 302 monitoring, 305 cf-tunnel-wolverine, 306 pbs-wolverine).
  # mac_address: required here. Both control nodes reach these guests through pfSense, so a
  # rebuild has to keep the MAC (see modules/lxc, variable mac_address). Pick one in Proxmox's
  # BC:24:11 range that no other guest uses.
  lxc_guests = {
    # MetaVersig's own Home Assistant (vault: 1-Projects/home-assistant, phase 1b). Same
    # platform as X-Mansion's (LXC 112), so it joins the same Ansible groups and keeps the
    # same service layout. Its Zigbee radio is on the network (wolverine-sw1 Gi1/0/2, LAB).
    # 6 cores / 6 GiB since 2026-10-25 for local voice (Parakeet + Kokoro on CPU, 2.3 GiB
    # between them). LXC cores are a ceiling, not a reservation; voice uses them in bursts.
    "home-assistant-wolverine" = {
      vmid        = 303
      ip          = "10.1.0.12"
      mac_address = "BC:24:11:AD:81:57"
      cores       = 6
      memory      = 6144
      swap        = 1024
      disk        = 32
      tags        = ["home-assistant"]
      groups      = ["docker_hosts", "home_assistant"]
      description = "Home Assistant (Container) + Mosquitto + Zigbee2MQTT, MetaVersig's house. App: homelab-infra hosts/home-assistant (GitOps). Vault: 1-Projects/home-assistant (phase 1b)."
    }

    # Public game servers on Wolverine's own edge: pfSense VM 300 forwards their ports
    # straight here, with no Traefik hop (vault: 5-Decisions/2026-11-08_wolverine-game-host).
    # Enshrouded first, for 4-8 players at peak: the server is Windows-only and runs under
    # Proton, about 6-8 GiB in use. Generic name so later public games can join it.
    "wolverine-games" = {
      vmid        = 304
      ip          = "10.1.0.14"
      mac_address = "BC:24:11:1D:79:0C"
      cores       = 4
      memory      = 12288
      swap        = 1024
      disk        = 64
      tags        = ["game-servers"]
      groups      = ["docker_hosts", "game_hosts"]
      description = "Public game servers (Enshrouded first), forwarded by pfSense VM 300. App: homelab-infra hosts/wolverine-games (GitOps). Vault: 1-Projects/enshrouded-server."
    }

    # Wolverine's own cloudflared tunnel, ninjaprivacy_wolverine: the Proxmox breakglass
    # name proxmox-wolverine.ninjaprivacy.us, so wolverine's UI stays reachable when
    # X-Mansion, Traefik or the site-to-site WireGuard is down. Its own tunnel, not a replica
    # of the X-Mansion ones: a replica here would carry their hostnames over WireGuard.
    # Same size and layout as cf-tunnel-1/-2 (terraform/xmansion).
    "cf-tunnel-wolverine" = {
      vmid        = 305
      ip          = "10.1.0.15"
      mac_address = "BC:24:11:5E:3C:A7"
      cores       = 1
      memory      = 512
      swap        = 256
      disk        = 8
      tags        = ["cloudflared"]
      groups      = ["docker_hosts", "cf_tunnel"]
      description = "cloudflared for ninjaprivacy_wolverine (Proxmox breakglass for wolverine). App: homelab-infra hosts/cf-tunnel (GitOps). Vault: 1-Projects/tunnel-redundancy."
    }

    # Offsite copy of the X-Mansion backups (vault: 1-Projects/wolverine-offsite-backup): a
    # PBS that pulls from the main PBS (10.0.4.1) every night. The datastore lives on an
    # external disk (ZFS pool `offsite` on the node), bind-mounted in by pve_lxc_rootonly once
    # the disk is in; the root disk holds only PBS itself. Not Docker, no runner: PBS is a
    # Debian package and the pbs_server role configures it.
    "pbs-wolverine" = {
      vmid        = 306
      ip          = "10.1.0.16"
      mac_address = "BC:24:11:91:98:BF"
      cores       = 2
      memory      = 4096
      swap        = 512
      disk        = 16
      tags        = ["pbs"]
      groups      = ["pbs_hosts"]
      description = "Offsite PBS: pulls the X-Mansion backups from 10.0.4.1. Config: homelab-infra role pbs_server. Vault: 1-Projects/wolverine-offsite-backup."
    }
  }
}

module "lxc" {
  source   = "../modules/lxc"
  for_each = local.lxc_guests

  hostname        = each.key
  node            = "wolverine"
  vmid            = each.value.vmid
  description     = each.value.description
  cores           = each.value.cores
  memory          = each.value.memory
  swap            = each.value.swap
  disk            = each.value.disk
  ip              = each.value.ip
  mac_address     = each.value.mac_address
  bridge          = var.bridge
  template        = var.lxc_template
  gateway         = var.gateway
  dns_servers     = var.dns_servers
  ssh_public_keys = local.operator_keys
}
