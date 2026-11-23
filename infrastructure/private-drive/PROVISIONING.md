# Private Drive Provisioning

This playbook is conditional. It is run only when `capabilities.private_drive.enabled` is true.

## Required company configuration

Use `infrastructure/private-drive/config.example.yaml` as the complete multi-department reference, then copy the `private_drive` block into the protected company configuration. `config/company.example.yaml` is a company-pack skeleton, not a ready-to-install NAS map.

**Do not use a one-source `Public` example as the template for a multi-share company NAS.** The earlier minimal example made it possible to configure only Public while silently omitting Sales, Finance, Operations and other real NAS shares. The adapter now inventories every immediate child directory under `inventory_root`: each must either be covered by a FileBrowser source or explicitly listed in `excluded_paths`. An unaccounted directory blocks both plan and install, including when NAS shares are mounted individually.

The generic six-share example demonstrates this mapping:

| FileBrowser account | Sources visible |
|---|---|
| `sales` | Public + Sales |
| `procurement` | Public + Procurement |
| `operations` | Public + Operations |
| `finance` | Public + Finance |
| `management` | All six business sources |
| `admin` | All six business sources, plus FileBrowser system administration |

The generic example grants view/download/modify/create on the listed sources and leaves department deletion disabled. Change those flags only to match the adopting company's approved NAS policy. `admin` receives explicit scopes for every declared source; it is not assumed that FileBrowser's built-in administrator automatically sees sources configured with `defaultEnabled: false`.

`inventory_root` is the parent directory containing all relevant NAS shares or their individual mount points. When all sources share one parent `mount_guard` and every `host_path` is below it, it defaults to that guard. Set it explicitly when sources use multiple mount guards or when a source is mounted at its own mount root. `excluded_paths` is a list of exact, existing directories directly beneath `inventory_root`. Use it for directories that must remain outside the cloud drive, such as an `Imported` area or filesystem `lost+found`, if those directories actually exist. Do not add guessed paths. An excluded path cannot overlap a source. If a source is itself a dedicated share mount root, set `expose_mount_root: true` and set `inventory_root` to the parent directory containing that mount; never set the inventory root to the share itself.

Replace every source path, mount guard, hostname, runtime identity, excluded path, department account and permission grant with the adopting company's real values. Do not copy another company's paths, IDs or group mappings.

### Host prerequisites

- Linux with systemd; this adapter does not install the operating system or NAS mount.
- Python 3 with PyYAML (`python3-yaml` on Ubuntu) for reading the protected Company Pack.
- Docker Engine plus Docker Compose v2.14 or newer when `runtime: docker` is selected.
- The NAS mount must already be configured and available before the installer runs.
- For Cloudflare Tunnel, the existing system-level `cloudflared` service and its config/credentials must already work.
- For `access_layer: cloudflare-access`, the DNS route and an existing Cloudflare Access application/employee policy must already cover the Private Drive hostname. The installer verifies the anonymous Access challenge before adding the origin route; it does not create Access policies. Keep `create_dns_route: false` in this mode.
- For the SSH fallback, the VPS/Caddy route and a restricted remote SSH account must already exist; the local private key must be unencrypted for unattended systemd operation, owned by the configured local service user, and mode 0600.

### Source design

- Use one source per NAS share or explicitly approved directory boundary. A company-wide shared directory (for example Work or Public) is mapped once as a single source; every authorized department receives scope `/` to that same root. Do not create department subdirectories solely for the cloud drive.
- Grant each authorized department account access to the shared source with create/modify permissions as required. The cloud drive does not redefine the NAS's existing access policy.
- Keep confidential Finance/Management data in its existing separate NAS shares; do not move it into a shared directory or invent new subdirectories to model department permissions.
- `host_path` must exist and resolve inside `mount_guard`.
- `mount_guard` must be the most specific real mount point that contains `host_path`. This prevents a disconnected NAS share from silently falling back to an empty local mount-point directory.
- Set `inventory_root` to the common parent containing all NAS share directories or individual share mount points. If all sources use one common parent `mount_guard` and every source path is below it, it defaults to that guard; multiple mount guards or a source mounted at its own root require an explicit parent `inventory_root`.
- The adapter scans every immediate child directory under `inventory_root`. Each child must be covered by a declared source or explicitly listed in `excluded_paths`. This prevents a Public-only mapping from being mistaken for a complete company NAS integration, including when shares are mounted individually.
- `excluded_paths` entries must be exact existing directories directly beneath `inventory_root`. They are recorded in the deployment state but never mounted into FileBrowser.
- `host_path` must be a subdirectory of `mount_guard` by default. If `host_path` is exactly a dedicated share mount root, set `expose_mount_root: true` explicitly; never use this for the NAS root or a generic system mount.
- Mark a source `read_only: true` when no account may write to it. If only certain departments are read-only, keep the source mount writable and grant those accounts view/download only.
- Do not expose `/`, `/var`, system directories, the NAS root, the EAO runtime directory, or a broad parent directory that contains unrelated departments.
- Every department account must have an explicit `source_access` list. No matching grant means the account does not receive that source scope. FileBrowser sources are `defaultEnabled: false`, private, and have no implicit default permissions.
- If a department needs read-only access to a source, grant view and download only. If it needs to create or modify files, grant those flags explicitly. Delete remains false unless separately approved.

