"""Read-only SQLite FTS5 project & directory cataloger (stdlib-only, MIT)."""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Sequence
from urllib.parse import urlsplit, urlunsplit

SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", "dist", "build", "target", ".mypy_cache"}
MARKERS = {
    "pyproject.toml": "python",
    "requirements.txt": "python",
    "package.json": "node",
    "Cargo.toml": "rust",
    "go.mod": "go",
    "project.godot": "godot",
    "pack.mcmeta": "minecraft",
    "fabric.mod.json": "minecraft",
}
META_TABLE = "nsp_dir_fts_meta"


def scrub_remote_url(raw_url: str) -> str:
    """Remove embedded user:pass@ credentials from HTTP(S)/SSH/Git remote URLs."""
    url = raw_url.strip()
    if not url:
        return ""
    if "://" in url:
        parts = urlsplit(url)
        if parts.username or parts.password or "@" in parts.netloc:
            host = parts.hostname or ""
            if ":" in host and not host.startswith("["):
                host = f"[{host}]"
            netloc = f"{host}:{parts.port}" if parts.port else host
            return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
        return url
    # SCP-style git@host:org/repo — preserve standard git@ user but strip user:pass@
    m = re.match(r"^([^:@/\s]+):([^@/\s]+)@(.+)$", url)
    if m:
        return f"{m.group(1)}@{m.group(3)}"
    return url


def _resolve_git_dir(dir_path: Path) -> tuple[Path | None, Path | None]:
    """Return (git_dir, common_dir) supporting both standard .git folders and .git worktree files."""
    dot_git = dir_path / ".git"
    if dot_git.is_dir():
        return dot_git, dot_git
    if dot_git.is_file():
        try:
            first = dot_git.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            return None, None
        if first.lower().startswith("gitdir:"):
            target = first.split(":", 1)[1].strip()
            gdir = Path(target)
            if not gdir.is_absolute():
                gdir = (dir_path / gdir).resolve()
            common = gdir
            cfile = gdir / "commondir"
            if cfile.is_file():
                ctext = cfile.read_text(encoding="utf-8", errors="ignore").strip()
                cpath = Path(ctext)
                common = cpath if cpath.is_absolute() else (gdir / cpath).resolve()
            return gdir, common
    return None, None


def probe_git(dir_path: Path) -> tuple[str, str]:
    git_dir, common_dir = _resolve_git_dir(dir_path)
    if git_dir is None:
        return "", ""
    branch = ""
    remote = ""
    head = git_dir / "HEAD"
    if head.is_file():
        txt = head.read_text(encoding="utf-8", errors="ignore").strip()
        if txt.startswith("ref: refs/heads/"):
            branch = txt.removeprefix("ref: refs/heads/")
        else:
            branch = txt[:12]
    for cfg_base in (git_dir, common_dir):
        if cfg_base is None:
            continue
        cfg = cfg_base / "config"
        if cfg.is_file():
            m = re.search(r'\[remote "origin"\][^\[]*?url\s*=\s*(.+)', cfg.read_text(encoding="utf-8", errors="ignore"))
            if m:
                remote = scrub_remote_url(m.group(1).strip())
                break
    return branch, remote


def init_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        existing_tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
            if not r[0].startswith("sqlite_")
        }
        if existing_tables:
            if META_TABLE not in existing_tables:
                raise ValueError(f"Refusing to modify non-nsp-dir-fts SQLite database: {db_path}")
            row = conn.execute(f"SELECT value FROM {META_TABLE} WHERE key = 'tool'").fetchone()
            if not row or row[0] != "nsp-dir-fts":
                raise ValueError(f"Refusing to modify foreign SQLite database: {db_path}")

        conn.execute(f"CREATE TABLE IF NOT EXISTS {META_TABLE} (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(f"INSERT OR REPLACE INTO {META_TABLE} VALUES ('tool', 'nsp-dir-fts')")
        conn.execute(f"INSERT OR REPLACE INTO {META_TABLE} VALUES ('schema_version', '2')")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS entries ("
            "path TEXT PRIMARY KEY, name TEXT, tags TEXT, git_branch TEXT, git_remote TEXT, file_count INTEGER)"
        )
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(path, name, tags, git_branch, git_remote)"
        )
        conn.commit()
    except Exception:
        conn.close()
        raise
    return conn


