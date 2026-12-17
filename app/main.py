import asyncio
import logging
import json
from datetime import datetime
from zoneinfo import ZoneInfo
from sqlalchemy import select

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from app.config import settings
from app.db import engine
from app.backup import database_backup_loop
from app.services import init_db
from app.db import SessionLocal
from app.models import CompetitionState, DailyCompetitionReport, Order, TelegramUser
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


async def daily_competition_report(bot: Bot):
    """Send one leaderboard each day after 09:00 in the delivery timezone."""
    tz = ZoneInfo(settings.delivery_timezone)
    while True:
        now = datetime.now(tz)
        if now.hour >= 9:
            report_date = now.date().isoformat()
            async with SessionLocal() as session:
                existing = await session.get(DailyCompetitionReport, report_date)
                competition = await session.get(CompetitionState, 1)
                competition_finished = competition is not None and datetime.utcnow() >= competition.ends_at
                if existing is None and competition is not None and not competition_finished:
                    orders = (await session.scalars(select(Order).where(
                        Order.status == "closed",
                        Order.created_at >= competition.started_at,
                        Order.created_at < competition.ends_at,
                    ))).all()
                    scores = {}
                    for order in orders:
                        try:
                            parsed = json.loads(order.items_json)
                            positions = sum(
                                max(0, int(item.get("quantity", 1) or 0))
                                for item in parsed
                                if isinstance(item, dict)
                            ) if isinstance(parsed, list) else 0
                        except (TypeError, ValueError, json.JSONDecodeError):
                            positions = 0
                        if positions:
                            entry = scores.setdefault(order.telegram_user_id, {"toys": 0, "orders": 0})
                            entry["toys"] += positions
                            entry["orders"] += 1
                    users = {}
                    if scores:
                        rows = await session.scalars(select(TelegramUser).where(
                            TelegramUser.telegram_user_id.in_(list(scores))
                        ))
                        users = {u.telegram_user_id: u for u in rows.all()}
                    ranking = sorted(scores.items(), key=lambda pair: (-pair[1]["toys"], pair[0]))
                    lines = []
                    for rank, (user_id, stats) in enumerate(ranking, 1):
                        toys = stats["toys"]
                        orders_count = stats["orders"]
                        user = users.get(user_id)
                        label = (f"@{user.username}" if user and user.username else
                                 " ".join(x for x in [user.first_name, user.last_name] if x) if user else f"ID {user_id}")
                        word = "игрушка" if toys % 10 == 1 and toys % 100 != 11 else "игрушки" if toys % 10 in (2, 3, 4) and toys % 100 not in (12, 13, 14) else "игрушек"
                        order_word = "заказ" if orders_count % 10 == 1 and orders_count % 100 != 11 else "заказа" if orders_count % 10 in (2, 3, 4) and orders_count % 100 not in (12, 13, 14) else "заказов"
                        lines.append(f"{rank}. {label} — {orders_count} {order_word} · 🎄 {toys} {word}")
                    body = "\n".join(lines) if lines else "Пока нет участников с успешно завершёнными заказами."
                    report = (
                        f"🎄 НОВОГОДНИЙ РЕЙТИНГ · {report_date}\n\n{body}\n\n"
                        "Только успешно завершённые заказы. Каждая единица товара = 1 игрушка. "
                        "Финиш конкурса — 1 января 2027 года."
                    )
                    try:
                        sent = await bot.send_message(settings.admin_group_id, report)
                        session.add(DailyCompetitionReport(report_date=report_date, message_id=sent.message_id))
                        await session.commit()
                    except Exception:
                        logger.exception("Could not send daily competition report")
        await asyncio.sleep(1800)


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
    contest_task = asyncio.create_task(daily_competition_report(bot))
    backup_task = asyncio.create_task(database_backup_loop())

    try:
        logger.info("SOTW bot started")
        await dp.start_polling(bot)

    finally:
        logger.info("Stopping SOTW bot")

        api_task.cancel()
        schedule_task.cancel()
        contest_task.cancel()
        backup_task.cancel()

        for task in (api_task, schedule_task, contest_task, backup_task):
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
