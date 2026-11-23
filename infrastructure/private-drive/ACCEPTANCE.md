# Private Drive Acceptance

Run this suite only when `capabilities.private_drive.enabled: true`. It is a capability-specific acceptance contract; it does not replace the Release's Core acceptance.

## Configuration and source inventory

- [ ] The selected Company Pack explicitly enables Private Drive.
- [ ] `capabilities.remote_access.enabled` is true and its method is `cloudflare-tunnel` or `ssh-reverse-tunnel`.
- [ ] `capabilities.remote_access.employee_surfaces` includes `private-drive`.
- [ ] The configured hostname is dedicated to Private Drive and resolves through the already-authorized remote-access layer.
- [ ] `inventory_root` exists and contains the parent of all relevant NAS shares or individually mounted share points.
- [ ] Every immediate child directory under `inventory_root` is covered by a declared source or an exact existing `excluded_paths` entry.
- [ ] No source exposes `inventory_root`, the whole NAS root, a system directory, or the EAO runtime directory.
- [ ] Every source path exists below its real mount guard; dedicated share mount roots use explicit `expose_mount_root: true`.
- [ ] Excluded paths do not overlap a source, are recorded in deployment state, and are never mounted into FileBrowser.
- [ ] A missing NAS mount blocks startup rather than exposing an empty local mount-point directory.

## Runtime identity and account policy

- [ ] FileBrowser runs as an explicit non-root UID/GID with every required supplementary NAS ACL group GID; no implicit `1000:1000` fallback exists.
- [ ] The exact runtime identity has the required NAS filesystem access without installer-driven `chmod`, `chown`, `setfacl`, or OMV/Samba edits.
- [ ] If Enterprise Archive is enabled, `reserved_runtime_ids` contains its numeric service UID and/or reader group GIDs, and the Private Drive runtime identity does not overlap them.
- [ ] The protected secrets file is root-owned, mode `0600`, outside Git, and contains current passwords of at least 12 characters.
- [ ] The `admin` account authenticates and has an explicit scope for every declared source.
- [ ] Every department has one intended FileBrowser account; no accidental per-employee account fan-out occurs.
- [ ] Every department account has exactly its declared source scopes; unlisted shares are denied.
- [ ] Department global `admin`, `api`, `share`, and `realtime` permissions are disabled.
- [ ] Public signup and public sharing are disabled.
- [ ] Delete remains disabled unless the Company Pack explicitly sets `allow_department_delete: true`.
- [ ] A company-wide shared root such as Work or Public is mapped once; no department subdirectories are invented to model permissions.

## Runtime and ingress

- [ ] FileBrowser listens on loopback only.
- [ ] Config, database and cache are stored under the EAO runtime directory, never on a NAS share.
- [ ] The systemd service owns container/native lifecycle and waits for NAS mounts.
- [ ] Docker container restart policy is not a second competing lifecycle owner.
- [ ] Existing Cloudflare Tunnel or SSH reverse-tunnel route is used; no second VPN, Tunnel, VPS or public listener is created.
- [ ] Public HTTPS health is successful, or the expected existing Cloudflare Access challenge is observed.
- [ ] Anonymous access to protected FileBrowser API endpoints is denied.

## Live account/source isolation probes

- [ ] `verify` successfully logs in as the configured administrator and every department account using the protected current credentials.
- [ ] The administrator can read every declared source root.
- [ ] Each department account receives HTTP 200 for every source it is authorized to view.
- [ ] Each department account receives HTTP 403/404 for every source it is not authorized to view.
- [ ] The live results match the configured source permission matrix; stored database scopes alone are not accepted as proof.

## Non-destructive human spot-check

- [ ] Using a disposable test file, an authorized department can perform the approved upload/download/modify workflow.
- [ ] An unauthorized department cannot discover or retrieve that test file.
- [ ] No valuable NAS document is used for destructive testing.
- [ ] No NAS file is deleted as part of automated acceptance.

## Completion boundary

Acceptance is complete only when the complete inventory, runtime identity, administrator access, department allow/deny matrix, service lifecycle and remote ingress all pass. Any missing source, unexpected directory, stale password, permission mismatch or failed negative test blocks completion.

This suite does not certify per-employee attribution for shared department accounts, equivalent SMB `full_audit` logging, or changes to the underlying NAS ACL model.
