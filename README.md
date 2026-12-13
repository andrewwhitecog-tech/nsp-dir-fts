# nsp-dir-fts (v1.1.0 — MIT)

**Index thousands of project folders across multiple drives into a millisecond SQLite FTS5 search engine — 100% read-only on scanned directories, zero external dependencies.**

- **Pure-Filesystem Git Probing (Including Worktrees):** Reads `.git/HEAD` and `.git/config` directly (including `.git` pointer files in Git worktrees) without spawning `git.exe`.
- **Automatic Credential Scrubbing:** Strips embedded `user:pass@` userinfo from remote URLs before writing to SQLite.
- **Safe Punctuation Search:** Safely quotes hyphens (`my-app`), slashes (`feature/x-1`), URLs (`github.com/example`), and Windows paths (`C:\Users`) with an automatic case-insensitive `LIKE` fallback so queries never crash FTS5.
- **Database Ownership Guard & Multi-Drive `--append`:** Marks databases it creates (`nsp_dir_fts_meta`) and refuses to overwrite unrelated SQLite files. Pass `--append` to add additional drives without clearing prior roots.
- **Configurable Depth:** Defaults to `--max-depth 3` (adjustable per scan).

## Usage
```bash
python -m nsp_dir_fts.catalog scan ./Projects --db catalog.db --max-depth 4
python -m nsp_dir_fts.catalog scan D:\Archive --db catalog.db --append
python -m nsp_dir_fts.catalog search "my-app" --db catalog.db
python -m nsp_dir_fts.catalog search "feature/x-1" --db catalog.db
```

*Built by [NorthStar Prime](https://northstarprime.net/software/) · MIT License · AI-assisted engineering; automated test suite verified on Windows.*

## Quick Install on Windows via Scoop

```powershell
scoop bucket add northstarprime https://github.com/andrewwhitecog-tech/scoop-northstarprime
scoop install nsp-dir-fts
dir-fts --help
```
