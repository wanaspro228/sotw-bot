import logging
import shutil
from pathlib import Path

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

from app.config import settings

logger = logging.getLogger(__name__)


def _persistent_sqlite_url(database_url: str) -> str:
    """Keep SQLite data on Amvera's durable /data volume.

    Relative and non-persistent absolute SQLite paths are redirected to the
    mounted volume. An existing database is copied only when the destination
    does not exist, preserving data during the first upgrade and every restart.
    Outside Amvera, relative paths use ./data for local persistence.
    """
    url = make_url(database_url)
    if not url.drivername.startswith("sqlite") or not url.database or url.database == ":memory:":
        return database_url

    database_path = Path(url.database)
    amvera_mount = Path("/data")
    has_amvera_volume = amvera_mount.is_dir()

    if database_path.is_absolute():
        if not has_amvera_volume:
            return database_url
        try:
            database_path.relative_to(amvera_mount)
            return database_url
        except ValueError:
            # An absolute path outside /data may point to the ephemeral
            # container filesystem. Move it to the persistent volume.
            target = amvera_mount / database_path.name
    else:
        persistent_dir = amvera_mount if has_amvera_volume else Path("./data")
        target = persistent_dir / database_path

    target.parent.mkdir(parents=True, exist_ok=True)

    legacy_source = database_path
    if not legacy_source.is_absolute():
        legacy_source = Path.cwd() / legacy_source

    # Never overwrite the persistent copy on restart.
    if legacy_source.is_file() and legacy_source.resolve() != target.resolve() and not target.exists():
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
