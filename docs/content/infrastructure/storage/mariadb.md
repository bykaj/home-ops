---
description: The mariadb-operator component for apps that need MySQL or MariaDB
---

# MariaDB

Apps that need MySQL or MariaDB get their own
[MariaDB](https://mariadb.org) from the shared
[`kubernetes/components/database/mariadb`](https://github.com/bykaj/home-ops/tree/main/kubernetes/components/database/mariadb)
component, run by [mariadb-operator](https://github.com/mariadb-operator/mariadb-operator)
(in the `database` namespace): a single instance on Ceph RBD, hourly physical
backups to Garage S3, a restore from S3 when the instance is created, and a
nightly dump to the NAS. Unlike the [PostgreSQL](postgres.md) component it
doesn't replicate; see [Topology](#topology) for why.

## Using the component

Add the component and its health check to the app's Flux Kustomization:

```yaml
spec:
  components:
    - ../../../../components/database/mariadb
  healthCheckExprs:
    - apiVersion: k8s.mariadb.com/v1alpha1
      kind: MariaDB
      current: has(status.conditions) && status.conditions.exists(e, e.type == 'Ready' && e.status == 'True')
  healthChecks:
    - apiVersion: k8s.mariadb.com/v1alpha1
      kind: MariaDB
      name: myapp-mariadb
      namespace: <namespace>
  postBuild:
    substitute:
      APP: *app
      MARIADB_BACKUP_SCHEDULE: "<minute> 0 * * *"
```

Flux only evaluates `healthCheckExprs` for the resources listed in
`healthChecks` (or with `wait: true`), so both are needed.

The app's HelmRelease needs `dependsOn: []`: the component appends
`mariadb-operator` to it.

| Variable | Default | Notes |
| --- | --- | --- |
| `APP` | _(required)_ | Name of the consuming app; used for the `MariaDB`, its Secrets and the backup paths |
| `MARIADB_USERNAME` | `${APP}` | User created with the instance; can't change afterwards |
| `MARIADB_DATABASE` | `${APP}` | Database created with the instance, the user gets all privileges on it; can't change afterwards |
| `MARIADB_MAX_USER_CONNECTIONS` | `100` | Connection limit of that user. The operator would give it a fixed 20, which Seafile exceeds at idle |
| `MARIADB_BACKUP_SCHEDULE` | `23 0 * * *` | Cron schedule for the dump to the NAS. Set it per app to `<minute> 0 * * *` with the minute from `just k8s cron-minute <app>` |
| `MARIADB_TIMELINE` | `1` | Backup generation in S3: backups go to and restores come from `s3://mariadb/${APP}/v<timeline>/base/`, see [Rebuilding](#rebuilding) |

A brand-new database has no backup to restore yet. Deploy it once with the
label `components.database/mariadb: init` on the Flux Kustomization: a patch
in `cluster-apps` then removes `bootstrapFrom` and the instance starts empty.
Remove the label once the first physical backup has completed (the
`PhysicalBackup` takes one right away), as with
[PostgreSQL](../../operations/runbooks/new-database.md#3-remove-the-label).
Right after that change is applied, mark the instance as initialized:

```sh
just k8s mariadb-mark-initialized <namespace> <app>
```

!!! warning "Without this step the operator stops managing the instance"

    mariadb-operator only sets the `Initialized` condition at the end of a
    `bootstrapFrom` restore. An instance created without `bootstrapFrom` (the
    init label) doesn't have it, so once the label is gone the operator tries
    to restore into the existing PVC and stops with "Init error: storage PVCs
    already exist" (`Ready=False`). The database keeps running, but the
    operator does nothing else for it: the scheduled backups stop, Users,
    Grants and Databases aren't reconciled, and the app's health check fails. The recipe sets both
    conditions, as a restore would have (`BinlogsReplayed` with reason
    `ReplayBinlogsSkipped`). A `MariaDB` that is later recreated has no
    status yet and restores from `bootstrapFrom` as intended.

Create the NAS dump folder before the first scheduled dump:

```sh
sudo install -d -o 4000 -g 4000 /mnt/vault/Backups/Database/myapp
```

More databases or users (some apps need several) are `Database`, `User` and
`Grant` resources in the app itself, with `mariaDbRef: ${APP}-mariadb`.

## Connecting from an app

The instance is the `${APP}-mariadb` Service on port 3306. The
operator generates the user's password into the `${APP}-mariadb-app` Secret
(key `password`):

```yaml
env:
  DB_HOST: "${APP}-mariadb"
  DB_PASSWORD:
    valueFrom:
      secretKeyRef:
        name: "${APP}-mariadb-app"
        key: password
```

TLS is optional, so clients without TLS can connect.

## Topology

One instance, with its data on `ceph-block`. A node drain moves the pod to
another node and remounts the volume there, which takes the database away for
a minute or two; a lost node doesn't lose the data.

Until 2026-12 the component ran three instances with replication, like
PostgreSQL. mariadb-operator (26.10.2) kept leaving a replica frozen on the
old primary after a switchover during a node drain, four times in three Talos
upgrades ([KB-021](../../operations/troubleshooting/kb/021-mariadb-replica-stale.md)),
and a switchover that waited for a drained node took the database away for
minutes anyway. The databases are small (Seafile's is about 15 MB), so a
single instance with hourly backups is simpler and loses little. The cost is
point-in-time recovery: the operator only supports binlog archiving with
replication, and replication needs at least two instances.

The root password comes from the `mariadb` 1Password item
(`MARIADB_ROOT_PASSWORD`), shared by every instance: a restore needs the root
password the backup was taken with, so it can't be generated per cluster.

## Upgrades

The image stays on MariaDB's LTS releases: 11.8, and from 12 on the `.3`
release of each major (12.3, 13.3, ...). The other minors are rolling
releases with about six months of support, so Renovate's `allowedVersions`
rule in `.renovaterc.json5` doesn't offer them.

An update restarts the instance. With
`updateStrategy.mariadbAutoUpgradeEnabled`, it runs
`mariadb-upgrade` on start, which migrates the system tables after a major
upgrade and does nothing otherwise. MariaDB doesn't support downgrades, so
take a backup with `just k8s db-backup <namespace> <app>` before merging
a major upgrade; going back means [rebuilding](#rebuilding) from it.

## Backups

All in the `mariadb` Garage bucket, under the app's name, plus a dump on the
NAS:

| What | Resource | Where | When | Kept |
| --- | --- | --- | --- | --- |
| Physical backups (`mariadb-backup`) | `PhysicalBackup` `${APP}-mariadb-v<timeline>` | `s3://mariadb/${APP}/v<timeline>/base/` | Hourly at minute 50, and once right after creation | 14 days |
| Logical dump (`mariadb-dump`) | `Backup` `${APP}-mariadb-dump` | NAS, `/mnt/vault/Backups/Database/${APP}` | `MARIADB_BACKUP_SCHEDULE` | 30 days |

The S3 credentials are `MARIADB_S3_ACCESS_KEY_ID` and
`MARIADB_S3_SECRET_ACCESS_KEY` in the `mariadb` 1Password item; the component
copies them into the `${APP}-mariadb` Secret.

The newest physical backup is the recovery point, so a restore loses at most
the last hour of changes. Older binlog archives from the replicated setup stay
in S3 under `v<timeline>/binlogs/`; nothing reads them anymore.

Take a backup outside the schedule, for example before a risky change, with:

```sh
just k8s db-backup <namespace> <app>
```

It sets a new `spec.schedule.onDemand` on the app's scheduled (not suspended)
`PhysicalBackup`, found through its `mariaDbRef`, which runs it once. Flux
leaves that field alone, because it isn't in the manifest. The backup counts toward the 14-day retention like
the scheduled ones.

## Rebuilding

A new `MariaDB` (deleted together with its PVC, or on a fresh cluster)
restores through `bootstrapFrom`: the operator restores the newest backup of
the `PhysicalBackup` `${APP}-mariadb-v<timeline>`. Stop the app first, so
nothing is written after that backup:

1. `flux suspend ks <app> -n <namespace>`, and scale the app's workloads to 0.
2. `just k8s db-backup <namespace> <app>`, and wait for the `PhysicalBackup`
   to report the backup as complete.
3. Delete the `MariaDB` `${APP}-mariadb` and its PVC
   `storage-${APP}-mariadb-0`.
4. `flux resume ks <app> -n <namespace>`. Flux recreates the `MariaDB`, which
   restores the backup and then takes a fresh one. Scale the app's workloads
   back up by hand: resuming keeps the manual scale.

The timeline stays the same. `MARIADB_TIMELINE` only needs a bump to start
over in an empty prefix, and the instance then has nothing to restore until
the first backup there.

`storage` and `schedule` can't change on a `PhysicalBackup`, so a change to
either means deleting the `PhysicalBackup` object and letting Flux recreate
it. Its backups in S3 stay, and a recreated one keeps using them.
