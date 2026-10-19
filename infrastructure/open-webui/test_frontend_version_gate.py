"""Regression checks for the EAO Open WebUI frontend cache gate."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parent / "patches" / "install-eao-frontend-version-gate.py"
spec = importlib.util.spec_from_file_location("eao_frontend_gate", SCRIPT)
gate = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(gate)


class FrontendVersionGateTests(unittest.TestCase):
    def build(self, css: str) -> tuple[str, str, str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build = root / "build"
            entry = build / "_app" / "immutable" / "entry"
            entry.mkdir(parents=True)
            (entry / "app.BOOTHASH.js").write_text(
                'import("../nodes/0.NODEHASH.js");import("../nodes/0.NODEHASH.js");'
            )
            (build / "index.html").write_text(
                '<html><head>\n'
                '<link rel="stylesheet" href="/static/custom.css?v=legacy">\n'
                '<link href="/_app/immutable/entry/start.BOOTHASH.js" rel="modulepreload">\n'
                '<link href="/_app/immutable/entry/app.BOOTHASH.js" rel="modulepreload">\n'
                '<link href="/_app/immutable/nodes/0.NODEHASH.js" rel="modulepreload">\n'
                '<title>Enterprise AI Office</title>\n'
                '</head><body>\n'
                '<script>Promise.all([import("/_app/immutable/entry/start.BOOTHASH.js"),'
                'import("/_app/immutable/entry/app.BOOTHASH.js")]);</script>\n'
                '</body></html>'
            )
            css_file = root / "custom.css"
            css_file.write_text(css)
            main_file = root / "main.py"
            main_file.write_text(gate.OLD_CLASS + '\n' + gate.MOUNT_MARKER)
            original = (
                gate.BUILD_DIR, gate.MAIN_PY, gate.INDEX_HTML,
                gate.VERSION_JSON, gate.CUSTOM_CSS_SOURCE,
            )
            try:
                gate.BUILD_DIR = build
                gate.MAIN_PY = main_file
                gate.INDEX_HTML = build / "index.html"
                gate.VERSION_JSON = build / "eao-frontend-version.json"
                gate.CUSTOM_CSS_SOURCE = css_file
                gate.main()
                page = gate.INDEX_HTML.read_text()
                manifest = json.loads(gate.VERSION_JSON.read_text())
                backend = main_file.read_text()
                return page, manifest["revision"], backend
            finally:
                (
                    gate.BUILD_DIR, gate.MAIN_PY, gate.INDEX_HTML,
                    gate.VERSION_JSON, gate.CUSTOM_CSS_SOURCE,
                ) = original

    def test_css_and_entry_version_follow_hash(self):
        page, revision, backend = self.build("body { color: red; }")
        self.assertRegex(revision, r"^eao-[a-f0-9]{16}$")
        self.assertIn(f'/static/custom.css?v={revision}', page)
        self.assertIn(f'/entry/app.BOOTHASH.js?{revision}', page)
        self.assertIn('../nodes/0.NODEHASH.js?eao-1234567890abcdef', self._app_rewrite_probe())
        self.assertIn("no-store, max-age=0", backend)
        self.assertIn("eao_cache_reset", backend)

    def _app_rewrite_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "app.BOOTHASH.js"
            path.write_text('import("../nodes/0.NODEHASH.js");import("../nodes/0.NODEHASH.js");')
            original = gate.BUILD_DIR
            try:
                gate.BUILD_DIR = Path(tmp)
                entry = gate.BUILD_DIR / "_app" / "immutable" / "entry"
                entry.mkdir(parents=True)
                (entry / path.name).write_text(path.read_text())
                html = (
                    '/_app/immutable/entry/start.BOOTHASH.js '
                    '/_app/immutable/entry/app.BOOTHASH.js '
                    '/_app/immutable/nodes/0.NODEHASH.js'
                )
                gate.version_startup_assets(html, "eao-1234567890abcdef")
                return (entry / path.name).read_text()
            finally:
                gate.BUILD_DIR = original

    def test_css_change_changes_revision(self):
        self.assertNotEqual(
            self.build("body { color: red; }")[1],
            self.build("body { color: blue; }")[1],
        )

    def test_existing_tab_notice_and_valid_javascript(self):
        page, _, _ = self.build("body {}")
        self.assertIn("window.addEventListener('focus'", page)
        self.assertIn("document.addEventListener('visibilitychange'", page)
        self.assertIn("showUpdateNotice()", page)
        self.assertIn("check(true)", page)
        self.assertIn("window.confirm(", page)
        self.assertIn("previousRevision = localStorage.getItem(storageKey)", page)
        self.assertIn("initial && previousRevision && previousRevision !== pageRevision", page)
        match = re.search(
            r'<script id="eao-frontend-version-gate">(.*?)</script>',
            page, re.S,
        )
        self.assertIsNotNone(match)
        if shutil.which("node"):
            with tempfile.TemporaryDirectory() as tmp:
                script = Path(tmp) / "gate.js"
                script.write_text(match.group(1))
                result = subprocess.run(
                    ["node", "--check", str(script)],
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_new_html_purges_cached_old_revision(self):
        if not shutil.which("node"):
            self.skipTest("Node.js is required to exercise the browser bootstrap")
        page, revision, _ = self.build("body {}")
        match = re.search(
            r'<script id="eao-frontend-version-gate">(.*?)</script>',
            page, re.S,
        )
        self.assertIsNotNone(match)
        harness = """
const vm = require('node:vm');
(async () => {
  const source = SOURCE_PLACEHOLDER;
  const current = REVISION_PLACEHOLDER;
  const calls = [];
  const stored = {'eao.frontend.revision': 'eao-0000000000000000'};
  let reloads = 0;
  const location = {
    href: 'https://eao.example.test/',
    replace: () => { reloads++; },
  };
  const win = {location, addEventListener: () => {}, history: {replaceState: () => {}}};
  const doc = {addEventListener: () => {}};
  const localStorage = {
    getItem: (key) => stored[key] ?? null,
    setItem: (key, value) => { stored[key] = value; },
  };
  const fetch = async (url) => {
    calls.push(url);
    if (url.startsWith('/eao-cache-reset')) return {ok: true};
    return {ok: true, json: async () => ({revision: current})};
  };
  vm.runInNewContext(source, {
    window: win, document: doc, localStorage, fetch, URL,
    Date, Promise, encodeURIComponent,
  });
  await new Promise(setImmediate);
  await new Promise(setImmediate);
  if (reloads !== 1) throw Error('The old browser revision was not reloaded');
  if (!calls.some((url) => url.startsWith('/eao-cache-reset')))
    throw Error('The old browser cache was not purged');
  if (stored['eao.frontend.revision'] !== current)
    throw Error('The revision marker was not updated');
})().catch((error) => { console.error(error); process.exitCode = 1; });
""".replace("SOURCE_PLACEHOLDER", json.dumps(match.group(1))).replace(
            "REVISION_PLACEHOLDER", json.dumps(revision)
        )
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bootstrap.js"
            target.write_text(harness)
            result = subprocess.run(
                ["node", str(target)], capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
