#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

BUILD_DIR = Path("/app/build")
MAIN_PY = Path("/app/backend/open_webui/main.py")
INDEX_HTML = BUILD_DIR / "index.html"
VERSION_JSON = BUILD_DIR / "eao-frontend-version.json"
CUSTOM_CSS_SOURCE = Path("/tmp/eao-custom.css")

GATE_START = "<!-- EAO_FRONTEND_VERSION_GATE_START -->"
GATE_END = "<!-- EAO_FRONTEND_VERSION_GATE_END -->"

OLD_CLASS = "class SPAStaticFiles(StaticFiles):\n    async def get_response(self, path: str, scope):\n        try:\n            return await super().get_response(path, scope)\n        except (HTTPException, StarletteHTTPException) as ex:\n            if ex.status_code == 404:\n                if path.endswith('.js'):\n                    # Return 404 for javascript files\n                    raise ex\n                else:\n                    return await super().get_response('index.html', scope)\n            else:\n                raise ex\n\n    def file_response(\n        self, full_path: str, stat_result: os.stat_result, scope: dict, status_code: int = 200\n    ) -> Response:\n        response = super().file_response(full_path, stat_result, scope, status_code)\n        if full_path.endswith('.html'):\n            # Stale cached HTML references chunks from an older build\n            response.headers['Cache-Control'] = 'no-cache'\n        return response\n\n"
NEW_CLASS = """class SPAStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        try:
            response = await super().get_response(path, scope)
        except (HTTPException, StarletteHTTPException) as ex:
            if ex.status_code == 404:
                if path.endswith('.js'):
                    # Return 404 for javascript files
                    raise ex
                else:
                    response = await super().get_response('index.html', scope)
            else:
                raise ex

        # EAO frontend-version policy:
        # - HTML and the revision manifest are never served stale.
        # - In-place patched upstream hash-named chunks must revalidate.
        #   A one-time version-gate reset evicts old browser cache on deployment.
        content_type = response.headers.get('content-type', '')
        if path == 'eao-frontend-version.json' or content_type.startswith('text/html'):
            response.headers['Cache-Control'] = 'no-store, max-age=0'
        elif path.startswith('_app/immutable/'):
            # Preserve caching and conditional revalidation. A frontend
            # revision change clears cached chunks once before reloading.
            response.headers['Cache-Control'] = 'no-cache, max-age=0, must-revalidate'

        return response
"""

RESET_ROUTE = """

# EAO frontend cache reset endpoint. The client calls this only after it has
# detected a revision mismatch. Clearing only "cache" preserves cookies,
# authentication and local storage.
@app.get('/eao-cache-reset', include_in_schema=False)
async def eao_cache_reset():
    return Response(
        status_code=204,
        headers={
            'Clear-Site-Data': '"cache"',
            'Cache-Control': 'no-store, max-age=0',
        },
    )
"""

MOUNT_MARKER = "# Serve build-time static assets (CSS, JS, images, favicon, etc.)"


def strip_existing_gate(html: str) -> str:
    pattern = re.compile(
        re.escape(GATE_START) + r".*?" + re.escape(GATE_END) + r"\s*",
        flags=re.S,
    )
    return pattern.sub("", html)


def compute_revision(html_without_gate: str) -> str:
    h = hashlib.sha256()
    h.update(b"index.html\0")
    h.update(html_without_gate.encode("utf-8"))
    # A changed version-gate bootstrap is itself a frontend update.
    h.update(b"\0gate-source\0")
    h.update(Path(__file__).read_bytes())
    if not CUSTOM_CSS_SOURCE.is_file():
        raise SystemExit("EAO custom.css build input is missing")
    h.update(b"\0custom.css\0")
    h.update(CUSTOM_CSS_SOURCE.read_bytes())
    brand_revision = BUILD_DIR / "eao-brand-revision.txt"
    if brand_revision.exists():
        h.update(b"\0branding\0")
        h.update(brand_revision.read_bytes())

    immutable = BUILD_DIR / "_app" / "immutable"
    files = [
        p
        for p in immutable.rglob("*")
        if p.is_file() and p.suffix in {".js", ".css"}
    ]
    for path in sorted(files):
        rel = path.relative_to(BUILD_DIR).as_posix().encode("utf-8")
        h.update(rel)
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")

    return f"eao-{h.hexdigest()[:16]}"


