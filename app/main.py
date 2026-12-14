import asyncio
import logging

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from app.config import settings
from app.db import engine
from app.services import init_db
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


async def main():
    await init_db(engine)

    bot = Bot(token=settings.bot_token)

    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    api_task = asyncio.create_task(run_api())

    try:
        logger.info("SOTW bot started")
        await dp.start_polling(bot)

    finally:
        logger.info("Stopping SOTW bot")

        api_task.cancel()

        try:
            await api_task
        except asyncio.CancelledError:
            pass

        await bot.session.close()
        await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