### Runtime identity

Set `run_as.uid`, `run_as.gid`, and `run_as.supplementary_gids` explicitly to the exact non-root identity FileBrowser will use. There is no assumed `1000:1000` fallback. Use `[]` only when no supplementary NAS groups are required.

For Docker, the container does **not** inherit the host user's supplementary groups automatically. List every numeric NAS ACL group GID required for the configured shares in `supplementary_gids`. The same identity and groups are used by the native systemd runtime.

FileBrowser uses one dedicated OS service identity for all configured sources; it does not impersonate each web user's SMB/Samba identity. Department separation is enforced by FileBrowser's explicit source-scope matrix, which must mirror the company's approved NAS access matrix. The OS service identity must be able to reach all configured sources. If Enterprise Archive is enabled, populate `reserved_runtime_ids.uids` and `reserved_runtime_ids.gids` with the actual numeric UID and group GIDs of its service identity; the adapter requires at least one reserved ID and rejects any overlap. These values are host-specific and must not be copied from another company. Empty lists are acceptable when Enterprise Archive is disabled.

The adapter checks read/write access using that exact UID/GID/group set before deployment. If access is missing, it stops and asks for the NAS ACL/group mapping to be corrected. It will not run `chmod`, `chown`, `setfacl`, or rewrite OMV/Samba configuration.

## Secrets

Create a root-owned file outside Git:

    sudo install -d -m 0700 /etc/eao
    sudo install -m 0600 /dev/null /etc/eao/private-drive.env
    sudoedit /etc/eao/private-drive.env

Map each password_ref to an uppercase environment variable by replacing hyphens with underscores:

    PRIVATE_DRIVE_ADMIN_PASSWORD=<strong-admin-password>
    PRIVATE_DRIVE_SALES_PASSWORD=<strong-sales-password>
    PRIVATE_DRIVE_PROCUREMENT_PASSWORD=<strong-procurement-password>
    PRIVATE_DRIVE_OPERATIONS_PASSWORD=<strong-operations-password>
    PRIVATE_DRIVE_FINANCE_PASSWORD=<strong-finance-password>
    PRIVATE_DRIVE_MANAGEMENT_PASSWORD=<strong-management-password>

`secrets.env.example` lists common department variables. Add one variable for every account actually declared in `accounts`. Every password must be at least 12 characters. The secrets file must be root-owned and have exact mode 0600. Passwords are not written to logs or deployment state. The first-run administrator password is written temporarily to the FileBrowser config to bootstrap the initial database, then removed immediately after account provisioning; no backup copy of that transient secret is made.

For each new department account, the referenced password is used once at creation. On subsequent runs, the account's existing password is preserved while scopes, global permissions, and the shared-account password lock are reconciled. Keep the protected secrets file synchronized with the current passwords: `verify` performs real login and source-access probes for every department account, so a password reset must also be reflected in this file. If a department account previously managed by this component is removed from the company configuration, its account record is retained but all NAS scopes and global privileges are revoked; the adapter does not delete user records.

## Install

Run on the Linux EAO/NAS host after the NAS mounts and the selected remote-access layer are already configured:

    sudo python3 scripts/eao-private-drive.py plan --config /etc/eao/company.yaml

    sudo python3 scripts/eao-private-drive.py install \
      --config /etc/eao/company.yaml \
      --secrets /etc/eao/private-drive.env

The install command:

