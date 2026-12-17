"""Create verified, rotating SQLite backups on the persistent data volume."""
import asyncio
import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy.engine import make_url

from app.db import DATABASE_URL

logger = logging.getLogger(__name__)
BACKUP_INTERVAL_SECONDS = 24 * 60 * 60
BACKUP_RETENTION_DAYS = 30


def _create_sqlite_backup() -> tuple[str, int]:
    url = make_url(DATABASE_URL)
    if not url.drivername.startswith("sqlite") or not url.database or url.database == ":memory:":
        raise RuntimeError("Automatic file backup is configured for SQLite; current database is not a file-backed SQLite database")

    database_path = Path(url.database).resolve()
    if not database_path.is_file():
        raise FileNotFoundError(f"SQLite database file not found: {database_path}")

    backup_dir = database_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination = backup_dir / f"sotw-{stamp}.sqlite3"
    temporary = backup_dir / f".{destination.name}.tmp"

    source = sqlite3.connect(str(database_path), timeout=30)
    target = sqlite3.connect(str(temporary), timeout=30)
    try:
        source.backup(target)
        result = target.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            raise RuntimeError(f"SQLite backup integrity check failed: {result!r}")
        target.commit()
    finally:
        target.close()
        source.close()

    os.replace(temporary, destination)
    size = destination.stat().st_size

    cutoff = datetime.now(timezone.utc) - timedelta(days=BACKUP_RETENTION_DAYS)
    for old_file in backup_dir.glob("sotw-*.sqlite3"):
        try:
            if datetime.fromtimestamp(old_file.stat().st_mtime, timezone.utc) < cutoff:
                old_file.unlink()
        except OSError:
            logger.warning("Could not rotate old database backup %s", old_file, exc_info=True)

    return str(destination), size


async def create_database_backup() -> None:
    path, size = await asyncio.to_thread(_create_sqlite_backup)
    logger.info("Verified database backup created: %s (%d bytes)", path, size)


async def database_backup_loop() -> None:
    """Take an immediate snapshot, then keep one daily snapshot while running."""
    while True:
        try:
            await create_database_backup()
        except Exception:
            logger.exception("Automatic database backup failed; live database remains untouched")
        await asyncio.sleep(BACKUP_INTERVAL_SECONDS)