def version_startup_assets(html: str, revision: str) -> str:
    entry_dir = BUILD_DIR / "_app" / "immutable" / "entry"
    apps = list(entry_dir.glob("app.*.js"))
    if len(apps) != 1:
        raise SystemExit(f"Expected exactly one app entry, found {len(apps)}")

    app_path = apps[0]
    app = app_path.read_text(encoding="utf-8")
    node_match = re.search(r"\.\./nodes/0\.[A-Za-z0-9_-]+\.js", app)
    if not node_match:
        raise SystemExit("Could not find root node import in app entry")

    node_ref = node_match.group(0)
    node_count = app.count(node_ref)
    if node_count < 2:
        raise SystemExit(f"Expected root node import at least twice, found {node_count}")

    app_path.write_text(
        app.replace(node_ref, f"{node_ref}?{revision}"),
        encoding="utf-8",
    )

    html, entry_count = re.subn(
        r"(_app/immutable/entry/(?:start|app)\.[A-Za-z0-9_-]+\.js)(?!\?)",
        lambda match: f"{match.group(1)}?{revision}",
        html,
    )
    html, preload_count = re.subn(
        r"(_app/immutable/nodes/0\.[A-Za-z0-9_-]+\.js)(?!\?)",
        lambda match: f"{match.group(1)}?{revision}",
        html,
    )

    if entry_count < 2:
        raise SystemExit(f"Expected startup entry references in index, found {entry_count}")
    if preload_count < 1:
        raise SystemExit(f"Expected root node preload in index, found {preload_count}")

    return html


def version_custom_css(html: str, revision: str) -> str:
    patched, count = re.subn(
        r'href="/static/custom\.css(?:\?[^\"]*)?"',
        f'href="/static/custom.css?v={revision}"',
        html,
    )
    if count != 1:
        raise SystemExit(f"Expected exactly one EAO custom.css link, found {count}")
    return patched


