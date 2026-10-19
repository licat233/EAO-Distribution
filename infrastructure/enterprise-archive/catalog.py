#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import time
from pathlib import Path, PurePosixPath
from typing import Any

from file_ref import make_file_ref, normalize_relpath

SCHEMA_VERSION = 1
IGNORE_FILES = {".DS_Store", "Thumbs.db"}
IGNORE_DIRS = {".recycle", "@eaDir", ".Trash", ".Trashes"}
ZERO_ENUMERATION_GUARD_MIN_ACTIVE = 5


def load_config(path: str) -> dict[str, Any]:
    data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    shares = data.get("shares")
    if not isinstance(shares, dict) or not shares:
        raise RuntimeError("config.shares must be a non-empty object")
    for name, cfg in shares.items():
        if not isinstance(cfg, dict) or not isinstance(cfg.get("path"), str):
            raise RuntimeError(f"share {name!r} requires a path")
        profiles = cfg.get("profiles")
        if not isinstance(profiles, list) or not profiles:
            raise RuntimeError(f"share {name!r} requires profiles")
    return data


def connect(db_path: str) -> sqlite3.Connection:
    path = Path(db_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS catalog_meta (
      key TEXT PRIMARY KEY,
      value TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS files (
      share TEXT NOT NULL,
      relpath TEXT NOT NULL,
      name TEXT NOT NULL,
      ext TEXT NOT NULL,
      is_dir INTEGER NOT NULL,
      size INTEGER NOT NULL,
      mtime_ns INTEGER NOT NULL,
      status TEXT NOT NULL,
      first_seen INTEGER NOT NULL,
      last_seen INTEGER NOT NULL,
      last_changed INTEGER NOT NULL,
      search_text TEXT NOT NULL,
      PRIMARY KEY (share, relpath)
    );
    CREATE INDEX IF NOT EXISTS idx_files_share_status ON files(share, status);
    CREATE INDEX IF NOT EXISTS idx_files_mtime ON files(mtime_ns);
    """)
    conn.execute(
        "INSERT INTO catalog_meta(key,value) VALUES('schema_version',?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()


def ignored(name: str, is_dir: bool) -> bool:
    if name in IGNORE_FILES or name.startswith("._"):
        return True
    return bool(is_dir and name in IGNORE_DIRS)


def upsert(conn: sqlite3.Connection, *, share: str, relpath: str, name: str,
           ext: str, is_dir: bool, size: int, mtime_ns: int, now: int) -> tuple[bool, bool]:
    prior = conn.execute(
        "SELECT size,mtime_ns,status,last_changed FROM files WHERE share=? AND relpath=?",
        (share, relpath),
    ).fetchone()
    created = prior is None
    changed = created or prior["size"] != size or prior["mtime_ns"] != mtime_ns or prior["status"] != "active"
    last_changed = now if changed else prior["last_changed"]
    search_text = f"{name} {relpath} {ext}".casefold()
    conn.execute("""
      INSERT INTO files
        (share,relpath,name,ext,is_dir,size,mtime_ns,status,
         first_seen,last_seen,last_changed,search_text)
      VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
      ON CONFLICT(share,relpath) DO UPDATE SET
        name=excluded.name, ext=excluded.ext, is_dir=excluded.is_dir,
        size=excluded.size, mtime_ns=excluded.mtime_ns, status='active',
        last_seen=excluded.last_seen, last_changed=excluded.last_changed,
        search_text=excluded.search_text
    """, (
        share, relpath, name, ext, int(is_dir), size, mtime_ns, "active",
        now, now, last_changed, search_text,
    ))
    return created, changed


def scan_share(conn: sqlite3.Connection, share: str, root: Path) -> dict[str, int]:
    if not root.exists() or not root.is_dir():
        raise RuntimeError(f"share {share!r} is not mounted/readable at {root}")
    now = int(time.time())
    seen: set[str] = set()
    counts = {"created": 0, "changed": 0, "active": 0, "deleted": 0}
    prior_active = int(conn.execute(
        "SELECT COUNT(*) FROM files WHERE share=? AND status='active'",
        (share,),
    ).fetchone()[0])

    def walk_error(error: OSError) -> None:
        raise RuntimeError(
            f"share {share!r} enumeration failed at "
            f"{getattr(error, 'filename', root)}: {error}"
        ) from error

    for dirpath, dirnames, filenames in os.walk(root, onerror=walk_error):
        dirnames[:] = [d for d in dirnames if not ignored(d, True)]
        base = Path(dirpath)
        if base != root:
            rel = base.relative_to(root).as_posix()
            try:
                st = base.stat()
            except OSError:
                continue
            created, changed = upsert(
                conn, share=share, relpath=rel, name=base.name, ext="",
                is_dir=True, size=0, mtime_ns=st.st_mtime_ns, now=now,
            )
            seen.add(rel)
            counts["created"] += int(created)
            counts["changed"] += int(changed and not created)
            counts["active"] += 1

        for filename in filenames:
            if ignored(filename, False):
                continue
            path = base / filename
            try:
                st = path.stat()
            except (FileNotFoundError, PermissionError, OSError):
                continue
            rel = path.relative_to(root).as_posix()
            created, changed = upsert(
                conn, share=share, relpath=rel, name=filename,
                ext=path.suffix.lower().lstrip("."), is_dir=False,
                size=st.st_size, mtime_ns=st.st_mtime_ns, now=now,
            )
            seen.add(rel)
            counts["created"] += int(created)
            counts["changed"] += int(changed and not created)
            counts["active"] += 1

    if prior_active >= ZERO_ENUMERATION_GUARD_MIN_ACTIVE and not seen:
        conn.rollback()
        raise RuntimeError(
            f"share {share!r} enumeration returned zero entries while "
            f"{prior_active} active catalog entries exist; refusing mass deletion"
        )

    for row in conn.execute(
        "SELECT relpath FROM files WHERE share=? AND status='active'", (share,)
    ).fetchall():
        if row["relpath"] not in seen:
            conn.execute(
                "UPDATE files SET status='deleted',last_seen=?,last_changed=? "
                "WHERE share=? AND relpath=?",
                (now, now, share, row["relpath"]),
            )
            counts["deleted"] += 1
    conn.commit()
    return counts


def allowed_shares(config: dict[str, Any], profile: str) -> list[str]:
    return sorted(
        name for name, cfg in config["shares"].items()
        if profile in cfg.get("profiles", [])
    )


def search(conn: sqlite3.Connection, config: dict[str, Any], *, profile: str,
           query: str, share: str, ext: str, limit: int) -> list[dict[str, Any]]:
    shares = allowed_shares(config, profile)
    if share:
        if share not in shares:
            return []
        shares = [share]
    if not shares:
        return []
    clauses = ["status='active'", f"share IN ({','.join('?' for _ in shares)})"]
    params: list[Any] = list(shares)
    for token in [x.casefold() for x in query.split() if x.strip()]:
        clauses.append("search_text LIKE ?")
        params.append(f"%{token}%")
    if ext:
        clauses.append("ext=?")
        params.append(ext.lower().lstrip("."))
    params.append(max(1, min(int(limit), 50)))
    rows = conn.execute(
        "SELECT share,relpath,name,ext,is_dir,size,mtime_ns,last_changed "
        f"FROM files WHERE {' AND '.join(clauses)} "
        "ORDER BY last_changed DESC, name COLLATE NOCASE LIMIT ?",
        params,
    ).fetchall()
    results = [dict(row) for row in rows]
    for item in results:
        item["file_ref"] = make_file_ref(item["share"], item["relpath"])
    return results


def list_directory(conn: sqlite3.Connection, config: dict[str, Any], *,
                   profile: str, share: str, relpath: str = "",
                   limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """List immediate children of a Profile-authorized Catalog directory.

    This never touches NAS mounts, never enumerates directories and never
    widens the current Profile's share visibility.
    """
    if share not in allowed_shares(config, profile):
        return {"status": "NOT_FOUND"}
    if not isinstance(relpath, str):
        raise ValueError("directory path must be a relative string")
    folder = normalize_relpath(relpath) if relpath else ""
    resolved_from = None
    if folder:
        row = conn.execute(
            "SELECT is_dir FROM files WHERE share=? AND relpath=? AND status='active'",
            (share, folder),
        ).fetchone()
        if row is not None and not row["is_dir"]:
            return {"status": "NOT_FOUND"}
        if row is None:
            # A user often supplies only the folder name, not its whole path.
            # Resolve via authorized indexed directory metadata, never NAS I/O.
            if "/" in folder:
                suffix = "/" + folder
                candidates = conn.execute(
                    "SELECT relpath FROM files WHERE share=? AND status='active' "
                    "AND is_dir=1 AND substr(relpath, -?)=? "
                    "ORDER BY relpath LIMIT 11",
                    (share, len(suffix), suffix),
                ).fetchall()
            else:
                candidates = conn.execute(
                    "SELECT relpath FROM files WHERE share=? AND status='active' "
                    "AND is_dir=1 AND name=? ORDER BY relpath LIMIT 11",
                    (share, folder),
                ).fetchall()
            if not candidates:
                return {"status": "NOT_FOUND"}
            if len(candidates) != 1:
                return {
                    "status": "AMBIGUOUS", "share": share,
                    "requested_directory": folder,
                    "candidates": [row["relpath"] for row in candidates[:10]],
                    "more_candidates": len(candidates) > 10,
                    "message": "Multiple authorized Catalog directories match. Choose a full relative path.",
                }
            resolved_from = folder
            folder = candidates[0]["relpath"]
    page_size = max(1, min(int(limit), 50))
    start = int(offset)
    if start < 0 or start > 10000:
        raise ValueError("offset must be between 0 and 10000")
    prefix = folder + "/" if folder else ""
    rows = conn.execute(
        "SELECT share,relpath,name,ext,is_dir,size,mtime_ns "
        "FROM files WHERE share=? AND status='active' "
        "AND substr(relpath,1,?)=? "
        "AND instr(substr(relpath,?),'/' )=0 "
        "AND relpath!=? "
        "ORDER BY is_dir DESC, name COLLATE NOCASE, relpath "
        "LIMIT ? OFFSET ?",
        (share, len(prefix), prefix, len(prefix) + 1, folder,
         page_size + 1, start),
    ).fetchall()
    has_more = len(rows) > page_size
    results = [dict(row) for row in rows[:page_size]]
    for item in results:
        item["file_ref"] = make_file_ref(item["share"], item["relpath"])
    return {
        "status": "SUCCESS", "share": share, "directory": folder,
        "resolved_from": resolved_from,
        "source": "catalog", "items": results, "count": len(results),
        "has_more": has_more,
        "next_offset": start + page_size if has_more else None,
    }


def get_metadata(conn: sqlite3.Connection, config: dict[str, Any], *,
                 profile: str, share: str, relpath: str) -> dict[str, Any] | None:
    if share not in allowed_shares(config, profile):
        return None
    row = conn.execute(
        "SELECT share,relpath,name,ext,is_dir,size,mtime_ns,status,"
        "first_seen,last_seen,last_changed FROM files "
        "WHERE share=? AND relpath=? AND status='active'",
        (share, relpath),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["file_ref"] = make_file_ref(item["share"], item["relpath"])
    return item


def _normalize_relpath(relpath: str) -> str:
    return normalize_relpath(relpath)


def refresh_path(conn: sqlite3.Connection, config: dict[str, Any], *,
                 profile: str, share: str, relpath: str) -> dict[str, Any]:
    """Verify one exact authorized NAS file path and upsert its metadata.

    This is intentionally not a discovery scan: it never walks directories and
    must not be used to search for an unknown filename.
    """
    if share not in allowed_shares(config, profile):
        return {"status": "NOT_FOUND"}

    normalized = _normalize_relpath(relpath)
    root = Path(config["shares"][share]["path"]).expanduser()
    try:
        root_resolved = root.resolve(strict=True)
    except OSError as exc:
        raise RuntimeError(
            f"share {share!r} is not mounted/readable at {root}"
        ) from exc
    if not root_resolved.is_dir():
        raise RuntimeError(f"share {share!r} is not mounted/readable at {root}")

    candidate = root / normalized
    probe = root
    for part in PurePosixPath(normalized).parts:
        probe = probe / part
        if probe.is_symlink():
            return {"status": "LIVE_NOT_FOUND"}
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root_resolved)
    except FileNotFoundError:
        return {"status": "LIVE_NOT_FOUND"}
    except ValueError as exc:
        raise ValueError("relpath escapes the configured share") from exc
    except OSError:
        return {"status": "LIVE_NOT_FOUND"}

    parts = PurePosixPath(normalized).parts
    for part in parts[:-1]:
        if ignored(part, True):
            return {"status": "NOT_FOUND"}
    if ignored(parts[-1], False) or not candidate.is_file():
        return {"status": "LIVE_NOT_FOUND"}

    try:
        st = candidate.stat()
    except (FileNotFoundError, PermissionError, OSError):
        return {"status": "LIVE_NOT_FOUND"}

    now = int(time.time())
    created, changed = upsert(
        conn,
        share=share,
        relpath=normalized,
        name=candidate.name,
        ext=candidate.suffix.lower().lstrip("."),
        is_dir=False,
        size=st.st_size,
        mtime_ns=st.st_mtime_ns,
        now=now,
    )
    conn.commit()
    item = get_metadata(
        conn, config, profile=profile, share=share, relpath=normalized
    )
    return {
        "status": "REFRESHED",
        "created": created,
        "changed": changed,
        "item": item,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="EAO Enterprise Archive metadata catalog")
    parser.add_argument("--db", required=True)
    parser.add_argument("--config", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    p_scan = sub.add_parser("scan")
    p_scan.add_argument("--share", action="append", default=[])
    p_search = sub.add_parser("search")
    p_search.add_argument("--profile", required=True)
    p_search.add_argument("--query", default="")
    p_search.add_argument("--share", default="")
    p_search.add_argument("--ext", default="")
    p_search.add_argument("--limit", type=int, default=20)
    p_get = sub.add_parser("get")
    p_get.add_argument("--profile", required=True)
    p_get.add_argument("--share", required=True)
    p_get.add_argument("--relpath", required=True)
    sub.add_parser("stats")

    args = parser.parse_args()
    config = load_config(args.config)
    conn = connect(args.db)
    init_db(conn)

    if args.command == "init":
        result: Any = {"status": "SUCCESS", "schema_version": SCHEMA_VERSION}
    elif args.command == "scan":
        targets = args.share or list(config["shares"])
        result = {"status": "SUCCESS", "shares": {}}
        for share in targets:
            if share not in config["shares"]:
                raise RuntimeError(f"unknown share: {share}")
            result["shares"][share] = scan_share(
                conn, share, Path(config["shares"][share]["path"]).expanduser()
            )
    elif args.command == "search":
        result = {"status": "SUCCESS", "results": search(
            conn, config, profile=args.profile, query=args.query,
            share=args.share, ext=args.ext, limit=args.limit,
        )}
    elif args.command == "get":
        item = get_metadata(
            conn, config, profile=args.profile, share=args.share, relpath=args.relpath
        )
        result = {"status": "SUCCESS", "item": item} if item else {"status": "NOT_FOUND"}
    else:
        rows = conn.execute(
            "SELECT share,status,COUNT(*) AS count,SUM(size) AS bytes "
            "FROM files GROUP BY share,status ORDER BY share,status"
        ).fetchall()
        result = {"status": "SUCCESS", "rows": [dict(row) for row in rows]}

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
