# Ubuntu 26.04 LTS (amd64) — EAO clean-host preparation

Status: **draft / unqualified**. Scope: preparation and isolated clean-host
qualification on an explicitly authorized Linux target. NOT a certified customer
installation; `distribution/INSTALL.md` still requires a certified manifest.
This document does not authorize mutation of ARMOR production or any new host.

## Authority and source pin

- Read `AGENTS.md`, `distribution/QUALIFY.md`, `distribution/INSTALL.md`.
- Freeze a *single exact* repository commit and the Linux draft Release Manifest
  **before** any target mutation. Do not mix the ARMOR `config/validated-stack.yaml`
  reference versions with the previous Ubuntu 24.04 draft.
- Ubuntu 26.04.1 Server amd64 is the **target to qualify**, not a certified OS.
- The Linux candidate must be explicitly verified for Docker Engine + Compose v2,
  upstream Hermes, WeKnora and Open WebUI, OpenCodex (if selected), and their
  exact image/commit artifacts. Fail closed on missing artifacts.
- Do not claim Linux compatibility from repository-only tests.

## Initial host checks (before writing disks / installing applications)

1. Confirm independent customer authorization and OS/data backup. Never erase the
   2TB disk automatically. Mount Docker runtime, databases and indexes on SSD
   after checking actual disk layout; place approved files/backups on HDD.
2. Observe `uname -m` (expect `x86_64`), `/etc/os-release` (26.04),
   `free -h`, `lsblk -f`, `df -h`, network, and sudo privileges.
3. Install required official Docker Engine/Compose v2, Git, curl, Python 3,
   and Hermes/toolscout-specific toolchains only as declared by the exact
   selected Release. Do not install a large local LLM on a 16GB host by default.
4. Install the customer's authorized outbound proxy; confirm GitHub, image
   registries and selected model-provider endpoints are actually reachable.
   Container image pulls may require a separate Docker daemon proxy.
   Keep SSH/LAN routes direct; do not turn on blanket TUN without testing.
5. Run `sh scripts/preflight.sh`. Its Apple Silicon warning is expected on
   Ubuntu; it is not Linux acceptance evidence.

## Independent Company Pack and protected secrets

- Start from `config/company.example.yaml (Company Pack schema_version 2)` (not the ARMOR
  private overlay and not `distribution/qualification/company-pack.yaml`).
  Materialize a **company-owned**, reviewed real Company Pack **outside public
  Git**, with the actual company ID, display name, timezone, employee groups,
  Profile `general`, knowledge-base names, and approved model tiers.
- Start with Core only. Optional Archive, Ledger, web research, local ASR,
  and other special capabilities remain disabled unless the customer selects
  them and their acceptance paths.
- Resolve all credential refs using customer-owned protected storage, including
  distinct Open WebUI administrator password, session secret, Hermes keys, and
  model-provider authorization. Never copy ARMOR OAuth, NAS mounts, customer
  data, API keys or database volumes. Do not record secrets in shell history.
- Personal ChatGPT subscriptions are **not** authorization for aggregating
  other employees' model requests. A five-user rollout needs a model-service
  arrangement permitting those users; do not mark that gate PASS based on
  successful personal OAuth login.

## Minimal Linux Core runtime

1. WeKnora: use the *exact pinned upstream* Compose project plus
   `infrastructure/weknora/docker-compose.eaio.override.yml`. Verify its
   frontend entrypoint wrapper and app/docreader/postgres/redis compatibility.
2. Hermes: install the exact pinned Linux-compatible source. Its native
   `hermes gateway install --system --run-as-user <service-user>` supports
   Linux systemd. Use the upstream supervisor rather than writing a second
   Hermes daemon. Verify the resulting unit, restart, Profile `general`,
   gateway health and Profile-scoped credentials.
3. OpenCodex **only if selected**: obtain and verify the exact Linux amd64
   standalone release including adjacent `gui/dist` assets. Keep port 10100
   loopback-only. Provide a host-native systemd restart path after checking
   the exact release's foreground/startup semantics. A reviewable systemd
   template exists at `infrastructure/model-gateway/eao-opencodex.ubuntu.service.example`;
   fill its service-account paths from the observed target. Do not reuse macOS
   launchd units or private tokens. Check `127.0.0.1:10100/healthz` and a
   real authorized provider request. Do not expose 10100 on employee LAN.
4. Open WebUI: use `infrastructure/open-webui/docker-compose.ubuntu-core.yml`
   as the **only** Open WebUI Compose file. Do not merge it with the ARMOR
   `docker-compose.yml`, which contains mandatory macOS Archive mounts.
   This Linux Core variant does not mount Archive or depend on local Ollama STT.
   Build the pinned `Dockerfile.v0.12.3`; never substitute upstream `latest`.
5. Put the Compose environment in a protected deployment-local file,
   readable only by the operator. Required names:
   `EAIO_EMPLOYEE_URL`, `OPEN_WEBUI_SECRET_KEY`,
   `OPEN_WEBUI_ADMIN_EMAIL`, `OPEN_WEBUI_ADMIN_PASSWORD`.
   Optional: `OPEN_WEBUI_ADMIN_NAME` and `EAIO_WEBUI_BIND_IP`.
   The latter defaults to `127.0.0.1`; explicitly select a specific private
   interface IP and firewall-restricted LAN only with customer approval.
   Remember that Docker-published ports may bypass UFW rules; verify Docker
   firewall policy / `DOCKER-USER` restrictions and real LAN isolation.
   Example **syntax check only** (no creation or runtime mutation):

   ```sh
   cd infrastructure/open-webui
   docker compose --env-file /secure/eaio/open-webui.env \
     -f docker-compose.ubuntu-core.yml config -q
   ```

6. On Linux, Compose's `host.docker.internal:host-gateway` mapping is only
   name resolution. Verify an actual request **inside** Open WebUI to the
   Hermes bind/listener and a real authorized WeKnora retrieval through Hermes.
   Bind the host service to an address reachable only by the selected Docker
   bridge and authorized interfaces. Restrict firewall appropriately; never
   solve reachability by exposing Hermes to the public internet.

## Acceptance / handoff

Do not call this a successful customer install until all are observed:

- L1: OS, architecture, runtime, filesystem ownership, private secret access.
- L2: WeKnora, Hermes, Open WebUI, selected gateway are healthy and recover
  after `systemctl` / Docker restart and host reboot.
- L3: fresh company/admin user, dedicated keys, RBAC/ACL deny checks,
  exact component identity and non-ARMOR model/knowledge bindings.
- L4: a real employee-browser login, chat through Hermes `general`,
  model answer, uploaded non-sensitive PDF, WeKnora sourced retrieval.
- L5: customer-approved access boundaries and backup/restore evidence; no
  exposure of admin-only services or another company's data.
- Write deployment-local protected Runtime State. Distinguish verified PASS,
  failed, deferred, and blocked. A draft remains uncertified until reviewed
  clean-host qualification and explicit maintainer certification.

## Existing-vs-new boundaries

- `distribution/releases/2.0.0.yaml` is the **untouched** Ubuntu 24.04 draft.
- Linux 26.04 candidate is separately frozen and remains draft; no silent
  change to the existing source commit, 24.04 release, or ARMOR reference.
- Repository Readiness PASS validates contracts and offline tests **only**,
  not Linux installation or version interoperability.
