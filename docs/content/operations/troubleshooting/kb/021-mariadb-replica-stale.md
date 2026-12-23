---
description: A MariaDB replica reports Ready and no lag but no longer receives changes
---

# KB-021: MariaDB replica is stale but reports Ready

## Symptom

A `MariaDB` is `Ready` and every replica shows running threads and
`Seconds_Behind_Master: 0`, but one replica's GTID doesn't move. After a
failover, a former primary can fail with:

```text
Got fatal error 1236 from master when reading data from binary log: 'Error:
connecting slave requested to start from GTID 0-10-15337, which is not in the
master's binlog.
```

`MariadbReplicaChained` fires after 10 minutes and names the replica and the
replica it follows.

## Cause

In the switchover during a drain, mariadb-operator (26.10.2) doesn't repoint a
replica that isn't ready, and doesn't do it later either
([mariadb-operator#2013](https://github.com/mariadb-operator/mariadb-operator/issues/2013),
[#2014](https://github.com/mariadb-operator/mariadb-operator/issues/2014)).
The replica keeps following the old primary, which has become a replica
itself. With `log_slave_updates` off it forwards nothing, so the replica is
frozen. Lag is measured against the server it follows, so it stays at 0.

The replica that isn't promoted is unready because its source is the primary
being drained. Once that primary is gone, the agent's readiness probe can't
determine the lag, and its liveness probe fails on the IO thread error, so
with the default thresholds (3 x 10 s) the replica is unready or restarting
within 30 seconds. A switchover that takes longer skips it. The component
raises both thresholds to 30 (5 minutes), long enough for a switchover that
waits for the drained node to come back.

If such a replica is promoted, the transactions it missed are lost. Another
replica that has them diverges from the new primary (error 1236).

## Fix

1. Compare the replicas with the primary:

    ```sh
    kubectl -n <namespace> get mariadb <app>-mariadb -o json |
      jq '.status | .currentPrimary, (.replication.replicas | map_values(.gtidCurrentPos))'
    kubectl -n <namespace> exec <pod> -c mariadb -- sh -c \
      'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" -e "SHOW ALL SLAVES STATUS\G"' |
      grep Master_Host
    ```

2. Before changing anything, check whether the replica has transactions the
   primary lacks. Compare the tables with `CHECKSUM TABLE`, and take a
   `mariadb-dump` of the replica.
3. Point the replica at the primary. If it has diverged, it fails with 1236 and
   the operator deletes its data and rebuilds it from a backup:

    ```sh
    kubectl -n <namespace> exec <pod> -c mariadb -- sh -c \
      'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" -e "STOP ALL SLAVES; CHANGE MASTER TO MASTER_HOST=\"<primary-pod>.<app>-mariadb-internal.<namespace>.svc.cluster.local\"; START ALL SLAVES"'
    ```

tuppr's MariaDB health check holds a Talos upgrade while replicas are at
different GTIDs.

`log_slave_updates` would keep a chained replica up to date, but it is left
off: the operator's point-in-time recovery builds its timeline from each
server's own binlogs, and with it on those would also hold other servers'
transactions.

## Seen

2026-11-25, during the Talos 1.14.7 upgrade: `seafile-mariadb-2` was promoted
without nine transactions of the previous primary, and `seafile-mariadb-1` was
left following a replica. All 198 tables had the same checksum on all three.

2026-12-09, during the Talos 1.14.8 upgrade: in the switchover from
`seafile-mariadb-1` to `-0` while k8s-01 drained, `-2` had just restarted and
kept following `-1`. The MariaDB health check held the upgrade before k8s-03
for 8 hours, unnoticed (since then `TupprUpgradeStuckHealthChecking` alerts).
Repointing `-2` at `-0` caught up at once, without error 1236, and the upgrade
continued.

2026-12-23, twice during the Talos 1.15.0 upgrade. In the k8s-01 drain
(`-1` to `-0`), `-2` kept following `-1` and held the upgrade for 10 minutes.
In the k8s-02 drain, `-2`'s liveness probe restarted it as soon as `-0` was
gone, and the switchover to `-1` waited 3.5 minutes for k8s-02 to come back
(Seafile had no writable primary meanwhile). `-2` then followed `-0`. Both
times repointing caught up at once, without error 1236. The component's probe
thresholds and the `MariadbReplicaChained` alert came out of this.
