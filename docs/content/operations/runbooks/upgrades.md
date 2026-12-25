---
description: Talos and Kubernetes upgrades with tuppr, and manual fallbacks
---

# Upgrades

## Automatic (tuppr)

[tuppr](https://github.com/home-operations/tuppr) handles Talos and Kubernetes
upgrades declaratively. The target versions are pinned in two places, and
Renovate's `talos` and `kubernetes` groups update them together in one PR each
(the Talos group also bumps `talosctl` in `.mise/config.toml`):

- [`kubernetes/talos/version.yaml`](https://github.com/bykaj/home-ops/blob/main/kubernetes/talos/version.yaml):
  used by `just talos` and bootstrap
- [`kubernetes/apps/system-upgrade/tuppr/upgrades/`](https://github.com/bykaj/home-ops/tree/main/kubernetes/apps/system-upgrade/tuppr/upgrades):
  the `TalosUpgrade` and `KubernetesUpgrade` resources

Each Talos release supports a fixed range of Kubernetes minors (Talos 1.14:
1.32 to 1.37). Before every run, the
[Renovate workflow](https://github.com/bykaj/home-ops/blob/main/.github/workflows/renovate.yaml)
reads that range from Talos's `pkg/machinery/compatibility` package for the
`talos_version` in `version.yaml` and only allows kubelet versions inside it.
So a new Kubernetes minor is only proposed after the Talos upgrade that
supports it is merged, and an open Kubernetes PR that the pinned Talos doesn't
support is closed. If the range can't be read, the workflow fails instead of
running without the cap.

Merging the PR is the upgrade. tuppr upgrades one node at a time
(`rebootMode: powercycle` for Talos), and only starts each step when:

- no Kopiur `Snapshot` is `Running`
- no Kopiur `Restore` is `Resolving` or `Restoring`
- the `CephCluster` reports `HEALTH_OK`
- Talos only: every CNPG `Cluster` is `Ready` with all its instances
- Talos only: every `MariaDB` is `Ready`

Nodes due for an upgrade get the `tuppr.home-operations.com/outdated` taint.
Ceph daemons tolerate it, so they aren't evicted early.

### Alerts during an upgrade

While a Talos upgrade runs, tuppr holds an Alertmanager silence for every alert
except `Tuppr*` and `Watchdog`, because rebooting nodes sets off Ceph, etcd and
CNPG alerts. This also hides unrelated alerts, such as those for the NAS or the
UPS; they stay visible in the Alertmanager UI. The silence ends with the
upgrade, or after 2 hours if the upgrade is still running. Kubernetes upgrades
don't reboot nodes and aren't silenced.

### What normal looks like

A full rolling Talos upgrade takes a while and logs some alarming but harmless
events:

- image pre-pull retries before a node starts
- CNPG's Barman plugin pods being evicted and rescheduled
- Envoy taking around 3 minutes to drain connections
- the Ceph OSD's `expand-bluefs` init step taking around 75 seconds after a
  reboot

Watch progress with:

```sh
kubectl get talosupgrade,kubernetesupgrade
kubectl -n system-upgrade logs -l app.kubernetes.io/name=tuppr -f
```

If the upgrade fails with a node still cordoned, see
[KB-020](../troubleshooting/kb/020-talos-drain-cnpg-shutdown-hang.md).
`TupprUpgradeFailed` alerts on that.

An upgrade that waits on a health check doesn't fail; it waits until the check
passes, and `TupprUpgradeStuckHealthChecking` alerts after 30 minutes. The
status message names the failing check. The upgrade continues by itself once
the check passes, without a reset.

When it's done, run the [Health Check](health-check.md).

## Manual

When tuppr can't be used (it's broken, or a node needs a one-off), use the
`just talos` recipes. Each one asks for confirmation.

```sh
just talos upgrade-node <node>        # Talos, using the node's schematic image
just talos upgrade-k8s <version>      # Kubernetes, across the cluster
```

Upgrade one node at a time, and wait for `ceph status` to return to
`HEALTH_OK` before moving to the next.

## Changing the schematic

Adding a system extension or kernel argument changes the schematic ID, and
therefore the installer image. Edit `kubernetes/talos/schematic.yaml.j2`, then
run `just talos upgrade-node <node>` for each node to move it onto the new
image at the current Talos version.

## Applying machine config changes

Most changes to the Talos templates apply without a reboot:

```sh
just talos render-config <node> | talosctl -n <node> apply-config -f /dev/stdin --dry-run
just talos apply-node <node>
```
