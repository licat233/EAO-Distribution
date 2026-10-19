# EAO Distribution — Ubuntu Qualification Candidate

This repository contains a trimmed Ubuntu 26.04 amd64 EAO candidate from
`licat233/Enterprise-AI-Office`. It contains real components, manifests,
scripts and branding assets. No ARMOR company documents, secrets or Git history
are copied into it.

**NOT PRODUCTION INSTALLABLE.** The selected Linux Release Manifest is still
`draft`; only an explicitly authorized, empty qualification host is permitted.

## Qualification Core startup

Have Docker Engine / Compose v2, Git and Python 3 available. Create protected,
mode-0600 local files outside this Git checkout:

- `open-webui.env`: `EAIO_EMPLOYEE_URL`, `OPEN_WEBUI_SECRET_KEY`,
  `OPEN_WEBUI_ADMIN_EMAIL`, `OPEN_WEBUI_ADMIN_PASSWORD` and optional bind IP.
- `weknora.env`: `DB_PASSWORD`, `REDIS_PASSWORD`, `JWT_SECRET`,
  `SYSTEM_AES_KEY`, `WEKNORA_VERSION=v0.8.3`,
  `FRONTEND_PORT=127.0.0.1:8088`, `APP_PORT=127.0.0.1:18081`.

For the installer plan: `bash install.sh --plan`.

For an explicitly authorized **empty qualification** Ubuntu 26.04 amd64 host:

```bash
bash install.sh --qualification \
  --runtime-root /opt/eao-distribution \
  --secrets-dir /etc/eao/credentials
```

The bounded first-stage installer pins upstream WeKnora, starts its official
containers, and builds the existing version-pinned EAO Open WebUI adapter.
It fails on an occupied runtime directory and verifies file digests.

**Service startup is NOT a completed EAO installation.** Hermes Profiles,
WeKnora knowledge/model provisioning, Open WebUI users/Groups/ACL, Skills,
file delivery and functional acceptance are separate unfinished work. Do not
call this ready for employees merely because containers start.

`upgrade.sh` blocks until a certified, non-destructive upgrade path exists.
