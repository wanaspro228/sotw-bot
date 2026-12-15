import logging
import shutil
from pathlib import Path

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

from app.config import settings

logger = logging.getLogger(__name__)


def _persistent_sqlite_url(database_url: str) -> str:
    """Move relative SQLite databases into Amvera's persistent volume.

    Amvera mounts its durable volume at /data. Outside Amvera, use ./data.
    Existing relative databases are copied once so an upgrade does not start
    with an empty catalog when the old file is still present.
    """
    url = make_url(database_url)
    if not url.drivername.startswith("sqlite") or not url.database or url.database == ":memory:":
        return database_url

    database_path = Path(url.database)
    if database_path.is_absolute():
        return database_url

    persistent_dir = Path("/data") if Path("/data").is_dir() else Path("./data")
    persistent_dir.mkdir(parents=True, exist_ok=True)
    target = persistent_dir / database_path
    target.parent.mkdir(parents=True, exist_ok=True)

    legacy_source = database_path
    if legacy_source.exists() and legacy_source.resolve() != target.resolve() and not target.exists():
        shutil.copy2(legacy_source, target)
        logger.info("Copied existing SQLite database from %s to persistent storage %s", legacy_source, target)

    return url.set(database=str(target.resolve())).render_as_string(hide_password=False)


DATABASE_URL = _persistent_sqlite_url(settings.database_url)
logger.info("Database configured with persistent storage (dialect=%s)", make_url(DATABASE_URL).get_backend_name())

engine = create_async_engine(DATABASE_URL, echo=False)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_session():
    async with SessionLocal() as session:
        yield session
