---
description: What's planned next for the platform, and what earlier plans became
---

# Future Plans

## Planned

### Q1 2027

- [ ] **NAS rebuild**: move TrueNAS to proper server hardware with more
      storage spread over two vdevs and a separate fast pool.

    - **Platform**: an ASRock Rack ROMED8-2T with an EPYC 7302P and 64 GB of
      ECC RAM, in a 4U SilverStone RM45-360 with 13 hot-swap bays.
    - **Bulk pool**: two 6-wide RAIDZ2 vdevs, one of 6 × 22 TB and one of
      6 × 14 TB. The 14 TB disks come from the current NAS.
    - **Fast pool**: 2 × 2 TB NVMe, mirrored, for apps and AI models.
    - **No L2ARC**: an earlier version of this plan had one, but RAM already
      serves about 96% of reads.
    - **Migration**: build the new NAS next to the old one, copy the data to
      the 22 TB vdev over 10GbE, then cut over. The old NAS stays untouched as
      a fallback for 1-2 weeks before its 14 TB disks are wiped and added as
      the second vdev.

- [ ] **Second rack**: add a second rack with dedicated top-of-rack and
      management switches, and better power distribution through PDUs.

### Postponed

- [ ] **Network restructure**: rework the network's structure so it scales to
      multiple sites.

    - **Naming convention**: one strict naming scheme for everything on the
      network. Names encode the site, device type and role, and the same
      scheme applies to VLANs and networks.
    - **Domain names**: move to new domain names that fit the naming scheme.
      These are already registered.
    - **IP addressing**: new IP ranges that follow the same structure, so an
      address shows which site and network it belongs to.
    - **IoT network**: a separate VLAN for speakers and smart devices. Apps on
      the [Home LAN](../infrastructure/networking/index.md#home-lan-for-pods)
      through Multus move along with the devices they talk to.

## Completed

### Q3 2026

- [x] **Upgrading to more powerful hardware**: replace the Lenovo M920q units
      and the self-built server with three Minisforum MS-01 units as Proxmox VE
      hosts.

    Done differently: the cluster now runs on 2 × Lenovo M920x and
    1 × Lenovo M90q Gen 5, going from 15 to 48 CPU cores. See
    [Hardware](../infrastructure/hardware/index.md).

- [x] **Expanding network capacity**: add an aggregation switch, because the
      existing 10G SFP+ ports were at capacity. This also follows networking
      best practices.

    Done: a UniFi USW Aggregation now connects the cluster nodes and the NAS.

- [x] **Dedicated NAS hardware**: move TrueNAS from a virtualized setup with
      hardware passthrough to bare metal on the existing 3U server.

    Done: TrueNAS SCALE runs bare metal. See [Hardware → NAS](../infrastructure/hardware/index.md#nas).

- [x] **Better power management**: upgrade to a more powerful UPS and add a
      managed PDU for better power distribution and management.

    Done: a UniFi UPS 2U (1500 VA) is in the rack and monitored by
    `nut-exporter`.

## Dropped

- [ ] ~~**Building a distributed storage foundation**: run Ceph directly on the
      Proxmox VE cluster, with Kubernetes consuming it through
      `rook-ceph-operator` only.~~

    No more virtualization: the cluster is bare metal now, and Rook-Ceph runs
    inside Kubernetes. Proxmox and Ceph competing for disk I/O was... not
    great. See [Storage](../infrastructure/storage/index.md).

- [ ] ~~**Optimizing inter-node connectivity**: 20G Thunderbolt networking
      between the cluster nodes, plus dedicated 10G SFP+ links for virtualized
      Kubernetes nodes.~~

    Not possible with the current hardware.
