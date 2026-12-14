import asyncio
import threading
import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from app.config import settings
from app.db import engine
from app.services import init_db
from app.bot.handlers import router

async def run_api():
    config = uvicorn.Config("app.api:app", host=settings.api_host, port=settings.api_port, log_level="info")
    server = uvicorn.Server(config)
    await server.serve()

async def main():
    await init_db(engine)
    bot = Bot(token=settings.bot_token)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    api_task = asyncio.create_task(run_api())
    try:
        await dp.start_polling(bot)
    finally:
        api_task.cancel()
        await bot.session.close()
        await engine.dispose()

if __name__ == "__main__":
    asyncio.run(main())
