# EAO Private Drive

Status: optional EAO capability. The employee-facing file browser is FileBrowser Quantum; the NAS remains the source of truth.

## Responsibility boundary

Private Drive gives employees a browser-based way to browse, upload, download, and manage the NAS files explicitly granted to their department. It is separate from:

- **Enterprise Archive** — bounded, read-only metadata discovery and authorized file delivery to Hermes.
- **WeKnora** — approved business knowledge and RAG/Wiki.
- **NAS/OMV/Samba** — authoritative storage, filesystem ACLs, snapshots, and backup policy.

Private Drive must never become a second NAS, a backup system, or a way around the NAS permission model.

## Capability reuse decision

| Check | Result |
| --- | --- |
| Business need | Employees browse, upload, download, and manage the existing NAS files from a normal browser offsite |
| Existing EAO / Hermes / Skills | Enterprise Archive, Hermes file tools, and the knowledge bridge serve AI retrieval; they do not provide a normal governed employee NAS file manager |
| Open WebUI / WeKnora | Chat/knowledge frontends are not authoritative filesystem file managers; do not duplicate data there |
| Official upstream | FileBrowser Quantum already implements a browser file explorer, per-user source scopes, and password auth; reuse its upstream functionality |
| Remaining gap / proposed addition | Only the reproducible installer, NAS mount gate, existing remote access integration, accounts, and acceptance; no new file storage platform |
| Authority and security | Original NAS data remains in OMV; FileBrowser stores only its user configuration, requires a dedicated runtime principal, and adds its own authorization boundary |
| Maintenance, rollback, acceptance | Exact runtime image/binary pinned, systemd-managed, managed config backups; removal leaves NAS untouched; acceptance in `infrastructure/private-drive/ACCEPTANCE.md` |

## Runtime architecture

    Employee browser
          │ HTTPS
          ▼
    Existing EAO remote_access layer
      ├─ Cloudflare Tunnel (default; no employee VPN client)
      └─ SSH reverse tunnel + existing VPS/Caddy (fallback)
          │
          ▼
    127.0.0.1:<private_drive.listen.port>
          │
          ▼
    FileBrowser Quantum v2.0.2-stable
          │
          ├─ explicit NAS source A
          ├─ explicit NAS source B
          └─ explicit NAS source N

No new VPN product is introduced. The Cloudflare path reuses the company's existing Tunnel/domain; the SSH path reuses an existing VPS and Caddy route. Domain ownership, an existing Cloudflare account, or an existing VPS are prerequisites, not costs created by this component.

## Supported deployment modes

- **docker** — default for EAO Linux hosts. Uses the pinned full-preview image gtstef/filebrowser:2.0.2-stable@sha256:de2b4c4d18485ea202ab2cdada5bd25d8f0b8ed071712c8216a67194c31285ae. The container has no Docker restart policy; systemd owns its lifecycle and waits for NAS mounts.
- **native** — installs the upstream v2.0.2-stable Linux binary and a systemd service. Official release assets are SHA-256 pinned for amd64 and arm64.

## Identity and authorization

