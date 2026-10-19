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

## API provisioning (next stage)

Once the host-native Hermes employee Profile is running and both container
services are healthy, prepare a company-owned YAML file **outside the repository**
using `config/company.example.yaml`. Provide locally protected, mode-0600
`weknora-owner.env` (owner email/password), `open-webui.env` (admin
email/password), and `provision.env` (profile-specific Hermes URL/API keys,
and any required embedding model endpoint/credential).

Inspect non-destructively with:
```bash
./reconcile.sh --company /etc/eao/company.yaml
```

For an explicitly authorized qualification instance only:
```bash
./reconcile.sh --apply --qualification --component both \
  --company /etc/eao/company.yaml --secrets-dir /etc/eao/credentials
```

This reconciles WeKnora embedding and Knowledge Base records plus Open WebUI
Groups, Hermes connection records and Assistant ACL through supported APIs.
It does not create real employees, grant cross-Profile privileges, ingest
company files or declare end-to-end acceptance. Model/API schemas must be
confirmed against the pinned runtime before customer certification.
