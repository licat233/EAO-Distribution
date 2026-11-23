"""Offline regression tests for the EAO Private Drive installer.

All host/network boundaries are mocked. These tests never install services,
touch a NAS, or call the public network.
"""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

import yaml

ADAPTER_PATH = Path(__file__).with_name("adapter.py")
SPEC = importlib.util.spec_from_file_location("eao_private_drive_adapter", ADAPTER_PATH)
adapter = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(adapter)


def company_config(root: Path, *, read_only: bool = False,
                   permissions: dict | None = None,
                   access_method: str = "cloudflare-tunnel") -> dict:
    nas_root = root / "nas share"
    source = nas_root / "Public"
    source.mkdir(parents=True, exist_ok=True)
    runtime_root = root / "runtime root"
    cf_dir = root / "cloudflared"
    cf_dir.mkdir(exist_ok=True)
    credentials = cf_dir / "tunnel.json"
    credentials.write_text("{}")
    cf_config = cf_dir / "config.yml"
    cf_config.write_text(yaml.safe_dump({
        "tunnel": "existing-tunnel",
        "credentials-file": str(credentials),
        "ingress": [{"hostname": "ai.example.com", "service": "http://127.0.0.1:3000"},
                    {"service": "http_status:404"}],
    }))
    access = {
        "enabled": True,
        "method": access_method,
        "employee_surfaces": ["open-webui", "private-drive"],
    }
    if access_method == "cloudflare-tunnel":
        access["cloudflare_tunnel"] = {
            "config_path": str(cf_config),
            "service_name": "cloudflared.service",
            "service_scope": "system",
            "tunnel_name": "existing-tunnel",
            "create_dns_route": False,
            "access_layer": "none",
        }
    else:
        access["ssh_reverse_tunnel"] = {
            "remote_host": "vps.example.com",
            "remote_user": "eao-tunnel",
            "remote_port": 18080,
            "identity_file": str(root / "id_ed25519"),
            "known_hosts_file": str(root / "known_hosts"),
            "service_user": "nobody",
            "service_name": "eao-private-drive-tunnel.service",
        }
    return {
        "company": {"name": "Example Co", "primary_language": "zh-cn"},
        "deployment": {"runtime_root": str(runtime_root)},
        "capabilities": {
            "remote_access": access,
            "private_drive": {
                "enabled": True,
                "runtime": "docker",
                "version": adapter.VERSION,
                "image": "gtstef/filebrowser:2.0.2-stable@sha256:de2b4c4d18485ea202ab2cdada5bd25d8f0b8ed071712c8216a67194c31285ae",
                "hostname": "drive.example.com",
                "listen": {"host": "127.0.0.1", "port": 18080},
                "account_model": "one-per-department",
                "admin": {"username": "admin", "password_ref": "private-drive-admin-password"},
                "run_as": {"uid": 1000, "gid": 1000, "supplementary_gids": [2000]},
                "ui_locale": "zh-cn",
                "allow_department_delete": False,
                "excluded_paths": [],
                "sources": [{
                    "id": "public",
                    "name": "Public",
                    "host_path": str(source),
                    "mount_guard": str(nas_root),
                    "read_only": read_only,
                }],
                "accounts": [{
                    "id": "sales",
                    "username": "sales",
                    "password_ref": "private-drive-sales-password",
                    "source_access": [{
                        "source_id": "public",
                        "permissions": permissions if permissions is not None else {
                            "view": True, "download": True, "modify": False,
                            "create": False, "delete": False,
                        },
                    }],
                }],
            },
        },
    }


class PrivateDriveAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.company = company_config(self.root)
        self.mount_patch = patch.object(adapter.os.path, "ismount", return_value=True)
        self.mount_patch.start()
        self.addCleanup(self.mount_patch.stop)
        self.cfg = adapter.normalize_config(self.company)

    def test_normalize_builds_scoped_private_drive_plan(self):
        plan = adapter.plan(self.cfg)
        self.assertEqual(plan["component"], "eao-private-drive")
        self.assertEqual(plan["listen"], "127.0.0.1:18080")
        self.assertEqual(plan["inventory_root"], self.cfg["inventory_root"])
        self.assertEqual(plan["department_accounts"][0]["username"], "sales")
        self.assertFalse(plan["nas_mutation"])
        self.assertFalse(plan["employee_vpn_client"])
        self.assertNotIn("password", json.dumps(plan).lower())

    def test_generic_multi_share_example_declares_complete_department_matrix(self):
        template = yaml.safe_load(
            (ADAPTER_PATH.parent / "config.example.yaml").read_text()
        )
        policy = template["capabilities"]["private_drive"]
        names = [source["name"] for source in policy["sources"]]
        self.assertEqual(names, ["Public", "Sales", "Procurement", "Operations", "Finance", "Management"])
        self.assertIsNone(policy["run_as"]["uid"])
        self.assertIsNone(policy["run_as"]["gid"])
        self.assertIn("supplementary_gids", policy["run_as"])
        self.assertEqual(policy["inventory_root"], "/srv/company-nas")
        self.assertIn("excluded_paths", policy)
        expected = {
            "sales": {"Public", "Sales"},
            "procurement": {"Public", "Procurement"},
            "operations": {"Public", "Operations"},
            "finance": {"Public", "Finance"},
            "management": set(names),
        }
        self.assertEqual({account["username"] for account in policy["accounts"]}, set(expected))
        for account in policy["accounts"]:
            granted = {entry["source_id"].title() for entry in account["source_access"]}
            self.assertEqual(granted, expected[account["username"]])

    def test_armor_omv_reference_seven_share_matrix(self):
        """The ARMOR-specific template must exactly match the 2026-09-23 OMV guide."""
        template = yaml.safe_load(
            (ADAPTER_PATH.parent / "armor-omv-2026-09-23.example.yaml").read_text()
        )
        policy = template["capabilities"]["private_drive"]
        names = ["Public", "Work", "Customers", "Procurement", "Finance", "Management", "Archive"]
        expected_modes = {
            "employees": {"Public": "ro", "Work": "rw", "Archive": "ro"},
            "sales": {"Public": "ro", "Work": "rw", "Customers": "rw", "Archive": "ro"},
            "procurement": {"Public": "ro", "Work": "rw", "Procurement": "rw", "Archive": "ro"},
            "finance": {"Public": "ro", "Work": "rw", "Procurement": "ro", "Finance": "rw", "Archive": "ro"},
            "management": {
                "Public": "ro", "Work": "rw", "Customers": "rw",
                "Procurement": "rw", "Finance": "rw", "Management": "rw",
                "Archive": "ro",
            },
        }
        self.assertEqual([source["name"] for source in policy["sources"]], names)
        self.assertEqual([source["id"] for source in policy["sources"]], [n.lower() for n in names])
        self.assertEqual({acc["username"] for acc in policy["accounts"]}, set(expected_modes))
        self.assertNotIn("eaoarchive", [acc["username"] for acc in policy["accounts"]])
        self.assertTrue(policy["allow_department_delete"])
        for account in policy["accounts"]:
            grant_map = {
                names_by_id["source_id"]: names_by_id["permissions"]
                for names_by_id in account["source_access"]
            }
            expected = expected_modes[account["username"]]
            self.assertEqual(set(grant_map), {name.lower() for name in expected})
            for share_name, mode in expected.items():
                self.assertEqual(grant_map[share_name.lower()], {
                    "view": True, "download": True,
                    "modify": mode == "rw",
                    "create": mode == "rw",
                    "delete": mode == "rw",
                })
        company = company_config(self.root / "armor-matrix-qualification")
        cap = company["capabilities"]["private_drive"]
        nas_mount = Path(cap["sources"][0]["mount_guard"])
        for source in policy["sources"]:
            source["host_path"] = str(nas_mount / source["name"])
            source["mount_guard"] = str(nas_mount)
            Path(source["host_path"]).mkdir(exist_ok=True)
        cap["sources"] = policy["sources"]
        cap["accounts"] = policy["accounts"]
        cap["allow_department_delete"] = True
        cfg = adapter.normalize_config(company)
        self.assertEqual(len(cfg["sources"]), 7)
        self.assertEqual(len(cfg["accounts"]), 5)
        self.assertEqual(len(adapter.compose_config(cfg)["services"]["eao-private-drive"]["volumes"]), 8)
        for account in cfg["accounts"]:
            expected = expected_modes[account["username"]]
            scopes = adapter.account_payload(cfg, account)["scopes"]
            self.assertEqual({scope["name"] for scope in scopes}, set(expected))
            self.assertTrue(all(scope["scope"] == "/" for scope in scopes))
        self.assertEqual(
            [s["host_path"] for s in cfg["sources"] if s["name"] == "Work"],
            [str(nas_mount.resolve() / "Work")],
        )

    def test_unmapped_nas_directories_block_a_public_only_configuration(self):
        company = company_config(self.root / "incomplete-inventory")
        root = Path(company["capabilities"]["private_drive"]["sources"][0]["mount_guard"])
        (root / "Sales").mkdir()
        (root / "Finance").mkdir()
        with self.assertRaisesRegex(adapter.DriveError, "Unaccounted NAS directory"):
            adapter.normalize_config(company)

    def test_explicitly_excluded_nas_directories_complete_the_inventory(self):
        company = company_config(self.root / "complete-inventory")
        root = Path(company["capabilities"]["private_drive"]["sources"][0]["mount_guard"])
        imported = root / "Imported"
        lost_found = root / "lost+found"
        imported.mkdir()
        lost_found.mkdir()
        company["capabilities"]["private_drive"]["excluded_paths"] = [str(imported), str(lost_found)]
        cfg = adapter.normalize_config(company)
        self.assertEqual(cfg["excluded_paths"], [str(imported.resolve()), str(lost_found.resolve())])
        self.assertEqual(adapter.plan(cfg)["excluded_paths"], cfg["excluded_paths"])

    def test_multiple_mount_guards_require_a_common_inventory_root(self):
        company = company_config(self.root / "multiple-mount-guards")
        cap = company["capabilities"]["private_drive"]
        root = Path(cap["sources"][0]["mount_guard"])
        public = root / "Public"
        sales = root / "Sales"
        sales.mkdir()
        cap.pop("inventory_root", None)
        cap["sources"] = [
            {"id": "public", "name": "Public", "host_path": str(public),
             "mount_guard": str(public), "read_only": False, "expose_mount_root": True},
            {"id": "sales", "name": "Sales", "host_path": str(sales),
             "mount_guard": str(sales), "read_only": False, "expose_mount_root": True},
        ]
        with self.assertRaisesRegex(adapter.DriveError, "set private_drive.inventory_root"):
            adapter.normalize_config(company)

    def test_inventory_root_detects_unmapped_individually_mounted_share(self):
        company = company_config(self.root / "individual-share-mounts")
        cap = company["capabilities"]["private_drive"]
        root = Path(cap["sources"][0]["mount_guard"])
        public = root / "Public"
        sales = root / "Sales"
        finance = root / "Finance"
        sales.mkdir()
        finance.mkdir()
        cap["inventory_root"] = str(root)
        cap["sources"] = [
            {"id": "public", "name": "Public", "host_path": str(public),
             "mount_guard": str(public), "read_only": False, "expose_mount_root": True},
            {"id": "sales", "name": "Sales", "host_path": str(sales),
             "mount_guard": str(sales), "read_only": False, "expose_mount_root": True},
        ]
        with self.assertRaisesRegex(adapter.DriveError, "Unaccounted NAS directory"):
            adapter.normalize_config(company)
        cap["excluded_paths"] = [str(finance)]
        cfg = adapter.normalize_config(company)
        self.assertEqual(cfg["inventory_root"], str(root.resolve()))
        self.assertEqual(cfg["excluded_paths"], [str(finance.resolve())])

    def test_excluded_directory_cannot_overlap_an_exposed_source(self):
        company = company_config(self.root / "excluded-overlap")
        source = Path(company["capabilities"]["private_drive"]["sources"][0]["host_path"])
        company["capabilities"]["private_drive"]["excluded_paths"] = [str(source)]
        with self.assertRaisesRegex(adapter.DriveError, "overlaps a configured source"):
            adapter.normalize_config(company)

    def test_runtime_uid_gid_and_supplementary_groups_must_be_explicit(self):
        company = company_config(self.root / "implicit-runtime-identity")
        del company["capabilities"]["private_drive"]["run_as"]["uid"]
        with self.assertRaisesRegex(adapter.DriveError, "private_drive.run_as.uid"):
            adapter.normalize_config(company)
        company = company_config(self.root / "implicit-runtime-groups")
        del company["capabilities"]["private_drive"]["run_as"]["supplementary_gids"]
        with self.assertRaisesRegex(adapter.DriveError, "supplementary_gids must be explicit"):
            adapter.normalize_config(company)

    def test_admin_scope_payload_covers_every_source_and_respects_read_only_mounts(self):
        company = company_config(self.root / "admin-scope-matrix")
        root = Path(company["capabilities"]["private_drive"]["sources"][0]["mount_guard"])
        (root / "Sales").mkdir()
        company["capabilities"]["private_drive"]["sources"].append({
            "id": "sales", "name": "Sales", "host_path": str(root / "Sales"),
            "mount_guard": str(root), "read_only": True,
        })
        cfg = adapter.normalize_config(company)
        scopes = adapter.admin_scope_payload(cfg)["scopes"]
        self.assertEqual({scope["name"] for scope in scopes}, {"Public", "Sales"})
        sales = next(scope for scope in scopes if scope["name"] == "Sales")
        self.assertTrue(sales["permissions"]["view"])
        self.assertTrue(sales["permissions"]["download"])
        self.assertFalse(sales["permissions"]["modify"])
        self.assertFalse(sales["permissions"]["create"])
        self.assertFalse(sales["permissions"]["delete"])

    def test_live_source_access_probe_checks_allowed_and_denied_sources(self):
        sources = [{"name": "Public"}, {"name": "Sales"}, {"name": "Finance"}]
        with patch.object(adapter, "fb_login", return_value="employee-token"), \
             patch.object(adapter, "http_request", side_effect=[(200, b"{}"), (404, b""), (403, b"")]) as request:
            adapter.verify_live_source_access(
                "http://127.0.0.1:18080", "sales", "password", sources, {"Public"}
            )
        self.assertEqual(request.call_count, 3)
        self.assertIn("source=Public", request.call_args_list[0].args[0])
        self.assertFalse(request.call_args_list[0].kwargs["follow_redirects"])

    def test_live_source_access_probe_fails_when_an_unauthorized_source_is_reachable(self):
        sources = [{"name": "Public"}, {"name": "Finance"}]
        with patch.object(adapter, "fb_login", return_value="employee-token"), \
             patch.object(adapter, "http_request", side_effect=[(200, b"{}"), (200, b"{}")]):
            with self.assertRaisesRegex(adapter.DriveError, "Live source isolation failed"):
                adapter.verify_live_source_access(
                    "http://127.0.0.1:18080", "sales", "password", sources, {"Public"}
                )

    def test_provision_accounts_reconciles_explicit_admin_source_scopes(self):
        secrets = {
            "PRIVATE_DRIVE_ADMIN_PASSWORD": "admin-password-strong",
            "PRIVATE_DRIVE_SALES_PASSWORD": "sales-password-strong",
        }
        existing = [{"username": "admin", "permissions": {"admin": True}, "scopes": []}]
        with patch.object(adapter, "fb_login", return_value="jwt"), \
             patch.object(adapter, "api_json", side_effect=[existing, None, None]) as api:
            adapter.provision_accounts(self.cfg, secrets)
        admin_call = api.call_args_list[1]
        self.assertEqual(admin_call.args[2], "PATCH")
        self.assertEqual(admin_call.args[3], "/api/users?username=admin")
        self.assertEqual(admin_call.args[4]["which"], ["scopes"])
        self.assertEqual(
            admin_call.args[4]["data"]["scopes"],
            adapter.admin_scope_payload(self.cfg)["scopes"],
        )

    def test_bootstrap_password_is_removed_when_account_provisioning_fails(self):
        """A user API error must not leave the initial admin secret in YAML."""
        secrets = {
            "PRIVATE_DRIVE_ADMIN_PASSWORD": "admin-password-strong",
            "PRIVATE_DRIVE_SALES_PASSWORD": "sales-password-strong",
        }
        with patch.object(adapter, "preflight"), \
             patch.object(adapter, "read_secrets", return_value=secrets), \
             patch.object(adapter, "install_app"), \
             patch.object(adapter, "wait_health"), \
             patch.object(adapter, "provision_accounts", side_effect=adapter.DriveError("api failure")), \
             patch.object(adapter, "remove_bootstrap_password", return_value=True) as remove, \
             patch.object(adapter, "run") as run:
            with self.assertRaisesRegex(adapter.DriveError, "api failure"):
                adapter.install(self.company, self.cfg, Path("/etc/eao/private-drive.env"))
        remove.assert_called_once_with(self.cfg)
        run.assert_called_once_with(["systemctl", "restart", adapter.SERVICE_NAME], timeout=90)

    def test_dedicated_cloud_drive_identity_cannot_reuse_eaoarchive(self):
        from types import SimpleNamespace
        cfg = dict(self.cfg, uid=1234)
        with patch.object(adapter.os, "geteuid", return_value=0), \
             patch.object(adapter.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=1234)):
            with self.assertRaisesRegex(adapter.DriveError, "eaoarchive AI read-only account"):
                adapter.check_not_ai_archive_identity(cfg)

    def test_cloud_drive_identity_must_not_join_ai_archive_reader_group(self):
        from types import SimpleNamespace
        cfg = dict(self.cfg, uid=1234, gid=2000, groups=[4321])
        with patch.object(adapter.os, "geteuid", return_value=0), \
             patch.object(adapter.pwd, "getpwnam", side_effect=KeyError), \
             patch.object(adapter.grp, "getgrnam", return_value=SimpleNamespace(gr_gid=4321)), \
             patch.object(adapter.pwd, "getpwuid", side_effect=KeyError):
            with self.assertRaisesRegex(adapter.DriveError, "eao-archive-readers group"):
                adapter.check_not_ai_archive_identity(cfg)

    def test_nas_share_paths_must_not_overlap(self):
        company = company_config(self.root / "overlapping-shares")
        cap = company["capabilities"]["private_drive"]
        first = cap["sources"][0]
        nested = Path(first["host_path"]) / "UnrelatedChild"
        nested.mkdir()
        cap["sources"].append({
            "id": "unrelated", "name": "Unrelated",
            "host_path": str(nested), "mount_guard": first["mount_guard"],
            "read_only": True,
        })
        with self.assertRaisesRegex(adapter.DriveError, "source paths overlap"):
            adapter.normalize_config(company)

    def test_work_is_single_shared_root_not_split_into_department_sources(self):
        company = company_config(self.root / "work-root-case")
        cap = company["capabilities"]["private_drive"]
        root = Path(cap["sources"][0]["mount_guard"])
        (root / "Public").rmdir()
        work = root / "Work"
        work.mkdir()
        cap["sources"] = [{
            "id": "work", "name": "Work", "host_path": str(work),
            "mount_guard": str(root), "read_only": False,
        }]
        grant = {
            "view": True, "download": True, "modify": True,
            "create": True, "delete": False,
        }
        cap["accounts"][0]["source_access"] = [{
            "source_id": "work", "permissions": grant,
        }]
        cap["accounts"].append({
            "id": "operations", "username": "operations",
            "password_ref": "private-drive-operations-password",
            "source_access": [{"source_id": "work", "permissions": grant.copy()}],
        })
        cfg = adapter.normalize_config(company)
        self.assertEqual(len(cfg["sources"]), 1)
        self.assertEqual(cfg["sources"][0]["host_path"], str(work.resolve()))
        self.assertFalse(cfg["sources"][0]["read_only"])
        self.assertEqual(
            [account["source_access"][0]["source_id"] for account in cfg["accounts"]],
            ["work", "work"],
        )
        self.assertEqual(
            [scope["scope"] for account in cfg["accounts"] for scope in adapter.account_payload(cfg, account)["scopes"]],
            ["/", "/"],
        )
        bind = adapter.compose_config(cfg)["services"]["eao-private-drive"]["volumes"][1]
        self.assertEqual(bind["source"], str(work.resolve()))
        self.assertFalse(bind["read_only"])
        # A pre-existing folder inside Work is not restructured by planning.
        (work / "existing-folder").mkdir()
        before = sorted(child.name for child in work.iterdir())
        adapter.plan(cfg)
        self.assertEqual(sorted(child.name for child in work.iterdir()), before)

    def test_work_subdirectory_cannot_be_split_into_separate_source(self):
        company = company_config(self.root / "work-split-case")
        cap = company["capabilities"]["private_drive"]
        root = Path(cap["sources"][0]["mount_guard"])
        work = root / "Work"
        nested = work / "Sales"
        nested.mkdir(parents=True)
        cap["sources"] = [
            {"id": "work", "name": "Work", "host_path": str(work),
             "mount_guard": str(root), "read_only": False},
            {"id": "sales-files", "name": "Sales Files", "host_path": str(nested),
             "mount_guard": str(root), "read_only": False},
        ]
        cap["accounts"][0]["source_access"][0]["source_id"] = "work"
        with self.assertRaisesRegex(adapter.DriveError, "Do not split the public Work root"):
            adapter.normalize_config(company)

    def test_mount_root_exposure_requires_explicit_opt_in(self):
        company = company_config(self.root / "mount-root-case")
        source = company["capabilities"]["private_drive"]["sources"][0]
        inventory_root = self.root / "mount-root-case" / "inventory"
        share_mount = inventory_root / "Public"
        share_mount.mkdir(parents=True)
        company["capabilities"]["private_drive"]["inventory_root"] = str(inventory_root)
        source["host_path"] = str(share_mount)
        source["mount_guard"] = str(share_mount)
        with self.assertRaisesRegex(adapter.DriveError, "explicit expose_mount_root"):
            adapter.normalize_config(company)
        source["expose_mount_root"] = True
        cfg = adapter.normalize_config(company)
        self.assertTrue(cfg["sources"][0]["expose_mount_root"])

    def test_system_directory_cannot_be_exposed_even_with_mount_root_opt_in(self):
        company = company_config(self.root / "system-root-case")
        source = company["capabilities"]["private_drive"]["sources"][0]
        source["host_path"] = "/etc"
        source["mount_guard"] = "/etc"
        source["expose_mount_root"] = True
        original_is_symlink = adapter.Path.is_symlink
        original_resolve = adapter.Path.resolve

        def is_symlink(path):
            return False if str(path) == "/etc" else original_is_symlink(path)

        def resolve(path, strict=False):
            return adapter.Path("/etc") if str(path) == "/etc" else original_resolve(path, strict=strict)

        with patch.object(adapter.Path, "is_symlink", autospec=True, side_effect=is_symlink), \
             patch.object(adapter.Path, "resolve", autospec=True, side_effect=resolve):
            with self.assertRaisesRegex(adapter.DriveError, "system roots"):
                adapter.normalize_config(company)

    def test_source_mount_must_be_mounted(self):
        with patch.object(adapter.os.path, "ismount", return_value=False):
            with self.assertRaisesRegex(adapter.DriveError, "mount is not ready"):
                adapter.normalize_config(self.company)

    def test_read_only_source_rejects_write_permissions(self):
        company = company_config(
            self.root / "read-only-case", read_only=True,
            permissions={"view": True, "download": True, "modify": True,
                         "create": False, "delete": False},
        )
        with self.assertRaisesRegex(adapter.DriveError, "read-only NAS source"):
            adapter.normalize_config(company)

    def test_delete_requires_explicit_company_policy(self):
        company = company_config(
            self.root / "delete-case",
            permissions={"view": True, "download": True, "modify": False,
                         "create": False, "delete": True},
        )
        with self.assertRaisesRegex(adapter.DriveError, "delete is disabled"):
            adapter.normalize_config(company)

    def test_write_actions_require_view_permission(self):
        company = company_config(
            self.root / "no-view-case",
            permissions={"view": False, "download": False, "modify": False,
                         "create": True, "delete": False},
        )
        with self.assertRaisesRegex(adapter.DriveError, "must include view: true"):
            adapter.normalize_config(company)

    def test_invalid_filebrowser_username_is_rejected(self):
        company = company_config(self.root / "bad-user")
        company["capabilities"]["private_drive"]["accounts"][0]["username"] = "sales..ops"
        with self.assertRaisesRegex(adapter.DriveError, "valid FileBrowser names"):
            adapter.normalize_config(company)

    def test_compose_binds_only_loopback_and_honors_read_only_mount(self):
        company = company_config(self.root / "compose-case", read_only=True)
        cfg = adapter.normalize_config(company)
        compose = adapter.compose_config(cfg)["services"]["eao-private-drive"]
        self.assertEqual(compose["ports"], ["127.0.0.1:18080:80"])
        self.assertEqual(compose["volumes"][-1]["source"], cfg["sources"][0]["host_path"])
        self.assertEqual(compose["volumes"][-1]["target"], "/eao-sources/public")
        self.assertTrue(compose["volumes"][-1]["read_only"])
        self.assertEqual(compose["restart"], "no")
        self.assertEqual(compose["user"], "1000:1000")
        self.assertIn("ALL", compose["cap_drop"])

    def docker_inspect_payload(self, *, host_ip: str = "127.0.0.1", managed: bool = True):
        mounts = [{
            "Type": "bind",
            "Source": str(self.cfg["data_dir"]),
            "Destination": "/home/filebrowser/data",
            "RW": True,
        }]
        for source in self.cfg["sources"]:
            mounts.append({
                "Type": "bind",
                "Source": source["host_path"],
                "Destination": "/eao-sources/" + source["id"],
                "RW": not source["read_only"],
            })
        return [{
            "Config": {
                "Image": self.cfg["image"],
                "User": "1000:1000",
                "Labels": {
                    "com.eao.component": "private-drive" if managed else "other",
                    "com.eao.managed-by": "eao",
                    "com.eao.filebrowser-version": adapter.VERSION,
                },
            },
            "HostConfig": {
                "PortBindings": {"80/tcp": [{"HostIp": host_ip, "HostPort": "18080"}]},
                "Privileged": False,
                "ReadonlyRootfs": True,
                "Tmpfs": {"/tmp": "size=256m,mode=1777"},
                "PidsLimit": 128,
                "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges:true"],
                "RestartPolicy": {"Name": "no"},
            },
            "Mounts": mounts,
        }]

    def test_existing_container_is_adopted_only_when_security_boundary_matches(self):
        result = adapter.subprocess.CompletedProcess(
            args=["docker", "inspect"], returncode=0,
            stdout=json.dumps(self.docker_inspect_payload()), stderr="",
        )
        with patch.object(adapter.subprocess, "run", return_value=result):
            self.assertTrue(adapter.check_existing_container(self.cfg))

    def test_existing_container_bound_to_all_interfaces_is_rejected(self):
        result = adapter.subprocess.CompletedProcess(
            args=["docker", "inspect"], returncode=0,
            stdout=json.dumps(self.docker_inspect_payload(host_ip="0.0.0.0")), stderr="",
        )
        with patch.object(adapter.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(adapter.DriveError, "loopback port"):
                adapter.check_existing_container(self.cfg)

    def test_unmanaged_container_is_not_adopted(self):
        result = adapter.subprocess.CompletedProcess(
            args=["docker", "inspect"], returncode=0,
            stdout=json.dumps(self.docker_inspect_payload(managed=False)), stderr="",
        )
        with patch.object(adapter.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(adapter.DriveError, "not this EAO Private Drive release"):
                adapter.check_existing_container(self.cfg)

    def test_unmanaged_container_is_checked_before_any_runtime_write(self):
        with patch.object(adapter, "check_existing_container", side_effect=adapter.DriveError("unmanaged")) as check, \
             patch.object(adapter, "write_runtime_files") as write_files:
            with self.assertRaisesRegex(adapter.DriveError, "unmanaged"):
                adapter.install_app(self.cfg, None, False)
        check.assert_called_once_with(self.cfg)
        write_files.assert_not_called()

    def test_existing_filebrowser_users_with_case_collisions_fail_closed(self):
        with self.assertRaisesRegex(adapter.DriveError, "collide case-insensitively"):
            adapter.index_users([{"username": "Sales"}, {"username": "sales"}])

    def test_filebrowser_config_is_default_deny_and_bootstrap_secret_is_one_time(self):
        company = company_config(self.root / "fb-config-case", read_only=True)
        cfg = adapter.normalize_config(company)
        first = adapter.fb_config(cfg, "a-very-strong-admin-password", database_exists=False)
        later = adapter.fb_config(cfg, None, database_exists=True)
        self.assertEqual(first["auth"]["adminPassword"], "a-very-strong-admin-password")
        self.assertNotIn("adminPassword", later["auth"])
        self.assertFalse(first["auth"]["methods"]["password"]["signup"])
        self.assertTrue(first["userDefaults"]["account"]["lockPassword"])
        source = first["server"]["sources"][0]
        self.assertFalse(source["config"]["defaultEnabled"])
        self.assertTrue(source["config"]["private"])
        self.assertTrue(source["config"]["readOnly"])
        self.assertTrue(source["config"]["defaultPermissions"])
        self.assertFalse(any(source["config"]["defaultPermissions"].get(key, False)
                             for key in adapter.PERMISSION_KEYS))

    def test_systemd_uses_mount_gate_and_valid_unit_argument_quoting(self):
        unit = adapter.systemd_unit(self.cfg)
        self.assertIn('ExecStartPre=/usr/bin/mountpoint -q "' + self.cfg["sources"][0]["mount_guard"] + '"', unit)
        self.assertIn('WorkingDirectory="' + str(self.cfg["runtime_dir"]) + '"', unit)
        self.assertIn("Restart=always", unit)
        self.assertIn('127.0.0.1:18080:80', str(adapter.compose_config(self.cfg)))
        setting_path = adapter.systemd_quote('/path/with spaces/$cash/100%/"file"')
        command_arg = adapter.systemd_quote('/path/with spaces/$cash/100%/"file"', command=True)
        self.assertIn("/$cash/", setting_path)
        self.assertIn("$$cash", command_arg)
        self.assertIn("100%%", command_arg)

    def test_string_permission_values_are_rejected(self):
        company = company_config(
            self.root / "string-permissions",
            permissions={"view": "true", "download": False},
        )
        with self.assertRaisesRegex(adapter.DriveError, "YAML booleans"):
            adapter.normalize_config(company)

    def test_cloudflare_access_challenge_is_a_valid_public_probe(self):
        with patch.object(adapter, "http_request", return_value=(302, b"")) as request:
            result = adapter.wait_public_endpoint(
                "https://drive.example.com", "cloudflare-access", 1
            )
        self.assertEqual(result, "ACCESS_GATED_HTTP_302")
        self.assertFalse(request.call_args.kwargs["follow_redirects"])

    def test_cloudflare_access_fails_if_anonymous_probe_reaches_origin(self):
        with patch.object(adapter, "http_request", return_value=(200, b"")):
            with self.assertRaisesRegex(adapter.DriveError, "anonymously reachable"):
                adapter.wait_public_endpoint(
                    "https://drive.example.com", "cloudflare-access", 1
                )

    def test_public_probe_requires_success_without_access_layer(self):
        with patch.object(adapter, "http_request", return_value=(403, b"")):
            with self.assertRaisesRegex(adapter.DriveError, "Unexpected public redirect/authentication gate"):
                adapter.wait_public_endpoint("https://drive.example.com", "none", 1)

    def test_public_probe_does_not_follow_unexpected_redirects(self):
        with patch.object(adapter, "http_request", return_value=(302, b"")) as request:
            with self.assertRaisesRegex(adapter.DriveError, "Unexpected public redirect"):
                adapter.wait_public_endpoint("https://drive.example.com", "none", 1)
        self.assertFalse(request.call_args.kwargs["follow_redirects"])

    def test_secret_placeholders_are_rejected_even_when_long_enough(self):
        with self.assertRaisesRegex(adapter.DriveError, "replace the placeholder"):
            adapter.resolve_secret(
                {"PRIVATE_DRIVE_ADMIN_PASSWORD": "<replace-with-strong-password>"},
                "private-drive-admin-password",
                "private_drive.admin.password_ref",
            )

    def test_login_url_encodes_password_for_quantum(self):
        with patch.object(adapter, "http_request", return_value=(200, b'"jwt-token"')) as request:
            token = adapter.fb_login("http://127.0.0.1:18080", "admin", "p@ss+word x")
        self.assertEqual(token, "jwt-token")
        headers = request.call_args.kwargs["headers"]
        self.assertEqual(headers["X-Password"], "p%40ss%2Bword%20x")

    def test_api_json_forwards_reauthentication_header(self):
        with patch.object(adapter, "http_request", return_value=(204, b"")) as request:
            adapter.api_json("http://127.0.0.1:18080", "jwt", "PATCH",
                             "/api/users?username=sales", {"which": ["scopes"]},
                             extra_headers={"X-Password": "p%40ss"})
        self.assertEqual(request.call_args.kwargs["headers"]["X-Password"], "p%40ss")
        self.assertEqual(request.call_args.kwargs["method"], "PATCH")

    def test_create_account_uses_password_reauthentication_header(self):
        secrets = {
            "PRIVATE_DRIVE_ADMIN_PASSWORD": "admin-password-strong",
            "PRIVATE_DRIVE_SALES_PASSWORD": "sales-password-strong",
        }
        existing = [{
            "username": "admin", "permissions": {"admin": True},
            "scopes": adapter.admin_scope_payload(self.cfg)["scopes"],
        }]
        with patch.object(adapter, "fb_login", return_value="jwt"), \
             patch.object(adapter, "api_json", side_effect=[existing, None]) as api:
            adapter.provision_accounts(self.cfg, secrets)
        create_call = api.call_args_list[1]
        self.assertEqual(create_call.args[2], "POST")
        self.assertEqual(create_call.kwargs["extra_headers"]["X-Password"], "admin-password-strong")

    def test_removed_department_account_is_retained_but_all_access_is_revoked(self):
        state_path = self.cfg["runtime_dir"] / "state" / "private-drive.json"
        state_path.parent.mkdir(parents=True)
        state_path.write_text(json.dumps({
            "schema_version": 1,
            "component": "eao-private-drive",
            "accounts": [{"username": "sales"}, {"username": "operations"}],
        }))
        state_path.chmod(0o600)
        secrets = {
            "PRIVATE_DRIVE_ADMIN_PASSWORD": "admin-password-strong",
            "PRIVATE_DRIVE_SALES_PASSWORD": "sales-password-strong",
        }
        existing = [
            {"username": "admin", "permissions": {"admin": True},
             "scopes": adapter.admin_scope_payload(self.cfg)["scopes"]},
            {"username": "sales"},
            {"username": "operations"},
        ]
        with patch.object(adapter, "fb_login", return_value="jwt"), \
             patch.object(adapter, "api_json", side_effect=[existing, None, None]) as api:
            adapter.provision_accounts(self.cfg, secrets)
        retire_call = api.call_args_list[1]
        self.assertEqual(retire_call.args[2], "PATCH")
        self.assertEqual(retire_call.args[3], "/api/users?username=operations")
        self.assertEqual(retire_call.args[4]["which"], ["permissions", "scopes"])
        self.assertEqual(retire_call.args[4]["data"]["scopes"], [])
        self.assertFalse(any(retire_call.args[4]["data"]["permissions"].values()))
        self.assertEqual(
            adapter.previous_managed_usernames(self.cfg),
            {"sales", "operations"},
        )

    def test_existing_account_reconciliation_uses_username_query_and_password_header(self):
        secrets = {
            "PRIVATE_DRIVE_ADMIN_PASSWORD": "admin-password-strong",
            "PRIVATE_DRIVE_SALES_PASSWORD": "sales-password-strong",
        }
        existing = [
            {"username": "admin", "permissions": {"admin": True},
             "scopes": adapter.admin_scope_payload(self.cfg)["scopes"]},
            {"username": "sales"},
        ]
        with patch.object(adapter, "fb_login", return_value="jwt"), \
             patch.object(adapter, "api_json", side_effect=[existing, None]) as api:
            adapter.provision_accounts(self.cfg, secrets)
        update_call = api.call_args_list[1]
        self.assertEqual(update_call.args[2], "PATCH")
        self.assertEqual(update_call.args[3], "/api/users?username=sales")
        self.assertEqual(update_call.kwargs["extra_headers"]["X-Password"], "admin-password-strong")
        self.assertEqual(update_call.args[4]["which"], ["permissions", "scopes", "lockPassword"])
        self.assertTrue(update_call.args[4]["data"]["lockPassword"])

    def test_cloudflare_ingress_is_inserted_before_catchall(self):
        path = Path(self.company["capabilities"]["remote_access"]["cloudflare_tunnel"]["config_path"])
        cfg = dict(self.cfg)
        cfg["access"] = dict(self.cfg["access"])
        self.assertTrue(adapter.cloudflare_ingress(cfg, apply=False))
        self.assertFalse(any(
            route.get("hostname") == "drive.example.com"
            for route in yaml.safe_load(path.read_text())["ingress"]
        ))
        with patch.object(adapter, "run") as run:
            self.assertTrue(adapter.cloudflare_ingress(cfg, apply=True))
        routes = yaml.safe_load(path.read_text())["ingress"]
        self.assertEqual(routes[-1]["service"], "http_status:404")
        self.assertEqual(routes[-2]["hostname"], "drive.example.com")
        self.assertEqual(run.call_count, 2)  # validate config, restart existing tunnel

    def test_cloudflare_hostname_conflict_fails_closed(self):
        path = Path(self.company["capabilities"]["remote_access"]["cloudflare_tunnel"]["config_path"])
        data = yaml.safe_load(path.read_text())
        data["ingress"].insert(0, {"hostname": "drive.example.com", "service": "http://127.0.0.1:9999"})
        path.write_text(yaml.safe_dump(data))
        with self.assertRaisesRegex(adapter.DriveError, "already routes elsewhere"):
            adapter.cloudflare_ingress(self.cfg, apply=False)

    def test_backup_write_is_idempotent_and_preserves_previous_content(self):
        target = self.root / "state" / "managed.yaml"
        target.parent.mkdir()
        target.write_text("before: true\n")
        self.assertTrue(adapter.backup_write(target, "after: true\n"))
        backups = list(target.parent.glob("managed.yaml.bak.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), "before: true\n")
        self.assertFalse(adapter.backup_write(target, "after: true\n"))


if __name__ == "__main__":
    unittest.main()
