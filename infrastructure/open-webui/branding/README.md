# EAO Open WebUI Branding Assets

## Brand identity v2.0

EAO Logo v2.0 is the frozen visual identity for **Enterprise AI Office**.

The authoritative master is:

`infrastructure/open-webui/branding/source/EAO-logo-source-pack-v2.0/EAO-logo.svg`

The logo geometry and its single brand color are frozen. The mark uses **EAO Teal `#00B8AE`** only. Do not introduce gradients, alternate logo colors, shadows, glow, or transparency effects. White and Graphite canvases may be used as application backgrounds; they do not create alternate logo colorways.

Historical v1.0 and v1.1 source packs remain in the repository for provenance only and are not active identities.

## Source of truth

**Source-first rule:** all runtime PNG/ICO assets are derived from the frozen v2.0 SVG. Do not redesign or hand-edit exported runtime assets as brand masters.

The root `logo-source.svg` and `favicon.svg` are convenience/runtime copies of the same approved v2.0 master.

## Color token

| Token | Value | Role |
| --- | --- | --- |
| EAO Teal | `#00B8AE` | The single official EAO logo color |

## Asset mapping

| Open WebUI asset | Treatment |
| --- | --- |
| `logo-source.svg`, `favicon.svg` | Exact v2.0 vector master |
| `logo.png` | Transparent raster of the v2.0 mark |
| `favicon.png`, `favicon-dark.png`, `favicon-96x96.png`, `favicon.ico` | Same EAO Teal mark; no alternate dark colorway |
| `apple-touch-icon.png` | User-authored Apple app icon asset; deployed without recomposition |
| `web-app-manifest-192x192.png`, `web-app-manifest-512x512.png` | User-authored app icon assets; deployed without recomposition |
| `splash.png` | Same mark on white loading canvas |
| `splash-dark.png` | Same mark on Graphite loading canvas |
| `custom.css` | Repository-owned EAO UI policy; unrelated to logo geometry |

## Deployment rule

Regenerate the runtime files from the v2.0 master, copy them to the protected runtime branding directory, and recreate **only Open WebUI**. Preserve the named `open-webui-data` volume; never use `down -v`. Do not modify Hermes, WeKnora, RBAC, networking, or unrelated EAO services for a logo update.

### EAO frontend revision gate

EAO also installs a build-time frontend revision gate as the final Open WebUI UI build step. The installer hashes `index.html` plus the generated `_app/immutable` JavaScript/CSS set and writes `/eao-frontend-version.json`. The same revision is embedded into a small bootstrap check in `index.html`.

On each fresh page load, the bootstrap fetches the manifest with `cache: no-store`. If the page revision differs from the server revision, it requests `/eao-cache-reset`, whose response sends `Clear-Site-Data: "cache"`, clears Cache Storage when available, and reloads once with an `_eao_rev` cache-busting query. Only browser cache is cleared; cookies, authentication, local storage, chat data, and the Open WebUI data volume are untouched.

On a new page load the gate also compares the previous revision stored in browser local storage against the current HTML revision, so previously cached dynamic chunks get purged even when the new HTML and manifest already match. An already-open tab checks the revision when it regains focus, becomes visible or returns from the back/forward cache. Rather than abruptly reloading an in-progress chat, it displays a small update notice. Choosing **Update** checks for unsent input before activating the new revision.

Caching remains enabled for EAO static assets. The SPA serves HTML and the revision manifest with `Cache-Control: no-store, max-age=0` to make version detection authoritative; `_app/immutable` assets use `Cache-Control: no-cache, max-age=0, must-revalidate` so cached bytes may be reused after revalidation. Cloudflare can apply a browser cache lifetime to static assets, but a changed frontend revision triggers a one-time cache reset and reload, instead of globally disabling asset caching. The Dockerfile also fingerprints the repository `branding/custom.css` bytes and appends that revision to its CSS URL, so CSS updates do not reuse a stale fixed URL. Keep the protected runtime branding mount synchronized with the repository input. Validate both LAN and public responses after deployment.

`install-eao-frontend-version-gate.py` must remain the **last frontend build step** in the Dockerfile so its hash covers all preceding EAO UI patches and the custom CSS build input. The Open WebUI upgrade manager freezes the CSS input with the overlay digest, materializes it in qualification builds, and checks the gate and manifest before accepting a candidate. Routine EAO frontend changes should not require employees to manually clear browser caches.

## Deployment record

EAO Visual Identity v1.0 was first deployed to the ARMOR reference Open WebUI runtime in repository commit `1521a31`.

That commit is **historical provenance, not a version pin**. The current branch state remains authoritative for present runtime assets and documentation.

The initial deployment validated all 10 originally requested branding resources with HTTP 200 responses, preserved the Open WebUI data volume, survived service recreation, and did not modify RBAC, Hermes, WeKnora, or network configuration. The iOS-specific `apple-touch-icon.png` was added later after real-device testing showed Safari Home Screen shortcuts still used the upstream Open WebUI icon; it is now part of the persistent branding mount surface.
