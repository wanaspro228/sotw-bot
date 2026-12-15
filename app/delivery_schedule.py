import logging
from datetime import datetime, date
from zoneinfo import ZoneInfo

from sqlalchemy import select
from app.config import settings
from app.db import SessionLocal
from app.models import Order, AdminUser, DailySchedule

logger = logging.getLogger(__name__)


def delivery_window(day_text: str) -> str:
    try:
        day = date.fromisoformat(day_text)
    except (TypeError, ValueError):
        return "время уточняется"
    return "14:00–16:00" if day.weekday() >= 5 else "16:00–18:00"


async def refresh_daily_delivery_schedule(bot):
    """Update today's persisted schedule message instead of posting duplicates."""
    today = datetime.now(ZoneInfo(settings.delivery_timezone)).date().isoformat()
    try:
        async with SessionLocal() as session:
            admin_rows = await session.scalars(select(AdminUser.telegram_user_id))
            admin_ids = settings.admins | set(admin_rows.all())
            stmt = select(Order).where(
                Order.delivery_time == today,
                Order.status.in_(["pending", "accepted"]),
            )
            if admin_ids:
                stmt = stmt.where(Order.telegram_user_id.not_in(admin_ids))
            orders = (await session.scalars(stmt.order_by(Order.id.asc()))).all()
            lines = [
                f"• Заказ #{order.id} — {order.customer_name}\n"
                f"  {order.address} · {order.contact}\n"
                f"  {delivery_window(today)} · {order.status}"
                for order in orders
            ]
            body = "\n\n".join(lines) if lines else "На сегодня доставок нет."
            schedule_text = f"📋 ГРАФИК ДОСТАВОК НА СЕГОДНЯ · {today}\n\n{body}"

            record = await session.get(DailySchedule, today)
            if record is not None:
                try:
                    await bot.edit_message_text(
                        chat_id=settings.admin_group_id,
                        message_id=record.message_id,
                        text=schedule_text,
                    )
                    return
                except Exception as exc:
                    if "message is not modified" in str(exc).lower():
                        return
                    logger.warning("Could not edit saved daily schedule %s; replacing it", record.message_id, exc_info=True)
                    sent = await bot.send_message(settings.admin_group_id, schedule_text)
                    record.message_id = sent.message_id
                    await session.commit()
                    try:
                        await bot.pin_chat_message(settings.admin_group_id, sent.message_id, disable_notification=True)
                    except Exception:
                        logger.exception("Could not pin replacement daily schedule")
                    return

            sent = await bot.send_message(settings.admin_group_id, schedule_text)
            session.add(DailySchedule(delivery_date=today, message_id=sent.message_id))
            await session.commit()
            try:
                await bot.pin_chat_message(settings.admin_group_id, sent.message_id, disable_notification=True)
            except Exception:
                logger.exception("Could not pin daily delivery schedule")
    except Exception:
        logger.exception("Could not refresh daily delivery schedule")
