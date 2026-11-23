#!/usr/bin/env python3
"""EAO Private Drive adapter.

Deploys FileBrowser Quantum as a bounded employee file surface. The NAS remains
the source of truth; this adapter never formats, moves, chmods, or chowns NAS data.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

try:
    import yaml
except ImportError:  # pragma: no cover - checked at runtime
    yaml = None

VERSION = "2.0.2-stable"
DEFAULT_IMAGE = "gtstef/filebrowser:2.0.2-stable@sha256:de2b4c4d18485ea202ab2cdada5bd25d8f0b8ed071712c8216a67194c31285ae"
CONTAINER_NAME = "eao-private-drive"
SERVICE_NAME = "eao-private-drive.service"
CONTAINER_PORT = 80
BINARY_PATH = Path("/usr/local/bin/eao-filebrowser")
RELEASE_ASSETS = {
    "x86_64": (
        "https://github.com/gtsteffaniak/filebrowser/releases/download/v2.0.2-stable/linux-amd64-filebrowser",
        "5710dc6f51d77f1db884eace44f6952286c49f2ce40b6a59af37e0dc7c4a8bbd",
    ),
    "aarch64": (
        "https://github.com/gtsteffaniak/filebrowser/releases/download/v2.0.2-stable/linux-arm64-filebrowser",
        "03eac074efc1b0ef3cb39882c04eeee26027049d261b6b6706650d4ac2d8e21c",
    ),
}
PERMISSION_KEYS = ("view", "download", "modify", "create", "delete")
GLOBAL_PERMISSIONS = ("admin", "api", "share", "realtime")


class DriveError(RuntimeError):
    pass


def need_yaml() -> None:
    if yaml is None:
        raise DriveError("PyYAML is required: install python3-yaml or python3 -m pip install PyYAML")


def run(command: list[str], *, check: bool = True, timeout: int = 60,
        capture: bool = True, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    safe = [("REDACTED" if "PASSWORD" in item.upper() else item) for item in command]
    print("RUN:", " ".join(safe[:10]), flush=True)
    result = subprocess.run(
        command, check=False, timeout=timeout, text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        env=env,
    )
    if check and result.returncode:
        detail = (result.stderr or result.stdout or "").strip()
        raise DriveError("Command failed ({}): {}{}".format(
            result.returncode, " ".join(safe[:8]), (": " + detail[-800:] if detail else "")
        ))
    return result


def read_yaml(path: Path) -> dict[str, Any]:
    need_yaml()
    if not path.is_file() or path.is_symlink():
        raise DriveError("Configuration file not found or is a symlink: " + str(path))
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        raise DriveError("Invalid YAML configuration: " + str(path)) from exc
    if not isinstance(data, dict):
        raise DriveError("Configuration root must be a YAML mapping")
    return data


def required(value: Any, label: str) -> Any:
    if value is None or value == "" or (
        isinstance(value, str) and (value.startswith("<") or value.strip().lower() in {"null", "none"})
    ):
        raise DriveError("REQUIRED INPUT: " + label)
    return value


def absolute_path(value: Any, label: str) -> Path:
    raw = str(required(value, label))
    path = Path(raw)
    if not path.is_absolute():
        raise DriveError(label + " must be an absolute path")
    if ".." in path.parts:
        raise DriveError(label + " must not contain '..'")
    if any(ord(character) < 32 or ord(character) == 127 for character in raw):
        raise DriveError(label + " must not contain control characters")
    return path


def safe_identifier(value: Any, label: str) -> str:
    raw = str(required(value, label))
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", raw):
        raise DriveError(label + " must use lowercase letters, digits, '_' or '-'")
    return raw


def validate_hostname(value: Any) -> str:
    hostname = str(required(value, "capabilities.private_drive.hostname")).strip().lower()
    from urllib.parse import urlsplit
    parsed = urlsplit("//" + hostname)
    if parsed.hostname != hostname or parsed.port or parsed.path or parsed.username or parsed.password:
        raise DriveError("private_drive.hostname must be a hostname only, without scheme, port, or path")
    labels = hostname.split(".")
    if len(hostname) > 253 or len(labels) < 2:
        raise DriveError("private_drive.hostname must be a fully qualified domain name")
    if any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels):
        raise DriveError("private_drive.hostname contains an invalid DNS label")
    return hostname


def secret_env_name(secret_ref: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", secret_ref.upper()).strip("_")


def read_secrets(path: Path) -> dict[str, str]:
    if not path.is_file() or path.is_symlink():
        raise DriveError("Protected secret file not found or is a symlink: " + str(path))
    secret_stat = path.stat()
    if secret_stat.st_uid != 0:
        raise DriveError("Protected secret file must be owned by root: " + str(path))
    if stat.S_IMODE(secret_stat.st_mode) != 0o600:
        raise DriveError("Protected secret file must have exact mode 0600: " + str(path))
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key.strip()):
            raise DriveError("Invalid protected secret file syntax")
        if key.strip() in values:
            raise DriveError("Duplicate secret key in protected secret file: " + key.strip())
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key.strip()] = value
    return values


def resolve_secret(secrets: dict[str, str], ref: Any, label: str) -> str:
    name = secret_env_name(str(required(ref, label)))
    value = secrets.get(name, "")
    if not value:
        raise DriveError("REQUIRED INPUT: secret reference '{}' must be supplied as {}".format(ref, name))
    lowered = value.strip().lower()
    if (
        (value.strip().startswith("<") and value.strip().endswith(">"))
        or any(marker in lowered for marker in ("replace-with", "change-me", "your-password", "placeholder"))
    ):
        raise DriveError("REQUIRED INPUT: replace the placeholder value for secret reference '{}'".format(ref))
    if len(value) < 12:
        raise DriveError(label + " must be at least 12 characters")
    return value


def is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def validate_source_inventory(sources: list[dict[str, Any]], excluded_paths: list[str],
                              inventory_root: str) -> None:
    """Require every top-level NAS directory to be mapped or explicitly excluded.

    inventory_root may be a shared NAS mount root or a parent containing
    individually mounted shares. This prevents a valid-looking one-source
    config (for example Public only) from silently passing on a multi-share NAS.
    """
    root = Path(inventory_root)
    source_paths = [Path(source["host_path"]) for source in sources]
    mount_guards = [Path(source["mount_guard"]) for source in sources]
    excluded = {Path(path) for path in excluded_paths}

    for path in excluded:
        if path.parent != root:
            raise DriveError(
                "excluded_paths entries must be immediate child directories of private_drive.inventory_root: "
                + str(path)
            )
        if any(is_relative_to(path, source) or is_relative_to(source, path) for source in source_paths):
            raise DriveError("An excluded NAS directory overlaps a configured source: " + str(path))

    try:
        children = sorted(root.iterdir(), key=lambda item: item.name.casefold())
    except OSError as exc:
        raise DriveError("Cannot inspect NAS directory inventory under inventory_root: " + str(root)) from exc
    for child in children:
        if child.is_symlink():
            raise DriveError(
                "NAS inventory root contains a symlink entry that must be reviewed separately: "
                + str(child)
            )
        if not child.is_dir():
            continue
        resolved_child = child.resolve(strict=True)
        if resolved_child in excluded:
            continue
        covered = any(
            is_relative_to(path, resolved_child)
            for path in source_paths + mount_guards
        )
        if not covered:
            raise DriveError(
                "Unaccounted NAS directory under inventory_root: {}. Add it as an explicit source or list it in "
                "capabilities.private_drive.excluded_paths."
                .format(child)
            )


def check_identity_access(path: Path, uid: int, gid: int, groups: list[int],
                          *, write: bool) -> None:
    """Check NAS access using the exact runtime UID/GID without changing NAS ACLs."""
    if os.geteuid() != 0:
        return  # Non-root plan mode still checks paths; install mode requires root.
    pid = os.fork()
    if pid == 0:
        try:
            os.setgroups(groups)
            os.setgid(gid)
            os.setuid(uid)
            ok = os.access(path, os.R_OK | os.X_OK)
            if write:
                ok = ok and os.access(path, os.W_OK)
            os._exit(0 if ok else 1)
        except Exception:
            os._exit(2)
    _, status = os.waitpid(pid, 0)
    code = os.waitstatus_to_exitcode(status)
    if code != 0:
        mode = "read/write" if write else "read"
        raise DriveError(
            "Runtime identity uid={} gid={} supplementary={} lacks {} access to {}. "
            "Adjust the NAS/OMV ACL or selected runtime identity; EAO will not chmod/chown NAS data."
            .format(uid, gid, groups, mode, path)
        )


def normalize_config(company: dict[str, Any]) -> dict[str, Any]:
    cap = (company.get("capabilities") or {}).get("private_drive") or {}
    if cap.get("enabled") is not True:
        raise DriveError("capabilities.private_drive.enabled must be true")
    runtime = cap.get("runtime", "docker")
    if runtime not in {"docker", "native"}:
        raise DriveError("private_drive.runtime must be docker or native")
    if cap.get("version", VERSION) != VERSION:
        raise DriveError("Only the qualified FileBrowser Quantum version {} is accepted".format(VERSION))
    if cap.get("account_model", "one-per-department") != "one-per-department":
        raise DriveError("The supported account model is one-per-department (no individual employee accounts)")
    listen = cap.get("listen") or {}
    if not isinstance(listen, dict):
        raise DriveError("private_drive.listen must be a YAML mapping")
    listen_host = listen.get("host", "127.0.0.1")
    if listen_host != "127.0.0.1":
        raise DriveError("Private Drive must bind to 127.0.0.1; public exposure is handled by the access layer")
    listen_port = int(listen.get("port", 18080))
    if listen_port < 1024 or listen_port > 65535:
        raise DriveError("private_drive.listen.port must be between 1024 and 65535")

    deployment = company.get("deployment") or {}
    runtime_root_input = absolute_path(
        cap.get("runtime_dir") or (str(required(deployment.get("runtime_root"), "deployment.runtime_root")) + "/runtime/private-drive"),
        "private_drive.runtime_dir",
    )
    if runtime_root_input.is_symlink():
        raise DriveError("private_drive.runtime_dir must not be a symlink")
    runtime_root = runtime_root_input.resolve()
    data_dir_input = absolute_path(
        cap.get("data_dir") or str(runtime_root / "data"),
        "private_drive.data_dir",
    )
    if data_dir_input.is_symlink():
        raise DriveError("private_drive.data_dir must not be a symlink")
    data_dir = data_dir_input.resolve()
    if data_dir == Path("/") or runtime_root == Path("/"):
        raise DriveError("Private Drive runtime/data directories cannot be filesystem root")

    admin_username = str((cap.get("admin") or {}).get("username", "admin"))
    if admin_username != "admin":
        raise DriveError("The standard administrator username is fixed as admin")
    run_as = cap.get("run_as") or {}
    if not isinstance(run_as, dict):
        raise DriveError("private_drive.run_as must be a YAML mapping")
    uid_raw = required(run_as.get("uid"), "private_drive.run_as.uid")
    gid_raw = required(run_as.get("gid"), "private_drive.run_as.gid")
    if "supplementary_gids" not in run_as:
        raise DriveError("REQUIRED INPUT: private_drive.run_as.supplementary_gids must be explicit (use [] when none are needed)")
    groups_raw = run_as.get("supplementary_gids")
    if (
        isinstance(uid_raw, bool) or not isinstance(uid_raw, int)
        or isinstance(gid_raw, bool) or not isinstance(gid_raw, int)
        or not isinstance(groups_raw, list)
        or any(isinstance(group, bool) or not isinstance(group, int) for group in groups_raw)
    ):
        raise DriveError("run_as uid/gid/supplementary_gids must be integers and supplementary_gids must be an explicit list")
    uid = uid_raw
    gid = gid_raw
    groups = groups_raw
    if uid < 1 or gid < 1 or any(x < 1 for x in groups):
        raise DriveError("run_as uid/gid/supplementary_gids must be positive integers")

    reserved_raw = cap.get("reserved_runtime_ids", {})
    if reserved_raw is None:
        reserved_raw = {}
    if not isinstance(reserved_raw, dict):
        raise DriveError("private_drive.reserved_runtime_ids must be a YAML mapping")
    reserved_uids_raw = reserved_raw.get("uids", [])
    reserved_gids_raw = reserved_raw.get("gids", [])
    if (
        not isinstance(reserved_uids_raw, list)
        or not isinstance(reserved_gids_raw, list)
        or any(isinstance(value, bool) or not isinstance(value, int) or value < 1
               for value in reserved_uids_raw + reserved_gids_raw)
    ):
        raise DriveError("reserved_runtime_ids.uids/gids must be lists of positive numeric IDs")
    reserved_uids = sorted(set(reserved_uids_raw))
    reserved_gids = sorted(set(reserved_gids_raw))
    archive_enabled = ((company.get("capabilities") or {}).get("enterprise_archive") or {}).get("enabled") is True
    if archive_enabled and not (reserved_uids or reserved_gids):
        raise DriveError(
            "Enterprise Archive is enabled; declare its reserved runtime UID/GID values in "
            "private_drive.reserved_runtime_ids before enabling Private Drive"
        )

    sources_raw = cap.get("sources") or []
    if not isinstance(sources_raw, list) or not sources_raw:
        raise DriveError("At least one explicit NAS source list is required")
    allow_department_delete = cap.get("allow_department_delete", False)
    if not isinstance(allow_department_delete, bool):
        raise DriveError("allow_department_delete must be a YAML boolean (true/false)")
    sources: list[dict[str, Any]] = []
    source_ids: set[str] = set()
    source_names: set[str] = set()
    for raw in sources_raw:
        if not isinstance(raw, dict):
            raise DriveError("Each NAS source must be a YAML mapping")
        read_only = raw.get("read_only", False)
        expose_mount_root = raw.get("expose_mount_root", False)
        if not isinstance(read_only, bool):
            raise DriveError("source.read_only must be a YAML boolean (true/false)")
        if not isinstance(expose_mount_root, bool):
            raise DriveError("source.expose_mount_root must be a YAML boolean (true/false)")
        sid = safe_identifier(raw.get("id"), "source.id")
        name = str(required(raw.get("name"), "source.name")).strip()
        if not name:
            raise DriveError("source.name must not be empty")
        if sid in source_ids or name in source_names:
            raise DriveError("NAS source IDs and names must be unique")
        source_ids.add(sid)
        source_names.add(name)
        host_path = absolute_path(raw.get("host_path"), "source.host_path")
        mount_guard = absolute_path(raw.get("mount_guard"), "source.mount_guard")
        if not host_path.exists() or not host_path.is_dir() or host_path.is_symlink():
            raise DriveError("NAS source must be an existing real directory: " + str(host_path))
        if not mount_guard.exists() or not mount_guard.is_dir() or mount_guard.is_symlink():
            raise DriveError("NAS mount guard must be an existing real directory: " + str(mount_guard))
        resolved_source = host_path.resolve(strict=True)
        resolved_guard = mount_guard.resolve(strict=True)
        if not is_relative_to(resolved_source, resolved_guard):
            raise DriveError("NAS source escapes its mount guard: " + str(host_path))
        if resolved_source == resolved_guard and not expose_mount_root:
            raise DriveError("NAS source equals its mount root; explicit expose_mount_root approval is required")
        if expose_mount_root and resolved_source != resolved_guard:
            raise DriveError("expose_mount_root is valid only when host_path equals mount_guard")
        forbidden_system_roots = {
            Path("/boot"), Path("/dev"), Path("/etc"), Path("/home"), Path("/opt"),
            Path("/proc"), Path("/root"), Path("/run"), Path("/sys"), Path("/tmp"),
            Path("/usr"), Path("/var"),
        }
        if (
            resolved_source == Path("/")
            or resolved_source in {Path("/mnt"), Path("/srv")}
            or any(is_relative_to(resolved_source, root) for root in forbidden_system_roots)
        ):
            raise DriveError("Filesystem/system roots must never be exposed as NAS sources")
        if not os.path.ismount(mount_guard):
            raise DriveError("NAS mount is not ready (mountpoint check failed): " + str(mount_guard))
        sources.append({
            "id": sid,
            "name": name,
            "host_path": str(resolved_source),
            "mount_guard": str(resolved_guard),
            "read_only": read_only,
            "expose_mount_root": expose_mount_root,
        })

    inventory_root_raw = cap.get("inventory_root")
    if inventory_root_raw is None:
        mount_guards = {Path(source["mount_guard"]) for source in sources}
        if len(mount_guards) != 1 or any(Path(source["host_path"]) == Path(source["mount_guard"]) for source in sources):
            raise DriveError(
                "REQUIRED INPUT: set private_drive.inventory_root to the common parent directory when sources use "
                "multiple mount guards or a source is mounted at its own mount_guard"
            )
        inventory_root_path = next(iter(mount_guards))
    else:
        inventory_root_path = absolute_path(inventory_root_raw, "private_drive.inventory_root")
    if not inventory_root_path.exists() or not inventory_root_path.is_dir() or inventory_root_path.is_symlink():
        raise DriveError("private_drive.inventory_root must be an existing real directory")
    inventory_root = inventory_root_path.resolve(strict=True)
    for source in sources:
        source_path = Path(source["host_path"])
        mount_guard = Path(source["mount_guard"])
        if source_path == inventory_root:
            raise DriveError(
                "private_drive.inventory_root must be the parent containing the share mount; it cannot be the source itself"
            )
        if not is_relative_to(source_path, inventory_root):
            raise DriveError("NAS source must be a child of inventory_root")
        if mount_guard != inventory_root and not is_relative_to(mount_guard, inventory_root):
            raise DriveError("NAS mount_guard must be inside or equal to inventory_root: " + str(mount_guard))

    # Work is the company-wide shared directory, not a namespace for per-team
    # sub-shares. A single Work source is shared via account grants at scope "/".
    work_sources = [
        source for source in sources
        if source["id"] == "work" or source["name"].casefold() == "work"
    ]
    if len(work_sources) > 1:
        raise DriveError("Only one Work shared-root source is allowed")
    if work_sources:
        work_path = Path(work_sources[0]["host_path"])
        for source in sources:
            source_path = Path(source["host_path"])
            if source is not work_sources[0] and is_relative_to(source_path, work_path):
                raise DriveError(
                    "Do not split the public Work root into separate sources; "
                    "grant departments access to the same Work source instead"
                )

    # Different declared NAS shares must have disjoint host paths. A parent
    # source would otherwise expose a child share even without its own grant.
    for left_index, left in enumerate(sources):
        for right in sources[left_index + 1:]:
            first = Path(left["host_path"])
            second = Path(right["host_path"])
            if is_relative_to(first, second) or is_relative_to(second, first):
                raise DriveError(
                    "NAS source paths overlap; separate shared directories must be disjoint: "
                    + left["name"] + " / " + right["name"]
                )

    excluded_raw = cap.get("excluded_paths") or []
    if not isinstance(excluded_raw, list):
        raise DriveError("private_drive.excluded_paths must be a YAML list of exact NAS directory paths")
    excluded_paths: list[str] = []
    for raw_path in excluded_raw:
        path = absolute_path(raw_path, "private_drive.excluded_paths[]")
        if not path.exists() or not path.is_dir() or path.is_symlink():
            raise DriveError("Excluded NAS path must be an existing real directory: " + str(path))
        resolved = path.resolve(strict=True)
        if str(resolved) in excluded_paths:
            raise DriveError("Duplicate excluded NAS directory: " + str(resolved))
        excluded_paths.append(str(resolved))
    validate_source_inventory(sources, excluded_paths, str(inventory_root))

    accounts_raw = cap.get("accounts") or []
    if not isinstance(accounts_raw, list) or not accounts_raw:
        raise DriveError("At least one department account list is required")
    accounts: list[dict[str, Any]] = []
    account_ids: set[str] = set()
    usernames: set[str] = {"admin"}
    source_by_id = {item["id"]: item for item in sources}
    for raw in accounts_raw:
        if not isinstance(raw, dict):
            raise DriveError("Each department account must be a YAML mapping")
        aid = safe_identifier(raw.get("id"), "account.id")
        username = str(required(raw.get("username"), "account.username")).strip()
        if (
            not re.fullmatch(r"[a-zA-Z0-9_.-]{2,48}", username)
            or username.lower() in usernames
            or username.lower() == "anonymous"
            or ".." in username
        ):
            raise DriveError("Department usernames must be unique, valid FileBrowser names, and must not collide with admin/anonymous")
        if aid in account_ids:
            raise DriveError("Department account IDs must be unique")
        account_ids.add(aid)
        usernames.add(username.lower())
        access_raw = raw.get("source_access") or []
        if not isinstance(access_raw, list) or not access_raw:
            raise DriveError("Each department account must have an explicit source_access list: " + username)
        access: list[dict[str, Any]] = []
        access_ids: set[str] = set()
        for entry in access_raw:
            if not isinstance(entry, dict):
                raise DriveError("Each account source_access entry must be a YAML mapping")
            sid = safe_identifier(entry.get("source_id"), "account.source_access.source_id")
            if sid not in source_by_id or sid in access_ids:
                raise DriveError("Account references an unknown or duplicate NAS source: " + sid)
            access_ids.add(sid)
            perms_raw = entry.get("permissions") or {}
            if not isinstance(perms_raw, dict) or any(not isinstance(key, str) for key in perms_raw):
                raise DriveError("source_access.permissions must be a YAML mapping with string keys")
            unknown_permissions = set(perms_raw) - set(PERMISSION_KEYS)
            if unknown_permissions:
                raise DriveError("Unknown source permission key(s): " + ", ".join(sorted(unknown_permissions)))
            if any(not isinstance(value, bool) for value in perms_raw.values()):
                raise DriveError("Source permission values must be YAML booleans (true/false)")
            perms = {key: perms_raw.get(key, False) for key in PERMISSION_KEYS}
            if not perms["view"]:
                raise DriveError("Every department source grant must include view: true")
            if source_by_id[sid]["read_only"] and (perms["modify"] or perms["create"] or perms["delete"]):
                raise DriveError("A read-only NAS source cannot grant write permissions: " + sid)
            if perms["delete"] and not allow_department_delete:
                raise DriveError("Department delete is disabled by default; set allow_department_delete: true only after explicit policy approval")
            access.append({"source_id": sid, "permissions": perms})
        accounts.append({
            "id": aid,
            "username": username,
            "password_ref": required(raw.get("password_ref"), "account.password_ref"),
            "source_access": access,
        })

    hostname = validate_hostname(cap.get("hostname"))
    remote = company.get("capabilities", {}).get("remote_access") or {}
    if not isinstance(remote, dict):
        raise DriveError("capabilities.remote_access must be a YAML mapping")
    if remote.get("enabled") is not True:
        raise DriveError("REQUIRED INPUT: capabilities.remote_access.enabled must be true for anywhere access")
    method = remote.get("method")
    if method not in {"cloudflare-tunnel", "ssh-reverse-tunnel"}:
        raise DriveError("private_drive requires remote_access.method cloudflare-tunnel or ssh-reverse-tunnel")
    surfaces = remote.get("employee_surfaces") or []
    if not isinstance(surfaces, list):
        raise DriveError("remote_access.employee_surfaces must be a YAML list")
    if "private-drive" not in surfaces:
        raise DriveError("remote_access.employee_surfaces must include private-drive when this capability is enabled")

    access: dict[str, Any] = {"method": method, "hostname": hostname}
    if method == "cloudflare-tunnel":
        cf = remote.get("cloudflare_tunnel") or {}
        if not isinstance(cf, dict):
            raise DriveError("remote_access.cloudflare_tunnel must be a YAML mapping")
        create_dns_route = cf.get("create_dns_route", False)
        if not isinstance(create_dns_route, bool):
            raise DriveError("cloudflare_tunnel.create_dns_route must be a YAML boolean")
        access.update({
            "config_path": str(absolute_path(cf.get("config_path"), "remote_access.cloudflare_tunnel.config_path")),
            "service_name": str(required(cf.get("service_name"), "remote_access.cloudflare_tunnel.service_name")),
            "service_scope": cf.get("service_scope", "system"),
            "tunnel_name": cf.get("tunnel_name"),
            "create_dns_route": create_dns_route,
            "access_layer": cf.get("access_layer", "none"),
        })
        if access["access_layer"] not in {"none", "cloudflare-access"}:
            raise DriveError("cloudflare_tunnel.access_layer must be none or cloudflare-access")
        if access["access_layer"] == "cloudflare-access" and create_dns_route:
            raise DriveError("With Cloudflare Access, pre-create the DNS route and set create_dns_route: false so the perimeter can be verified before origin exposure")
        if not re.fullmatch(r"[A-Za-z0-9_.@-]+\.service", access["service_name"]):
            raise DriveError("cloudflare_tunnel.service_name must be a systemd .service unit name")
        if access["service_scope"] != "system":
            raise DriveError("Linux Cloudflare Tunnel adapter currently supports system-level systemd services")
    else:
        ssh = remote.get("ssh_reverse_tunnel") or {}
        if not isinstance(ssh, dict):
            raise DriveError("remote_access.ssh_reverse_tunnel must be a YAML mapping")
        access.update({
            "remote_host": str(required(ssh.get("remote_host"), "remote_access.ssh_reverse_tunnel.remote_host")),
            "remote_user": str(required(ssh.get("remote_user"), "remote_access.ssh_reverse_tunnel.remote_user")),
            "remote_port": int(required(ssh.get("remote_port"), "remote_access.ssh_reverse_tunnel.remote_port")),
            "identity_file": str(absolute_path(ssh.get("identity_file"), "remote_access.ssh_reverse_tunnel.identity_file")),
            "known_hosts_file": str(absolute_path(ssh.get("known_hosts_file"), "remote_access.ssh_reverse_tunnel.known_hosts_file")),
            "service_user": str(required(ssh.get("service_user"), "remote_access.ssh_reverse_tunnel.service_user")),
            "service_name": str(ssh.get("service_name", "eao-private-drive-tunnel.service")),
        })
        if not re.fullmatch(r"[A-Za-z0-9_.@-]+\.service", access["service_name"]):
            raise DriveError("ssh_reverse_tunnel.service_name must be a systemd .service unit name")
        if not 1024 <= access["remote_port"] <= 65535:
            raise DriveError("ssh_reverse_tunnel.remote_port must be between 1024 and 65535")
        if not re.fullmatch(r"[A-Za-z0-9_.@-]+", access["remote_user"]):
            raise DriveError("ssh_reverse_tunnel.remote_user contains unsupported characters")
        if access["remote_user"].lower() == "root":
            raise DriveError("SSH reverse tunnel must use a restricted non-root remote account")
        if access["service_user"].lower() == "root":
            raise DriveError("SSH reverse tunnel service must run as a non-root local account")
        if not re.fullmatch(r"[A-Za-z0-9.-]+", access["remote_host"]):
            raise DriveError("ssh_reverse_tunnel.remote_host contains unsupported characters")

    locale = cap.get("ui_locale")
    if not locale:
        primary = str((company.get("company") or {}).get("primary_language", "en")).lower()
        locale = "zh-cn" if primary in {"zh-cn", "zh", "zh-hans"} else "en"
    if locale not in {"en", "zh-cn", "zh-tw"}:
        raise DriveError("private_drive.ui_locale must be en, zh-cn, or zh-tw")

    return {
        "runtime": runtime,
        "version": VERSION,
        "image": cap.get("image", DEFAULT_IMAGE),
        "hostname": hostname,
        "listen_host": listen_host,
        "listen_port": listen_port,
        "runtime_dir": runtime_root,
        "data_dir": data_dir,
        "uid": uid,
        "gid": gid,
        "groups": groups,
        "reserved_runtime_ids": {"uids": reserved_uids, "gids": reserved_gids},
        "sources": sources,
        "inventory_root": str(inventory_root),
        "excluded_paths": excluded_paths,
        "accounts": accounts,
        "admin_username": str((cap.get("admin") or {}).get("username", "admin")),
        "admin_password_ref": required((cap.get("admin") or {}).get("password_ref"), "private_drive.admin.password_ref"),
        "locale": locale,
        "company_name": str((company.get("company") or {}).get("display_name") or (company.get("company") or {}).get("name") or "Enterprise AI Office"),
        "access": access,
        "allow_department_delete": cap.get("allow_department_delete") is True,
    }


def check_user_read_access(path: Path, username: str) -> None:
    if os.geteuid() != 0:
        return
    account = pwd.getpwnam(username)
    groups = os.getgrouplist(username, account.pw_gid)
    pid = os.fork()
    if pid == 0:
        try:
            os.setgroups(groups)
            os.setgid(account.pw_gid)
            os.setuid(account.pw_uid)
            os._exit(0 if os.access(path, os.R_OK) else 1)
        except Exception:
            os._exit(2)
    _, status = os.waitpid(pid, 0)
    if os.waitstatus_to_exitcode(status) != 0:
        raise DriveError(
            "SSH tunnel service user '{}' cannot read required file: {}"
            .format(username, path)
        )


def check_reserved_runtime_identity(cfg: dict[str, Any]) -> None:
    """Prevent Private Drive from reusing explicitly reserved host service IDs.

    Numeric IDs are supplied by the adopting company. No company-specific user or
    group names are assumed by the Distribution.
    """
    if os.geteuid() != 0:
        return
    reserved = cfg.get("reserved_runtime_ids") or {"uids": [], "gids": []}
    reserved_uids = set(reserved.get("uids") or [])
    reserved_gids = set(reserved.get("gids") or [])
    if cfg["uid"] in reserved_uids:
        raise DriveError(
            "Private Drive runtime UID overlaps a reserved host service identity"
        )
    runtime_gids = {cfg["gid"], *cfg["groups"]}
    overlap = runtime_gids.intersection(reserved_gids)
    if overlap:
        raise DriveError(
            "Private Drive runtime groups overlap reserved host service identity groups: "
            + ", ".join(str(gid) for gid in sorted(overlap))
        )


def preflight(cfg: dict[str, Any], *, root_required: bool) -> None:
    if platform.system() != "Linux":
        raise DriveError("Private Drive installer supports Linux hosts only")
    if root_required and os.geteuid() != 0:
        raise DriveError("Run install as root (sudo)")
    for command in ("systemctl", "mountpoint"):
        if not shutil.which(command):
            raise DriveError("Required host command missing: " + command)
    validate_runtime_targets(cfg)
    assert_managed_unit_target(
        Path("/etc/systemd/system") / SERVICE_NAME,
        "# EAO_MANAGED_PRIVATE_DRIVE",
    )
    if os.geteuid() == 0:
        previous_managed_usernames(cfg)
        check_reserved_runtime_identity(cfg)
    if cfg["runtime"] == "docker":
        if not shutil.which("docker"):
            raise DriveError("Docker is required for runtime: docker")
        run(["docker", "info", "--format", "{{.ServerVersion}}"])
        compose_version = run(["docker", "compose", "version", "--short"]).stdout.strip().lstrip("v")
        version_match = re.match(r"^(\d+)\.(\d+)", compose_version)
        if not version_match or (int(version_match.group(1)), int(version_match.group(2))) < (2, 14):
            raise DriveError("Docker Compose v2.14 or newer is required for safe long-syntax bind mounts")
        if cfg["image"] != DEFAULT_IMAGE:
            raise DriveError("Docker runtime requires the verified multi-platform FileBrowser Quantum image digest " + DEFAULT_IMAGE)
    else:
        validate_native_binary_target()
    for source in cfg["sources"]:
        # A FileBrowser administrator can write to any writable source, even
        # when every ordinary department has a read-only grant. The single
        # runtime identity therefore needs write ACL on each writable source.
        # This check must not be mistaken for a per-department POSIX check.
        write_needed = not source["read_only"]
        check_identity_access(Path(source["host_path"]), cfg["uid"], cfg["gid"], cfg["groups"], write=write_needed)
    for source in cfg["sources"]:
        guard = Path(source["mount_guard"]).resolve()
        if is_relative_to(cfg["runtime_dir"].resolve(), guard) or is_relative_to(cfg["data_dir"].resolve(), guard):
            raise DriveError("Private Drive runtime/SQLite/cache data must stay off NAS storage")
        if is_relative_to(cfg["runtime_dir"].resolve(), Path(source["host_path"]).resolve()):
            raise DriveError("Private Drive runtime/data must not be stored inside a NAS source")
        if is_relative_to(cfg["data_dir"].resolve(), Path(source["host_path"]).resolve()):
            raise DriveError("Private Drive SQLite/cache data must not be stored inside a NAS source")
    if cfg["access"]["method"] == "cloudflare-tunnel":
        if not shutil.which("cloudflared"):
            raise DriveError("cloudflared must already be installed for the existing Cloudflare Tunnel")
        config_path = Path(cfg["access"]["config_path"])
        if not config_path.is_file() or config_path.is_symlink():
            raise DriveError("Existing Cloudflare Tunnel config file is missing or is a symlink: " + str(config_path))
        # Fail on hostname conflicts and invalid shared Tunnel config before
        # creating runtime directories, containers, or units.
        cloudflare_ingress(cfg, apply=False)
        run(["cloudflared", "tunnel", "ingress", "validate", "--config", str(config_path)])
        run(["systemctl", "cat", cfg["access"]["service_name"]])
        if cfg["access"].get("access_layer") == "cloudflare-access":
            # Confirm the perimeter policy before adding a new public Tunnel route.
            wait_public_endpoint(
                "https://" + cfg["hostname"], "cloudflare-access", 15
            )
    else:
        if not shutil.which("ssh"):
            raise DriveError("Required command missing: ssh")
        for key in ("identity_file", "known_hosts_file"):
            path = Path(cfg["access"][key])
            if not path.is_file() or path.is_symlink():
                raise DriveError("SSH tunnel file missing or symlink: " + str(path))
        if stat.S_IMODE(Path(cfg["access"]["identity_file"]).stat().st_mode) != 0o600:
            raise DriveError("SSH tunnel identity file must have exact mode 0600")
        try:
            service_account = pwd.getpwnam(cfg["access"]["service_user"])
        except KeyError as exc:
            raise DriveError("SSH tunnel service_user does not exist on this host") from exc
        identity_path = Path(cfg["access"]["identity_file"])
        if identity_path.stat().st_uid != service_account.pw_uid:
            raise DriveError("SSH tunnel identity_file must be owned by its non-root service_user")
        check_user_read_access(identity_path, cfg["access"]["service_user"])
        check_user_read_access(Path(cfg["access"]["known_hosts_file"]), cfg["access"]["service_user"])
        assert_managed_unit_target(
            Path("/etc/systemd/system") / cfg["access"]["service_name"],
            "# EAO_MANAGED_PRIVATE_DRIVE_TUNNEL",
        )


def fb_config(cfg: dict[str, Any], admin_password: str | None, *, database_exists: bool) -> dict[str, Any]:
    docker = cfg["runtime"] == "docker"
    source_list = []
    for source in cfg["sources"]:
        source_list.append({
            "name": source["name"],
            "path": ("/eao-sources/" + source["id"]) if docker else source["host_path"],
            "config": {
                "defaultEnabled": False,
                "private": True,
                "readOnly": bool(source["read_only"]),
                "defaultPermissions": {
                    "view": False, "download": False, "modify": False, "create": False, "delete": False
                },
            },
        })
    auth: dict[str, Any] = {
        "adminUsername": cfg["admin_username"],
        "methods": {"password": {"enabled": True, "signup": False, "minLength": 12}},
    }
    if admin_password and not database_exists:
        auth["adminPassword"] = admin_password
    return {
        "http": {
            "port": CONTAINER_PORT if docker else cfg["listen_port"],
            "listen": "0.0.0.0" if docker else "127.0.0.1",
            "baseURL": "/",
            "externalUrl": "https://" + cfg["hostname"],
            "trustProxyHeaders": True,
        },
        "server": {
            "database": {
                "path": "/home/filebrowser/data/database.sqlite" if docker
                else str(cfg["data_dir"] / "database.sqlite")
            },
            "cacheDir": "/home/filebrowser/data/tmp" if docker else str(cfg["data_dir"] / "tmp"),
            "logging": [{"output": "stdout", "levels": "info|warning|error"}],
            "sources": source_list,
        },
        "auth": auth,
        "userDefaults": {
            "ui": {"locale": cfg["locale"]},
            "account": {
                "permissions": {"admin": False, "api": False, "share": False, "realtime": False},
                "lockPassword": True,
                "disableSettings": False,
                "loginMethod": "password",
            },
        },
        "frontend": {
            "name": cfg["company_name"] + " Private Drive",
            "description": cfg["company_name"] + " employee file access",
        },
    }


def compose_config(cfg: dict[str, Any]) -> dict[str, Any]:
    volumes = [{
        "type": "bind",
        "source": str(cfg["data_dir"]),
        "target": "/home/filebrowser/data",
        "bind": {"create_host_path": False},
    }]
    for source in cfg["sources"]:
        volumes.append({
            "type": "bind",
            "source": source["host_path"],
            "target": "/eao-sources/" + source["id"],
            "read_only": source["read_only"],
            "bind": {"create_host_path": False},
        })
    service = {
        "image": cfg["image"],
        "container_name": CONTAINER_NAME,
        "restart": "no",
        "user": "{}:{}".format(cfg["uid"], cfg["gid"]),
        "group_add": [str(g) for g in cfg["groups"]],
        "ports": ["127.0.0.1:{}:{}".format(cfg["listen_port"], CONTAINER_PORT)],
        "volumes": volumes,
        "read_only": True,
        "security_opt": ["no-new-privileges:true"],
        "cap_drop": ["ALL"],
        "pids_limit": 128,
        "tmpfs": ["/tmp:size=256m,mode=1777"],
        "labels": {
            "com.eao.component": "private-drive",
            "com.eao.managed-by": "eao",
            "com.eao.filebrowser-version": VERSION,
        },
        "healthcheck": {
            "test": ["CMD-SHELL", "curl -fsS http://127.0.0.1:{}/health >/dev/null || exit 1".format(CONTAINER_PORT)],
            "interval": "30s", "timeout": "5s", "retries": 3, "start_period": "20s",
        },
    }
    return {"services": {"eao-private-drive": service}}


def systemd_quote(value: str, *, command: bool = False) -> str:
    """Quote one systemd unit-file argument (not shell/shlex syntax)."""
    escaped = (
        str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("%", "%%")
    )
    if command:
        escaped = escaped.replace("$", "$$")
    return '"' + escaped + '"'


def systemd_unit(cfg: dict[str, Any]) -> str:
    guards = sorted({source["mount_guard"] for source in cfg["sources"]})
    paths = sorted({source["host_path"] for source in cfg["sources"]})
    lines = [
        "# EAO_MANAGED_PRIVATE_DRIVE",
        "[Unit]",
        "Description=EAO Private Drive (FileBrowser Quantum)",
        "Wants=network-online.target",
        "After=network-online.target" + (" docker.service" if cfg["runtime"] == "docker" else ""),
        "StartLimitIntervalSec=0", "",
        "[Service]", "Type=simple",
    ]
    if cfg["runtime"] == "docker":
        lines.append("Requires=docker.service")
    for path in guards:
        lines.append("ExecStartPre=/usr/bin/mountpoint -q " + systemd_quote(path, command=True))
    for path in paths:
        lines.append("ExecStartPre=/usr/bin/test -d " + systemd_quote(path, command=True))
    if cfg["runtime"] == "docker":
        lines.extend([
            "WorkingDirectory=" + systemd_quote(str(cfg["runtime_dir"])),
            "ExecStart=/usr/bin/docker start --attach " + CONTAINER_NAME,
            "ExecStop=/usr/bin/docker stop --time=30 " + CONTAINER_NAME,
            "Restart=always", "RestartSec=15", "TimeoutStopSec=45",
        ])
    else:
        lines.extend([
            "User=" + str(cfg["uid"]), "Group=" + str(cfg["gid"]),
        ])
        if cfg["groups"]:
            lines.append("SupplementaryGroups=" + " ".join(str(g) for g in cfg["groups"]))
        lines.extend([
            "ExecStart=" + str(BINARY_PATH) + " -c " + systemd_quote(str(cfg["data_dir"] / "config.yaml"), command=True),
            "Restart=always", "RestartSec=15", "TimeoutStopSec=45",
            "NoNewPrivileges=true", "PrivateTmp=true",
        ])
    lines.extend(["", "[Install]", "WantedBy=multi-user.target", ""])
    return "\n".join(lines)


def ssh_tunnel_unit(cfg: dict[str, Any]) -> str:
    access = cfg["access"]
    user = access["service_user"]
    account = pwd.getpwnam(user)
    supplementary_groups = sorted(set(os.getgrouplist(user, account.pw_gid)) - {account.pw_gid})
    remote = "{}@{}".format(access["remote_user"], access["remote_host"])
    args = [
        "/usr/bin/ssh", "-N", "-T", "-i", access["identity_file"],
        "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes",
        "-o", "UserKnownHostsFile=" + access["known_hosts_file"],
        "-o", "ConnectTimeout=10", "-o", "ExitOnForwardFailure=yes",
        "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3",
        "-R", "127.0.0.1:{}:127.0.0.1:{}".format(access["remote_port"], cfg["listen_port"]),
        remote,
    ]
    return "\n".join([
        "# EAO_MANAGED_PRIVATE_DRIVE_TUNNEL",
        "[Unit]", "Description=EAO Private Drive SSH reverse tunnel",
        "Wants=network-online.target", "Requires=eao-private-drive.service",
        "After=network-online.target eao-private-drive.service",
        "StartLimitIntervalSec=0", "",
        "[Service]", "Type=simple", "User=" + user, "Group=" + str(account.pw_gid),
        *([ "SupplementaryGroups=" + " ".join(str(group) for group in supplementary_groups) ] if supplementary_groups else []),
        "ExecStart=" + " ".join(systemd_quote(x, command=True) for x in args),
        "Restart=always", "RestartSec=10", "TimeoutStopSec=15", "",
        "[Install]", "WantedBy=multi-user.target", "",
    ])


def backup_write(path: Path, content: str, mode: int = 0o600, *, backup_existing: bool = True) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.is_symlink():
        raise DriveError("Refusing to overwrite symlink: " + str(path))
    encoded = content.encode("utf-8")
    if path.is_file() and path.read_bytes() == encoded:
        return False
    if path.exists() and backup_existing:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = path.with_name(path.name + ".bak." + stamp)
        shutil.copy2(path, backup)
        os.chmod(backup, 0o600)
        print("BACKUP:", backup)
    previous_stat = path.stat() if path.exists() else None
    fd, tmp_name = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        if previous_stat is not None and os.geteuid() == 0:
            os.chown(tmp_name, previous_stat.st_uid, previous_stat.st_gid)
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return True


def ensure_marker(runtime_dir: Path) -> None:
    marker = runtime_dir / ".eao-private-drive-managed"
    if runtime_dir.is_symlink():
        raise DriveError("Private Drive runtime directory must not be a symlink")
    if runtime_dir.exists() and any(runtime_dir.iterdir()) and not marker.exists():
        raise DriveError("Runtime directory is non-empty but not EAO-managed; refusing to adopt it: " + str(runtime_dir))
    runtime_dir.mkdir(parents=True, exist_ok=True)
    backup_write(marker, "managed-by=EAO\ncomponent=private-drive\n", 0o600)


def write_filebrowser_config(cfg: dict[str, Any], admin_password: str | None,
                             database_exists: bool) -> Path:
    need_yaml()
    config_path = cfg["data_dir"] / "config.yaml"
    data = fb_config(cfg, admin_password, database_exists=database_exists)
    content = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    # Never back up a config file that currently contains a bootstrap password.
    old_has_bootstrap_secret = False
    if config_path.is_file():
        try:
            old_data = read_yaml(config_path)
            old_has_bootstrap_secret = "adminPassword" in (old_data.get("auth") or {})
        except Exception:
            old_has_bootstrap_secret = True
    backup_write(
        config_path, content, 0o600,
        backup_existing=(not bool(admin_password) and not old_has_bootstrap_secret),
    )
    # The service runs as the configured non-root identity. Keep the file private,
    # but make it readable by that identity (Docker and native modes alike).
    os.chown(config_path, cfg["uid"], cfg["gid"])
    os.chmod(config_path, 0o600)
    return config_path


def install_native_binary() -> None:
    machine = platform.machine().lower()
    if machine not in RELEASE_ASSETS:
        raise DriveError("Native runtime supports only Linux amd64 and arm64")
    url, expected = RELEASE_ASSETS[machine]
    if BINARY_PATH.is_symlink():
        raise DriveError("Refusing to replace a symlink at the managed native binary path")
    if BINARY_PATH.exists():
        if not BINARY_PATH.is_file():
            raise DriveError("Managed native binary path exists but is not a regular file")
        current = hashlib.sha256(BINARY_PATH.read_bytes()).hexdigest()
        if current != expected:
            raise DriveError(
                "Existing native binary does not match the approved release hash; "
                "refusing to overwrite an unqualified binary at " + str(BINARY_PATH)
            )
        os.chown(BINARY_PATH, 0, 0)
        os.chmod(BINARY_PATH, 0o755)
        return
    BINARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = BINARY_PATH.with_name("." + BINARY_PATH.name + ".download")
    try:
        with urlopen(url, timeout=120) as response, tmp.open("wb") as output:
            shutil.copyfileobj(response, output)
        actual = hashlib.sha256(tmp.read_bytes()).hexdigest()
        if actual != expected:
            raise DriveError("FileBrowser binary SHA-256 mismatch")
        os.chown(tmp, 0, 0)
        os.chmod(tmp, 0o755)
        os.replace(tmp, BINARY_PATH)
    finally:
        if tmp.exists():
            tmp.unlink()


def validate_native_binary_target() -> None:
    machine = platform.machine().lower()
    if machine not in RELEASE_ASSETS:
        raise DriveError("Native runtime supports only Linux amd64 and arm64")
    _, expected = RELEASE_ASSETS[machine]
    if BINARY_PATH.is_symlink():
        raise DriveError("Refusing to use a symlink at the managed native binary path")
    if BINARY_PATH.exists():
        if not BINARY_PATH.is_file():
            raise DriveError("Managed native binary path exists but is not a regular file")
        if hashlib.sha256(BINARY_PATH.read_bytes()).hexdigest() != expected:
            raise DriveError("Existing native binary does not match the approved release hash")


def validate_runtime_targets(cfg: dict[str, Any]) -> None:
    runtime_dir = cfg["runtime_dir"]
    if runtime_dir.is_symlink() or (runtime_dir.exists() and not runtime_dir.is_dir()):
        raise DriveError("Private Drive runtime path must be a real directory")
    if runtime_dir.exists() and os.geteuid() == 0 and runtime_dir.stat().st_uid != 0:
        raise DriveError("Private Drive runtime directory must be root-owned")
    marker = runtime_dir / ".eao-private-drive-managed"
    if marker.is_symlink() or (marker.exists() and not marker.is_file()):
        raise DriveError("Private Drive ownership marker must be a regular non-symlink file")
    if marker.exists():
        marker_stat = marker.stat()
        if (
            marker.read_text(encoding="utf-8") != "managed-by=EAO\ncomponent=private-drive\n"
            or (os.geteuid() == 0 and marker_stat.st_uid != 0)
            or stat.S_IMODE(marker_stat.st_mode) != 0o600
        ):
            raise DriveError("Private Drive ownership marker content/owner/mode does not match EAO")
    if runtime_dir.exists() and any(runtime_dir.iterdir()) and not marker.is_file():
        raise DriveError("Runtime directory is non-empty but not EAO-managed; refusing to adopt it: " + str(runtime_dir))
    data_dir = cfg["data_dir"]
    if data_dir.is_symlink() or (data_dir.exists() and not data_dir.is_dir()):
        raise DriveError("Private Drive data path must be a real directory")
    for path in (data_dir / "config.yaml", data_dir / "database.sqlite"):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise DriveError("Private Drive managed file path must be a regular non-symlink file: " + str(path))
    database_path = data_dir / "database.sqlite"
    if database_path.exists():
        database_stat = database_path.stat()
        if database_stat.st_uid != cfg["uid"] or database_stat.st_gid != cfg["gid"]:
            raise DriveError("Existing FileBrowser database has unexpected ownership; refusing to chown it")
    cache_dir = data_dir / "tmp"
    if cache_dir.is_symlink() or (cache_dir.exists() and not cache_dir.is_dir()):
        raise DriveError("Private Drive cache path must be a real directory")
    if cache_dir.exists():
        cache_stat = cache_dir.stat()
        if cache_stat.st_uid != cfg["uid"] or cache_stat.st_gid != cfg["gid"]:
            raise DriveError("Existing FileBrowser cache directory has unexpected ownership")
    state_dir = runtime_dir / "state"
    if state_dir.is_symlink() or (state_dir.exists() and not state_dir.is_dir()):
        raise DriveError("Private Drive state path must be a real directory")
    if state_dir.exists() and os.geteuid() == 0 and state_dir.stat().st_uid != 0:
        raise DriveError("Private Drive state directory must be root-owned")
    state_path = state_dir / "private-drive.json"
    if state_path.is_symlink() or (state_path.exists() and not state_path.is_file()):
        raise DriveError("Private Drive state file must be a regular non-symlink file")
    if cfg["runtime"] == "docker":
        compose_path = runtime_dir / "compose.yaml"
        if compose_path.is_symlink() or (compose_path.exists() and not compose_path.is_file()):
            raise DriveError("Private Drive Compose path must be a regular non-symlink file")


def write_runtime_files(cfg: dict[str, Any], admin_password: str | None,
                        database_exists: bool) -> None:
    validate_runtime_targets(cfg)
    if cfg["data_dir"].is_symlink():
        raise DriveError("Private Drive data directory must not be a symlink")
    if cfg["data_dir"].exists() and not cfg["data_dir"].is_dir():
        raise DriveError("Private Drive data path exists but is not a directory")
    if cfg["data_dir"].exists():
        existing_data_stat = cfg["data_dir"].stat()
        if (
            (existing_data_stat.st_uid != cfg["uid"] or existing_data_stat.st_gid != cfg["gid"])
            and any(cfg["data_dir"].iterdir())
        ):
            raise DriveError("Existing Private Drive data directory has unexpected ownership; refusing to chown existing data")
    ensure_marker(cfg["runtime_dir"])
    cfg["data_dir"].mkdir(parents=True, exist_ok=True)
    # Native runtime users must traverse to the private data directory; the
    # data directory itself remains 0700 and all root-only files remain 0600.
    os.chmod(cfg["runtime_dir"], 0o711)
    data_stat = cfg["data_dir"].stat()
    if data_stat.st_uid != cfg["uid"] or data_stat.st_gid != cfg["gid"]:
        if any(cfg["data_dir"].iterdir()):
            raise DriveError("Existing Private Drive data directory has unexpected ownership; refusing to chown existing data")
        try:
            os.chown(cfg["data_dir"], cfg["uid"], cfg["gid"])
        except PermissionError as exc:
            raise DriveError("Cannot set owner on new Private Drive data directory") from exc
    os.chmod(cfg["data_dir"], 0o700)
    write_filebrowser_config(cfg, admin_password, database_exists)
    if cfg["runtime"] == "docker":
        need_yaml()
        compose_path = cfg["runtime_dir"] / "compose.yaml"
        compose_text = yaml.safe_dump(compose_config(cfg), sort_keys=False)
        backup_write(compose_path, compose_text, 0o600)
        os.chown(compose_path, 0, 0)
        os.chmod(compose_path, 0o600)


def check_existing_container(cfg: dict[str, Any]) -> bool:
    result = subprocess.run(["docker", "inspect", CONTAINER_NAME], text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        return False
    try:
        items = json.loads(result.stdout)
        labels = items[0]["Config"].get("Labels") or {}
    except Exception as exc:
        raise DriveError("Cannot inspect existing Private Drive container") from exc
    if (
        labels.get("com.eao.component") != "private-drive"
        or labels.get("com.eao.managed-by") != "eao"
        or labels.get("com.eao.filebrowser-version") != VERSION
    ):
        raise DriveError("Container name {} already exists but is not this EAO Private Drive release; refusing to adopt it".format(CONTAINER_NAME))
    info = items[0]
    if info.get("Config", {}).get("Image") != cfg["image"]:
        raise DriveError("Existing EAO Private Drive container image differs from configured pin")
    expected_mounts = {
        (str(cfg["data_dir"]), "/home/filebrowser/data", True),
    }
    for source in cfg["sources"]:
        expected_mounts.add((
            source["host_path"],
            "/eao-sources/" + source["id"],
            not source["read_only"],
        ))
    actual_mounts = set()
    for mount in info.get("Mounts", []):
        if mount.get("Type") == "tmpfs" and mount.get("Destination") == "/tmp":
            continue
        if mount.get("Type") != "bind":
            raise DriveError("Existing EAO Private Drive container has an unexpected non-bind mount")
        actual_mounts.add((
            mount.get("Source"), mount.get("Destination"), bool(mount.get("RW"))
        ))
    if actual_mounts != expected_mounts:
        raise DriveError("Existing EAO Private Drive container mounts differ from the declared NAS source allowlist")
    host_config = info.get("HostConfig") or {}
    port_bindings = host_config.get("PortBindings") or {}
    bindings = port_bindings.get("80/tcp") or []
    expected_binding = [{"HostIp": "127.0.0.1", "HostPort": str(cfg["listen_port"])}]
    if set(port_bindings) != {"80/tcp"} or bindings != expected_binding:
        raise DriveError("Existing EAO Private Drive container is not bound exclusively to the configured loopback port")
    if info.get("Config", {}).get("User") != "{}:{}".format(cfg["uid"], cfg["gid"]):
        raise DriveError("Existing EAO Private Drive container runtime identity differs from configuration")
    if host_config.get("Privileged") is True:
        raise DriveError("Existing EAO Private Drive container must not be privileged")
    if host_config.get("ReadonlyRootfs") is not True:
        raise DriveError("Existing EAO Private Drive container root filesystem must be read-only")
    if (host_config.get("Tmpfs") or {}).get("/tmp") != "size=256m,mode=1777":
        raise DriveError("Existing EAO Private Drive container must use the declared writable /tmp tmpfs")
    if host_config.get("PidsLimit") != 128:
        raise DriveError("Existing EAO Private Drive container process limit differs from the qualified value")
    if "ALL" not in (host_config.get("CapDrop") or []):
        raise DriveError("Existing EAO Private Drive container must drop all Linux capabilities")
    if "no-new-privileges:true" not in (host_config.get("SecurityOpt") or []):
        raise DriveError("Existing EAO Private Drive container must enforce no-new-privileges")
    if (host_config.get("RestartPolicy") or {}).get("Name") != "no":
        raise DriveError("Existing EAO Private Drive container restart policy must remain disabled; systemd owns lifecycle")
    return True


def assert_managed_unit_target(path: Path, marker: str) -> None:
    if not path.exists():
        return
    if path.is_symlink() or not path.is_file():
        raise DriveError("Managed systemd unit path must be a regular non-symlink file: " + str(path))
    unit_stat = path.stat()
    if os.geteuid() == 0 and unit_stat.st_uid != 0:
        raise DriveError("EAO-managed systemd unit must be root-owned: " + str(path))
    if marker not in path.read_text(encoding="utf-8"):
        raise DriveError("Systemd unit already exists but is not EAO-managed: " + str(path))


def write_managed_unit(path: Path, content: str, marker: str) -> bool:
    assert_managed_unit_target(path, marker)
    changed = backup_write(path, content, 0o644)
    os.chown(path, 0, 0)
    os.chmod(path, 0o644)
    return changed


def install_app(cfg: dict[str, Any], admin_password: str | None, database_exists: bool) -> None:
    # Inspect any pre-existing container before writing runtime files or systemd
    # units. An unmanaged/conflicting container must leave the host untouched.
    exists = check_existing_container(cfg) if cfg["runtime"] == "docker" else False
    if cfg["runtime"] == "docker" and exists:
        inspect = json.loads(run(["docker", "inspect", CONTAINER_NAME]).stdout)[0]
        if inspect.get("Config", {}).get("Image") != cfg["image"]:
            raise DriveError("Existing EAO container image differs from configured pin; manual upgrade procedure required")

    unit_path = Path("/etc/systemd/system") / SERVICE_NAME
    assert_managed_unit_target(unit_path, "# EAO_MANAGED_PRIVATE_DRIVE")
    write_runtime_files(cfg, admin_password, database_exists)
    unit_changed = write_managed_unit(unit_path, systemd_unit(cfg), "# EAO_MANAGED_PRIVATE_DRIVE")
    if cfg["runtime"] == "docker":
        compose_path = cfg["runtime_dir"] / "compose.yaml"
        if not exists:
            run(["docker", "compose", "-f", str(compose_path), "pull"], timeout=600)
            run(["docker", "compose", "-f", str(compose_path), "create"], timeout=600)
    else:
        install_native_binary()
    run(["systemctl", "daemon-reload"])
    if unit_changed or run(["systemctl", "is-enabled", SERVICE_NAME], check=False).returncode != 0:
        run(["systemctl", "enable", SERVICE_NAME])
    action = "restart" if run(["systemctl", "is-active", SERVICE_NAME], check=False).returncode == 0 else "start"
    run(["systemctl", action, SERVICE_NAME])


class NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def http_request(url: str, *, method: str = "GET", headers: dict[str, str] | None = None,
                 body: bytes | None = None, timeout: int = 10,
                 follow_redirects: bool = True) -> tuple[int, bytes]:
    request = Request(url, data=body, method=method, headers=headers or {})
    try:
        opener = build_opener() if follow_redirects else build_opener(NoRedirectHandler())
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, exc.read()
    except URLError as exc:
        raise DriveError("HTTP request failed for {}: {}".format(url, exc.reason)) from exc


def wait_health(url: str, max_seconds: int = 120) -> None:
    deadline = time.monotonic() + max_seconds
    last = None
    while time.monotonic() < deadline:
        try:
            status, _ = http_request(url.rstrip("/") + "/health", timeout=4)
            if status == 200:
                return
            last = "HTTP {}".format(status)
        except Exception as exc:
            last = str(exc)
        time.sleep(2)
    raise DriveError("Private Drive health check timed out: " + str(last))


def wait_public_endpoint(url: str, access_layer: str, max_seconds: int = 60) -> str:
    deadline = time.monotonic() + max_seconds
    last = None
    while time.monotonic() < deadline:
        try:
            # Do not follow redirects: a 302 to a Cloudflare Access login page
            # must not be mistaken for a healthy anonymous origin response.
            status, _ = http_request(
                url.rstrip("/") + "/health", timeout=5, follow_redirects=False
            )
            if access_layer == "cloudflare-access":
                if status == 200:
                    raise DriveError(
                        "Cloudflare Access is selected but the public endpoint is anonymously reachable; "
                        "check the Access application/policy for this hostname"
                    )
                # Cloudflare Access intentionally intercepts anonymous probes
                # before the origin. A redirect/challenge is expected.
                if status in {301, 302, 303, 307, 308, 401, 403}:
                    return "ACCESS_GATED_HTTP_{}".format(status)
            else:
                if status == 200:
                    return "HTTP_200"
                if status in {301, 302, 303, 307, 308, 401, 403}:
                    raise DriveError(
                        "Unexpected public redirect/authentication gate while access_layer is none "
                        "(HTTP {})".format(status)
                    )
            last = "HTTP {}".format(status)
        except DriveError:
            raise
        except Exception as exc:
            last = str(exc)
        time.sleep(2)
    raise DriveError("Private Drive public endpoint probe timed out: " + str(last))


def fb_login(base_url: str, username: str, password: str) -> str:
    url = base_url.rstrip("/") + "/api/auth/login?" + urlencode({"username": username})
    # Quantum expects X-Password to be URL-encoded, including on login.
    status, body = http_request(
        url, method="POST",
        headers={"X-Password": quote(password, safe="")},
        timeout=15,
    )
    if status != 200:
        raise DriveError("FileBrowser login failed for account '{}' (HTTP {})".format(username, status))
    token = body.decode("utf-8").strip().strip('"')
    if not token:
        raise DriveError("FileBrowser returned an empty authentication token")
    return token


def api_json(base_url: str, token: str, method: str, path: str,
             payload: dict[str, Any] | None = None,
             extra_headers: dict[str, str] | None = None) -> Any:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)
    status, response = http_request(base_url.rstrip("/") + path, method=method, headers=headers, body=body, timeout=20)
    if status < 200 or status >= 300:
        raise DriveError("FileBrowser API {} {} returned HTTP {}".format(method, path, status))
    if not response:
        return None
    try:
        return json.loads(response.decode("utf-8"))
    except Exception:
        return response.decode("utf-8", errors="replace")


def user_list(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("users", "data", "items"):
            if isinstance(payload.get(key), list):
                return [x for x in payload[key] if isinstance(x, dict)]
    raise DriveError("Unexpected FileBrowser /api/users response shape")


def index_users(users: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for user in users:
        username = str(user.get("username", "")).strip()
        if not username:
            raise DriveError("FileBrowser returned a user without a username")
        key = username.lower()
        if key in indexed:
            raise DriveError("FileBrowser contains usernames that collide case-insensitively: " + username)
        indexed[key] = user
    return indexed


def account_payload(cfg: dict[str, Any], account: dict[str, Any]) -> dict[str, Any]:
    source_by_id = {item["id"]: item for item in cfg["sources"]}
    scopes = []
    for access in account["source_access"]:
        source = source_by_id[access["source_id"]]
        scopes.append({"name": source["name"], "scope": "/", "permissions": access["permissions"]})
    return {
        "username": account["username"],
        "loginMethod": "password",
        "lockPassword": True,
        "permissions": {"admin": False, "api": False, "share": False, "realtime": False},
        "scopes": scopes,
    }


def admin_scope_payload(cfg: dict[str, Any]) -> dict[str, Any]:
    """Give the system administrator explicit access to every declared source.

    Sources are deliberately defaultEnabled=false, so the bootstrap admin has
    no source scopes unless this component provisions them explicitly.
    """
    scopes = []
    for source in cfg["sources"]:
        writable = not source["read_only"]
        scopes.append({
            "name": source["name"],
            "scope": "/",
            "permissions": {
                "view": True,
                "download": True,
                "modify": writable,
                "create": writable,
                "delete": writable,
            },
        })
    return {"scopes": scopes}


def scope_matrix_matches(actual_scopes: Any, expected_scopes: list[dict[str, Any]]) -> bool:
    if not isinstance(actual_scopes, list):
        return False
    actual: dict[tuple[str, str], dict[str, Any]] = {}
    for scope in actual_scopes:
        if not isinstance(scope, dict):
            return False
        key = (str(scope.get("name", "")), str(scope.get("scope", "/")))
        if key in actual:
            return False
        actual[key] = scope.get("permissions") or {}
    expected = {
        (scope["name"], scope.get("scope", "/")): scope["permissions"]
        for scope in expected_scopes
    }
    if set(actual) != set(expected):
        return False
    return all(
        bool(actual[key].get(permission, False)) == bool(expected[key].get(permission, False))
        for key in expected
        for permission in PERMISSION_KEYS
    )


def probe_source_access(base_url: str, token: str, source_name: str) -> int:
    url = base_url.rstrip("/") + "/api/resources?" + urlencode({"path": "/", "source": source_name})
    status, _ = http_request(
        url, headers={"Authorization": "Bearer " + token}, timeout=15,
        follow_redirects=False,
    )
    return status


def verify_live_source_access(base_url: str, username: str, password: str,
                              sources: list[dict[str, Any]], allowed_source_names: set[str]) -> None:
    """Probe actual source roots with the real account token, including denied sources."""
    token = fb_login(base_url, username, password)
    for source in sources:
        name = source["name"]
        status = probe_source_access(base_url, token, name)
        if name in allowed_source_names:
            if status != 200:
                raise DriveError(
                    "Live source access failed for allowed account/source {}/{} (HTTP {})"
                    .format(username, name, status)
                )
        elif status not in {403, 404}:
            raise DriveError(
                "Live source isolation failed: unauthorized account/source {}/{} returned HTTP {}"
                .format(username, name, status)
            )


def previous_managed_usernames(cfg: dict[str, Any]) -> set[str]:
    state_path = cfg["runtime_dir"] / "state" / "private-drive.json"
    if state_path.is_symlink():
        raise DriveError("Previous Private Drive state must not be a symlink")
    if not state_path.exists():
        return set()
    if not state_path.is_file():
        raise DriveError("Previous Private Drive state must be a regular file")
    state_stat = state_path.stat()
    if (
        (os.geteuid() == 0 and state_stat.st_uid != 0)
        or stat.S_IMODE(state_stat.st_mode) != 0o600
    ):
        raise DriveError("Previous Private Drive state must be root-owned and mode 0600")
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise DriveError("Previous Private Drive state is not valid JSON") from exc
    if state.get("component") != "eao-private-drive" or state.get("schema_version") != 1:
        raise DriveError("Refusing to use state not owned by the current EAO Private Drive schema")
    accounts = state.get("accounts") or []
    if not isinstance(accounts, list):
        raise DriveError("Previous Private Drive state has an invalid accounts list")
    names = set()
    for account in accounts:
        username = account if isinstance(account, str) else account.get("username") if isinstance(account, dict) else None
        if isinstance(username, str) and username:
            names.add(username.lower())
    return names


def provision_accounts(cfg: dict[str, Any], secrets: dict[str, str]) -> None:
    admin_password = resolve_secret(secrets, cfg["admin_password_ref"], "private_drive.admin.password_ref")
    base_url = "http://127.0.0.1:{}".format(cfg["listen_port"])
    token = fb_login(base_url, cfg["admin_username"], admin_password)
    existing = user_list(api_json(base_url, token, "GET", "/api/users"))
    by_name = index_users(existing)
    actor_password_header = {"X-Password": quote(admin_password, safe="")}
    admin = by_name.get(cfg["admin_username"].lower())
    if not admin or (admin.get("permissions") or {}).get("admin") is not True:
        raise DriveError("Configured FileBrowser administrator is missing or lacks admin permission")
    expected_admin_scopes = admin_scope_payload(cfg)["scopes"]
    if not scope_matrix_matches(admin.get("scopes"), expected_admin_scopes):
        api_json(
            base_url, token, "PATCH",
            "/api/users?username=" + quote(cfg["admin_username"], safe=""),
            {"which": ["scopes"], "data": {"scopes": expected_admin_scopes}},
            extra_headers=actor_password_header,
        )
        print("ADMIN_SCOPES_RECONCILED:", cfg["admin_username"])
    current_names = {account["username"].lower() for account in cfg["accounts"]}
    retired_names = previous_managed_usernames(cfg) - current_names
    for username in sorted(retired_names):
        if username not in by_name:
            continue
        existing_user = by_name[username]
        if (existing_user.get("permissions") or {}).get("admin") is True:
            raise DriveError(
                "Previously managed department account '{}' is now an administrator; "
                "manual review is required before retirement".format(username)
            )
        target_username = str(existing_user.get("username") or username)
        retired_payload = {
            "which": ["permissions", "scopes"],
            "data": {
                "permissions": {"admin": False, "api": False, "share": False, "realtime": False},
                "scopes": [],
            },
        }
        api_json(
            base_url, token, "PATCH",
            "/api/users?username=" + quote(target_username, safe=""),
            retired_payload, extra_headers=actor_password_header,
        )
        print("ACCOUNT_RETIRED_NO_SCOPES:", target_username)

    for account in cfg["accounts"]:
        password = resolve_secret(secrets, account["password_ref"], "account.password_ref")
        data = account_payload(cfg, account)
        username = account["username"]
        if username.lower() in by_name:
            payload = {"which": ["permissions", "scopes", "lockPassword"], "data": data}
            api_json(
                base_url, token, "PATCH",
                "/api/users?username=" + quote(username, safe=""),
                payload, extra_headers=actor_password_header,
            )
            print("ACCOUNT_RECONCILED:", username)
        else:
            payload = {"which": [], "data": {**data, "password": password}}
            api_json(
                base_url, token, "POST", "/api/users",
                payload, extra_headers=actor_password_header,
            )
            print("ACCOUNT_CREATED:", username)


def remove_bootstrap_password(cfg: dict[str, Any]) -> bool:
    path = cfg["data_dir"] / "config.yaml"
    data = read_yaml(path)
    auth = data.get("auth") or {}
    if "adminPassword" not in auth:
        return False
    auth.pop("adminPassword", None)
    data["auth"] = auth
    content = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    backup_write(path, content, 0o600, backup_existing=False)
    return True


def cloudflare_ingress(cfg: dict[str, Any], *, apply: bool) -> bool:
    access = cfg["access"]
    path = Path(access["config_path"])
    data = read_yaml(path)
    if not data.get("tunnel") or not data.get("credentials-file"):
        raise DriveError("Cloudflare config must contain tunnel and credentials-file")
    credentials = Path(str(data["credentials-file"]))
    if not credentials.is_absolute():
        credentials = path.parent / credentials
    if not credentials.is_file() or credentials.is_symlink():
        raise DriveError("Cloudflare Tunnel credentials file is missing or is a symlink")
    try:
        credential_data = json.loads(credentials.read_text(encoding="utf-8"))
    except Exception as exc:
        raise DriveError("Cloudflare Tunnel credentials file is not valid JSON") from exc
    tunnel_id = credential_data.get("TunnelID") if isinstance(credential_data, dict) else None
    ingress = data.get("ingress")
    if not isinstance(ingress, list) or not ingress:
        raise DriveError("Existing Cloudflare Tunnel config must contain an ingress list")
    host = access["hostname"]
    origin = "http://127.0.0.1:{}".format(cfg["listen_port"])
    matching_routes = [
        route for route in ingress
        if isinstance(route, dict) and route.get("hostname") == host
    ]
    if len(matching_routes) > 1:
        raise DriveError("Cloudflare ingress contains duplicate entries for hostname: " + host)
    if matching_routes:
        if matching_routes[0].get("service") != origin:
            raise DriveError("Cloudflare hostname already routes elsewhere; refusing to overwrite: " + host)
        return False
    if access.get("create_dns_route"):
        if not isinstance(tunnel_id, str) or not re.fullmatch(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
            tunnel_id,
        ):
            raise DriveError("create_dns_route requires a valid TunnelID in the configured credentials file")
        cert_path = Path(os.environ.get("TUNNEL_ORIGIN_CERT", str(Path.home() / ".cloudflared" / "cert.pem")))
        if not cert_path.is_file():
            raise DriveError(
                "create_dns_route requires cloudflared origin certificate {}. "
                "Create the DNS CNAME manually and set create_dns_route: false if no cert.pem is available."
                .format(cert_path)
            )
    catchall = next((i for i, route in enumerate(ingress)
                     if isinstance(route, dict) and not route.get("hostname") and route.get("service")), None)
    ingress.insert(catchall if catchall is not None else len(ingress),
                   {"hostname": host, "service": origin})
    if catchall is None:
        ingress.append({"service": "http_status:404"})
    if not apply:
        return True
    rendered = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    fd, temp_name = tempfile.mkstemp(prefix=".cloudflared-private-drive.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(rendered)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, stat.S_IMODE(path.stat().st_mode))
        # Validate before replacing the active shared Tunnel configuration.
        run(["cloudflared", "tunnel", "ingress", "validate", "--config", temp_name])
        if access.get("create_dns_route"):
            # Use the UUID from this exact credentials file, not the human tunnel
            # name (which cloudflared may resolve against a different local cert).
            run(["cloudflared", "tunnel", "route", "dns", tunnel_id, host], timeout=60)
        backup_write(path, rendered, stat.S_IMODE(path.stat().st_mode))
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    run(["systemctl", "restart", access["service_name"]], timeout=90)
    return True


def install_ssh_tunnel(cfg: dict[str, Any], *, apply: bool) -> bool:
    access = cfg["access"]
    path = Path("/etc/systemd/system") / access["service_name"]
    content = ssh_tunnel_unit(cfg)
    if not apply:
        return path.read_text(encoding="utf-8") != content if path.exists() else True
    changed = write_managed_unit(path, content, "# EAO_MANAGED_PRIVATE_DRIVE_TUNNEL")
    run(["systemctl", "daemon-reload"])
    if changed or run(["systemctl", "is-enabled", access["service_name"]], check=False).returncode != 0:
        run(["systemctl", "enable", access["service_name"]])
    action = "restart" if run(["systemctl", "is-active", access["service_name"]], check=False).returncode == 0 else "start"
    run(["systemctl", action, access["service_name"]], timeout=60)
    return changed


def verify(cfg: dict[str, Any], secrets: dict[str, str]) -> dict[str, Any]:
    run(["systemctl", "is-active", SERVICE_NAME])
    run(["systemctl", "is-enabled", SERVICE_NAME])
    for source in cfg["sources"]:
        if not os.path.ismount(source["mount_guard"]):
            raise DriveError("NAS mount guard is not mounted: " + source["mount_guard"])
        if not Path(source["host_path"]).is_dir():
            raise DriveError("NAS source path disappeared: " + source["host_path"])
    inventory_root = Path(cfg["inventory_root"])
    if not inventory_root.is_dir() or inventory_root.is_symlink():
        raise DriveError("NAS inventory_root disappeared or changed type: " + str(inventory_root))
    for excluded in cfg["excluded_paths"]:
        if not Path(excluded).is_dir() or Path(excluded).is_symlink():
            raise DriveError("An explicitly excluded NAS directory disappeared or changed type: " + excluded)
    validate_source_inventory(cfg["sources"], cfg["excluded_paths"], cfg["inventory_root"])
    base_url = "http://127.0.0.1:{}".format(cfg["listen_port"])
    wait_health(base_url, 20)
    runtime_config = read_yaml(cfg["data_dir"] / "config.yaml")
    runtime_auth = runtime_config.get("auth") or {}
    if "adminPassword" in runtime_auth:
        raise DriveError("Temporary bootstrap adminPassword remains in FileBrowser config")
    if (runtime_auth.get("methods") or {}).get("password", {}).get("signup") is not False:
        raise DriveError("FileBrowser public signup must be disabled")
    runtime_sources = runtime_config.get("server", {}).get("sources") or []
    runtime_source_map = {item.get("name"): item for item in runtime_sources}
    if set(runtime_source_map) != {source["name"] for source in cfg["sources"]}:
        raise DriveError("FileBrowser runtime source list differs from the declared NAS source allowlist")
    for source in cfg["sources"]:
        item = runtime_source_map[source["name"]]
        expected_path = ("/eao-sources/" + source["id"]) if cfg["runtime"] == "docker" else source["host_path"]
        if item.get("path") != expected_path:
            raise DriveError("FileBrowser runtime source path mismatch: " + source["name"])
        source_config = item.get("config") or {}
        if source_config.get("defaultEnabled") is not False:
            raise DriveError("FileBrowser source must remain disabled by default: " + source["name"])
        if source_config.get("private") is not True:
            raise DriveError("FileBrowser source must remain private (no public shares): " + source["name"])
        if bool(source_config.get("readOnly", False)) != source["read_only"]:
            raise DriveError("FileBrowser source read-only setting mismatch: " + source["name"])
        default_permissions = source_config.get("defaultPermissions") or {}
        if any(bool(default_permissions.get(key, False)) for key in PERMISSION_KEYS):
            raise DriveError("FileBrowser source defaults must not grant implicit permissions: " + source["name"])
    status, _ = http_request(base_url + "/api/users", timeout=10)
    if status not in {401, 403}:
        raise DriveError("Unauthenticated FileBrowser API should return 401/403, got {}".format(status))
    admin_password = resolve_secret(secrets, cfg["admin_password_ref"], "private_drive.admin.password_ref")
    token = fb_login(base_url, cfg["admin_username"], admin_password)
    existing = user_list(api_json(base_url, token, "GET", "/api/users"))
    by_name = index_users(existing)
    admin = by_name.get(cfg["admin_username"].lower())
    if not admin or not (admin.get("permissions") or {}).get("admin"):
        raise DriveError("Configured administrator account is missing or lacks admin permission")
    expected_admin_scopes = admin_scope_payload(cfg)["scopes"]
    if not scope_matrix_matches(admin.get("scopes"), expected_admin_scopes):
        raise DriveError("Administrator source scopes do not cover the exact declared NAS source set")
    verify_live_source_access(
        base_url, cfg["admin_username"], admin_password, cfg["sources"],
        {source["name"] for source in cfg["sources"]},
    )
    expected = {account["username"].lower() for account in cfg["accounts"]}
    missing = sorted(expected - set(by_name))
    if missing:
        raise DriveError("Department accounts missing: " + ", ".join(missing))
    retired = previous_managed_usernames(cfg) - expected
    for username in sorted(retired):
        user = by_name.get(username)
        if not user:
            continue
        if user.get("scopes"):
            raise DriveError("Retired department account still has NAS source scopes: " + username)
        permissions = user.get("permissions") or {}
        if any(permissions.get(key) is True for key in GLOBAL_PERMISSIONS):
            raise DriveError("Retired department account still has global privileges: " + username)
    for account in cfg["accounts"]:
        user = by_name[account["username"].lower()]
        if user.get("lockPassword") is not True:
            raise DriveError("Department account password changes must be locked for shared accounts: " + account["username"])
        actual_permissions = user.get("permissions") or {}
        if any(actual_permissions.get(key) is True for key in GLOBAL_PERMISSIONS):
            raise DriveError("Department account has unexpected global privilege: " + account["username"])
        expected_scopes = account_payload(cfg, account)["scopes"]
        if not scope_matrix_matches(user.get("scopes"), expected_scopes):
            raise DriveError("Department source scope/permission matrix mismatch: " + account["username"])
        password = resolve_secret(secrets, account["password_ref"], "account.password_ref")
        verify_live_source_access(
            base_url, account["username"], password, cfg["sources"],
            {scope["name"] for scope in expected_scopes},
        )
    public_url = "https://" + cfg["hostname"]
    public_probe = wait_public_endpoint(
        public_url, cfg["access"].get("access_layer", "none"), 60
    )
    if cfg["access"]["method"] == "cloudflare-tunnel":
        cf_data = read_yaml(Path(cfg["access"]["config_path"]))
        routes = [r for r in cf_data.get("ingress", []) if isinstance(r, dict) and r.get("hostname") == cfg["hostname"]]
        if len(routes) != 1 or routes[0].get("service") != base_url:
            raise DriveError("Cloudflare Tunnel ingress route does not match Private Drive origin")
        run(["systemctl", "is-active", cfg["access"]["service_name"]])
    else:
        run(["systemctl", "is-active", cfg["access"]["service_name"]])
    return {
        "status": "PASS",
        "version": VERSION,
        "runtime": cfg["runtime"],
        "hostname": cfg["hostname"],
        "local_origin": base_url,
        "public_url": public_url,
        "public_probe": public_probe,
        "access_method": cfg["access"]["method"],
        "sources": len(cfg["sources"]),
        "department_accounts": len(cfg["accounts"]),
        "retired_accounts_without_access": len(retired),
        "unauthenticated_api": "DENIED",
        "signup": "DISABLED",
        "global_department_privileges": "DENIED",
        "administrator_source_access": "PASS",
        "department_live_source_isolation": "PASS",
        "permission_matrix": "MATCH",
        "delete_policy": "EXPLICITLY_ENABLED" if cfg["allow_department_delete"] else "DENIED_BY_DEFAULT",
        "local_health": "HTTP_200",
        "systemd": "ACTIVE+ENABLED",
    }


def deployment_state(cfg: dict[str, Any], result: dict[str, Any]) -> None:
    state_dir = cfg["runtime_dir"] / "state"
    if state_dir.is_symlink():
        raise DriveError("Private Drive state directory must not be a symlink")
    if state_dir.exists() and not state_dir.is_dir():
        raise DriveError("Private Drive state path exists but is not a directory")
    state_dir.mkdir(parents=True, exist_ok=True)
    os.chown(state_dir, 0, 0)
    os.chmod(state_dir, 0o700)
    if cfg["runtime"] == "docker":
        container = json.loads(run(["docker", "inspect", CONTAINER_NAME]).stdout)[0]
        artifact_identity = {
            "image": cfg["image"],
            "image_id": container.get("Image"),
        }
    else:
        artifact_identity = {
            "binary_path": str(BINARY_PATH),
            "binary_sha256": hashlib.sha256(BINARY_PATH.read_bytes()).hexdigest(),
        }
    if cfg["access"]["method"] == "cloudflare-tunnel":
        tunnel_config = Path(cfg["access"]["config_path"])
        backups = sorted(tunnel_config.parent.glob(tunnel_config.name + ".bak.*"))
        access_integration = {
            "method": "cloudflare-tunnel",
            "service_name": cfg["access"]["service_name"],
            "config_path": str(tunnel_config),
            "latest_config_backup": str(backups[-1]) if backups else None,
            "access_layer": cfg["access"].get("access_layer", "none"),
        }
    else:
        access_integration = {
            "method": "ssh-reverse-tunnel",
            "service_name": cfg["access"]["service_name"],
            "unit_path": str(Path("/etc/systemd/system") / cfg["access"]["service_name"]),
            "remote_host": cfg["access"]["remote_host"],
            "remote_port": cfg["access"]["remote_port"],
        }
    record = {
        "schema_version": 1,
        "component": "eao-private-drive",
        "version": VERSION,
        "runtime": cfg["runtime"],
        "artifact_identity": artifact_identity,
        "runtime_dir": str(cfg["runtime_dir"]),
        "data_dir": str(cfg["data_dir"]),
        "config_path": str(cfg["data_dir"] / "config.yaml"),
        "service_unit": str(Path("/etc/systemd/system") / SERVICE_NAME),
        "hostname": cfg["hostname"],
        "local_origin": "http://127.0.0.1:{}".format(cfg["listen_port"]),
        "access_method": cfg["access"]["method"],
        "access_integration": access_integration,
        "inventory_root": cfg["inventory_root"],
        "reserved_runtime_ids": cfg["reserved_runtime_ids"],
        "sources": [
            {"id": s["id"], "name": s["name"], "host_path": s["host_path"],
             "mount_guard": s["mount_guard"], "read_only": s["read_only"],
             "expose_mount_root": s["expose_mount_root"]}
            for s in cfg["sources"]
        ],
        "excluded_paths": cfg["excluded_paths"],
        "administrator_sources": [scope["name"] for scope in admin_scope_payload(cfg)["scopes"]],
        "accounts": [
            {
                "username": a["username"],
                "source_access": [
                    {"source_id": entry["source_id"], "permissions": entry["permissions"]}
                    for entry in a["source_access"]
                ],
            }
            for a in cfg["accounts"]
        ],
        "runtime_identity": {"uid": cfg["uid"], "gid": cfg["gid"], "supplementary_gids": cfg["groups"]},
        "acceptance": result,
        "secrets_recorded": False,
    }
    backup_write(state_dir / "private-drive.json", json.dumps(record, indent=2) + "\n", 0o600)


def plan(cfg: dict[str, Any]) -> dict[str, Any]:
    return {
        "component": "eao-private-drive",
        "action": "install-or-reconcile",
        "runtime": cfg["runtime"],
        "version": cfg["version"],
        "image": cfg["image"] if cfg["runtime"] == "docker" else None,
        "listen": "127.0.0.1:{}".format(cfg["listen_port"]),
        "public_url": "https://" + cfg["hostname"],
        "access_method": cfg["access"]["method"],
        "access_layer": cfg["access"].get("access_layer", "none"),
        "runtime_dir": str(cfg["runtime_dir"]),
        "data_dir": str(cfg["data_dir"]),
        "inventory_root": cfg["inventory_root"],
        "reserved_runtime_ids": cfg["reserved_runtime_ids"],
        "sources": cfg["sources"],
        "excluded_paths": cfg["excluded_paths"],
        "administrator_sources": [scope["name"] for scope in admin_scope_payload(cfg)["scopes"]],
        "department_accounts": [
            {"username": a["username"], "source_access": a["source_access"]}
            for a in cfg["accounts"]
        ],
        "admin_username": cfg["admin_username"],
        "nas_mutation": False,
        "employee_vpn_client": False,
    }


def install(company: dict[str, Any], cfg: dict[str, Any], secrets_path: Path) -> dict[str, Any]:
    preflight(cfg, root_required=True)
    secrets = read_secrets(secrets_path)
    admin_password = resolve_secret(secrets, cfg["admin_password_ref"], "private_drive.admin.password_ref")
    for account in cfg["accounts"]:
        resolve_secret(secrets, account["password_ref"], "account.password_ref")
    db_path = cfg["data_dir"] / "database.sqlite"
    database_exists = db_path.is_file()
    install_app(cfg, admin_password if not database_exists else None, database_exists)
    wait_health("http://127.0.0.1:{}".format(cfg["listen_port"]), 120)
    try:
        provision_accounts(cfg, secrets)
    finally:
        # The first-run bootstrap secret must never persist in config when an
        # API/account reconciliation step fails partway through installation.
        if remove_bootstrap_password(cfg):
            run(["systemctl", "restart", SERVICE_NAME], timeout=90)
            wait_health("http://127.0.0.1:{}".format(cfg["listen_port"]), 60)
    if cfg["access"]["method"] == "cloudflare-tunnel":
        cloudflare_ingress(cfg, apply=True)
    else:
        install_ssh_tunnel(cfg, apply=True)
    result = verify(cfg, secrets)
    deployment_state(cfg, result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="EAO Private Drive installer and acceptance")
    parser.add_argument("action", choices=("plan", "install", "verify"))
    parser.add_argument("--config", type=Path, default=Path("private/company.yaml"))
    parser.add_argument("--secrets", type=Path, default=Path("/etc/eao/private-drive.env"))
    args = parser.parse_args()
    try:
        company = read_yaml(args.config)
        cfg = normalize_config(company)
        if args.action == "plan":
            preflight(cfg, root_required=False)
            print(json.dumps(plan(cfg), ensure_ascii=False, indent=2))
            return 0
        if args.action == "install":
            result = install(company, cfg, args.secrets)
            print("PRIVATE DRIVE INSTALLATION: PASS")
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        preflight(cfg, root_required=True)
        result = verify(cfg, read_secrets(args.secrets))
        print("PRIVATE DRIVE ACCEPTANCE: PASS")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        message = str(exc)
        prefix = "BLOCKED" if message.startswith("REQUIRED INPUT:") else "FAIL"
        print(prefix + " PRIVATE DRIVE: " + message, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