def build_gate(revision: str) -> str:
    js = f"""<script id="eao-frontend-version-gate">
\t\t\t(() => {{
\t\t\t\tconst pageRevision = {json.dumps(revision)};
\t\t\t\tconst versionUrl = '/eao-frontend-version.json';
\t\t\t\tconst resetUrl = '/eao-cache-reset';
\t\t\t\tconst storageKey = 'eao.frontend.revision';
\t\t\t\tlet checking = false;
\t\t\t\tlet firstCheck = true;

\t\t\t\tconst clearCacheStorage = async () => {{
\t\t\t\t\tif (!('caches' in window)) return;
\t\t\t\t\ttry {{
\t\t\t\t\t\tconst names = await caches.keys();
\t\t\t\t\t\tawait Promise.all(names.map((name) => caches.delete(name)));
\t\t\t\t\t}} catch (_) {{}}
\t\t\t\t}};

\t\t\t\tconst showUpdateNotice = () => {{
\t\t\t\t\tconst render = () => {{
\t\t\t\t\t\tif (document.getElementById('eao-frontend-update-notice')) return;
\t\t\t\t\t\tconst notice = document.createElement('div');
\t\t\t\t\t\tnotice.id = 'eao-frontend-update-notice';
\t\t\t\t\t\tnotice.setAttribute('role', 'status');
\t\t\t\t\t\tnotice.style.cssText = 'position:fixed;bottom:1rem;right:1rem;z-index:2147483647;max-width:25rem;padding:.75rem 1rem;background:#fff;color:#222;border:1px solid #bbb;border-radius:.375rem;box-shadow:0 2px 8px #0002;font:14px system-ui,sans-serif;';
\t\t\t\t\t\tconst text = document.createElement('span');
\t\t\t\t\t\ttext.textContent = 'EAO 已更新。完成当前工作后可刷新使用新版。';
\t\t\t\t\t\tconst refresh = document.createElement('button');
\t\t\t\t\t\trefresh.textContent = '更新页面';
\t\t\t\t\t\trefresh.style.cssText = 'margin-left:.75rem;border:1px solid currentColor;padding:.25rem .5rem;border-radius:.25rem;cursor:pointer;';
\t\t\t\t\t\trefresh.addEventListener('click', () => {{
\t\t\t\t\t\t\tconst draft = Array.from(document.querySelectorAll('[contenteditable="true"],textarea,input[type="text"]')).some((el) => (el.value ?? el.textContent ?? '').trim());
\t\t\t\t\t\t\tif (draft && !window.confirm('页面刷新可能丢失尚未发送的内容。确定更新吗？')) return;
\t\t\t\t\t\t\trefresh.disabled = true;
\t\t\t\t\t\t\tcheck(true);
\t\t\t\t\t\t}});
\t\t\t\t\t\tconst later = document.createElement('button');
\t\t\t\t\t\tlater.textContent = '稍后';
\t\t\t\t\t\tlater.style.cssText = 'margin-left:.5rem;padding:.25rem .5rem;cursor:pointer;';
\t\t\t\t\t\tlater.addEventListener('click', () => notice.remove());
\t\t\t\t\t\tnotice.append(text, refresh, later);
\t\t\t\t\t\tdocument.body.appendChild(notice);
\t\t\t\t\t}};
\t\t\t\t\tif (document.body) render();
\t\t\t\t\telse document.addEventListener('DOMContentLoaded', render, {{ once: true }});
\t\t\t\t}};

\t\t\t\tconst check = async (force = false) => {{
\t\t\t\t\tif (checking) return;
\t\t\t\t\tchecking = true;
\t\t\t\t\tconst initial = firstCheck;
\t\t\t\t\tfirstCheck = false;
\t\t\t\t\ttry {{
\t\t\t\t\t\tconst response = await fetch(`${{versionUrl}}?t=${{Date.now()}}`, {{
\t\t\t\t\t\t\tcache: 'no-store',
\t\t\t\t\t\t\tcredentials: 'same-origin'
\t\t\t\t\t\t}});
\t\t\t\t\t\tif (!response.ok) return;
\t\t\t\t\t\tconst data = await response.json();
\t\t\t\t\t\tconst latestRevision = data?.revision;
\t\t\t\t\t\tif (!latestRevision) return;

\t\t\t\t\t\tlet previousRevision = null;
\t\t\t\t\t\ttry {{
\t\t\t\t\t\t\tpreviousRevision = localStorage.getItem(storageKey);
\t\t\t\t\t\t}} catch (_) {{}}

\t\t\t\t\t\t// A fresh HTML shell can be new while dynamic JS chunks remain
\t\t\t\t\t\t// cached under old upstream URLs for Cloudflare's prior 4h TTL.
\t\t\t\t\t\tif (latestRevision !== pageRevision || (initial && previousRevision && previousRevision !== pageRevision)) {{
\t\t\t\t\t\t\tif (!initial && force !== true) {{
\t\t\t\t\t\t\t\tshowUpdateNotice();
\t\t\t\t\t\t\t\treturn;
\t\t\t\t\t\t\t}}
\t\t\t\t\t\t\ttry {{
\t\t\t\t\t\t\t\tawait fetch(
\t\t\t\t\t\t\t\t\t`${{resetUrl}}?from=${{encodeURIComponent(pageRevision)}}&to=${{encodeURIComponent(latestRevision)}}&t=${{Date.now()}}`,
\t\t\t\t\t\t\t\t\t{{ cache: 'no-store', credentials: 'same-origin' }}
\t\t\t\t\t\t\t\t);
\t\t\t\t\t\t\t}} catch (_) {{}}

\t\t\t\t\t\t\tawait clearCacheStorage();

\t\t\t\t\t\t\ttry {{
\t\t\t\t\t\t\t\tlocalStorage.setItem(storageKey, latestRevision);
\t\t\t\t\t\t\t}} catch (_) {{}}

\t\t\t\t\t\t\tconst next = new URL(window.location.href);
\t\t\t\t\t\t\tnext.searchParams.set('_eao_rev', latestRevision);
\t\t\t\t\t\t\twindow.location.replace(next.toString());
\t\t\t\t\t\t\treturn;
\t\t\t\t\t\t}}

\t\t\t\t\t\ttry {{
\t\t\t\t\t\t\tlocalStorage.setItem(storageKey, latestRevision);
\t\t\t\t\t\t}} catch (_) {{}}

\t\t\t\t\t\tconst current = new URL(window.location.href);
\t\t\t\t\t\tif (current.searchParams.get('_eao_rev') === latestRevision) {{
\t\t\t\t\t\t\tcurrent.searchParams.delete('_eao_rev');
\t\t\t\t\t\t\twindow.history.replaceState(
\t\t\t\t\t\t\t\twindow.history.state,
\t\t\t\t\t\t\t\t'',
\t\t\t\t\t\t\t\tcurrent.pathname + current.search + current.hash
\t\t\t\t\t\t\t);
\t\t\t\t\t\t}}
\t\t\t\t\t}} catch (_) {{
\t\t\t\t\t}} finally {{
\t\t\t\t\t\tchecking = false;
\t\t\t\t\t}}
\t\t\t\t}};

\t\t\t\tcheck();
\t\t\t\twindow.addEventListener('pageshow', (event) => {{
\t\t\t\t\tif (event.persisted) check();
\t\t\t\t}});
\t\t\t\twindow.addEventListener('focus', () => {{
\t\t\t\t\tif (document.visibilityState === 'visible') check();
\t\t\t\t}});
\t\t\t\tdocument.addEventListener('visibilitychange', () => {{
\t\t\t\t\tif (document.visibilityState === 'visible') check();
\t\t\t\t}});
\t\t\t\twindow.addEventListener('eao:check-frontend-version', () => check());
\t\t\t}})();
\t\t</script>"""
    return f"{GATE_START}\n\t\t{js}\n\t\t{GATE_END}\n"