- The default administrator username is admin.
- The default employee model is one shared account per department, not one account per employee; self-service password changes are locked so one employee cannot lock out the rest of the department.
- Department users receive only the explicitly listed source scopes. A company-wide shared directory (for example Work or Public) is mapped once as a single source; all authorized departments receive scope `/` to that same root. Do not create department subdirectories just to satisfy the cloud drive. Create/modify rights remain subject to both FileBrowser policy and NAS ACLs; delete is disabled by default.
- The administrator receives explicit scopes for every declared source. FileBrowser's built-in admin role alone does not auto-add sources whose `defaultEnabled` setting is false.
- Source-level view, download, modify, create, and delete permissions are reconciled through the FileBrowser Quantum API.
- Department global permissions admin, api, share, and realtime are disabled.
- Public signup and public sharing are disabled.
- Department deletion is denied by default. Enabling deletion requires an explicit allow_department_delete: true policy choice.
- FileBrowser uses one dedicated OS service identity for all configured sources; it does not impersonate each web user's SMB/Samba identity. Department isolation is enforced by the explicit FileBrowser source-scope matrix, which must mirror the company's approved NAS access matrix.
- Host NAS ACLs remain in force and must allow the configured runtime UID/GID and explicitly listed supplementary groups. The service identity can reach all configured shares, but it is not a NAS administrator or AI archive account. There is no implicit `1000:1000` runtime identity.
- **OMV/SMB users remain individual employee identities.** Cloud Drive deliberately uses department-level FileBrowser accounts (the approved initial model); these are separate credentials. No OMV user or Samba group is created, replaced, or reconfigured.
- **The FileBrowser process runs as a single Linux service identity.** Direct filesystem operations do not pass through the Samba `valid users`/`write list`/`read list` checks, so FileBrowser's per-account scopes are a real authorization boundary, not a cosmetic folder filter. The installer checks source grants and actual configured scopes, but cannot claim operating-system-level isolation per department.
- When Enterprise Archive is enabled, declare its numeric service UID/GID values under `private_drive.reserved_runtime_ids`. The adapter rejects UID or group overlap; it assumes no fixed archive account or group names.
- **Audit boundary:** Direct FileBrowser writes do not create SMB `full_audit` events. A shared department account also cannot identify which individual employee performed an action. Review FileBrowser's own supported logs if stronger attribution is required; this component does not claim equivalent SMB employee auditing.

## Storage safety

- Each configured source must be an existing directory beneath an explicit mounted NAS guard.
- `inventory_root` covers the parent containing all NAS shares or their individual mount points. Every immediate child directory must be covered by a source or explicitly listed in `excluded_paths`; a Public-only source list cannot silently pass on a multi-department NAS.
- Only configured source directories are mounted into the container; explicitly excluded paths are recorded but never mounted. A dedicated share mount root requires explicit `expose_mount_root: true` and a parent `inventory_root`; the whole NAS/system root is never exposed.
- SQLite, config, and preview cache live under the EAO runtime directory, never on a NAS share.
- The adapter never formats, moves, chmods, or chowns NAS data and never edits OMV/Samba ACLs.
- A missing NAS mount blocks service startup instead of exposing an empty mount-point directory.
- The FileBrowser HTTP listener binds to loopback only. Public access must pass through the selected EAO remote-access layer.

## Automation entry point

See PROVISIONING.md.

- plan — validate the desired state and print the proposed deployment without mutation.
- install — install/reconcile runtime, accounts, access route, and systemd services.
- verify — read-only acceptance of the local service, authentication boundary, administrator scopes, exact department scopes, live allowed/denied source-root access for every account, public HTTPS/Access challenge, and supervisor state.
- offline regression tests — `python3 infrastructure/private-drive/test_adapter.py` (mocks service/network boundaries; never touches NAS data).

The adapter is idempotent within the declared configuration. `verify` uses the protected secrets file to log in as each department account; keep those values current when an administrator resets a shared account password. It refuses to adopt unmanaged containers/services, conflicting public hostnames, unknown runtime directories, or changed Docker mount topology. When a previously EAO-managed department account is removed from company configuration, the adapter retains the account record but removes its NAS scopes and global privileges; it never deletes user records or NAS files.

## Qualified upstream identity

- FileBrowser Quantum: v2.0.2-stable
- Docker image: gtstef/filebrowser:2.0.2-stable@sha256:de2b4c4d18485ea202ab2cdada5bd25d8f0b8ed071712c8216a67194c31285ae (full preview build)
- Native release: gtsteffaniak/filebrowser GitHub release v2.0.2-stable
- Native SHA-256 values are pinned in adapter.py.
- v2 user creation and scope permissions use the upstream REST API; file-operation permissions belong to scopes[].permissions, not the user's global permissions.
