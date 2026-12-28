---
description: How the LiteLLM gateway wires models, MCP servers, keys and clients together
---

# AI

The cluster runs no models of its own. Everything AI goes through one
gateway, [LiteLLM](https://github.com/BerriAI/litellm) in the `ai` namespace,
which forwards model calls to hosted providers and MCP calls to a set of MCP
servers. Apps and workstations hold a scoped LiteLLM key, never a provider key.
Per-server details and gotchas are in [App Notes](app-notes.md#litellm).

## Overview

```mermaid
graph LR
    cc(Claude Code / Desktop<br/>on a Mac) -->|litellm.bykaj.app/mcp/| int[envoy-internal]
    int --> proxy[LiteLLM proxy]
    phone(Browser / Hermes app) -->|hermes.bykaj.app| int2[envoy-internal]
    int2 --> hermes[Hermes]
    hermes -->|litellm.ai.svc:4000<br/>/v1 and /mcp/| proxy
    apps(Karakeep, Paperless, Windshift,<br/>Seafile, kguardian) -->|litellm.ai.svc:4000/v1| proxy
    proxy --> models[(MiniMax, OpenAI,<br/>Scaleway)]
    proxy --> mcp[MCP servers]
    proxy --- pg[(Postgres)]
    proxy --- df[(Dragonfly)]
    op[litellm-operator] -.->|reconciles CRs| proxy
```

- **Apps in the cluster** call the proxy's Service directly
  (`http://litellm.ai.svc.cluster.local:4000/v1`, OpenAI-compatible).
- **Workstations** reach it at `https://litellm.bykaj.app`, which only has a
  route on `envoy-internal`. They use it for MCP only.
- **Admin UI** logins go through Pocket ID; the API and `/mcp/` take keys (see
  [App Notes](app-notes.md#litellm)).

Everything is declared as custom resources of the
[litellm-operator](https://github.com/home-operations/litellm-operator), which
runs from its own folder,
[`kubernetes/apps/ai/litellm-operator`](https://github.com/bykaj/home-ops/tree/main/kubernetes/apps/ai/litellm-operator)
(Flux Kustomization `litellm-operator`: the operator HelmRelease and its CRDs).
Apps that declare their own LiteLLM keys depend on it. The proxy is split over
two Flux Kustomizations in
[`kubernetes/apps/ai/litellm`](https://github.com/bykaj/home-ops/tree/main/kubernetes/apps/ai/litellm):

| Kustomization | Path | Contents |
| --- | --- | --- |
| `litellm` | `app/` | `LiteLLMProxy`, models, egress policy, ServiceMonitor, Postgres ([postgres](components.md#databasepostgres)), cache ([dragonfly](components.md#databasedragonfly)) and the ChatGPT token volume ([kopiur](components.md#kopiur)) |
| `litellm-mcp` | `mcp/` | MCP servers, the `claude-code` team and key, and the `hermes` team |

Postgres holds keys, teams, users and spend; Dragonfly is the response cache
and router state. Models and MCP servers are file-backed
(`store_model_in_db: false`): Git is the only source, and anything added in the
Admin UI is lost on the next reconcile.

## Models

Each model is a `LiteLLMModel` under `app/models/<provider>/`, named
`<provider>/<model>` in LiteLLM (the name clients and keys use). Provider API
keys come from the `litellm` 1Password item through `litellm-secret`; the
ChatGPT models sign in with a login instead (see below).

| Provider | Models | Notes |
| --- | --- | --- |
| ChatGPT | `gpt-6-luna`, `gpt-6.1-terra`, `gpt-6.2-sol`, `gpt-6.3-astra` | The OpenAI row's GPT-6 models, billed to the ChatGPT Plus subscription instead of `OPENAI_API_KEY`; see [ChatGPT subscription](#chatgpt-subscription) |
| MiniMax | `MiniMax-M3.1-Flash`, `MiniMax-M4` | Each twice: plain names use MiniMax's OpenAI-compatible API (`/v1`, with `reasoning_split`), `-anthropic` names its Anthropic-compatible API (`/anthropic`) |
| OpenAI | GPT-6 Luna, GPT-6.1 Terra, GPT-6.2 Sol, GPT-6.3 Astra, `gpt-4.1-mini`, `gpt-4o-mini`, `text-embedding-3-small` | GPT-6 models use the Responses API and drop `temperature` |
| Scaleway | `deepseek-v4.1-flash-1214`, `gemma-4-26b-a4b-it`, `gemma-4-26b-a4b-it-thinking`, `glm-5.3`, `qwen3-embedding-8b`, `qwen3.5-397b-a17b`, `qwen3.6-35b-a3b` | For apps with personal or cluster data; see [Personal data](#personal-data) |

The MiniMax models have prompt-cache injection points for the system prompt
and the last message; OpenAI caches prompts automatically.

Spend in the Admin UI comes from LiteLLM's bundled cost map (offline mode,
see [App Notes](app-notes.md#litellm)), which has no prices for the `anthropic/`
routes, `MiniMax-M3.1-Flash` or `MiniMax-M4`. The MiniMax models therefore set
MiniMax's official prices themselves (`input_cost_per_token`, `output_cost_per_token` and
`cache_read_input_token_cost` in `params.additional`); update them when MiniMax
changes its pricing. The Scaleway models and `openai/gpt-6.3-astra` (missing from the cost map of LiteLLM
1.114) set their prices the same way. The `chatgpt/` models log $0,
because the subscription isn't billed per token. Instead, the Plus fee ($20 a month from the 20th) is a subscription account
on the ChatGPT account, counted once per billing period. It's set in the Admin
UI and lives only in the database: neither the config nor the operator can
manage subscription accounts yet.

### Personal data

Paperless, Seafile, Karakeep and Windshift hold personal documents, bookmarks
and tasks, and kguardian's assistant sends details of the cluster (traffic,
vulnerabilities), so their keys only allow `scaleway/` models. [Scaleway](https://www.scaleway.com/en/generative-apis/)
hosts open models in Paris, bills per token without a subscription, doesn't
train on requests and by default doesn't store them. The exception is a request
that causes an error or looks like abuse, which it may keep for up to two weeks.
No fallback to another provider is configured: if Scaleway is down, AI in these
apps is down too. Give a new app with personal data the same models.

- The models use LiteLLM's `hosted_vllm/` provider with Scaleway's address. In
  LiteLLM 1.114 its own `scaleway/` provider silently drops `tools` and
  `tool_choice` and has no embeddings, and `openai/` drops the `dimensions` of
  an embedding request.
- Reasoning is switched off (`reasoning_effort: none` in `extra_body`),
  because the proxy would otherwise put it in the answer. Only
  `gemma-4-26b-a4b-it-thinking` and `glm-5.3` reason, at the lowest effort, and keep it
  out of the answer with `merge_reasoning_content_in_choices: false`. A
  `reasoning_effort` in a client's chat request still overrides this, so don't
  set one in the apps.
- After changing an embedding model, the apps' vector indexes must be rebuilt;
  see [Karakeep](app-notes.md#karakeep), [Paperless](app-notes.md#paperless)
  and [Seafile](app-notes.md#extensions).

### ChatGPT subscription

The `chatgpt/` models use LiteLLM's
[ChatGPT provider](https://docs.litellm.ai/docs/providers/chatgpt), which
signs in to the ChatGPT Plus account through the Codex OAuth flow instead of
using an API key. Usage counts against the subscription's rolling and weekly
limits, not API billing. The provider calls `chatgpt.com` (Codex backend) and
`auth.openai.com` (token refresh), which `litellm-egress` allows. The Codex
backend adds its own system prompt to every request and ignores
`response_format` and output token limits, so structured output comes only
from the client's prompt.

The login lives in `auth.json` in `CHATGPT_TOKEN_DIR` (`/app/tokens/chatgpt`).
The `litellm` PVC is mounted at `/app/tokens` with a folder per subscription
provider, and Kopiur backs it up hourly. The proxy rewrites the file
whenever it refreshes the access token, and the refresh token is single-use,
so the file has to be on writable storage that survives restarts: a copy kept
anywhere else (1Password, a Secret) goes stale at the first refresh. The proxy
can't run the device-code login itself, so the file is created on a
workstation and copied in:

1. Sign in, which prints a URL and a code to enter there; it writes
   `~/.config/litellm/chatgpt/auth.json`:

    ```bash
    uvx --from litellm python -c \
      "from litellm.llms.chatgpt.authenticator import Authenticator; Authenticator().get_access_token()"
    ```

2. Copy it onto the volume and restart the proxy, which only loads a
   deployment's login at startup. The proxy only creates the `chatgpt` folder
   when it writes a token, so create it first on a fresh volume:

    ```bash
    pod="$(kubectl -n ai get pod -l app.kubernetes.io/name=litellm -o name | cut -d/ -f2)"
    kubectl -n ai exec "$pod" -- mkdir -p /app/tokens/chatgpt
    kubectl -n ai cp ~/.config/litellm/chatgpt/auth.json "$pod":/app/tokens/chatgpt/auth.json
    kubectl -n ai rollout restart deployment litellm
    ```

3. Delete the local copy (`~/.config/litellm/chatgpt/auth.json`); the cluster
   copy is the only one that stays current.

Do the same when the proxy logs `ChatGPT refresh token failed, re-login
required`. Without a valid file, requests to the `chatgpt/` models fail with
`There are no healthy deployments for this model`.

## Keys and teams

Nobody gets the master key. Every client has its own `LiteLLMVirtualKey`,
which the operator creates through the proxy's admin API and writes to a
Secret (`api-key`) next to the CR. The key's `models` list is what the client
may call.

| Key | Lives in | Models | MCP |
| --- | --- | --- | --- |
| `claude-code` | `ai` (team `claude-code`) | none | all servers except `flux`, `kagi`, `kubectl` and `unifi_network_ro` |
| `hermes` | `ai/hermes` (team `hermes`) | `chatgpt/gpt-6-luna`, `chatgpt/gpt-6.2-sol`, `minimax/MiniMax-M3.1-Flash`, `minimax/MiniMax-M4` | all servers except `pocket_id`; UniFi read-only (`unifi_network_ro`) |
| `home-assistant` | `ai` | `scaleway/deepseek-v4.1-flash-1214`, `scaleway/gemma-4-26b-a4b-it`, `scaleway/gemma-4-26b-a4b-it-thinking`, `scaleway/glm-5.3`, `scaleway/qwen3.5-397b-a17b` | — |
| `karakeep` | `default/karakeep` | `scaleway/gemma-4-26b-a4b-it`, `scaleway/qwen3-embedding-8b` | — |
| `kguardian` | `observability/kguardian` | `scaleway/gemma-4-26b-a4b-it` | — |
| `paperless` | `default/paperless` | `scaleway/qwen3-embedding-8b`, `scaleway/qwen3.6-35b-a3b` | — |
| `seafile` | `default/seafile` | `scaleway/gemma-4-26b-a4b-it`, `scaleway/qwen3-embedding-8b` | — |
| `windshift` | `default/windshift` | `scaleway/gemma-4-26b-a4b-it` | — |

- **Consumer keys** are declared in the consuming app's own `app/` folder, with
  `proxyNamespace: ai`. The app reads the Secret by `secretKeyRef`, except
  Windshift, where the key is pasted into its AI Connection settings.
- **Keys for clients outside the cluster** are declared in
  `litellm/app/keys/`, and the key is copied from its Secret by hand. The only
  one is `home-assistant`, for Assist on the Home Assistant Yellow (see
  [Voice](voice.md)). It has a budget of $10 per 30 days (`maxBudget`,
  `budgetDuration`), which limits the damage of a loop or a leaked key.
- **Consumer apps** depend on `litellm-operator`, not `litellm`, on purpose:
  they only need the CRD, and depending on the proxy would hold back every
  reconcile of the app while LiteLLM, its Postgres or Dragonfly is unhealthy.
  On a fresh install the key waits for the proxy and Flux retries. kguardian
  is the exception: it depends on `litellm`, which is accepted as is.
- **MCP access** is granted per team: a key gets no MCP servers unless its team
  lists them. The operator has no per-tool allowlist per team, but a server can
  be registered twice, the second time with `params.allowed_tools`
  (`unifi_network_ro`); LiteLLM refuses calls to any other tool. The `claude-code`
  team lists every server except `flux`, `kagi`, `kubectl` and
  `unifi_network_ro`, and the model
  `no-default-models`, which matches nothing, so its key can't spend money.
  `kagi` is paid per search and Claude Code has its own web search, so only
  the `hermes` team gets it.
- **Cluster access** (the `flux` server, which can fix things, and the
  read-only `kubectl` server) only goes to the `hermes` team, the agent used
  for ops work. Claude Code on the Macs has kubectl and flux itself and
  doesn't get them.

## MCP servers

All MCP servers sit behind the proxy at `/mcp/`, so a client needs one URL and
one key for all of them. Tools appear as `<server>-<tool>`.

| Server | Runs | Reaches |
| --- | --- | --- |
| `context7` | Context7's hosted server | `mcp.context7.com`, bearer key from the `litellm` item |
| `flux` | Operator-run pod (flux-operator-mcp) | The Kubernetes API as ServiceAccount `flux-mcp`; see [below](#fixing-the-cluster-through-an-agent) |
| `home_assistant` | Operator-run pod (ha-mcp) | Home Assistant, as a dedicated user |
| `kagi` | Kagi's hosted server | `mcp.kagi.com`, bearer key from the `litellm` item; only the `hermes` team has it |
| `kguardian` | kguardian's own llm-bridge | `observability/kguardian-llm-bridge:8080`, no auth |
| `kubectl` | Operator-run pod (kubectl-mcp-server, `--read-only`) | The Kubernetes API as ServiceAccount `kubectl-mcp`, with the same read-only roles as `flux` (`view` and `flux-mcp-read`); only the `hermes` team has it |
| `kubesearch` | Operator-run pod | kubesearch.dev and GitHub clones (reference repos always cloned) |
| `pocket_id` | Pocket ID's built-in server | `security/pocket-id:1411`, read-only API key from the `litellm` item as `X-API-Key` |
| `unifi_network` | Operator-run pod | The UniFi gateway, as a dedicated local account |
| `unifi_network_ro` | The same pod, limited to its read tools | As `unifi_network`; only the `hermes` team has it |

Operator-run servers are `LiteLLMMCPServer` resources with a `workload` and
listen on port 3000; each has a network policy that admits only the proxy.
Agents use kubesearch first and Context7 only as a fallback (`AGENTS.md`).

## Fixing the cluster through an agent

The `flux` server runs flux-operator-mcp with its write tools on: reconcile,
suspend and resume Flux objects, apply a manifest, delete a resource. The
Flux controllers deploy whatever a Flux object points at as cluster-admin, so
a free patch to one (another repo URL, path or values) would be cluster-admin
too. What the server may do is therefore limited in the cluster, in
[`mcp/servers/flux`](https://github.com/bykaj/home-ops/tree/main/kubernetes/apps/ai/litellm/mcp/servers/flux):

| Layer | Allows |
| --- | --- |
| `flux-mcp-read` and `view` | get, list and watch on everything troubleshooting needs, pod logs included; no Secrets, `pods/exec`, port-forward, node proxy or ServiceAccount tokens |
| `flux-mcp-operate` | `patch` on Kustomizations, HelmReleases and sources, `patch` on Deployments and StatefulSets, `delete` on pods. No `create` anywhere, and no Flux object can be deleted (that would prune the app, PVCs included) |
| `flux-mcp-flux-objects` (VAP) | On Flux objects only the `reconcile.fluxcd.io/*` annotations (reconcile, force, reset) and `spec.suspend` may change |
| `flux-mcp-workloads` (VAP) | On Deployments and StatefulSets only `spec.replicas` and the pod template's `kubectl.kubernetes.io/restartedAt` annotation (rollout restart) may change |

That covers reconciling, suspending and resuming, forcing a stuck HelmRelease,
scaling an app back up after a resume (which keeps a manual scale), restarting
a workload and deleting a stuck pod. Anything that loses data or can't be
undone (deleting a PVC, a Kopiur cache, a Flux object) stays a job for a
workstation. Both admission policies only match `system:serviceaccount:ai:flux-mcp`.

Check the policies with a server-side dry run as the ServiceAccount; admission
runs on dry runs too:

```sh
SA=system:serviceaccount:ai:flux-mcp
# allowed
kubectl -n default annotate kustomization paperless --as=$SA --dry-run=server --overwrite \
  reconcile.fluxcd.io/requestedAt="$(date +%s)"
kubectl -n default patch kustomization paperless --as=$SA --dry-run=server --type merge -p '{"spec":{"suspend":true}}'
kubectl -n default patch deployment paperless --as=$SA --dry-run=server --type merge -p '{"spec":{"replicas":1}}'
# denied
kubectl -n default patch kustomization paperless --as=$SA --dry-run=server --type merge -p '{"spec":{"path":"./x"}}'
kubectl -n default patch deployment paperless --as=$SA --dry-run=server --type json \
  -p '[{"op":"replace","path":"/spec/template/spec/containers/0/image","value":"busybox"}]'
```

## Hermes

[Hermes](https://github.com/NousResearch/hermes-agent) is a self-hosted agent
that runs all the time, in
[`kubernetes/apps/ai/hermes`](https://github.com/bykaj/home-ops/tree/main/kubernetes/apps/ai/hermes):
chat from a browser or an app, scheduled jobs, memory, skills and a local
shell in its own pod. The web app, `https://hermes.bykaj.app`, is on
`envoy-internal` only, so away from home it needs One-Click VPN (UniFi
Endpoint app). It signs in through Pocket ID (see
[App Notes](app-notes.md#hermes)).

The apps connect to the web app's address: Hermes Desktop on the Macs, and
[Hermex](https://github.com/uzairansaruzi/hermex) (a community app, 2.1 or
later) on iPhone and iPad. They sign in to the gateway in the system browser,
and the gateway does the Pocket ID login, so they need nothing in Pocket ID
of their own.

It calls models and MCP servers only through LiteLLM's Service, with the
`hermes` key from the pod's environment (`LITELLM_API_KEY`): its models and
nearly every MCP server, `flux` included. Hermes is the agent for ops work on
the cluster, the network and Home Assistant. What it can do to the cluster is
limited in the cluster itself (see
[Fixing the cluster through an agent](#fixing-the-cluster-through-an-agent)).
UniFi is read-only, because nothing behind that server limits a write and
Hermes can reach the internet (see [App Notes](app-notes.md#hermes)).

`/etc/hermes/config.yaml` (from `app/resources/config.yaml`) is a read-only
overlay for sign-in, ports and security settings. Everything else lives on
the `hermes` PVC (backed up by Kopiur). Hermes seeds a new default profile
(`/opt/data/config.yaml`) with `anthropic/claude-opus-4.6` through OpenRouter,
and providers and MCP servers have to live in the profile itself: put in the
overlay, every save in the web app strips them from the profile. So the `setup`
init container
([`app/resources/setup.sh`](https://github.com/bykaj/home-ops/blob/main/kubernetes/apps/ai/hermes/app/resources/setup.sh)),
after running the image's config migration, creates the
named profiles listed in `HERMES_PROFILES` (now `homelab-operator`, under
`/opt/data/profiles/`) if they don't exist yet, and points the default
profile and those at LiteLLM with Hermes' own CLI (`hermes config set`, which
keeps the rest of the file and its comments), before the gateway starts:

| Setting | When |
| --- | --- |
| `providers.litellm` (the proxy's `/v1`, `key_env: LITELLM_API_KEY`, model discovery) and `mcp_servers.litellm` (`/mcp/`, `x-litellm-api-key` header, `connect_timeout: 120`, since a cold tool list through LiteLLM can pass the default 30 s) | Every start: Git wins over changes in the web app |
| `providers.litellm.session_affinity_header: x-litellm-session-id` | Every start |
| `secrets.command` (named profiles only): `echo LITELLM_API_KEY=$(cat /mnt/secrets/litellm/api-key)` | Every start |
| `fallback_providers` (named profiles only): `minimax/MiniMax-M3.1-Flash` | Every start |
| `model.provider: custom:litellm`, `model.default: chatgpt/gpt-6.2-sol`, `model.base_url`, `model.context_length: 272000` | Only while the profile doesn't use LiteLLM yet, so a model picked in the web app survives restarts. Exception: `chatgpt/gpt-6.1-sol`, which LiteLLM no longer has, becomes `chatgpt/gpt-6.2-sol` |

The session header gives every chat its own fixed ID, which LiteLLM passes to
ChatGPT. Without it LiteLLM makes up a new ID for each request, so ChatGPT rarely
reuses its prompt cache (13% of the input on 2026-12-27, against 96% at MiniMax)
and the subscription's limit is reached much sooner.

The fallback is paid per token. Hermes switches to it when the main model is
out of credits, overloaded or unreachable, and MiniMax then receives what the
agent reads. Without a fallback, chats and scheduled checks fail until the
subscription's limit resets. Check it with
`hermes -p <profile> fallback check --live`.

`model.context_length` is the LiteLLM model's `maxInputTokens`: Hermes can't
read a context length from LiteLLM and would assume 256K. To start the model
settings over, set `model.provider` to anything else and restart. The seed
adds about 15 seconds to every start. `hermes mcp test litellm` (run in the pod
with `HOME` and `HERMES_HOME` set to `/opt/data`) lists the tools Hermes gets
through the proxy; add `-p <profile>` for a named one.

The gateway serves every profile from one process (`gateway.multiplex_profiles`),
and to keep their credentials apart a named profile never reads them from the
pod's environment, only from its own `.env` and secret sources. The default
profile uses the `LITELLM_API_KEY` environment variable; the named ones get
the same `hermes` key from the `hermes-litellm` Secret, mounted at
`/mnt/secrets/litellm`, through the `secrets.command` helper above, so a key
rotation by the operator reaches them on the next start. All profiles share
the key and so the same models and MCP servers.

The web app calls profiles **agents**; the CLI, the settings and the paths still
say `profile`. To add one, add its name to `HERMES_PROFILES` in the HelmRelease. Its
persona goes in `/opt/data/profiles/<name>/SOUL.md` (optional, read with
every message; without one Hermes uses its default), and scheduled jobs
belong to a profile: `hermes -p <name> cron create ...` with
`--deliver bot-chat:<name>` puts the result in that profile's chat in the web
app. Removing a name from the list leaves the profile in place; delete it by
hand with `hermes profile delete <name>`.

The `homelab-operator` agent also talks Signal, through the
[signal-cli](app-notes.md#signal-cli) daemon in the same namespace: only the
owner may message it (allowed by number and by Signal UUID), and
`--deliver signal` sends a cron report to the owner. Only signal-cli reaches
Signal's servers.

The terminal has [mise](https://mise.jdx.dev) for installing CLI tools: its
binary comes from the `docker.io/jdxcode/mise` image, mounted as an image volume at
`/opt/mise`, and tools, shims and the global config
(`/opt/data/.config/mise/config.toml`) live on the PVC. The `MISE_*`
directories are fixed in the pod's environment because the terminal's `HOME`
moves into each profile, so every profile shares one install.
mise calls GitHub's API without a token, which allows 60 requests an hour.

## Network

The proxy holds every provider key, so
[`litellm-egress`](../../infrastructure/networking/index.md#cilium) allows it
to reach only DNS, its Postgres and Dragonfly, the MCP servers, Pocket ID, the
SMTP relay, GitHub's API and the model providers by FQDN. A blocked attempt
fires `CiliumEgressPolicyDenied`. Why it is this strict is in the
[LiteLLM compromise](../../operations/history/2026-10-litellm-compromise.md)
write-up.

## Workstation setup

Claude Code and Claude Desktop on the Macs use the `claude-code` key. The key
is read from the cluster when needed and never stored in Git.

Claude Code, from the repo (local scope, so the key stays out of the shared
`.mcp.json`):

```sh
claude mcp add --scope local --transport http litellm https://litellm.bykaj.app/mcp/ \
  --header "x-litellm-api-key: Bearer $(kubectl -n ai get secret claude-code-litellm -o jsonpath='{.data.api-key}' | base64 -d)"
claude mcp list   # litellm: ✔ Connected
```

Claude Desktop only runs stdio servers, so it starts a small script
(`~/.local/bin/litellm-mcp`) that reads the key with `kubectl`, exports it as
`LITELLM_API_KEY` and runs `npx mcp-remote <url> --transport http-only
--header 'x-litellm-api-key:Bearer ${LITELLM_API_KEY}'` from the repo, so the
key stays out of the process arguments and the repo's pinned Node is used. The
script's absolute path goes under `mcpServers.litellm.command` in
`claude_desktop_config.json`. Its log is
`~/Library/Logs/Claude/mcp-server-litellm.log`.

## Monitoring

A ServiceMonitor scrapes `/metrics` with the master key as bearer token
(`prometheus` success callback), which gives request, token and spend metrics
per key and model. Spend per key is also in the Admin UI. LiteLLM sends its
own email alerts through the [SMTP relay](../../infrastructure/networking/index.md#smtp-relay).

## Changing things

Add a model
:   Add a `LiteLLMModel` under `app/models/<provider>/` and to that folder's
    `kustomization.yaml`. A new provider host also needs a `toFQDNs` entry in
    `litellm-egress`, and its API key a field in the `litellm` item and
    `externalsecret.yaml`. Then add the model to the keys that should use it.

Add an MCP server
:   Add a folder under `mcp/servers/` with a `LiteLLMMCPServer` (plus a network
    policy that admits only the proxy and limits its egress). A port other than
    3000, or a server outside the operator, needs its own rule in
    `litellm-egress`. Then add its alias to the `hermes` team, and to
    `claude-code` unless it can change the cluster. Add a section to
    [App Notes](app-notes.md#litellm).

Add a consumer app
:   Add a `LiteLLMVirtualKey` with `proxyNamespace: ai` and only the models it
    needs to the app's `app/` folder, read the Secret into the app, point it at
    `http://litellm.ai.svc.cluster.local:4000/v1`, and add `dependsOn:
    litellm-operator` (namespace `ai`) to its `ks.yaml`.

Change `litellm-secret`
:   The proxy doesn't restart on Secret changes, and the operator reverts a
    `kubectl rollout restart`. After the ExternalSecret has refreshed, delete
    the `litellm` pod by its exact name.
