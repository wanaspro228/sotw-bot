import asyncio
import logging
from sqlalchemy import select

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from app.config import settings
from app.db import engine
from app.services import init_db
from app.db import SessionLocal
from app.bot.handlers import router


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)

logger = logging.getLogger(__name__)


async def run_api():
    config = uvicorn.Config(
        "app.api:app",
        host=settings.api_host,
        port=settings.api_port,
        log_level="info",
    )

    server = uvicorn.Server(config)
    await server.serve()


async def hourly_delivery_schedule(bot: Bot):
    from app.delivery_schedule import refresh_daily_delivery_schedule
    while True:
        await refresh_daily_delivery_schedule(bot)
        await asyncio.sleep(3600)


async def load_dynamic_admins():
    from app.bot.handlers import dynamic_admin_ids
    from app.models import AdminUser
    async with SessionLocal() as session:
        rows = await session.scalars(select(AdminUser.telegram_user_id))
        dynamic_admin_ids.update(rows.all())


async def main():
    await init_db(engine)
    await load_dynamic_admins()

    bot = Bot(token=settings.bot_token)

    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    api_task = asyncio.create_task(run_api())
    schedule_task = asyncio.create_task(hourly_delivery_schedule(bot))

    try:
        logger.info("SOTW bot started")
        await dp.start_polling(bot)

    finally:
        logger.info("Stopping SOTW bot")

        api_task.cancel()
        schedule_task.cancel()

        for task in (api_task, schedule_task):
            try:
                await task
            except asyncio.CancelledError:
                pass

        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
