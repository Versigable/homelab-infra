# A VM cloned from the cloud-init template that pve-templates.yml builds on the node.
#
# A VM has its own kernel, so a guest that writes to TrueNAS over NFS keeps its dirty pages in
# guest RAM. A node-side NFS client (an LXC's bind mount) can deadlock TrueNAS, which runs on
# the same node (2026-10-23). Guests that write to TrueNAS are VMs for that reason.
#
# cloud-init creates the ansible user with the operators' keys (iac/keys), so a VM needs no root bootstrap:
# site.yml reaches it directly. Tags are applied by Ansible (pve_vm_rootonly), for the same
# pool-permission reason as for containers (see modules/lxc).
resource "proxmox_virtual_environment_vm" "this" {
  node_name = var.node
  # A node change migrates the VM; the provider's default is to destroy and recreate it.
  # The provider reads each VM's real node from the cluster, so a VM moved outside
  # Terraform shows up as a node change until the code follows it; without this, the next
  # apply would replace that VM and its disks.
  migrate     = true
  vm_id       = var.vmid
  pool_id     = var.pool
  name        = var.hostname
  description = var.description

  on_boot = var.start_on_boot
  started = true

  # Defaults (null machine, SeaBIOS) are what every VM had before these became variables.
  # GPU passthrough needs q35 and OVMF (see the studio Forge in xmansion/studio.tf).
  machine = var.machine
  bios    = var.bios

  clone {
    vm_id        = var.template_vmid
    full         = true
    datastore_id = var.datastore
  }

  # Off by default: the cloud image doesn't ship qemu-guest-agent. With guest_agent on, the
  # package comes from Ansible (base_guest_agent) and Terraform never waits for the agent to
  # report addresses (the IP is static, var.ip), so a plan doesn't hang on a VM whose agent
  # isn't up yet. The update window and pve_restart_check reach VMs through the agent.
  agent {
    enabled = var.guest_agent
    dynamic "wait_for_ip" {
      for_each = var.guest_agent ? [1] : []
      content {
        disabled = true
      }
    }
  }

  # Turning the agent on (or any change Proxmox can only apply at a cold boot) stays pending
  # until the next planned restart, the Tuesday window, instead of rebooting the VM mid-apply.
  # Changes that need the VM offline then fail the apply rather than reboot it.
  reboot_after_update = !var.guest_agent

  cpu {
    cores = var.cores
    # Default: the Proxmox default model, which runs on every node, so the VM can migrate.
    type  = var.cpu_type
    units = var.cpu_units
    # No affinity here: Proxmox lets only root set it. Ansible sets it on the node
    # (pve_vm_rootonly, host var pve_affinity), and lifecycle ignores it below.
  }

  # Secure Boot keys are not enrolled, so unsigned DKMS modules (NVIDIA's) load.
  dynamic "efi_disk" {
    for_each = var.efi_disk ? [1] : []
    content {
      datastore_id      = var.datastore
      file_format       = "raw"
      type              = "4m"
      pre_enrolled_keys = false
    }
  }

  # By resource mapping only: the IaC token may use a mapping (Mapping.Use, granted per
  # mapping by pve-cluster.yml) but can't pass raw PCI ids, which Proxmox keeps for root.
  dynamic "hostpci" {
    for_each = var.hostpci
    content {
      device  = hostpci.value.device
      mapping = hostpci.value.mapping
      pcie    = hostpci.value.pcie
      rombar  = hostpci.value.rombar
    }
  }

  memory {
    dedicated = var.memory
    # 0 (the default) = no balloon device: the VM's RAM is fixed, never reclaimed by the host.
    # Above 0, the host may reclaim RAM down to that floor when it runs short.
    floating = var.memory_min
  }

  # A fixed SMBIOS UUID, part of a stable machine identity (studio cells: Unity licences
  # are per machine, so a rebuilt cell must look like the same machine).
  dynamic "smbios" {
    for_each = var.smbios_uuid == null ? [] : [var.smbios_uuid]
    content {
      uuid = smbios.value
    }
  }

  disk {
    datastore_id = var.datastore
    interface    = "scsi0"
    size         = var.disk
    iothread     = true
    discard      = "on"
  }

  # Data disks (the studio hub's depot), scsi1 onwards. SCSI disks hot-plug, so adding one
  # to a running VM needs no restart.
  dynamic "disk" {
    for_each = var.data_disks
    content {
      datastore_id = var.datastore
      interface    = "scsi${disk.key + 1}"
      size         = disk.value.size
      file_format  = "raw"
      iothread     = true
      discard      = "on"
    }
  }

  network_device {
    bridge      = var.bridge
    model       = "virtio"
    firewall    = true
    mtu         = var.nic_mtu
    mac_address = var.mac_address
  }

  # Second and later NICs, in order (a router such as studio-gw has one per network).
  dynamic "network_device" {
    for_each = var.extra_nics
    content {
      bridge   = network_device.value.bridge
      model    = "virtio"
      firewall = true
      mtu      = network_device.value.mtu
    }
  }

  operating_system {
    type = "l26"
  }

  initialization {
    datastore_id = var.datastore

    ip_config {
      ipv4 {
        address = "${var.ip}/${var.prefix}"
        gateway = var.gateway
      }
    }

    # One per extra NIC, same order; no gateway (the first NIC's is the default route).
    dynamic "ip_config" {
      for_each = var.extra_nics
      content {
        ipv4 {
          address = "${ip_config.value.ip}/${ip_config.value.prefix}"
        }
      }
    }

    dns {
      servers = var.dns_servers
    }

    user_account {
      username = var.admin_user
      keys     = var.ssh_public_keys
    }
  }

  lifecycle {
    ignore_changes = [
      # Owned by Ansible (pve_vm_rootonly): both are root-only or pool-restricted for the token.
      tags,
      cpu[0].affinity,
      # Creation-time inputs. A new template or a rotated key must not replace a running VM;
      # Ansible manages access afterwards.
      clone,
      initialization[0].user_account,
    ]
  }
}
