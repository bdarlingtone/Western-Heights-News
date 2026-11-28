#!/usr/bin/env python3
"""Create a consistent, restorable database backup.

For SQLite the database is dumped through the backup API (safe while the app
is running) and wrapped in a timestamped zip together with a manifest.
For PostgreSQL it shells out to ``pg_dump`` when available.

Examples
--------
    python scripts/backup_db.py                    # writes instance/backups/
    python scripts/backup_db.py --keep 14          # keep 14 most recent
    python scripts/backup_db.py --verify           # restore-test the new backup
"""
from __future__ import annotations

import argparse
import sqlite3
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import INSTANCE_DIR, settings  # noqa: E402

BACKUP_DIR = INSTANCE_DIR / "backups"


def backup_sqlite(source: str, destination: Path) -> None:
    with sqlite3.connect(source) as src, sqlite3.connect(destination) as dst:
        src.backup(dst)
        dst.execute("PRAGMA integrity_check")


def backup_postgres(destination: Path) -> None:
    try:
        subprocess.run(
            ["pg_dump", "--no-owner", "--format=custom", "--file", str(destination), settings.effective_database_url],
            check=True,
            timeout=600,
        )
    except FileNotFoundError:
        raise SystemExit("pg_dump not found — install postgresql-client or back up from your provider.")
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"pg_dump failed with exit code {exc.returncode}")


def verify_sqlite(path: Path) -> bool:
    try:
        with sqlite3.connect(path) as connection:
            result = connection.execute("PRAGMA integrity_check").fetchone()
            tables = connection.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        return result[0] == "ok" and tables >= 8
    except sqlite3.DatabaseError:
        return False


def prune(directory: Path, pattern: str, keep: int) -> list[Path]:
    files = sorted(directory.glob(pattern), reverse=True)
    removed = files[keep:]
    for path in removed:
        path.unlink(missing_ok=True)
    return removed


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up the news agent database")
    parser.add_argument("--keep", type=int, default=30, help="number of archives to retain (default 30)")
    parser.add_argument("--verify", action="store_true", help="run an integrity check on the produced backup")
    args = parser.parse_args()

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    url = settings.effective_database_url
    workdir = BACKUP_DIR / f"tmp-{stamp}"
    workdir.mkdir()

    if url.startswith("sqlite"):
        source = url.replace("sqlite:///", "").replace("sqlite://", "")
        source_path = Path(source)
        if not source_path.exists():
            raise SystemExit(f"Database file not found: {source_path}")
        dump = workdir / "database.sqlite"
        backup_sqlite(str(source_path), dump)
        archive = BACKUP_DIR / f"whn-sqlite-{stamp}.zip"
        pattern = "whn-sqlite-*.zip"
    else:
        dump = workdir / "database.pgcustom"
        backup_postgres(dump)
        archive = BACKUP_DIR / f"whn-postgres-{stamp}.zip"
        pattern = "whn-postgres-*.zip"

    manifest = workdir / "manifest.txt"
    manifest.write_text(
        f"application: {settings.app_name}\n"
        f"environment: {settings.app_env}\n"
        f"timezone: {settings.site_timezone}\n"
        f"created_utc: {datetime.now(timezone.utc).isoformat()}\n"
        f"source: {'sqlite' if url.startswith('sqlite') else 'postgresql'}\n"
        "restore: see docs/DEPLOYMENT.md § Database backup and restore\n",
        encoding="utf-8",
    )

    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for file in workdir.iterdir():
            bundle.write(file, file.name)
    for file in workdir.iterdir():
        file.unlink()
    workdir.rmdir()

    print(f"Backup written: {archive} ({archive.stat().st_size / 1024:.0f} KB)")
    if args.verify and dump.suffix == ".sqlite" and not verify_sqlite(dump):
        print("WARNING: integrity check did not pass", file=sys.stderr)
    removed = prune(BACKUP_DIR, pattern, args.keep)
    if removed:
        print(f"Pruned {len(removed)} old archive(s)")


if __name__ == "__main__":
    main()
