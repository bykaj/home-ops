---
description: The CloudNative-PG component that backs every app database
---

# PostgreSQL

Every app that needs PostgreSQL gets its own [CloudNative-PG](https://cloudnative-pg.io)
cluster from the shared
[`kubernetes/components/database/postgres`](https://github.com/bykaj/home-ops/tree/main/kubernetes/components/database/postgres)
component. There is no shared database server. Apps that need MySQL or
MariaDB use the [MariaDB](mariadb.md) component instead.

## Using the component

Add the component and its health check to the app's Flux Kustomization:

```yaml
spec:
  components:
    - ../../../../components/database/postgres
  healthCheckExprs:
    - apiVersion: postgresql.cnpg.io/v1
      kind: Cluster
      current: has(status.conditions) && status.conditions.exists(e, e.type == 'Ready' && e.status == 'True')
  healthChecks:
    - apiVersion: postgresql.cnpg.io/v1
      kind: Cluster
      name: myapp-postgres
      namespace: <namespace>
  postBuild:
    substitute:
      APP: *app
```

Flux only evaluates `healthCheckExprs` for the resources listed in
`healthChecks` (or with `wait: true`), so both are needed. The expression only
defines `current`: a cluster that is still starting or switching over counts as
in progress until the Kustomization's timeout, instead of failing at once.

| Variable | Default | Notes |
| --- | --- | --- |
| `APP` | _(required)_ | Name of the consuming app; used for cluster, Secret and backup paths |
| `POSTGRES_USERNAME` | `${APP}` | Owner role created on initial bootstrap |
| `POSTGRES_DATABASE` | `${APP}` | Database created on initial bootstrap |
| `POSTGRES_BACKUP_SCHEDULE` | `23 0 * * *` | Cron schedule for the local NFS dump. Set it per app to `<minute> 0 * * *` with the minute from `just k8s cron-minute <app>`, so the dumps are spread over the hour |
| `POSTGRES_BASE_BACKUP_SCHEDULE` | `0 40 4 * * *` | Barman base backup to Garage: six fields, seconds first, in the operator's time zone (Europe/Amsterdam, injected by k8tz, like the MariaDB operator's). Set it per app to its own slot in the 04:xx hour, see [Backups](#backups) |

A brand-new database needs one extra label on first deploy. See
[New Database](../../operations/runbooks/new-database.md).

## Connecting from an app

CNPG names everything after the `Cluster`, `${APP}-postgres`. It generates a
`${APP}-postgres-app` Secret with the keys `uri`, `jdbc-uri`,
`username`, `password`, `host`, `port`, `dbname` and `pgpass`. In an
app-template HelmRelease:

```yaml
env:
  DATABASE_URL:
    valueFrom:
      secretKeyRef:
        name: "${APP}-postgres-app"
        key: uri
```

`uri` points at the read-write primary Service `${APP}-postgres-rw`. There is no
PgBouncer `Pooler`. Apps connect directly. If transaction-mode pooling is
ever needed, add a CNPG `Pooler` per
cluster.

## Bootstrap behavior

By default the `Cluster` bootstraps with `bootstrap.recovery` from Barman at
`s3://postgresql/${APP}/${POSTGRES_DATABASE}/`. Delete the `Cluster` CR and its
PVCs, and it rebuilds from the latest base backup plus WAL replay.

Same-path, same-`serverName` rebuilds work because of the
`cnpg.io/skipEmptyWalArchiveCheck: enabled` annotation. The recovered cluster
inherits the source's `system_identifier` and writes new WAL on a new timeline,
so names don't collide.

## Backups

Every database is backed up in two independent ways, both to the NAS:

| What | Tool | Where | When | Kept |
| --- | --- | --- | --- | --- |
| Base backups and WAL | Barman Cloud plugin (`ScheduledBackup` `${APP}-daily`) | Garage, `s3://postgresql/${APP}/${POSTGRES_DATABASE}/` | WAL continuously, base backup daily in the app's [slot](#base-backup-slots) | 14 days |
| Logical dump (`pg_dump`) | [postgres-backup-local](https://github.com/prodrigestivill/docker-postgres-backup-local) | NAS, `/mnt/vault/Backups/Database/${APP}` | Daily, `POSTGRES_BACKUP_SCHEDULE` | 7 daily, 4 weekly, 1 monthly |

The base backup plus the WAL written after it is what a cluster
[rebuilds from](#bootstrap-behavior). The dump is a plain copy that doesn't
depend on CNPG or Garage.

Take a base backup outside the schedule, for example before a risky change,
with:

```sh
just k8s db-backup <namespace> <app>
```

### Base backup slots

Base backups start eight minutes apart, so they don't all upload to Garage at
once. Times are Europe/Amsterdam:

| Time | App |
| --- | --- |
| 04:00 | autobrr |
| 04:08 | immich |
| 04:16 | litellm |
| 04:24 | mail-archiver |
| 04:32 | paperless |
| 04:40 | windshift |
| 04:50 | _Taken: MariaDB physical backup_ |

For a new app, pick a free slot at least eight minutes from every other one,
set it as `POSTGRES_BASE_BACKUP_SCHEDULE` and add it to this table.

!!! note "Base backup fails with HTTP 499 on `UploadPart`"

    Traefik, which sits in front of Garage, answers 499 when a single upload
    takes longer than its read timeout. That happens when the NAS is too busy,
    for example with several base backups at once or heavy disk reads. The slots
    and the 10-minute timeout on the
    [Garage S3 route](../../platforms/docker/index.md#05-garage) are there to
    prevent it. A failed base backup doesn't stop WAL archiving, so the
    database can still be restored from the previous one.

### Local dumps

- **Folder:** `/mnt/vault/Backups/Database/${APP}` must exist on the NAS before
  the first dump, see
  [New Database](../../operations/runbooks/new-database.md#1-deploy-with-the-init-label).
- **Version:** the image's major tag is its `pg_dump` version and has to match
  the server's, because a dump from a newer `pg_dump` may not restore into an
  older server. Renovate's "Keep PostgreSQL on version 18.x" rule holds it
  back; bump both together when the clusters move to a new major.

## Administration

Manage the databases through [pgAdmin](https://www.pgadmin.org) in the `default`
namespace.