def patch_main() -> None:
    text = MAIN_PY.read_text(encoding="utf-8")

    if NEW_CLASS not in text:
        count = text.count(OLD_CLASS)
        if count != 1:
            raise SystemExit(
                f"Expected exactly one SPAStaticFiles baseline block, found {count}"
            )
        text = text.replace(OLD_CLASS, NEW_CLASS, 1)

    if "async def eao_cache_reset():" not in text:
        if text.count(MOUNT_MARKER) != 1:
            raise SystemExit("Could not find unique static-assets mount marker")
        text = text.replace(MOUNT_MARKER, RESET_ROUTE + "\n\n" + MOUNT_MARKER, 1)

    MAIN_PY.write_text(text, encoding="utf-8")


def patch_index_and_manifest() -> str:
    html = INDEX_HTML.read_text(encoding="utf-8")
    base = strip_existing_gate(html)
    revision = compute_revision(base)
    base = version_startup_assets(base, revision)
    base = version_custom_css(base, revision)

    match = re.search(r"(?m)^[ \t]*<title>(?:Open WebUI|Enterprise AI Office)</title>[ \t]*$", base)
    if not match:
        raise SystemExit("Could not find supported EAO/Open WebUI title marker in index.html")

    gate = build_gate(revision)
    title_line = match.group(0)
    patched = base[: match.start()] + gate + "\n" + title_line + base[match.end() :]
    INDEX_HTML.write_text(patched, encoding="utf-8")

    VERSION_JSON.write_text(
        json.dumps(
            {
                "revision": revision,
                "strategy": "eao-frontend-version-gate-v1",
            },
            separators=(",", ":"),
        )
        + "\n",
        encoding="utf-8",
    )
    return revision


def main() -> None:
    patch_main()
    revision = patch_index_and_manifest()
    print(f"Installed EAO frontend version gate: {revision}")


if __name__ == "__main__":
    main()
