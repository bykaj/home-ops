# mariadb

mariadb-operator backed MariaDB component for apps that need MySQL or MariaDB. It creates a single
`${APP}-mariadb` instance on `ceph-block` with hourly physical backups to S3, a restore from the newest one when it
is created, and daily dumps to NFS.

- [MariaDB](https://docs.bykaj.com/infrastructure/storage/mariadb/) ([source](../../../../docs/content/infrastructure/storage/mariadb.md)):
  substitution variables, connecting from an app, the `components.database/mariadb: init` label, backups, and
  rebuilding

```sh
just k8s db-backup <namespace> <app>   # manual physical backup
```
