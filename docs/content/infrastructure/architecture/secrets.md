---
description: How runtime secrets reach the cluster, the NAS, bootstrap tooling and GitHub Actions
---

# Secrets

Runtime secrets never live in Git. Everything resolves from three 1Password
vaults:

| Vault | Holds | Read by |
|---|---|---|
| `Homelab` | App and NAS stack secrets | The cluster (Connect), the NAS (doco-cd), a workstation (`op`) |
| `Automation` | CI credentials | GitHub Actions, and the cluster for the few it shares with the workflows |
| `Infrastructure` | The Talos secrets (`talos`), `kubeconfig` and `talosconfig` (`cluster`), the TrueNAS admin password (`truenas`), doco-cd's service account token (`doco-cd`) | A workstation (`op`) only |

GitHub never reads `Homelab`.

!!! warning "Keep `Infrastructure` out of reach of every token"

    Its items give full control of the cluster and the NAS. Never grant the Connect
    server, the doco-cd service account or the GitHub Actions service account
    access to it, and don't add it to the `onepassword` `ClusterSecretStore`.
    A leaked token then can't be used to read the Talos CA keys, an admin
    config or the NAS password.

## Kubernetes: External Secrets

[External Secrets Operator](https://external-secrets.io) reads from
[1Password Connect](https://github.com/1Password/connect) through the
`onepassword` `ClusterSecretStore`. Apps declare an `ExternalSecret`
that maps 1Password fields to keys in a Kubernetes `Secret`:

```yaml
apiVersion: external-secrets.io/v1
kind: ExternalSecret
metadata:
  name: myapp
spec:
  refreshInterval: 5m
  secretStoreRef:
    kind: ClusterSecretStore
    name: onepassword
  target:
    name: myapp-secret
    creationPolicy: Owner
    template:
      engineVersion: v2
      data:
        API_KEY: "{{ .API_KEY }}"
  dataFrom:
    - extract:
        key: myapp
```

The store searches two vaults in order: `Homelab` first, then `Automation`.
An item name found in `Homelab` always wins; `Automation` only supplies items
that exist there alone, like `github-bot`, whose GitHub App credentials the
home-ops runners and konflate use as well as the workflows. That keeps one
copy of the item, so a key rotation reaches both. The flip side: an item
missing from `Homelab` (renamed, deleted) silently resolves from `Automation`
if a same-named item exists there, instead of failing.

`PushSecret`s (the TLS certificates in `network`) follow the same order. A new
item is created in `Homelab`, the first vault; an existing one is updated
wherever it's found. Don't give an `Automation` item the name of a pushed
item, or a missing `Homelab` copy would send that certificate's private key to
the vault GitHub workflows read.

The Connect token must be able to read both vaults. The store's validation
fetches every listed vault, so one the token can't read makes the whole store
not ready, for every `ExternalSecret`: grant access in 1Password before adding
a vault here.

Random values that don't need to live in 1Password (tokens, passwords) come
from a `ClusterGenerator` instead, with `refreshPolicy: CreatedOnce`.

Force a refresh with `just k8s sync-es <namespace> <name>`, or all at once with
`just k8s sync es`.

!!! note "Chicken and egg"

    1Password Connect needs its own credentials before External Secrets can
    work. The bootstrap stage renders those Secrets (plus the Cloudflare tunnel
    ID) through `op inject` and applies them before the controllers start. See
    [Bootstrap](../../operations/runbooks/bootstrap.md).

## NAS: doco-cd

Compose-level secrets are declared in
[`docker/nas/.doco-cd.yaml`](https://github.com/bykaj/home-ops/blob/main/docker/nas/.doco-cd.yaml)
under `external_secrets` as `op://Homelab/<item>/<field>` references. doco-cd
resolves them at deploy time and exposes them as variables, which the compose
files consume as `${VAR_NAME}`.

```yaml
external_secrets:
  GARAGE_ADMIN_TOKEN: op://Homelab/garage/ADMIN_TOKEN
```

doco-cd itself signs in with a service account token, `1PW_SA_TOKEN` in the
`doco-cd` item of the `Infrastructure` vault. `just bootstrap docker nas` writes
it to the NAS. doco-cd's other secrets stay in the `doco-cd` item in `Homelab`.

## Workstation: `op inject`

Talos machine configs and bootstrap manifests contain `op://` references that
are resolved locally with the 1Password CLI:

```sh
minijinja-cli <template> | op inject
```

That is the `template` recipe in the root `.justfile`, used by
`just talos render-config` and `just bootstrap`. A signed-in `op` session is a
prerequisite for both. The Talos secrets and the client configs come from the
`Infrastructure` vault, the bootstrap Secrets from `Homelab`.

## GitHub Actions: `Automation` vault

Workflows load their credentials with
[`1password/load-secrets-action`](https://github.com/1password/load-secrets-action)
and a service account whose token is the repository secret
`OP_SERVICE_ACCOUNT_TOKEN`. That service account can only read the
`Automation` vault, never `Homelab`:

```yaml
- name: Load Secrets
  uses: 1password/load-secrets-action@<sha> # v5.0.1
  id: load-secrets
  env:
    OP_SERVICE_ACCOUNT_TOKEN: ${{ secrets.OP_SERVICE_ACCOUNT_TOKEN }}
    GITHUB_BOT_APP_CLIENT_ID: op://Automation/github-bot/GITHUB_BOT_APP_CLIENT_ID
```

| Item | Used for |
|---|---|
| `github-bot` | GitHub App token for Renovate, labeler, tag and the review bot; the cluster reads it too (home-ops runners, konflate) |
| `docker-hub` | Authenticated Docker Hub lookups in Renovate |
| `claude-review` | Review bot OAuth token |

The same service account is used by the public
[bykaj/containers](https://github.com/bykaj/containers) repository, which
also reads a `pushover` item for build-failure notifications. Anything in
`Automation` is therefore readable by workflows of a public repository: keep
it to credentials meant for CI, and keep one copy of each item, so a key
rotation can't leave a stale copy behind.
