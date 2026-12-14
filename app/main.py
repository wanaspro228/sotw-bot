import asyncio
import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from app.config import settings
from app.db import engine
from app.services import init_db
from app.db import SessionLocal
from app.models import Order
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


def _delivery_window(day_text: str) -> str:
    from datetime import date
    try:
        day = date.fromisoformat(day_text)
    except (TypeError, ValueError):
        return 'время уточняется'
    return '14:00–16:00' if day.weekday() >= 5 else '16:00–18:00'

async def daily_delivery_schedule(bot: Bot):
    timezone = ZoneInfo(settings.delivery_timezone)
    send_at = time(hour=settings.delivery_schedule_hour, minute=0)
    while True:
        now = datetime.now(timezone)
        target = datetime.combine(now.date(), send_at, tzinfo=timezone)
        if target <= now:
            target += timedelta(days=1)
        await asyncio.sleep(max(1, (target - now).total_seconds()))
        today = datetime.now(timezone).date().isoformat()
        async with SessionLocal() as session:
            stmt = select(Order).where(Order.delivery_time == today, Order.status.in_(['pending', 'accepted'])).order_by(Order.id.asc())
            orders = (await session.scalars(stmt)).all()
            lines = [f'• Заказ #{o.id} — {o.customer_name}\n  {o.address} · {o.contact}\n  {_delivery_window(today)} · {o.status}' for o in orders]
            body = '\n'.join(lines) if lines else 'На сегодня доставок нет.'
            text = f'📋 ГРАФИК ДОСТАВОК НА СЕГОДНЯ · {today}\n\n{body}'
        try:
            sent = await bot.send_message(settings.admin_group_id, text)
            try:
                await bot.pin_chat_message(settings.admin_group_id, sent.message_id, disable_notification=True)
            except Exception:
                logger.exception('Could not pin daily delivery schedule')
        except Exception:
            logger.exception('Could not send daily delivery schedule')

async def main():
    await init_db(engine)

    bot = Bot(token=settings.bot_token)

    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    api_task = asyncio.create_task(run_api())
    schedule_task = asyncio.create_task(daily_delivery_schedule(bot))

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