def scan_roots(roots: Sequence[Path], db_path: Path, max_depth: int = 3, *, append: bool = False) -> dict:
    conn = init_db(db_path)
    indexed = 0
    try:
        if not append:
            conn.execute("DELETE FROM entries")
            conn.execute("DELETE FROM entries_fts")
        for root in roots:
            root_res = root.resolve()
            if not root_res.is_dir():
                continue
            base_depth = len(root_res.parts)
            for cur, dirs, files in os.walk(root_res):
                cur_p = Path(cur)
                depth = len(cur_p.parts) - base_depth
                dirs[:] = [d for d in sorted(dirs) if d not in SKIP_DIRS]
                if depth >= max_depth:
                    dirs[:] = []
                tags = sorted({MARKERS[f] for f in files if f in MARKERS})
                branch, remote = probe_git(cur_p)
                if branch:
                    tags = sorted(set(tags) | {"git"})
                if depth == 0 or tags:
                    tag_str = " ".join(tags)
                    p_str = str(cur_p)
                    conn.execute(
                        "INSERT OR REPLACE INTO entries VALUES (?, ?, ?, ?, ?, ?)",
                        (p_str, cur_p.name, tag_str, branch, remote, len(files)),
                    )
                    if append:
                        conn.execute("DELETE FROM entries_fts WHERE path = ?", (p_str,))
                    conn.execute(
                        "INSERT INTO entries_fts VALUES (?, ?, ?, ?, ?)",
                        (p_str, cur_p.name, tag_str, branch, remote),
                    )
                    indexed += 1
        conn.commit()
    finally:
        conn.close()
    return {"indexed": indexed, "append": append, "max_depth": max_depth, "db": str(db_path)}


def _build_safe_fts_query(raw_query: str) -> str:
    tokens = [tok for tok in raw_query.strip().split() if tok]
    if not tokens:
        return ""
    return " ".join('"' + t.replace('"', '""') + '"' for t in tokens)


def search_db(db_path: Path, query: str, limit: int = 25) -> list[dict]:
    cleaned = query.strip()
    if not cleaned:
        return []
    conn = sqlite3.connect(str(db_path))
    try:
        rows: list[tuple] = []
        safe_q = _build_safe_fts_query(cleaned)
        if safe_q:
            try:
                cur = conn.execute(
                    "SELECT path, name, tags, git_branch, git_remote FROM entries_fts WHERE entries_fts MATCH ? LIMIT ?",
                    (safe_q, limit),
                )
                rows = cur.fetchall()
            except sqlite3.OperationalError:
                rows = []
        if not rows:
            # Case-insensitive substring fallback for exact punctuation/path fragments (e.g. C:\Users, feature/x-1)
            like_pat = f"%{cleaned.lower()}%"
            cur = conn.execute(
                "SELECT path, name, tags, git_branch, git_remote FROM entries "
                "WHERE lower(path) LIKE ? OR lower(name) LIKE ? OR lower(tags) LIKE ? "
                "OR lower(git_branch) LIKE ? OR lower(git_remote) LIKE ? LIMIT ?",
                (like_pat, like_pat, like_pat, like_pat, like_pat, limit),
            )
            rows = cur.fetchall()
        return [
            {"path": r[0], "name": r[1], "tags": r[2], "git_branch": r[3], "git_remote": r[4]}
            for r in rows
        ]
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dir-fts", description="Read-only SQLite FTS5 directory cataloger.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_scan = sub.add_parser("scan")
    p_scan.add_argument("roots", nargs="+", type=Path)
    p_scan.add_argument("--db", type=Path, required=True)
    p_scan.add_argument("--max-depth", type=int, default=3)
    p_scan.add_argument("--append", action="store_true", help="Keep existing indexed rows and upsert new roots.")

    p_search = sub.add_parser("search")
    p_search.add_argument("query")
    p_search.add_argument("--db", type=Path, required=True)
    p_search.add_argument("--limit", type=int, default=25)

    args = parser.parse_args(argv)
    if args.cmd == "scan":
        print(json.dumps(scan_roots(args.roots, args.db, max_depth=args.max_depth, append=args.append), indent=2))
    else:
        print(json.dumps(search_db(args.db, args.query, limit=args.limit), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