1. checks Linux/systemd and the selected Docker/native prerequisites;
2. checks every NAS mount guard, the complete top-level directory inventory, explicit exclusions, and the exact runtime UID/GID/supplementary-group access;
3. creates the private runtime/data directories off NAS;
4. installs the pinned FileBrowser runtime;
5. binds the web listener to loopback only;
6. waits for FileBrowser health;
7. creates missing department accounts, gives `admin` explicit scopes to every source, and reconciles each department's exact source scopes;
8. removes the temporary bootstrap admin password from config;
9. adds the hostname to the existing Cloudflare Tunnel ingress, or installs the SSH reverse-tunnel systemd unit;
10. checks local and public HTTPS health, authentication denial, administrator access to every source, and real department login probes proving allowed sources are reachable while unauthorized sources return 403/404.

The installer does not create or alter NAS shares, Samba users, OMV ACLs, Cloudflare accounts, Cloudflare Tunnels, or the remote VPS/Caddy host.

## Remote access modes

### Cloudflare Tunnel (default)

- Reuses the existing Linux system-level cloudflared service and its config.
- Adds only the configured private-drive hostname to the existing ingress list, before the catch-all.
- Validates the temporary YAML before replacing the live config.
- Creates a timestamped backup before changing the active config.
- Restarts only the configured existing systemd Tunnel service.
- create_dns_route: true asks the existing cloudflared login to create the DNS route when adding a new ingress entry. This requires the matching TunnelID in the configured credentials file and the Cloudflare origin certificate (normally `~/.cloudflared/cert.pem`); otherwise create the DNS CNAME manually and leave this option false.

Required values: config_path, service_name, and an existing tunnel + credentials-file + ingress configuration.

### SSH reverse tunnel + existing Caddy (fallback)

Configure the existing VPS/Caddy hostname route first. The route must forward the public hostname to 127.0.0.1:<remote_port> on the VPS. The local installer then creates a restricted SSH reverse-forward service with:

- key-only authentication;
- pinned known_hosts;
- ExitOnForwardFailure;
- SSH keepalives and automatic restart;
- remote bind restricted to 127.0.0.1.

The remote SSH account should be restricted to TCP forwarding and must not receive an interactive shell. The VPS/Caddy configuration is not modified by this local adapter.

Required values: remote_host, remote_user, remote_port, identity_file, known_hosts_file, and a local service_user.

## Verify

    sudo python3 scripts/eao-private-drive.py verify \
      --config /etc/eao/company.yaml \
      --secrets /etc/eao/private-drive.env

Acceptance checks:

- systemd service is active and enabled;
- all NAS mount guards remain mounted;
- local /health returns HTTP 200;
- unauthenticated /api/users is denied;
- the configured administrator can authenticate and has an explicit scope for every declared source;
- each configured department account exists and can authenticate using the current protected secret;
- department global admin/API/share/realtime privileges are off;
- the exact per-source scopes and view/download/modify/create/delete matrix match configuration;
- real authenticated requests to every source root return HTTP 200 for allowed sources and 403/404 for sources not granted to that account;
- the public HTTPS /health endpoint returns HTTP 200, or the expected Cloudflare Access redirect/challenge when `access_layer: cloudflare-access` is selected;
- the selected Tunnel/reverse-tunnel service is active.

The automated acceptance performs non-mutating source-root authorization probes for the administrator and every department account. It does not upload, modify or delete NAS files. A final human spot-check should confirm representative read/write workflows using disposable test files; do not use valuable company documents for testing.

## Offline regression tests

Run from the repository root on a development machine:

    python3 infrastructure/private-drive/test_adapter.py

These tests mock HTTP, Docker/systemd, and Cloudflare boundaries. They do not
install services, access a live NAS, or make public network requests.

## Operations

    sudo systemctl status eao-private-drive.service
    sudo journalctl -u eao-private-drive.service -n 100 --no-pager

For SSH fallback:

    sudo systemctl status eao-private-drive-tunnel.service
    sudo journalctl -u eao-private-drive-tunnel.service -n 100 --no-pager

For Docker runtime, the container restart policy is deliberately no; systemd is the single lifecycle owner. The unit waits for NAS mount guards before starting the container. A missing NAS mount blocks startup rather than exposing an empty directory.

## Rollback

Rollback is intentionally non-destructive:

1. stop and disable eao-private-drive.service (and the tunnel unit if used);
2. remove only the EAO-managed Cloudflare ingress entry after confirming it is no longer needed, or remove the local SSH tunnel unit;
3. retain the Private Drive data directory and SQLite database until an explicit retention decision is made;
4. do not delete or alter any NAS source data;
5. restore the timestamped Cloudflare config backup if the shared ingress file must be reverted.

The adapter has no automatic uninstall/delete command.
