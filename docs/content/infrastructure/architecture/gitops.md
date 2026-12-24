---
description: How Flux, doco-cd and Renovate turn commits into running state
---

# GitOps

There is no separate deploy step. Pushing to `main` is the deploy.

## Kubernetes: Flux

Flux's top-level Kustomization, `cluster-apps`
([`kubernetes/clusters/main/apps.yaml`](https://github.com/bykaj/home-ops/blob/main/kubernetes/clusters/main/apps.yaml)),
points at `./kubernetes/apps` and recurses: it finds the top-most
`kustomization.yaml` in each namespace directory and applies what it lists.
That is usually the `Namespace` plus one Flux `Kustomization` (`ks.yaml`) per
app. Each app's `Kustomization` then applies the `HelmRelease` and related
resources from its `app/` directory.

A GitHub webhook `Receiver`
([`receiver.yaml`](https://github.com/bykaj/home-ops/blob/main/kubernetes/apps/flux-system/flux-instance/app/receiver.yaml))
triggers reconciliation on every push. After merging, verify the result. There
is no need to run `flux reconcile`.

### Cluster-wide defaults

`cluster-apps` patches every Flux `Kustomization` and `HelmRelease` it manages,
so individual apps don't repeat this boilerplate:

| Applied to | Default |
| --- | --- |
| `Kustomization` | `retryInterval: 2m`, `timeout: 15m`, `deletionPolicy: WaitForTermination` |
| `HelmRelease` install | `crds: CreateReplace`, strategy `RetryOnFailure` |
| `HelmRelease` upgrade | `crds: CreateReplace`, `cleanupOnFail`, strategy `RemediateOnFailure` (2 retries, remediate last failure) |
| `HelmRelease` | `timeout: 15m`, `maxHistory: 3` (each revision is a `helm.sh/release.v1` Secret holding the whole chart, and they make up most of etcd) |

`cluster-apps` itself uses `deletionPolicy: Orphan`, so deleting or
recreating it (for example during a re-bootstrap) leaves the apps it applied
running instead of deleting all of them.

Two label-driven patches handle brand-new databases: a CNPG `Cluster` gets a
plain `initdb` bootstrap when its Flux Kustomization carries
`components.database/postgres: init` (see
[New Database](../../operations/runbooks/new-database.md)), and a `MariaDB`
loses its `bootstrapFrom` with `components.database/mariadb: init` (see
[MariaDB](../storage/mariadb.md)).

### Dependencies

Apps declare ordering through `dependsOn`. In the example below, `plex` is not
deployed or upgraded until `rook-ceph-cluster` is healthy:

```mermaid
graph TD
    A>Kustomization: rook-ceph] -->|Creates| B[HelmRelease: rook-ceph]
    A -->|Creates| C[HelmRelease: rook-ceph-cluster]
    C -->|Depends on| B
    D>Kustomization: plex] -->|Creates| E(HelmRelease: plex)
    E -->|Depends on| C
```

CRDs for the core operators are installed out-of-band during
[bootstrap](../../operations/runbooks/bootstrap.md), so Kustomizations that only consume
CRD-backed resources don't need `dependsOn` chains.

## NAS: doco-cd

[doco-cd](https://github.com/kimdre/doco-cd) runs on the NAS. A GitHub push
webhook triggers a deploy on every push to `main`, and it also polls `main`
every hour as a fallback (`reconciliation.interval: 3600`). It auto-discovers
stacks one directory deep under `docker/nas/` and deletes stacks whose
directory disappears. Its own stack (`00-doco-cd`) is one of them, so doco-cd
updates itself. See [Docker](../../platforms/docker/index.md#webhook).

## Dependency updates: Renovate

Renovate scans the **entire** repository and opens a PR for each update it
finds: Helm charts, container images, Talos and Kubernetes versions, tools in
`.mise/config.toml`, and GitHub Actions. Configuration lives in
[`.renovaterc.json5`](https://github.com/bykaj/home-ops/blob/main/.renovaterc.json5)
and extends
[home-operations/renovate-presets](https://github.com/home-operations/renovate-presets).
Open PRs are only rebased when they conflict with `main` (`rebaseWhen:
conflicted`), not every time `main` moves.

LiteLLM releases wait 3 days before Renovate proposes them (`minimumReleaseAge`),
after a compromised release was pulled within hours
([BerriAI/litellm#47826](https://github.com/BerriAI/litellm/issues/47826)).
Renovate only gets release timestamps from Docker Hub, not from ghcr.io or
Quay, so the image comes from `docker.io/litellm/litellm`; on a ghcr.io image
the rule would hold every update indefinitely. LiteLLM has more than 1,000
tags, more than Docker Hub lists to anonymous requests, so the Renovate
workflow signs in with a read-only Docker Hub token from `op://Automation/docker-hub`
(see [KB-015](../../operations/troubleshooting/kb/015-renovate-release-age-holds-forever.md)).

### Yanked images

Every 2 hours the
[Yanked Images](https://github.com/bykaj/home-ops/blob/main/.github/workflows/yanked-images.yaml)
workflow checks that every pinned image still exists upstream: all images Flux
renders for the cluster (`flate get images`) and all images in the
`docker/<host>` compose files. It checks both the digest and the tag of each
image. Upstreams rarely delete a published release; when they do it is often
because it was compromised, which is how the LiteLLM incident first showed up.
A tag or digest the registry explicitly reports as gone (`MANIFEST_UNKNOWN` or
`NAME_UNKNOWN`) opens a `type/security` issue, one per image, naming the files
that pin it. Other errors (rate limits, auth, network) only produce workflow
warnings. The check is in `scripts/check-yanked-images.sh` and can be run
locally against a file of image references.

If a run itself fails, nothing or only part of the list was checked, so the
workflow opens one `type/security` issue, "Yanked Images workflow is failing".
Close it once the workflow passes again: no new one is opened while it is open.

Talos and Kubernetes version bumps are applied by tuppr once merged. See
[Upgrades](../../operations/runbooks/upgrades.md).
