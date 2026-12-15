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


_schedule_message_id: int | None = None


async def refresh_daily_delivery_schedule(bot):
    """Create or edit today's delivery schedule, keeping one message per process."""
    global _schedule_message_id
    try:
        today = datetime.now(ZoneInfo(settings.delivery_timezone)).date().isoformat()
        async with SessionLocal() as session:
            admin_rows = await session.scalars(select(AdminUser.telegram_user_id))
            admin_ids = settings.admins | set(admin_rows.all())
            stmt = (
                select(Order)
                .where(
                    Order.delivery_time == today,
                    Order.status.in_(["pending", "accepted"]),
                    Order.telegram_user_id.not_in(admin_ids) if admin_ids else True,
                )
                .order_by(Order.id.asc())
            )
            orders = (await session.scalars(stmt)).all()
            lines = [
                f"• Заказ #{o.id} — {o.customer_name}\\n"
                f"  {o.address} · {o.contact}\\n"
                f"  {delivery_window(today)} · {o.status}"
                for o in orders
            ]
        body = "\\n\\n".join(lines) if lines else "На сегодня доставок нет."
        text = f"📋 ГРАФИК ДОСТАВОК НА СЕГОДНЯ · {today}\\n\\n{body}"
        chat = await bot.get_chat(settings.admin_group_id)
        pinned = getattr(chat, "pinned_message", None)
        if pinned and (pinned.text or "").startswith(
            f"📋 ГРАФИК ДОСТАВОК НА СЕГОДНЯ · {today}"
        ):
            _schedule_message_id = pinned.message_id
        if _schedule_message_id is not None:
            try:
                await bot.edit_message_text(
                    chat_id=settings.admin_group_id,
                    message_id=_schedule_message_id,
                    text=text,
                )
                return
            except Exception:
                logger.info("Previous delivery schedule message is no longer editable; creating a new one")
                _schedule_message_id = None
        sent = await bot.send_message(settings.admin_group_id, text)
        _schedule_message_id = sent.message_id
        try:
            await bot.pin_chat_message(
                settings.admin_group_id, sent.message_id, disable_notification=True
            )
        except Exception:
            logger.exception("Could not pin daily delivery schedule")
    except Exception:
        logger.exception("Could not refresh daily delivery schedule")
