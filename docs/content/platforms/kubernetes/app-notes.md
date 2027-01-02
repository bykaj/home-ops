---
description: Per-app setup choices, sign-in methods and gotchas that aren't obvious from the manifests
---

# App Notes

Notes on apps where the manifests don't tell the whole story: settings that
live in the app's own UI, decisions not to change something, and gotchas
found the hard way, grouped by namespace. Each namespace starts with how its
apps sign in. For the full catalog, see [Applications](applications.md). NAS
stacks have their notes on the [Docker](../docker/index.md#stacks) page.

Sign-in methods:

- **Native OIDC**: the app's own OpenID Connect support, with its own client
  in [Pocket ID](#pocket-id).
- **gateway-oidc**: Envoy logs the user in to Pocket ID before the request
  reaches the app ([`gateway-oidc`](components.md#gateway-oidc)), for apps
  without usable OIDC of their own.
- **Own login**: the app's own accounts, not on single sign-on.
- **No login**: deliberately open, so it stays reachable when something is
  broken.

## `ai`

| App | Sign-in |
| --- | --- |
| [Hermes](#hermes) | Native OIDC for the web app |
| [LiteLLM](#litellm) | Native OIDC for the Admin UI; the API and `/mcp/` use keys |

### LiteLLM

How the gateway, models, keys and MCP servers fit together is on the
[AI](ai.md) page; these are the gotchas.

- **Sign-in.** Native OIDC covers the Admin UI only, so the API and `/mcp/`
  keep working with keys. The Pocket ID client has callback URL
  `https://litellm.bykaj.app/sso/callback`, uses PKCE, and its credentials are
  `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` in the `litellm` 1Password item.
  The UI role comes from a `litellm_role` custom claim (`proxy_admin` for
  admins). The free tier allows up to 5 SSO users. The login page redirects
  straight to Pocket ID (`auto_redirect_ui_login_to_sso`), and the master key
  no longer works as a UI password (`disable_env_credential_login`). Password
  login is off for every account (`disable_password_login_when_sso_enabled`),
  so `/login` returns 403. The master key still works for API calls. If
  Pocket ID is down, the UI way back in is removing both settings and logging
  in with the master key, since SSO users have no password.
- Updates wait 3 days in Renovate, and the image comes from Docker Hub so that
  rule works ([KB-015](../../operations/troubleshooting/kb/015-renovate-release-age-holds-forever.md)).
- The `litellm-egress` policy allows model providers by FQDN. A provider on a
  new host needs a rule there, or its requests time out.
- The token PVC (`/app/tokens`, ChatGPT in `chatgpt/`) is `ReadWriteOnce`, and the operator's Deployment
  rolls out with a surge pod and has no `strategy` field. A required
  `podAffinity` on the proxy's own labels keeps the new pod on the old pod's
  node, where the volume can attach; elsewhere it would wait on a Multi-Attach
  error forever. With no other proxy pod (first start, drain) the scheduler
  lets it go anywhere.
- The image runs as `65532:65532` (since 1.111.0), set explicitly in
  `podSecurityContext` together with `fsGroup: 65532`, and the Kopiur mover
  uses the same UID/GID. The `fsGroupChangePolicy` stays at its default
  (`Always`): the PVC's root directory already has group 65532, so
  `OnRootMismatch` would skip the files below it and leave a root-owned
  `auth.json` unreadable. An `auth.json` copied in by hand ends up readable
  after the next pod start.
- Email (alerts and the UI's test email) goes through the
  [SMTP relay](../../infrastructure/networking/index.md#smtp-relay), which
  `litellm-egress` allows on port 25. The relay offers no STARTTLS, so
  `SMTP_TLS` is `"False"`; without it every send fails. The sender is
  `MAIL_FROM` from the `smtp` 1Password item. LiteLLM only sends email with
  `email` in `general_settings.alerting`.
- Anything else LiteLLM fetches from the internet times out against that
  policy, so `LITELLM_OFFLINE_MODE=true` turns off every fetch it makes on its
  own (model cost map, Admin UI blog posts and release check, Have I Been
  Pwned, tokenizers) and it uses the bundled copies instead. The blog fetch is
  synchronous, so without that every UI page load froze the whole proxy for 5
  seconds.
- The Prisma CLI that LiteLLM runs at startup for its database contacts
  `checkpoint.prisma.io` (version check and telemetry). `litellm-egress`
  blocks it and `CiliumEgressPolicyDenied` fired, so `CHECKPOINT_DISABLE=1`
  turns it off.
- MCP servers are `LiteLLMMCPServer` resources in `litellm/mcp/servers` (Flux
  Kustomization `litellm-mcp`); the operator runs each one and registers it
  with the proxy. `litellm-egress` allows them by the operator's
  `app.kubernetes.io/component: mcp-server` label on port 3000, so a server on
  another port needs that port added. Each server has its own policy that
  admits only the proxy.
- The kubesearch MCP server (kubesearch.dev search plus repo clones) may only
  reach GitHub, and keeps the reference repos permanently cloned through
  `KUBESEARCH_POOL_REPOS`. Clients reach it through the proxy with a LiteLLM
  key.
- The Context7 MCP server (upstream library docs by version) is Context7's
  hosted server at `mcp.context7.com`, not run by the operator: the proxy
  sends `CONTEXT7_API_KEY` from the `litellm` 1Password item as a bearer
  token, and `litellm-egress` allows that host on port 443. Agents use it
  only as a fallback after kubesearch (see `AGENTS.md`).
- The Kagi MCP server (web search and page extraction) is Kagi's hosted
  server at `mcp.kagi.com`, set up like Context7: the proxy sends
  `KAGI_API_KEY` from the `litellm` 1Password item as a bearer token, and
  `litellm-egress` allows that host on port 443. The key belongs to Kagi's
  Search API, which is billed per call and separate from the Kagi
  subscription (the subscription has no API credits and Kagi has no OAuth
  login). Only the `hermes` team has it, as Hermes' web search; the
  `claude-code` key leaves it out because Claude Code has its own.
- The Flux MCP server (flux-operator-mcp) is the only write-capable cluster
  access an agent gets, and only the `hermes` team has it. Its write tools are on
  (no `--read-only`), so what it may change comes from its ServiceAccount
  `flux-mcp` and two `ValidatingAdmissionPolicies`, not from the server; see
  [Fixing the cluster through an agent](ai.md#fixing-the-cluster-through-an-agent).
  Its policy allows only the Kubernetes API, so `search_flux_docs` fails.
- The kubectl MCP server (kubectl-mcp-server) runs with `--read-only`, which
  hides every tool that changes state, and its ServiceAccount `kubectl-mcp`
  only has `view` and `flux-mcp-read`. `MCP_TOOLSETS` swaps the default
  `helm` toolset (Helm keeps releases in Secrets, which it can't read) for
  `diagnostics`, `crds`, `certs` and `cilium`. It's FastMCP-based, so
  `FASTMCP_CHECK_FOR_UPDATES=off`, and it only accepts the `Host` LiteLLM
  sends because of `MCP_ALLOWED_HOSTS`. Only the `hermes` team has it.
- The kguardian MCP server isn't run by the operator: `kguardian-mcp` points
  the proxy at the `/mcp` endpoint kguardian's llm-bridge already serves
  (port 8080, no authentication). `litellm-egress` allows that port
  separately, and the `kguardian-llm-bridge` policy admits only the proxy and
  the kguardian frontend. Its `generate_network_policy` output is a starting
  point, not a finished policy: it selects on `pod-template-hash`, only knows
  flows seen since the pods started, and attributes kubelet probes to
  whichever host-network pod shares the node.
- The Pocket ID MCP server is Pocket ID's own, built in since v3:
  `pocket-id-mcp` points the proxy at `/api/admin/mcp` on the Pocket ID
  Service (port 1411), not at `cyrannus.id`, and `litellm-egress` allows that
  port separately. The proxy sends `POCKET_ID_API_KEY` from the `litellm`
  1Password item as `X-API-Key` (`authType: api_key`). The key is a Pocket ID
  API key scoped to the read permissions only, so the server offers only read
  tools; it acts as the admin who created it. See
  [Pocket ID](#pocket-id) for how to create or renew it.
- The Home Assistant MCP server (ha-mcp) has no route of its own: only the
  proxy may call it, and it may only reach `homeassistant.home.cetana.net` on
  port 443. It acts as a dedicated Home Assistant user through a long-lived
  access token (`HOMEASSISTANT_TOKEN` in the `litellm` 1Password item);
  revoking that token in Home Assistant cuts it off. Its settings page is
  disabled, so configuration only comes from Git.
- The UniFi MCP server (unifi-network-mcp) logs in to the gateway as the
  dedicated local account (password in the `unifi` 1Password item)
  and may only reach `gateway.home.cetana.net`. Its tools load on demand
  (`UNIFI_TOOL_REGISTRATION_MODE=lazy`), and changes still go through its
  preview-then-confirm flow.
- The proxy runs in DB mode on the `litellm-postgres` CNPG cluster, so every
  client gets its own key: a `LiteLLMVirtualKey` next to the app, which the
  operator creates through the proxy's admin API and writes to a Secret in
  the app's namespace. Limit each key to the models the app uses; an empty
  `models` list allows all of them, so a key that needs none (MCP only) gets
  `models: [no-default-models]`. The master key is only for the operator;
  don't hand it to apps.
- Virtual keys get no MCP servers unless their team grants them
  (`LiteLLMTeam.spec.mcpServers`), like the `claude-code` team in
  `litellm/mcp/teams/claude-code`.
- Models and MCP servers stay file-backed (`applyMode` at its default, and
  `store_model_in_db: false`); only keys, teams and spend live in the
  database.
- The proxy reaches Pocket ID for SSO through the envoy-external pods
  (`cyrannus.id` resolves to that LoadBalancer IP in the cluster), which
  `litellm-egress` allows on port 10443.
- The proxy takes the client IP from the rightmost `X-Forwarded-For` entry,
  which Envoy appends (`use_x_forwarded_for`, one trusted hop, pod network as
  trusted proxies). That only holds while the route is on envoy-internal:
  behind cloudflared there is one more hop.
- `LITELLM_SALT_KEY` encrypts credentials stored in the database. It must
  never change once the database holds data.
- Windshift's key is in the `windshift-litellm` Secret and is pasted into its
  AI Connection by hand, so a new key needs a manual update there. The same
  goes for the model name when the key's `models` change.
- Background: [LiteLLM 1.107.0 compromise](../../operations/history/2026-10-litellm-compromise.md).

### Hermes

How Hermes is wired to LiteLLM and how its profiles are set up is on the
[AI](ai.md#hermes) page; these are the gotchas.

- **Sign-in.** A confidential Pocket ID client (with PKCE) serves the web app
  (`hermes.bykaj.app`). The settings still carry the name of the deprecated
  dashboard, which is off: `dashboard.oauth` in the overlay, and the
  credentials are `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` in the `hermes`
  1Password item, set as `HERMES_DASHBOARD_OIDC_CLIENT_ID` and
  `HERMES_DASHBOARD_OIDC_CLIENT_SECRET`, which win over the managed config.
  Hermes' docs only describe public clients; if sign-in fails with
  `invalid_client`, the image ignores the secret, and turning the client into
  a public one in Pocket ID is the fallback. Callback URL:
  `https://hermes.bykaj.app/auth/callback`. Restrict the client to the
  admin group: everyone it admits has full agent access, shell included.
  The `offline_access` scope keeps the web app and Hermes Mobile signed in
  after the Pocket ID session ends (60 minutes), until they go unused for 30
  days. For a lost phone, use **Sign out everywhere** on the user's
  **Devices** tab in Pocket ID; the last token still works for up to an hour.
- The image's boot hook runs the config migration through `s6-setuidgid`,
  which fails as non-root, so the `setup` init container runs it first, before
  it seeds the profile with LiteLLM ([AI](ai.md#hermes)).
  `S6_YES_I_WANT_A_WORLD_WRITABLE_RUN_BECAUSE_KUBERNETES` lets s6 start on the
  `/run` emptyDir.
- The `setup` init container runs `app/resources/setup.sh` from the
  `hermes-scripts` ConfigMap. It writes `${LITELLM_API_KEY}` into the MCP
  header literally, for Hermes to expand; generated ConfigMaps skip Flux's
  variable substitution, so the script needs no `$${...}` escaping (in the
  HelmRelease itself a plain `${...}` would become an empty string).
- The probes check the gateway's cron heartbeat
  (`/opt/data/cron/ticker_heartbeat`, written every 60 s), not a port.
- The image also has older date tags (`v2026.9.24`) that sort above the
  version releases, so Renovate only accepts `vX.Y.Z` tags with a major of up
  to 3 digits. Updates wait 3 days, like LiteLLM's.
- `hermes-egress` allows the public internet on ports 80 and 443 (the
  `internet` CIDR group), and in the cluster DNS, LiteLLM, Pocket ID and the
  signal-cli daemon. The home network stays blocked: the NAS, the gateway and
  other devices are only reachable through the MCP servers. It was limited to a
  list of hosts until 2026-12-27; that made Hermes too limited as an agent (it
  couldn't read release notes, docs or issues) and every new host raised an
  alert.
  The price, accepted: a web page can carry a prompt injection, and that can
  now send out what Hermes can read, such as its chats, memories and
  cluster and home data. What it can change is limited elsewhere: the `flux`
  server in the cluster, UniFi is read-only (see
  [MCP servers](ai.md#mcp-servers)), and the rest waits for approval.
  `HERMES_DISABLE_LAZY_INSTALLS` stops Hermes from installing tool
  dependencies on first use.
- **Approvals.** The overlay (`approvals.tools`) makes every tool that changes
  the cluster or Home Assistant's setup wait for the owner, in every
  profile. Read tools and everyday device control (lights, switches, heating,
  media, activating a scene) run freely; `ha_call_service` asks only for the
  listed domains, such as `lock`, `alarm_control_panel`, `automation`,
  `script`, `homeassistant` and `hassio`. Scheduled runs can't use a tool that asks.
  A request expires after 30 minutes. It is a guard against mistakes, not a
  boundary: the shell can read the LiteLLM key and so could call the MCP
  servers directly. The hard limits are in the cluster (see
  [Fixing the cluster through an agent](ai.md#fixing-the-cluster-through-an-agent)).
  Preview a rule in the pod with
  `hermes approvals test --tool mcp__litellm__flux_reconcile_flux_resource`.
- **GitHub.** Hermes proposes fixes as draft PRs through the GitHub App
  ByKaj Operator (`github-operator` item in 1Password). External Secrets keeps
  the app's key and gives the pod only an access token
  (`/mnt/secrets/github/token`), valid for an hour and renewed every half hour;
  `/etc/gitconfig` makes `git` use it. For `gh`, set `GH_TOKEN` from that file.
  Every push to `main` deploys, so a branch ruleset on GitHub lets only the
  owner and ByKaj Assistant write to branches outside `operator/*`. The app also
  has no `workflows` permission, and the Image Pull workflow skips `operator/*`
  branches, because it would run their mise config on a runner in the cluster.
  The repository is public: nothing private belongs in a PR.
- **Hermes Mobile.** The app connects to `https://hermes.bykaj.app`, so away
  from home it needs One-Click VPN; notifications arrive without it.
  Push pairing is per profile, and each profile needs the
  `hermes-mobile-app-connector` plugin.
- The live plugin catalog has the current plugin versions and the list of
  withdrawn plugins; without it Hermes falls back to the copy in its image,
  which is as old as the release. Plugins that need extra Python packages
  can't be installed. A plugin runs with everything Hermes can reach, so prefer the `official` and
  `verified` tiers over `community`.
- Fetches Hermes makes on its own but doesn't need are off: the model catalog
  (`model_catalog.enabled: false`; polled every 20 minutes), the update check
  (`updates.check: false`) and boto3's EC2 metadata probe of
  `169.254.169.254` (`AWS_EC2_METADATA_DISABLED`), which fires
  `CiliumEgressPolicyDenied`.
- The LiteLLM key is a pod environment variable. The terminal tool only gets
  the variables in `terminal.env_passthrough` (none), so the agent's shell
  can't read it from there, but the named profiles need it as a file
  (`/mnt/secrets/litellm/api-key`, see [Hermes](ai.md#hermes)), and the shell
  runs as the same user, so it can read that. The key only works against
  LiteLLM, which is reachable from the cluster and the home network
  (`envoy-internal`), not from the internet.
- Settings that must stay in each profile's own `config.yaml` (providers,
  `mcp_servers`, secret sources, `skills.external_dirs`): declaring them in the
  managed overlay makes every dashboard save strip them from the profile.
- The backend migrates its databases on upgrades, and rolling back the image
  doesn't undo that; restore the Kopiur snapshot of the `hermes` PVC instead.
  Before merging a Hermes update, take a fresh snapshot with
  `just k8s pvc-backup ai hermes`, so the restore point isn't up to an hour old.
- Signal belongs to the `homelab-operator` agent (`HERMES_SIGNAL_PROFILE`): one number
  can only be held by one profile, and a cron job delivers to the home channel
  of its own profile. `setup.sh` writes `SIGNAL_HTTP_URL`, `SIGNAL_ACCOUNT`,
  `SIGNAL_ALLOWED_USERS` and `SIGNAL_HOME_CHANNEL` into that profile's `.env`
  from the `hermes-signal` Secret (fields in the `hermes` 1Password item:
  `SIGNAL_ACCOUNT_NUMBER`, Hermes' number; `SIGNAL_OWNER_UUID`, the owner's
  Signal account UUID; `SIGNAL_OWNER_NUMBER`, the owner's number). That
  Secret is not in the pod's environment: the default profile would pick up
  Signal from there too.
  Without the fields, setup skips Signal. Removing them later leaves the
  settings in the profile's `.env`; delete them there.
- The allowlist holds the owner's number **and** UUID. Signal leaves the
  number out while the owner keeps it hidden from non-contacts (the default)
  and includes it once it's shared, and Hermes only checks one identifier per
  message: the number if present, else the UUID. The UUID isn't shown in the
  Signal apps; a dropped message logs it ("Dropped a message from
  unrecognized signal user …" in the profile's `logs/gateway.log`). Cron
  reports go to the UUID, which works whatever the number settings are.

### signal-cli

The official `ghcr.io/asamk/signal-cli` image as a daemon for Hermes' Signal
adapter, which doesn't talk to Signal itself: it reads messages from the
daemon's event stream and sends through its JSON-RPC API
(`http://signal-cli.ai.svc.cluster.local:8080`). No route.

- Multi-account mode (`daemon --http`, no `--account`): the daemon starts
  before a number is registered, registration goes through its API, and
  Hermes passes the account with every call.
- The API has no authentication and can send, read and register as the
  account, so the `signal-cli` policy admits only the Hermes pod, and lets
  the daemon reach only `**.signal.org` (`**`, since the chat connection is
  `grpc.chat.signal.org`, two labels below `signal.org`).
- The PVC (`/var/lib/signal-cli`, backed up by Kopiur) holds the account's
  keys. Losing it means registering the number again, and contacts see a
  safety-number change.
- Hermes has its own number. Linking it as a device to a personal account
  would hand it every conversation of that account. Keep the number: a lapsed
  number can be registered by someone else.

Registering the number, from the Hermes pod (the only one the policy lets in):

1. Solve the captcha at
   [signalcaptchas.org/registration/generate.html](https://signalcaptchas.org/registration/generate.html)
   and copy the `signalcaptcha://…` link it opens.
2. Request the code by SMS (`"voice": false`). A VoIP number that can't
   receive SMS: wait a minute, then request again with `"voice": true`.
3. Verify the code, set a profile name and a PIN (registration lock, so the
   number can't be taken over by re-registering it).

```sh
kubectl -n ai exec -it deploy/hermes -c app -- sh
rpc() { curl -s http://signal-cli.ai.svc.cluster.local:8080/api/v1/rpc \
  -H 'content-type: application/json' -d "$1"; echo; }
rpc '{"jsonrpc":"2.0","id":1,"method":"register","params":{"account":"+31…","captcha":"signalcaptcha://…","voice":false}}'
rpc '{"jsonrpc":"2.0","id":2,"method":"verify","params":{"account":"+31…","verificationCode":"123456"}}'
rpc '{"jsonrpc":"2.0","id":3,"method":"updateProfile","params":{"account":"+31…","givenName":"Hermes"}}'
rpc '{"jsonrpc":"2.0","id":4,"method":"setPin","params":{"account":"+31…","pin":"…"}}'
```

Then add `SIGNAL_ACCOUNT_NUMBER`, `SIGNAL_OWNER_UUID` and `SIGNAL_OWNER_NUMBER`
to the `hermes` 1Password item.
Reloader restarts Hermes when the `hermes-signal` Secret changes, and the
`setup` init container switches Signal on for the `homelab-operator` agent.

### Wyoming

Dutch voice for Home Assistant, over the
[Wyoming protocol](https://github.com/OHF-Voice/wyoming), at `speech.bykaj.io`.
Speech recognition answers on port 10300 and the voice on port 10200. In Home
Assistant each port is a Wyoming Protocol integration, picked in the assistant's
settings. How it fits together with Home Assistant, LiteLLM and ElevenLabs is on
the [Voice](voice.md) page.

- One pod runs both, so they can share the IP. With
  `externalTrafficPolicy: Local`, BGP sends the traffic to nodes that run the
  pod; two pods on different nodes would get each other's traffic.
- Wyoming has no authentication or encryption, so the policy admits only the
  HA Yellow. `externalTrafficPolicy: Local` keeps its IP.
- Wyoming is plain TCP, so an HTTPRoute can't carry it.
- `whisper` picks Fluid Speech Pro for Dutch by itself. It logs every sentence
  it hears, so `WYO_WHISPER_LOG_FORMAT` leaves the messages out. Remove it for a
  moment when looking for a fault.
- Only approved voices may give commands. `voice-gate` runs
  `resources/voice_gate.py`, which compares every recording with the approved
  voiceprints before passing it on to the speech recognition in `whisper`. For
  any other voice, Home Assistant gets the fixed text in `REFUSED_TEXT` instead of
  the command, and its own sentence for that text speaks the refusal. Noise that
  is too short gets an empty text, so the device stays silent. With no approved
  voices, or when something fails, nobody gets through.
- Approve a voice, after which only that person talks to Home Assistant until
  it is done (20 full sentences):
  `kubectl -n ai exec -it deploy/wyoming -c voice-gate -- /usr/src/.venv/bin/python3 /app/voice_gate.py add <name>`.
  `list` and `remove <name>` work the same way.
- The log shows the time and score of allowed and refused commands, never the
  text.
  Raise `VOICE_THRESHOLD` if strangers get through, lower it if approved people
  are refused too often.
- The check is no lock: a recording or an imitation of an approved voice can get
  through. Keep doors and the alarm out of reach of voice commands.
- `supertonic` is the voice: F2 at 120% speed. `dutch-text` in front of it runs
  `resources/dutch_text.py`, which writes out times, temperatures and amounts
  ("21,5 °C" becomes "een en twintig en een halve graad", "2,5 uur" becomes
  "tweeënhalf uur"), because Supertonic misreads them.
- Home Assistant offers two voices: F2 (local) and Ruth, spoken by ElevenLabs
  (model Eleven v4). `dutch-text` calls ElevenLabs itself and has F2 speak the
  answer when that fails: no credits, no internet, or no sound within
  `ELEVENLABS_TIMEOUT`. The log then shows the reason.
- For a natural melody, Ruth gets a short answer in one request. A longer answer
  that is still being written goes in groups of sentences, each continuing the
  tone of the one before.
- With Ruth, the text of every answer goes to ElevenLabs. Voice commands and
  recordings don't.
- The key is `ELEVENLABS_API_KEY` in the `wyoming` 1Password item. Without it only
  F2 is offered.
- Home Assistant keeps spoken answers in its cache, so a repeated answer costs no
  credits. An answer that F2 took over stays in that cache too; the action
  `tts.clear_cache` empties it.
- Another local voice server: point `TTS_BACKEND` at it. The address in Home
  Assistant and the Dutch rules stay the same; pick the new voice in the
  assistant's settings.
- Test the rules after a change, from `app/resources`:
  `python3 -m unittest test_dutch_text.py`. `test_voice_gate.py` works the same
  way and needs the `wyoming` and `numpy` packages.
- Kopiur backs up the `wyoming` PVC with the voiceprints. They are biometric
  data: after `remove <name>`, older backups still hold that voiceprint for up
  to about a month. The `wyoming-cache` PVC only holds downloaded models, so it
  has no backup.
- The weekly backup check fails on an empty volume, so approve a voice soon
  after the first deploy.

## `default`

| App | Sign-in |
| --- | --- |
| [Actual Budget](#actual-budget) | Native OIDC, no password login |
| [Karakeep](#karakeep) | Native OIDC |
| [Mail Archiver](#mail-archiver) | Native OIDC, no password login |
| [Paperless](#paperless) | Native OIDC, no password login |
| [pgAdmin](#pgadmin) | Native OIDC |
| [Seafile](#seafile) | Native OIDC (OAuth), no password login |
| Wallos | Native OIDC, configured in its own UI |
| [Windshift](#windshift) | Native OIDC |

### Actual Budget

- Pocket ID is configured through `ACTUAL_OPENID_*`, with callback URL
  `https://budget.bykaj.app/openid/callback`. The server saves these settings in
  its database on every start.
- The first person to sign in becomes the server owner, which the UI can't
  change afterwards. Everyone else the Pocket ID client allows gets a basic
  account on their first login (`ACTUAL_USER_CREATION_MODE: login`).
- If Pocket ID is unreachable on the very first start, the server comes up
  without OIDC and asks for a new server password instead. Don't set one:
  restart the pod and check the log for `OpenID configured!`.
- Accounts are matched on the Pocket ID username, so renaming a user there
  creates a new, empty account.
- Sessions don't expire (`ACTUAL_TOKEN_EXPIRATION` defaults to `never`), so
  removing someone in Pocket ID doesn't sign them out. Disable the user in
  Actual too.
- Bank sync uses [Enable Banking](https://actualbudget.org/docs/advanced/bank-sync/enable-banking),
  with redirect URL `https://budget.bykaj.app/enablebanking/auth_callback`. The
  App ID and key are entered in Actual's UI, not in the repo. Access to a bank
  lasts 90 days at most and then has to be reauthorized in Actual.
- The server calls the sync provider's API and never the bank itself, so
  `actual-egress` (`networkpolicy.yaml`) only allows Pocket ID and
  `api.enablebanking.com`. Another provider needs its own rule.

### Karakeep

- It stores the profile picture only when a user is created. An account from
  a previous identity provider has no picture until it is set in the
  database.
- Tags, summaries and text recognition in images (`OCR_USE_LLM`) use
  `scaleway/gemma-4-26b-a4b-it`, search and similar bookmarks
  `scaleway/qwen3-embedding-8b` ([Personal data](ai.md#personal-data)).
  `EMBEDDING_TEXT_MODEL_DIMENSION_OVERRIDE` has to equal `EMBEDDING_DIMENSIONS`:
  without it Karakeep doesn't ask for a vector size and rejects the model's
  default of 4096. After changing the embedding model, run **Regenerate
  embeddings for all bookmarks** under the admin settings' background jobs.
- `karakeep-egress` and `karakeep-chrome-egress` (`networkpolicy.yaml`) let
  the app and Chrome reach the internet on any port, through the `internet`
  CIDR group (public space only: no private, CGNAT, link-local or other
  special-purpose ranges), since they fetch whatever is bookmarked.
  Inside the cluster and on the LAN, the app may only reach Meilisearch,
  Chrome, LiteLLM, Garage, envoy-external (Pocket ID) and the SMTP relay;
  Chrome reaches nothing, except ICMP port unreachable to the kube-dns
  Service IP (`10.43.0.10`): Chrome sends several DNS queries per hostname
  and closes the socket once one answers, so the late answers bounce. Without
  that rule, every page with many hosts set off `CiliumEgressPolicyDenied`
  (`karakeep-chrome -> 10.43.0.10`). Multicast (`224.0.0.0/4`) is in an
  explicit `egressDeny`: Chrome's own local discovery (mDNS on
  `224.0.0.251`) sends it now and then, even with no page open, and an
  explicit deny drops it as `POLICY_DENY`, which the alert ignores (it fired
  once on 2026-11-09, `karakeep-chrome -> 224.0.0.251`).
- Bookmarks of internal hosts (`*.bykaj.app` behind envoy-internal, the LAN)
  can't be crawled: `CRAWLER_ALLOWED_INTERNAL_HOSTNAMES` is unset, so the
  crawler refuses private addresses itself, and the policies block them too.
  There were none when this was set up (2026-11-04).

### Mail Archiver

- The NFS share `/mnt/vault/Applications/mail-archiver` holds `keys/`
  (ASP.NET Data Protection keys, `/app/DataProtection-Keys`),
  `data/import/` (local MBox/EML imports) and `data/raw-messages/`
  (original messages).
- The original of every archived message is kept byte for byte
  (`RawMessages__Storage: filesystem`), as gzip files under
  `data/raw-messages/`, sharded by email id: `xx/yy/<id>.eml.gz`. Postgres keeps the parsed
  fields plus each original's SHA-256, size and relative path. Restore the
  database and that directory together: a database restore without the
  files leaves rows whose original answers HTTP 404. A `zcat` of a file is a
  plain `.eml` that other tools can import; the account and folder of each
  message live only in Postgres.
- The periodic orphan sweep (`RawMessages__FileSystem__OrphanCleanupEnabled`,
  on by default since 2611.3) is off. It deletes every file under
  `data/raw-messages/` that no row refers to and that is older than 24 hours,
  with no check for an empty database, so it would wipe the originals after
  an `initdb` bootstrap and the newer ones after a restore to an earlier
  point. Deleting an email removes its file in the same step. To reclaim
  files left by deletions from before 2611.3 or by crashes, turn the sweep on
  for one run (about 5 minutes after the pod starts) while the database is
  known to be complete, then turn it off again.
- Mail archived before the switch has no original. Only a fresh sync
  (after deleting it from the archive) stores one; a Full Sync skips mail
  that is already archived.
- Folder exclusions are not anchored to the root: an entry also matches
  every folder whose own name ends with it, at any depth, so `Sent` also
  excludes `Archive/Sent`. Use entries that name only folders outside the
  tree you want to keep. `MailSync__ExcludeSubfolders` is on, so an entry
  also covers the folders below it.
- The 15-minute Quick Sync asks the server only for mail delivered since the
  last sync (minus 12 hours), and moving a message keeps its delivery date.
  Mail filed into an archived folder later is picked up by the daily Full
  Sync (`MailSync__FullSyncIntervalHours: "24"`), which also updates the
  stored folder of refiled mail.
- Mail account credentials (the IMAP app password) are encrypted in the
  database with `Security__CredentialEncryptionKey`, from `ENCRYPTION_KEY`
  in the `mail-archiver` 1Password item. A database dump alone can't reveal
  them. Losing the key means re-entering the account passwords; to rotate,
  keep the old key in `Security__CredentialEncryptionKeyPrevious` until
  every account has been saved again.

### Paperless

- AI suggestions and document chat go through LiteLLM with the `paperless`
  virtual key (`PAPERLESS_AI_LLM_*`): `scaleway/qwen3.6-35b-a3b` for
  suggestions and chat, `scaleway/qwen3-embedding-8b` for the chat's
  embeddings (why Scaleway: [Personal data](ai.md#personal-data)). Suggestions
  always need a tool call, and Paperless gives an error without one. Scaleway
  accepts `tool_choice: required` but doesn't enforce it: the model
  calls the tool because Paperless' prompt also asks for it. Test a replacement
  model with that prompt and real documents, not only with a bare request.
- Qwen was chosen over `scaleway/gemma-4-26b-a4b-it` after two rounds with 100
  real documents (2026-12-25). Gemma gave an unusable answer 4 times in 200, once
  because it kept generating; Qwen never did. Qwen also matched the filed
  correspondent, type, tags and date far more often. The chat was equally good
  with both.
- An AI request times out after 30 seconds
  (`PAPERLESS_AI_LLM_REQUEST_TIMEOUT`) and is retried three times, and an answer
  stops at 2,048 tokens (`PAPERLESS_AI_LLM_EXTRA_PARAMS`). With the default of
  120 seconds, one stalled request kept the suggestions loading for minutes
  (2026-12-25).
- AI output (suggested titles and tags, chat answers) is in Dutch through
  `PAPERLESS_AI_LLM_OUTPUT_LANGUAGE: nl-nl`. Without it Paperless falls back
  to the user's UI language. The "LLM output language" field in the UI's AI
  configuration overrides the variable, so leave that field empty.
- The embeddings are a SQLite file (`llmindex.db`) on the data PVC, rebuilt
  daily at 02:10 (`PAPERLESS_LLM_INDEX_TASK_CRON` default), so it is backed up
  with the rest of the PVC but can be regenerated. A changed embedding model
  triggers a full rebuild at the next run; to do it right away, run
  `document_llmindex rebuild` with `manage.py` in the pod (as the `paperless`
  user).
- `paperless-egress` (`networkpolicy.yaml`) allows Postgres, Dragonfly,
  LiteLLM, envoy-external (Pocket ID), the SMTP relay, `imap.fastmail.com` on
  port 993 (mail rules, below), and nothing on the internet at startup.
- The image has no Dutch OCR data, and Debian's other languages are the
  `fast` models. Instead of `PAPERLESS_OCR_LANGUAGES` (its
  `init-tesseract-langs` step apt-installs `tesseract-ocr-nld` from
  `deb.debian.org` on every start), Paperless mounts a complete tessdata
  folder from `ghcr.io/bykaj/paperless-tessdata`
  ([bykaj/containers](https://github.com/bykaj/containers)) as an image
  volume over `/usr/share/tesseract-ocr/5/tessdata`. It holds Tesseract's
  most accurate models (`tessdata_best`, slower than `fast`) for Dutch,
  English, German, French, Spanish and Italian, plus `osd` and Tesseract
  5.5.0's `configs`, `tessconfigs` and `pdf.ttf`. The kubelet pulls it, so
  the egress policy is not involved. The whole folder is mounted
  (`subPath: tessdata`) because containerd only mounts directories from an
  image volume (a single-file `subPath` fails with
  `ImageVolumeMountFailed: only directory subpath is supported`,
  2026-11-09). `PAPERLESS_OCR_LANGUAGE` picks which of the six are used
  (`nld+eng`). The apt route lost a Cilium toFQDNs race on fresh pods
  (2026-11-04 and 2026-11-09: the first connections to the mirror, a CNAME
  to `debian.map.fastlydns.net`, were dropped and the start failed), and
  pinning the mirror's IPs broke because Fastly answers the cluster's
  resolver with different addresses.
- The `5` in the mount path is Tesseract's major version. If a Paperless
  image ships Tesseract 6, the mount lands in an unused folder and OCR fails
  on the missing languages: move the mount path along with the bump, and
  bump the Tesseract version the image takes its configs from.
- The update check is off for every user and `api.github.com` is blocked.
  It is a per-user UI setting (Settings → General → Update checking) with no
  server-wide switch, so a user switching it on sets off
  `CiliumEgressPolicyDenied`; switch it back off rather than adding a rule.
- `paperless-egress` allows `imap.fastmail.com` on port 993 for mail rules
  (for example consuming attachments from `Archive/Receipts`). The mail
  account itself is set up in the Paperless UI. Another provider needs its
  own rule.

### pgAdmin

- It skips its login page (`OAUTH2_AUTO_LOGIN`); use `/login?no_auto_login` to
  see it.
- Logging out also ends the Pocket ID session (`OAUTH2_LOGOUT_URL`), so the
  pgAdmin URL must be in the client's logout callback URLs in Pocket ID.

### Seafile

Seafile Pro serves `files.bykaj.app` (`APP_SUBDOMAIN: files`). Pro is needed to store libraries in S3, and is free
for up to three active users.

#### Sign-in and roles

- Pocket ID is configured in `resources/local_settings.py`: Seahub only reads
  OAuth, email and role settings from Python, so the container command links
  the file into its install directory. The client is confidential, with
  callback URL `https://files.bykaj.app/oauth/callback/`. Accounts are keyed on
  the `sub` claim; the desktop and mobile apps sign in through the system
  browser.
- Every Pocket ID login creates an account, so the Pocket ID client only allows
  the `admins`, `family` and `friends` groups.
- Pocket ID accounts can't use or set a password
  (`DISABLE_SSO_USER_LOCAL_PWD_LOGIN`). Seafile exempts system admins, and the
  login page keeps showing the password form; Seahub can't hide it.
- The role follows the `groups` claim on every login: the highest group wins
  (`resources/seahub_custom_functions.py`), and `ENABLED_ROLE_PERMISSIONS` in
  `local_settings.py` sets the limits:

| Role | Disk | AI credits per month |
| --- | --- | --- |
| `admins` | 100 GB | unlimited |
| `family` | 100 GB | 500 |
| `friends` | 50 GB | 200 |
| `default` | 1 GB | none |

- 100 credits are USD 1, counted at the prices in `LLM_MODELS` and
  `EMBEDDING_MODEL`, which match those of the LiteLLM models. `default` is
  explicit because Seahub's own default is unlimited; it also applies to an
  account until its next login.
- A role set by hand is overwritten at the next login; a per-user quota still
  wins over the role quota. System admin rights are separate from the
  `admins` role.
- With an empty `groups` claim Seahub skips the update and the user keeps
  their last role. The client's allowed groups prevent that, so keep them in
  sync with the roles.
- The local admin from the `seafile` 1Password item is deactivated. A Pocket ID
  account can't be linked to it, so it only served to make the first Pocket ID
  account an admin. Inactive accounts don't count toward the three users.

#### Storage and database

- Libraries are in the `seafile-commits`, `seafile-fs` and `seafile-blocks`
  Garage buckets; the PVC (Kopiur) holds the generated config, avatars,
  thumbnails and logs.
- The database comes from the
  [mariadb component](../../infrastructure/storage/mariadb.md) (user
  `seafile`, database `seafile_db`); `mariadb.yaml` adds `ccnet_db` and
  `seahub_db`, so the first start uses existing databases (`USE_EXISTING_DB`)
  and needs no root password.

#### Extensions

They run as their own Deployments, because the PVC can only be mounted on one
node. The metadata server and Seafile AI read the libraries straight from S3
(`resources/seafile.env`).

| Deployment | Purpose | Notes |
| --- | --- | --- |
| `seafile-seadoc` | SeaDoc editor | Routed under `/sdoc-server/` (prefix stripped) and `/socket.io` |
| `seafile-metadata` | Metadata server | Data in the `seafile-metadata` bucket |
| `seafile-ai` | Seafile AI | Needs the metadata server; calls LiteLLM with the `seafile` virtual key |
| `seafile-seasearch` | Full-text search | Index on its own `ceph-block` PVC without backup, since it can be rebuilt |
| `seafile-notification` | Pushes library, lock and permission changes to clients | Websocket on `/notification`; Seafile posts events to `/events` internally (JWT) |

- The AI models are the `LLM_MODELS` and `EMBEDDING_MODEL` env vars on Seahub
  and Seafile AI, which override `seafile_ai_config.yaml`. The kubelet expands
  `$(AI_API_KEY)` in them, which only works because `AI_API_KEY` sorts first in
  the rendered env. Both are Scaleway models
  ([Personal data](ai.md#personal-data)).
- AI chat searches vectors of the files' AI summaries. Seafile doesn't notice a
  changed embedding model, so afterwards the library's owner has to switch the
  AI summary off and on again in each library that uses it. That deletes the
  summaries and their index and generates both again.
- SeaSearch's admin is `seafile` with `SEASEARCH_PASSWORD` from the `seafile`
  item, created on its first start; Seafile and Seafile AI send
  base64(`seafile:<password>`) as `SEASEARCH_TOKEN`.

#### Egress policy

`networkpolicy.yaml` gives every pod its own egress allowlist, besides DNS.
All but SeaSearch get the shared secrets and settings through `envFrom`, so
being internal-only is no reason to leave one open.

| Policy | Allows |
| --- | --- |
| `seafile-egress` | The extensions' ports, MariaDB, Dragonfly, LiteLLM, envoy-external (Pocket ID and Seafile's own public URLs for SeaDoc and notifications), the SMTP relay, Garage |
| `seafile-seadoc-egress` | MariaDB, Seahub on port 80 (`SEAHUB_SERVICE_URL`) |
| `seafile-ai-egress` | MariaDB, Dragonfly, Garage, LiteLLM, Seahub, the metadata server, SeaSearch, `raw.githubusercontent.com` |
| `seafile-metadata-egress` | MariaDB, Dragonfly, Garage |
| `seafile-notification-egress` | MariaDB |
| `seafile-seasearch-egress` | Nothing (index on disk) |

- On the internet, only Seafile AI may reach `raw.githubusercontent.com`: its
  LiteLLM library downloads a model price list from there at every start. A new
  feature or upgrade that calls out raises `CiliumEgressPolicyDenied`; add a
  rule only if the destination is expected.
- A new extension needs its own policy, and a new port on one needs adding to
  the policies of the pods that call it.

#### WebDAV

- SeafDAV serves `https://files.bykaj.app/seafdav`. The username is the contact
  email, the password the WebDAV password each user sets under Settings.
- Libraries show up as their name plus `-` and the first six characters of
  their ID.
- `ENABLE_SEAFDAV` only adds the WebDAV setting to Seahub; the server starts
  from `enabled` in `seafdav.conf` on the PVC, which the `shared-permissions`
  init container switches on at every start (on a fresh volume from the second
  start).
- The NAS reaches it on the envoy-external LoadBalancer directly, so uploads
  have no size limit; see
  [Document sync](../../infrastructure/storage/backups.md#document-sync).

#### Running as non-root

- The image starts as root; `NON_ROOT` runs the Seafile processes as uid 8000,
  which is also the Kopiur mover UID.
- The entrypoint refuses to start unless `/shared/seafile` has mode exactly
  `777`, but the image's boot script creates it as 755, and it inherits the
  setgid bit of the PVC root. The `shared-permissions` init container creates
  it with 777 and clears setgid first.
- SeaDoc runs without `NON_ROOT`: its boot script creates `/shared/logs` as
  root, after which its converter can't write its log. It only keeps logs, in
  an emptyDir.

### Windshift

- `windshift-egress` (`networkpolicy.yaml`) allows Postgres, LiteLLM,
  envoy-external (Pocket ID), the SMTP relay, Garage (the `nas` group on port
  443) and `github.com` and `api.github.com` for the GitHub SCM integration.
- Web push has no subscriptions yet, and Jira, Zammad and email intake aren't
  set up. Each needs an egress rule for its host when it is.
- `PROXY_TRUST_MODE` is `strict`: Windshift trusts forwarding headers only
  from loopback, so a LAN client can't pick its own IP with a forged
  `X-Forwarded-For` (which `legacy`, trusting every private address,
  allowed). The Service sends traffic to an nginx sidecar on port 8081
  (`resources/nginx.conf`) that forwards to Windshift over `127.0.0.1`.
- The sidecar doesn't pass headers through, unlike upstream's example
  (`deploy/proxy-trust.md`). Envoy passes a client-supplied
  `X-Forwarded-Proto` and `X-Real-IP` through on the LAN path and appends the
  cloudflared pod to `X-Forwarded-For` on the tunnel path. nginx's real-IP
  module trusts the pod CIDR (`10.42.0.0/16`, like Envoy's
  ClientTrafficPolicy), takes the right-most address outside it as the
  client, and overwrites `X-Forwarded-For`, `X-Real-IP` and
  `X-Forwarded-Proto: https`.
- `windshift-ingress` lets only envoy-external reach the sidecar, plus the
  kubelet probes on both ports. Admin → Diagnostics → Proxy trust shows the
  resolved client IP and any unlisted proxies.

## `downloads`

| App | Sign-in |
| --- | --- |
| Bazarr | gateway-oidc |
| Prowlarr | gateway-oidc |
| [Radarr](#radarr) | gateway-oidc |
| SABnzbd | gateway-oidc |
| [Sonarr](#sonarr) | gateway-oidc |
| Whisparr | gateway-oidc |

Each app has its own Pocket ID client; an `api` rule on the route stays open
for app-to-app calls that carry an API key.

### Sonarr

- It stays on gateway-oidc, because its native OIDC allows only one user.
- Its `api` rule includes `/signalr`, so Bazarr can follow it over SignalR
  with an API key.

### Radarr

- Like Sonarr, its `api` rule includes `/signalr` for Bazarr.

## `external-secrets`

| App | Sign-in |
| --- | --- |
| [1Password Connect](#1password-connect) | No UI; External Secrets uses its API token |

### 1Password Connect

Its credentials file must contain raw JSON while the 1Password field holds
base64; a mistake here also stops External Secrets from fixing it. See
[KB-010](../../operations/troubleshooting/kb/010-onepassword-connect-credentials.md) before
changing how Connect reads its credentials.

## `media`

| App | Sign-in |
| --- | --- |
| [Audiobookshelf](#audiobookshelf) | Native OIDC, configured in its own UI |
| [Immich](#immich) | Native OIDC, set through environment variables |
| [Jellyfin](#jellyfin) | Own login |
| [Music Assistant](#music-assistant) | Own login |
| [Plex](#plex) | Plex account; no login from the LAN and cluster networks |
| [Stash](#stash) | gateway-oidc, with its API key injected |

### Audiobookshelf

- Its group claim is empty, because it only accepts groups named exactly
  `admin`, `user` and `guest`.
- Its local password login is off.
- `audiobookshelf-egress` (`networkpolicy.yaml`) allows envoy-external
  (Pocket ID), the SMTP relay and, by FQDN, the metadata providers in use:
  the Audible catalog (every region), Audnexus, Google Books, iTunes and Open
  Library, plus their cover hosts. FantLab, audiobookcovers.com, MusicBrainz,
  podcast feeds and custom providers need a rule before they are used.
- Its email settings (send to e-reader) live in its own UI and database; they
  point at the SMTP relay (`smtp.bykaj.io`, port 25, no TLS or login).

### Immich

- OIDC (Pocket ID) and email are set through `IMMICH_CONFIG_*` environment
  variables from the `immich` ExternalSecret (`app/externalsecret.yaml`),
  which both the API and the microservices worker load: the OIDC client from
  the `immich` item in 1Password, the sender address from the `smtp` item.
  Immich shows these settings as locked in Administration → Settings; every
  other setting still lives in its database. Its local password login is off.
- Admin rights and storage quota come from Pocket ID: the `immich_role`
  (`admin` or `user`) and `immich_quota` (GiB) custom claims, set on groups.
  Immich applies both on every login, so a role of `user` removes admin rights.
- The API and the workers mount an `emptyDir` at `/cache` for Immich's
  re-downloadable data, and one at `/tmp` for the temporary pack files of
  FUTO Backups' restic, since their root filesystem is read-only. FUTO
  Backups keeps its state and job logs in `/data/backups/yucca` (the Backups
  share) and its restic cache in `/data/restic-cache` (the photo library).
- Each of the three pods has its own egress policy (`networkpolicy.yaml` in
  `app/`, `microservices/` and `machine-learning/`). The API and the workers
  may reach Postgres, Dragonfly, machine learning and the SMTP relay; the API
  also reaches envoy-external (Pocket ID).
- FUTO Backups (new in v4) runs in the API and the workers, so both policies
  allow `**.futo.cloud` on 443: discovery at `meta.futo.cloud`, the API at
  `backups.futo.cloud` and each site's restic storage at
  `rest.<site>.backups.futo.cloud`. Support for other S3 providers is
  announced; using one needs a rule for its host.
- The version check is off (Administration → Settings → Version Check) and
  `version.immich.cloud` is blocked. The setting is server-wide, so switching
  it back on sets off `CiliumEgressPolicyDenied`; switch it off rather than
  adding a rule.
- Machine learning may only reach Hugging Face. It downloads each model on
  first use into its `immich-machine-learning-cache` volume (10Gi
  `ceph-block`, no backup), so a restart keeps them; only a new model or a lost
  volume needs Hugging Face again. The volume is ReadWriteOnce, so the
  deployment uses the `Recreate` strategy. Model files redirect to CDN hosts
  several levels below `hf.co`, hence `**.hf.co` in the policy (`*.` matches
  one level only).
- Downloads use `HF_TOKEN` (the `immich` item in 1Password) for Hugging Face's
  higher rate limits. It's a fine-grained token without permissions, since
  the models are public. A revoked or expired token makes downloads fail
  with a 401 rather than fall back to anonymous, so replace it in 1Password
  (Reloader restarts the pod).
- onnxruntime in the machine-learning image sends usage telemetry to
  `mobile.events.data.microsoft.com`. `ORT_DISABLE_TELEMETRY` switches it off;
  without it, every start sets off `CiliumEgressPolicyDenied` (seen on the
  rollout, 2026-11-04).

### Jellyfin

- Not on single sign-on: the SSO plugin is archived and only worked in the
  browser.

### Music Assistant

- It has a second interface on the
  [Home LAN](../../infrastructure/networking/index.md#home-lan-for-pods)
  (`HOME_LAN_IP` in `ks.yaml`), because it discovers speakers through mDNS and
  SSDP. Speakers fetch their audio from that address, on port 8097.
- The `configure` init container writes that address and the web address into
  `/data/settings.json` on every start, so changes to those two in the web
  interface don't last. Left on "auto", speakers would get the pod's Cilium
  address and stay silent.
- The setup page of a new installation stays open for 15 minutes and lets
  anyone who can reach it create the admin account. After that, restart the pod
  to open it again.
- `music-assistant-egress` (`networkpolicy.yaml`) allows the internet and, in
  the cluster, only LiteLLM. It doesn't apply to the Home LAN interface.
- AI features use the OpenAI Compatible plugin, set up in the web interface:
  service "Custom", address `http://litellm.ai.svc.cluster.local:4000/v1` and the
  key from the `music-assistant-litellm` Secret. `chatgpt/gpt-6-luna` writes the
  text and `chatgpt/gpt-image-2` makes playlist covers, both on the
  [ChatGPT subscription](ai.md#chatgpt-subscription), whose limits it shares
  with Hermes. The key is pasted in by hand, so a new key needs a manual update
  there, and so do the model names when the key's `models` change.
- Music from the NAS is mounted read-only at `/media`. Unlike most apps with
  an NFS mount, it doesn't scale to zero when the NAS is down: only the local
  music is unavailable then, and reads of it hang until the NAS is back. A pod
  that starts during an outage does wait for the NAS, because it can't mount
  `/media`.
- The memory limit is 6Gi for similar-sounding music and smart crossfades.
  Music Assistant reads the limit, and the Smart Fades and Sonic Analysis
  plugins refuse to load below 4 GB (6 GB recommended). Similar-sounding music
  (Sonic Similarity) needs both. They download their models to `/data`, and
  scan the local music at night.
- Remote access is a built-in WebRTC feature, off until enabled, and not a
  public route. It connects through Music Assistant's signaling server. The
  phone also sends the private addresses of its mobile or Wi-Fi network (such
  as `10.x` and `192.0.0.x`), and Music Assistant tries them all. The policy
  denies those explicitly, so they don't set off `CiliumEgressPolicyDenied`.
  The home, pod and Service networks are left out of that: attempts to reach
  those are still blocked and still alert.

### Plex

`PLEX_NO_AUTH_NETWORKS` covers the LAN and the pod and Service networks.

`plex-egress` (`networkpolicy.yaml`) lets Plex reach the internet on any port
(the `internet` CIDR group) and nothing in the cluster or on the LAN. Remote
access comes in through envoy-external and the LoadBalancer
(`ManualPortMappingMode`, relay and DLNA off), so it isn't affected. The
policy explicitly denies multicast (`224.0.0.0/4`) and broadcast
(`255.255.255.255`) with an `egressDeny`: Plex's local discovery (SSDP about
twice a minute, GDM to `239.0.0.250` and the broadcast address, and multicast
group joins at startup) can't reach the LAN from the pod anyway, and the
explicit deny drops it as `POLICY_DENY`, which `CiliumEgressPolicyDenied`
ignores. Before that, the policy only allowed SSDP to
`239.255.255.250:1900`, and the startup burst set off the alert whenever the
NFS zeroscaler restarted Plex (a 2-minute LAN outage during a gateway firmware
update on 2026-11-11). It also allows Plex's hourly NAT-PMP check
(UDP 5351) to its own node, the pod's default gateway: nothing answers, so
Plex logs `NAT: PMP, got an error: Not Supported by gateway` and moves on;
dropped, it showed up as `plex -> 10.42.x.y` (the node's `cilium_host`
address, not a pod). Casting or remote control towards LAN devices would need
a rule.

### Stash

- It gets its API key from an `HTTPRouteFilter` after the Pocket ID login, so
  there is no second login.
- Its `api` rule matches the `ApiKey` header (Whisparr) or the `apikey` query
  parameter (Homepage, external players).
- Keep Stash's form login on: the API key only exists while credentials are
  set.

## `observability`

| App | Sign-in |
| --- | --- |
| Prometheus, Alertmanager, VictoriaLogs, Grafana (anonymous), Goldilocks, kguardian | No login |

The Flux UI (`flux-system`) has no login either. These tools deliberately stay
open, so they are reachable when something is broken.

## `rook-ceph`

| App | Sign-in |
| --- | --- |
| [Rook-Ceph](#rook-ceph) dashboard | Own login (Ceph dashboard) |

### Rook-Ceph

The active mgr leaks memory slowly; see
[Known Noise](../../operations/troubleshooting/known-noise.md#ceph).

## `security`

| App | Sign-in |
| --- | --- |
| [Pocket ID](#pocket-id) | Passkeys; it is the identity provider for everything above |

### Pocket ID

- SMTP is set in the HelmRelease (`SMTP_*`, the sender address as
  `SMTP_FROM` in the `pocket-id` 1Password item). Since v3 a setting from the
  environment wins over the one saved in the UI, one setting at a time, so
  `UI_CONFIG_DISABLED` stays off. The other app settings live in Pocket ID's
  own UI and database, not in Git, so the Kopiur backup of its volume is the
  only copy.
- It downloads the GeoLite2 City database with `MAXMIND_LICENSE_KEY`. Only the
  license key is needed, no MaxMind account ID.
- `ICON_LIBRARY_URL` points at the selfh.st icons on GitHub directly. jsDelivr
  serves only some files from that repository, because it exceeds jsDelivr's
  50 MB package limit.
- `pocket-id-egress` (`networkpolicy.yaml`) allows the SMTP relay and, by
  FQDN, `download.maxmind.com` and the Cloudflare R2 host it redirects the
  download to (GeoLite2, refreshed every 14 days), `raw.githubusercontent.com`
  (the icon index), `**.fidoalliance.org` (FIDO metadata: passkey names and
  icons from `c-mds`, weekly, and the authenticator metadata from `mds`, only
  used with Authenticator verification on) and `pocket-id.org` (the docs index
  for the MCP server's `search_docs`). LDAP, SCIM and backchannel
  logout are unused and blocked, and so is setting a client logo by URL:
  upload the image instead, or the download sets off
  `CiliumEgressPolicyDenied`.
- `TRUST_PROXY` is the pod CIDR (`10.42.0.0/16`), the Envoy and cloudflared
  pods, as in the gateway's ClientTrafficPolicy. With `true` Pocket ID trusted
  every address and took the left-most `X-Forwarded-For` entry, which the
  client writes, so anyone could choose the IP it saw (rate limits, audit log,
  sign-in locations).
- v3 keeps GeoLite2, the default profile pictures and its upgrade tool in
  `/app/cache` (`CACHE_PATH`), an `emptyDir` that needs no backup. The image
  defaults to UID 65532; the HelmRelease keeps UID 4000, which owns the volume.
- Its built-in MCP server (`/api/admin/mcp`) is registered with LiteLLM as
  `pocket_id` (see [LiteLLM](#litellm)). The key behind it is created under
  **My account → Developers → API keys**, which shows only while the
  **API keys** feature is on (Administration → Configuration → Features).
  Give it only the `:read` permissions (no `admin-access`) and an expiry date
  well ahead, because the default of 30 days would make the server fail
  quietly; then put it in the `litellm` 1Password item as
  `POCKET_ID_API_KEY`. Rotating it in Pocket ID keeps the old key valid for a
  grace period, long enough for External Secrets to pick up the new one.
- The admin API is LAN and VPN only. Pocket ID serves every admin endpoint,
  API key access and its MCP server under `/api/admin/`, so the route has a
  separate `admin` rule for that path, and the `pocket-id-admin`
  SecurityPolicy allows only the Home network (`10.73.0.0/20`) and One-Click
  VPN (`192.168.6.0/24`) there; everyone else gets a 403. Sign-in, passkeys
  and OIDC stay public. Away from home, the admin pages load but say they
  only work on the home network or with One-Click VPN: the
  `pocket-id-admin` BackendTrafficPolicy turns Envoy's plain-text 403 into a
  problem body whose `detail` Pocket ID shows (only Envoy's own 403s, merged
  into the Gateway's policy). Because the `admin` rule comes first, the route
  tells gatus-sidecar to probe `/healthz` (204) instead. Traffic through the Cloudflare Tunnel is
  judged by the real client IP, because the ClientTrafficPolicy trusts only
  the pod CIDR in `X-Forwarded-For`. The LiteLLM MCP server isn't affected:
  the proxy calls the Pocket ID Service directly, not through the gateway.
- Background: [Authentik to Pocket ID](../../operations/history/2026-10-pocket-id.md).
