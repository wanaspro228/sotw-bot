import asyncio
import json
import logging
import re
from urllib.parse import urlparse

from aiogram import Router, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup,
    InlineKeyboardButton, WebAppInfo,
)
from sqlalchemy import select, func

from app.config import settings
from app.db import SessionLocal
from app.models import Product, Order, PromoCode, Category, Brand, TelegramUser, AdminUser, GroupWishItem
from app.schemas import OrderPayload
from app.services import create_order
from app.delivery_schedule import refresh_daily_delivery_schedule
from app.bot.states import AddProduct, EditProduct, Support, PromoAdmin, CategoryAdmin, CategoryProductAdd, CourierMessage, CourierReschedule, AdminManagement, Broadcast, PersonalPromoAdmin, BrandAdmin

router = Router()
logger = logging.getLogger(__name__)
dynamic_admin_ids: set[int] = set()


def is_admin(user_id: int) -> bool:
    return user_id in (settings.admins | dynamic_admin_ids)


def shop_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Открыть каталог", web_app=WebAppInfo(url=settings.webapp_url))
    ]])


def welcome_text(user) -> str:
    name = user.first_name or user.username or "друг"
    return (
        f"Привет, {name}! 👋\n"
        "Добро пожаловать в Smoke on the Water!\n\n"
        "Выберите товары в каталоге, добавьте их в корзину и оформите заказ. "
        "Статус заказа можно посмотреть в разделе «Мои заказы». 18+\n\n"
        "🆘 /help — связаться с поддержкой."
    )


async def register_telegram_user(user):
    async with SessionLocal() as session:
        record = await session.get(TelegramUser, user.id)
        if record is None:
            record = TelegramUser(telegram_user_id=user.id)
            session.add(record)
        record.username = user.username
        record.first_name = user.first_name
        record.last_name = user.last_name
        admin_record = await session.get(AdminUser, user.id)
        if admin_record is not None:
            admin_record.username = user.username
        await session.commit()


@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await register_telegram_user(message.from_user)
    await state.clear()
    # Keep /start lightweight and reliable: no remote image fetch.
    await message.answer(welcome_text(message.from_user), reply_markup=shop_keyboard())


@router.message(Command("help"))
async def help_command(message: Message, state: FSMContext):
    await register_telegram_user(message.from_user)
    await state.set_state(Support.waiting_question)
    await message.answer(
        "🆘 Поддержка Smoke on the Water\n\n"
        "Напишите вопрос следующим сообщением — он будет передан администраторам.\n"
        "Чтобы открыть магазин, используйте /start."
    )


async def send_to_admins(message: Message, heading: str):
    user = message.from_user
    username = f"@{user.username}" if user.username else "без username"
    text = f"{heading}\nID пользователя: {user.id}\n{username}\n\n{message.text or message.caption or ''}"
    await message.bot.send_message(settings.admin_group_id, text)


@router.message(Support.waiting_question, F.text)
async def support_question(message: Message, state: FSMContext):
    await send_to_admins(message, "🆘 Новый вопрос")
    await state.clear()
    await message.answer("Ваш вопрос передан поддержке.")


@router.message(F.web_app_data)
async def webapp_order(message: Message):
    try:
        raw = json.loads(message.web_app_data.data)
        payload = OrderPayload.model_validate(raw)
        async with SessionLocal() as session:
            order, items = await create_order(session, message.from_user, payload)
        lines = "\n".join(f"• {item['name']} × {item['quantity']} — {item['price'] * item['quantity']} ₽" for item in items)
        sender_username = f"@{message.from_user.username}" if message.from_user.username else "не указан"
        text = (
            f"🛒 Заказ #{order.id}\nКлиент: {order.customer_name}\n"
            f"Отправитель: {message.from_user.full_name}\nUsername: {sender_username}\n"
            f"Telegram ID: {order.telegram_user_id}\nКонтакт: {order.contact}\n"
            f"Адрес: {order.address}\nЖелаемая дата: {order.delivery_time}\n\n"
            f"{lines}\n\nСумма: {order.subtotal} ₽\n"
            f"Промокод: {order.promo_code or 'не использован'}\n"
            f"Скидка: {order.discount_amount} ₽\nИтого: {order.total} ₽\nСтатус: ожидает подтверждения"
        )
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Принять", callback_data=f"order:accept:{order.id}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"order:reject:{order.id}"),
        ]])
        await message.bot.send_message(settings.admin_group_id, text, reply_markup=keyboard)
        await message.answer("Заказ отправлен. Ожидайте подтверждения.")
    except Exception:
        logger.exception("Order processing failed")
        await message.answer("Не удалось оформить заказ. Проверьте данные и попробуйте снова.")


@router.callback_query(F.data.startswith("order:"))
async def order_status(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    try:
        _, action, order_id_raw = callback.data.split(":", 2)
        if action not in {"accept", "reject", "delivered"} or not order_id_raw.isdigit():
            raise ValueError
    except ValueError:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    async with SessionLocal() as session:
        order = await session.get(Order, int(order_id_raw))
        if order is None:
            await callback.answer("Заказ не найден", show_alert=True)
            return
        allowed = {"accept": order.status == "pending", "reject": order.status == "pending", "delivered": order.status == "accepted"}
        if not allowed[action]:
            await callback.answer("Это действие уже недоступно", show_alert=True)
            return
        order.status = {"accept": "accepted", "reject": "rejected", "delivered": "closed"}[action]
        await session.commit()
        user_id = order.telegram_user_id
        new_status = order.status
    if action == "accept":
        customer_message = f"✅ Заказ #{order_id_raw} принят. Ожидайте доставку."
        next_keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🚚 Доставлено", callback_data=f"order:delivered:{order_id_raw}")],
            [
                InlineKeyboardButton(text="✉️ Написать клиенту", callback_data=f"courier:message:{order_id_raw}"),
                InlineKeyboardButton(text="📅 Перенести", callback_data=f"courier:reschedule:{order_id_raw}"),
            ],
        ])
    elif action == "reject":
        customer_message, next_keyboard = f"❌ Заказ #{order_id_raw} отклонён.", None
    else:
        customer_message, next_keyboard = f"📦 Заказ #{order_id_raw} доставлен и закрыт.", None
    try:
        await callback.bot.send_message(user_id, customer_message)
    except Exception:
        logger.exception("Could not notify customer for order %s", order_id_raw)
    if callback.message:
        current_text = callback.message.text or callback.message.caption or ""
        labels = {"accepted": "✅ Принят", "rejected": "❌ Отклонён", "closed": "📦 Закрыт"}
        updated_text = re.sub(r"Статус:.*", f"Статус: {labels[new_status]}", current_text)
        try:
            if callback.message.text is not None:
                await callback.message.edit_text(updated_text, reply_markup=next_keyboard)
            else:
                await callback.message.edit_caption(caption=updated_text, reply_markup=next_keyboard)
        except Exception:
            logger.exception("Could not update order message #%s in admin group", order_id_raw)
    await refresh_daily_delivery_schedule(callback.bot)
    await callback.answer("Заказ закрыт" if new_status == "closed" else "Статус обновлён")




# --- Admin order history and manual status management ---
ORDER_STATUS_LABELS = {
    "pending": "⏳ Ожидает подтверждения",
    "accepted": "✅ Принят",
    "rejected": "❌ Отклонён",
    "closed": "🎉 Успешно",
}


async def show_admin_orders(callback: CallbackQuery, page: int = 0):
    page = max(0, page)
    page_size = 8
    async with SessionLocal() as session:
        total = await session.scalar(select(func.count(Order.id))) or 0
        orders = (await session.scalars(
            select(Order).order_by(Order.created_at.desc(), Order.id.desc())
            .offset(page * page_size).limit(page_size)
        )).all()
        rows = [[InlineKeyboardButton(
            text=f"#{order.id} · {order.customer_name[:22]} · {ORDER_STATUS_LABELS.get(order.status, order.status)}",
            callback_data=f"admin:order:{order.id}",
        )] for order in orders]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="← Новее", callback_data=f"admin:orders:page:{page-1}"))
    if (page + 1) * page_size < total:
        nav.append(InlineKeyboardButton(text="Старее →", callback_data=f"admin:orders:page:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="⬅️ В админ-панель", callback_data="admin:back")])
    if callback.message:
        await callback.message.edit_text(
            f"📦 Заказы · всего: {total}\nВыберите заказ, чтобы изменить его статус:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
    await callback.answer()


async def show_admin_order(callback: CallbackQuery, order_id: int):
    async with SessionLocal() as session:
        order = await session.get(Order, order_id)
        if order is None:
            await callback.answer("Заказ не найден", show_alert=True)
            return
        try:
            items = json.loads(order.items_json)
            if not isinstance(items, list):
                items = []
        except (TypeError, json.JSONDecodeError):
            items = []
        item_lines = [f"• {item.get('name', 'Товар')} × {int(item.get('quantity', 0) or 0)}" for item in items]
        created = order.created_at.strftime("%d.%m.%Y %H:%M") if order.created_at else "—"
        body = (
            f"📦 Заказ #{order.id}\nКлиент: {order.customer_name}\n"
            f"Telegram ID: {order.telegram_user_id}\nСоздан: {created}\n"
            f"Статус: {ORDER_STATUS_LABELS.get(order.status, order.status)}\n"
            f"Позиции:\n" + ("\n".join(item_lines) if item_lines else "—") +
            f"\nСумма: {order.total}"
        )
        rows = [[InlineKeyboardButton(
            text=("✓ " if order.status == status else "") + ORDER_STATUS_LABELS[status],
            callback_data=f"admin:orderstatus:{order.id}:{status}",
        )] for status in ("pending", "accepted", "rejected", "closed")]
        rows.append([InlineKeyboardButton(text="← К списку заказов", callback_data="admin:orders")])
    if callback.message:
        await callback.message.edit_text(body, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data == "admin:orders")
async def admin_orders_open(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    await show_admin_orders(callback, 0)


@router.callback_query(F.data.startswith("admin:orders:page:"))
async def admin_orders_page(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    raw = callback.data.rsplit(":", 1)[-1]
    if not raw.isdigit():
        await callback.answer("Некорректная страница", show_alert=True)
        return
    await show_admin_orders(callback, int(raw))


@router.callback_query(F.data.startswith("admin:order:"))
async def admin_order_open(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    raw = callback.data.rsplit(":", 1)[-1]
    if not raw.isdigit():
        await callback.answer("Некорректный ID", show_alert=True)
        return
    await show_admin_order(callback, int(raw))


@router.callback_query(F.data.startswith("admin:orderstatus:"))
async def admin_order_set_status(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    try:
        _, _, order_id_raw, new_status = callback.data.split(":", 3)
        order_id = int(order_id_raw)
        if new_status not in ORDER_STATUS_LABELS:
            raise ValueError
    except (ValueError, TypeError):
        await callback.answer("Некорректный статус", show_alert=True)
        return
    async with SessionLocal() as session:
        order = await session.get(Order, order_id)
        if order is None:
            await callback.answer("Заказ не найден", show_alert=True)
            return
        old_status = order.status
        order.status = new_status
        user_id = order.telegram_user_id
        await session.commit()
    if old_status != new_status:
        customer_text = {
            "pending": f"⏳ Статус заказа #{order_id} изменён: ожидает подтверждения.",
            "accepted": f"✅ Заказ #{order_id} принят.",
            "rejected": f"❌ Заказ #{order_id} отклонён.",
            "closed": f"🎉 Заказ #{order_id} успешно завершён. Спасибо за покупку!",
        }[new_status]
        try:
            await callback.bot.send_message(user_id, customer_text)
        except Exception:
            logger.info("Could not notify customer %s about manual order status change", user_id)
    await refresh_daily_delivery_schedule(callback.bot)
    await show_admin_order(callback, order_id)



# --- Courier tools and delivery rescheduling ---
def _delivery_window(day_text: str) -> str:
    from datetime import date
    try:
        day = date.fromisoformat(day_text)
    except (TypeError, ValueError):
        return "время согласуется отдельно"
    return "14:00–16:00" if day.weekday() >= 5 else "16:00–18:00"


@router.callback_query(F.data.startswith("courier:message:"))
async def courier_message_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    order_id = callback.data.rsplit(":", 1)[-1]
    if not order_id.isdigit():
        await callback.answer("Некорректный заказ", show_alert=True)
        return
    await state.set_state(CourierMessage.waiting_text)
    await state.update_data(courier_order_id=int(order_id))
    await callback.answer()
    await callback.message.answer(f"✉️ Напишите сообщение клиенту по заказу #{order_id}. Оно уйдёт в личные сообщения с подписью «Сообщение от курьера».")


@router.message(CourierMessage.waiting_text, F.text)
async def courier_message_send(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
    data = await state.get_data()
    async with SessionLocal() as session:
        order = await session.get(Order, data.get("courier_order_id"))
        user_id = order.telegram_user_id if order else None
    if not user_id:
        await state.clear()
        await message.answer("Заказ не найден.")
        return
    try:
        await message.bot.send_message(user_id, f"🚚 Сообщение от курьера по заказу #{data['courier_order_id']}:\n\n{message.text}")
        await message.answer("✅ Сообщение от курьера отправлено клиенту.")
    except Exception:
        logger.exception("Courier message failed for order %s", data["courier_order_id"])
        await message.answer("Не удалось отправить сообщение. Проверьте, что клиент запускал бота.")
    await state.clear()


@router.callback_query(F.data.startswith("courier:reschedule:"))
async def courier_reschedule_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    order_id = callback.data.rsplit(":", 1)[-1]
    if not order_id.isdigit():
        await callback.answer("Некорректный заказ", show_alert=True)
        return
    await state.set_state(CourierReschedule.waiting_date)
    await state.update_data(courier_order_id=int(order_id))
    await callback.answer()
    await callback.message.answer(f"📅 Отправьте новую дату доставки для заказа #{order_id} в формате ГГГГ-ММ-ДД.")


@router.message(CourierReschedule.waiting_date, F.text)
async def courier_reschedule_save(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
    from datetime import date
    raw = message.text.strip()
    try:
        selected = date.fromisoformat(raw)
        if selected < date.today():
            raise ValueError
    except ValueError:
        await message.answer("Введите сегодняшнюю или будущую дату в формате ГГГГ-ММ-ДД.")
        return
    data = await state.get_data()
    async with SessionLocal() as session:
        order = await session.get(Order, data.get("courier_order_id"))
        if order is None or order.status not in {"pending", "accepted"}:
            await state.clear()
            await message.answer("Заказ не найден или уже закрыт.")
            return
        order.delivery_time = raw
        order.reschedule_requested_date = None
        user_id = order.telegram_user_id
        order_id = order.id
        await session.commit()
    await refresh_daily_delivery_schedule(message.bot)
    await message.bot.send_message(user_id, f"📅 Курьер перенёс доставку заказа #{order_id} на {raw}. Ориентировочное время: {_delivery_window(raw)}.")
    await message.answer(f"✅ Доставка заказа #{order_id} перенесена на {raw} ({_delivery_window(raw)}).")
    await state.clear()


@router.callback_query(F.data.startswith("reschedule:"))
async def customer_reschedule_decision(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    try:
        _, action, raw_id = callback.data.split(":", 2)
        order_id = int(raw_id)
    except (ValueError, TypeError):
        await callback.answer("Некорректный запрос", show_alert=True)
        return
    async with SessionLocal() as session:
        order = await session.get(Order, order_id)
        if order is None or not order.reschedule_requested_date:
            await callback.answer("Запрос уже обработан", show_alert=True)
            return
        proposed = order.reschedule_requested_date
        if action == "approve":
            order.delivery_time = proposed
            order.reschedule_requested_date = None
            status_text = f"✅ Перенос подтверждён: {proposed} ({_delivery_window(proposed)})."
        elif action == "reject":
            order.reschedule_requested_date = None
            status_text = "❌ Запрос на перенос доставки отклонён. Оставлена прежняя дата."
        else:
            await callback.answer("Неизвестное действие", show_alert=True)
            return
        user_id = order.telegram_user_id
        await session.commit()
    await refresh_daily_delivery_schedule(callback.bot)
    await callback.bot.send_message(user_id, f"📦 Заказ #{order_id}. {status_text}")
    if callback.message:
        await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Запрос обработан")


# --- Promo code administration ---
@router.callback_query(F.data == "promo:list")
async def promo_list(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    async with SessionLocal() as session:
        promos = (await session.scalars(select(PromoCode).order_by(PromoCode.id.desc()))).all()
        rows = [[InlineKeyboardButton(
            text=f"{p.code} · -{p.discount_percent}% · {p.uses}/{p.max_uses if p.max_uses is not None else '∞'}" + (f" · ID {p.assigned_user_id}" if p.assigned_user_id else " · общий"),
            callback_data=f"promo:toggle:{p.id}"
        )] for p in promos]
    rows.append([InlineKeyboardButton(text="➕ Создать общий промокод", callback_data="promo:add")])
    rows.append([InlineKeyboardButton(text="👤 Создать личный промокод", callback_data="promo:personal:add")])
    rows.append([InlineKeyboardButton(text="⬅️ В админ-панель", callback_data="admin:back")])
    await callback.message.edit_text("🎟 Промокоды. Нажмите на код, чтобы включить/отключить его:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()

@router.callback_query(F.data == "admin:back")
async def admin_back(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    await callback.message.edit_text("🛠 Панель управления Smoke on the Water", reply_markup=admin_menu())
    await callback.answer()

@router.callback_query(F.data == "promo:add")
async def promo_add(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    await state.set_state(PromoAdmin.code)
    await callback.answer()
    await callback.message.answer("Введите код промокода (латиница/цифры, до 32 символов):")

@router.callback_query(F.data.startswith("promo:toggle:"))
async def promo_toggle(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    raw = callback.data.rsplit(":", 1)[-1]
    if not raw.isdigit():
        await callback.answer("Некорректный ID", show_alert=True); return
    async with SessionLocal() as session:
        promo = await session.get(PromoCode, int(raw))
        if promo is None:
            await callback.answer("Промокод не найден", show_alert=True); return
        promo.active = not promo.active
        await session.commit()
        status = "включён" if promo.active else "отключён"
    await callback.answer(f"Промокод {status}")
    await promo_list_refresh(callback)

async def promo_list_refresh(callback: CallbackQuery):
    async with SessionLocal() as session:
        promos = (await session.scalars(select(PromoCode).order_by(PromoCode.id.desc()))).all()
        rows = [[InlineKeyboardButton(text=f"{p.code} · -{p.discount_percent}% · {'активен' if p.active else 'выключен'} · {p.uses}/{p.max_uses if p.max_uses is not None else '∞'}" + (f" · ID {p.assigned_user_id}" if p.assigned_user_id else " · общий"), callback_data=f"promo:toggle:{p.id}")] for p in promos]
    rows.append([InlineKeyboardButton(text="➕ Создать общий промокод", callback_data="promo:add")])
    rows.append([InlineKeyboardButton(text="👤 Создать личный промокод", callback_data="promo:personal:add")])
    rows.append([InlineKeyboardButton(text="⬅️ В админ-панель", callback_data="admin:back")])
    if callback.message:
        await callback.message.edit_text("🎟 Промокоды. Нажмите на код, чтобы включить/отключить его:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

@router.message(PromoAdmin.code, F.text)
async def promo_code_input(message: Message, state: FSMContext):
    code = message.text.strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{3,32}", code):
        await message.answer("Код: от 3 до 32 символов, только латиница, цифры, _ или -."); return
    async with SessionLocal() as session:
        exists = await session.scalar(select(PromoCode.id).where(PromoCode.code == code))
    if exists:
        await message.answer("Такой промокод уже существует. Введите другой:"); return
    await state.update_data(code=code)
    await state.set_state(PromoAdmin.discount)
    await message.answer("Укажите скидку в процентах (1–90):")

@router.message(PromoAdmin.discount, F.text)
async def promo_discount_input(message: Message, state: FSMContext):
    raw = message.text.strip()
    if not raw.isdigit() or not 1 <= int(raw) <= 90:
        await message.answer("Введите целое число от 1 до 90."); return
    await state.update_data(discount=int(raw))
    await state.set_state(PromoAdmin.limit)
    await message.answer("Лимит использований: целое число или 0 — без ограничений.")

@router.message(PromoAdmin.limit, F.text)
async def promo_limit_input(message: Message, state: FSMContext):
    raw = message.text.strip()
    if not raw.isdigit() or int(raw) > 1000000:
        await message.answer("Введите число от 0 до 1000000."); return
    data = await state.get_data()
    async with SessionLocal() as session:
        session.add(PromoCode(code=data["code"], discount_percent=data["discount"], max_uses=int(raw) or None, uses=0, active=True))
        await session.commit()
    await state.clear()
    await message.answer(f"✅ Промокод {data['code']} создан: скидка {data['discount']}%, лимит {'без ограничений' if int(raw) == 0 else raw}.", reply_markup=admin_menu())




@router.callback_query(F.data == "promo:personal:add")
async def personal_promo_add(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    await state.set_state(PersonalPromoAdmin.code)
    await callback.answer()
    await callback.message.answer("Введите личный код (латиница/цифры, 3–32 символа):")


@router.message(PersonalPromoAdmin.code, F.text)
async def personal_promo_code(message: Message, state: FSMContext):
    code = message.text.strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{3,32}", code):
        await message.answer("Код: от 3 до 32 символов, только латиница, цифры, _ или -.")
        return
    async with SessionLocal() as session:
        exists = await session.scalar(select(PromoCode.id).where(PromoCode.code == code))
    if exists:
        await message.answer("Такой промокод уже существует. Введите другой:")
        return
    await state.update_data(code=code)
    await state.set_state(PersonalPromoAdmin.discount)
    await message.answer("Укажите скидку в процентах (1–90):")


@router.message(PersonalPromoAdmin.discount, F.text)
async def personal_promo_discount(message: Message, state: FSMContext):
    raw = message.text.strip()
    if not raw.isdigit() or not 1 <= int(raw) <= 90:
        await message.answer("Введите целое число от 1 до 90.")
        return
    await state.update_data(discount=int(raw))
    await state.set_state(PersonalPromoAdmin.limit)
    await message.answer("Лимит применений этим пользователем: число или 0 — без ограничений.")


@router.message(PersonalPromoAdmin.limit, F.text)
async def personal_promo_limit(message: Message, state: FSMContext):
    raw = message.text.strip()
    if not raw.isdigit() or int(raw) > 1000000:
        await message.answer("Введите число от 0 до 1000000.")
        return
    await state.update_data(limit=int(raw))
    await state.set_state(PersonalPromoAdmin.user)
    await message.answer("Кому выдать промокод? Отправьте Telegram ID или @username. Пользователь должен хотя бы раз запустить бота через /start.")


@router.message(PersonalPromoAdmin.user, F.text)
async def personal_promo_assign(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
    raw = message.text.strip()
    async with SessionLocal() as session:
        if raw.isdigit():
            recipient = await session.get(TelegramUser, int(raw))
        else:
            username = raw.removeprefix("@").strip().lower()
            recipient = await session.scalar(select(TelegramUser).where(func.lower(TelegramUser.username) == username))
        if recipient is None:
            await message.answer("Пользователь не найден. Попросите его открыть бота и отправить /start, затем повторите.")
            return
        data = await state.get_data()
        session.add(PromoCode(
            code=data["code"], discount_percent=data["discount"],
            max_uses=data["limit"] or None, uses=0, active=True,
            assigned_user_id=recipient.telegram_user_id,
        ))
        await session.commit()
        recipient_id = recipient.telegram_user_id
        recipient_name = f"@{recipient.username}" if recipient.username else str(recipient_id)
    await state.clear()
    try:
        await message.bot.send_message(
            recipient_id,
            f"🎁 Вам выдан личный промокод: {data['code']}\n"
            f"Скидка: {data['discount']}%\n"
            f"Лимит использований: {data['limit'] or 'без ограничений'}\n"
            "Введите его в корзине магазина."
        )
        delivery_note = "Пользователю отправлено личное сообщение."
    except Exception:
        delivery_note = "Не удалось написать пользователю в личку — он сможет применить код, когда откроет бота."
        logger.info("Could not deliver personal promo %s to Telegram user %s", data["code"], recipient_id, exc_info=True)
    await message.answer(
        f"✅ Личный промокод {data['code']} создан для {recipient_name}. "
        f"Скидка {data['discount']}%, лимит: {data['limit'] or 'без ограничений'}.\n{delivery_note}",
        reply_markup=admin_menu(),
    )


# --- Admin product management ---
def admin_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📣 РАССЫЛКА", callback_data="broadcast:start")],
        [InlineKeyboardButton(text="➕ Добавить товар", callback_data="admin:add")],
        [InlineKeyboardButton(text="📦 Список товаров / изменить", callback_data="admin:list")],
        [InlineKeyboardButton(text="🎟 Промокоды", callback_data="promo:list")],
        [InlineKeyboardButton(text="👥 Администраторы", callback_data="admins:list")],
    ])


async def show_admin_products(target: Message | CallbackQuery):
    async with SessionLocal() as session:
        products = (await session.scalars(select(Product).order_by(Product.id.desc()))).all()
        rows = [[InlineKeyboardButton(text=f"✏️ #{p.id} {p.name[:35]} · {p.price} ₽", callback_data=f"admin:product:{p.id}") ] for p in products]
    rows.append([InlineKeyboardButton(text="➕ Добавить товар", callback_data="admin:add")])
    markup = InlineKeyboardMarkup(inline_keyboard=rows)
    text = "📦 Товары каталога. Выберите товар для изменения:" if products else "Каталог пока пуст. Добавьте первый товар."
    if isinstance(target, CallbackQuery):
        if target.message:
            await target.message.edit_text(text, reply_markup=markup)
        await target.answer()
    else:
        await target.answer(text, reply_markup=markup)


@router.message(Command("admin"))
async def admin_command(message: Message, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Команда доступна только администраторам.")
        return
    await message.answer("🛠 Панель управления Smoke on the Water", reply_markup=admin_menu())


@router.callback_query(F.data == "admin:list")
async def admin_list_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    await show_admin_products(callback)


@router.callback_query(F.data == "admin:add")
async def admin_add_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    await state.set_state(AddProduct.name)
    await callback.answer()
    if callback.message: await callback.message.answer("Введите название нового товара:")


@router.callback_query(F.data.startswith("admin:product:"))
async def admin_product_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    raw_id = callback.data.rsplit(":", 1)[-1]
    if not raw_id.isdigit():
        await callback.answer("Некорректный ID", show_alert=True); return
    async with SessionLocal() as session:
        product = await session.get(Product, int(raw_id))
        if product is None:
            await callback.answer("Товар не найден", show_alert=True); return
        category = await session.scalar(select(Category).where(Category.key == product.category))
        title = f"📦 {product.name}\nКатегория: {category.name if category else product.category}\nБренд: {product.description or 'не задан'}\nЦена: {product.price} ₽\nКартинка: {'фото загружено' if product.image_file_id else product.image_url or 'не задана'}"
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Название", callback_data=f"admin:edit:{raw_id}:name"), InlineKeyboardButton(text="Цена", callback_data=f"admin:edit:{raw_id}:price")],
        [InlineKeyboardButton(text="Бренд", callback_data=f"admin:edit:{raw_id}:description"), InlineKeyboardButton(text="Описание", callback_data=f"admin:edit:{raw_id}:details")],
        [InlineKeyboardButton(text="Картинка", callback_data=f"admin:edit:{raw_id}:image_url"), InlineKeyboardButton(text="Категория", callback_data=f"admin:edit:{raw_id}:category")],
        [InlineKeyboardButton(text="🗑 Удалить", callback_data=f"admin:delete:{raw_id}")],
        [InlineKeyboardButton(text="⬅️ К списку", callback_data="admin:list")],
    ])
    await callback.message.edit_text(title, reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("admin:edit:"))
async def admin_edit_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    parts = callback.data.split(":")
    if len(parts) != 4 or not parts[2].isdigit() or parts[3] not in {"name", "price", "image_url", "category", "description", "details"}:
        await callback.answer("Некорректное действие", show_alert=True); return
    product_id, field = int(parts[2]), parts[3]
    async with SessionLocal() as session:
        product = await session.get(Product, product_id)
        if product is None:
            await callback.answer("Товар не найден", show_alert=True); return
    await state.set_state(EditProduct.value)
    await state.update_data(product_id=product_id, field=field)
    prompts = {
        "name": "Отправьте новое название товара:",
        "price": "Отправьте новую цену целым числом в рублях:",
        "image_url": "Отправьте фотографию товара как фото (не файлом). Чтобы убрать картинку, отправьте -.",
        "category": "Отправьте ключ категории (или её название). Список категорий доступен в разделе «Управление категориями».",
        "description": "Выберите бренд товара:",
        "details": "Отправьте полное описание товара (до 4000 символов). Для пустого описания отправьте дефис -:",
    }
    await callback.answer()
    if callback.message:
        if field == "image_url":
            prompts[field] = "Отправьте изображение как документ PNG или WebP — так прозрачный фон сохранится. Обычная отправка как фото превращает его в JPEG. Чтобы убрать картинку, отправьте -."
        if field == "description":
            async with SessionLocal() as session:
                brands = (await session.scalars(select(Brand).order_by(Brand.name))).all()
            await callback.message.answer(prompts[field], reply_markup=_brand_keyboard(brands, f"brand:edit:{product_id}:"))
        else:
            await callback.message.answer(prompts[field])


@router.callback_query(F.data.startswith("admin:delete:"))
async def admin_delete_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    raw_id = callback.data.rsplit(":", 1)[-1]
    if not raw_id.isdigit():
        await callback.answer("Некорректный ID", show_alert=True); return
    markup = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Да, удалить", callback_data=f"admin:delete_confirm:{raw_id}"),
        InlineKeyboardButton(text="Отмена", callback_data=f"admin:product:{raw_id}"),
    ]])
    await callback.message.edit_text(f"Удалить товар #{raw_id}? Это действие нельзя отменить.", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("admin:delete_confirm:"))
async def admin_delete_confirm_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    raw_id = callback.data.rsplit(":", 1)[-1]
    if not raw_id.isdigit():
        await callback.answer("Некорректный ID", show_alert=True); return
    async with SessionLocal() as session:
        product = await session.get(Product, int(raw_id))
        if product is None:
            await callback.answer("Товар уже удалён", show_alert=True); return
        await session.delete(product)
        await session.commit()
    await callback.answer("Товар удалён")
    await show_admin_products(callback)


@router.message(AddProduct.name, F.text)
async def add_name(message: Message, state: FSMContext):
    name = message.text.strip()
    if not 2 <= len(name) <= 160:
        await message.answer("Название должно содержать от 2 до 160 символов."); return
    await state.update_data(name=name); await state.set_state(AddProduct.price)
    await message.answer("Введите цену в рублях (целое положительное число):")


@router.message(AddProduct.price, F.text)
async def add_price(message: Message, state: FSMContext):
    raw = message.text.strip()
    if not raw.isdigit() or not 1 <= int(raw) <= 10_000_000:
        await message.answer("Введите целое число от 1 до 10000000."); return
    await state.update_data(price=int(raw)); await state.set_state(AddProduct.category)
    await message.answer("Введите название или ключ категории (например, Поды):")


@router.message(AddProduct.category, F.text)
async def add_category(message: Message, state: FSMContext):
    raw_category = message.text.strip()
    async with SessionLocal() as session:
        category_row = await session.scalar(select(Category).where((Category.key == raw_category.lower()) | (Category.name.ilike(raw_category))))
    if category_row is None:
        await message.answer("Категория не найдена. Сначала добавьте её в /admin → Управление категориями."); return
    category = category_row.key
    async with SessionLocal() as session:
        brands = (await session.scalars(select(Brand).order_by(Brand.name))).all()
    await state.update_data(category=category); await state.set_state(AddProduct.description)
    await message.answer("Выберите бренд товара:", reply_markup=_brand_keyboard(brands, "brand:add_product:"))


@router.message(AddProduct.description, F.text)
async def add_description(message: Message, state: FSMContext):
    await message.answer("Выберите бренд кнопкой выше. Если бренда нет, добавьте его через /admin → Бренды.")

@router.message(AddProduct.details, F.text)
async def add_product_details(message: Message, state: FSMContext):
    value = message.text.strip()
    if len(value) > 4000:
        await message.answer("Подробное описание не должно превышать 4000 символов."); return
    await state.update_data(details="" if value == "-" else value)
    await state.set_state(AddProduct.image_url)
    await message.answer("📎 Теперь отправьте изображение как PNG/WebP-файл или обычное фото. Для товара без картинки отправьте -.")


@router.message(AddProduct.image_url, F.photo)
async def add_product_photo(message: Message, state: FSMContext):
    file_id = message.photo[-1].file_id
    data = await state.get_data()
    async with SessionLocal() as session:
        session.add(Product(
            name=data["name"], price=data["price"], category=data["category"],
            description=data["description"], details=data.get("details", ""), image_file_id=file_id, image_url=None
        ))
        await session.commit()
    await state.clear()
    await message.answer_photo(file_id, caption="✅ Фото сохранено. Товар добавлен в каталог.", reply_markup=admin_menu())


@router.message(AddProduct.image_url, F.document)
async def add_product_image_document(message: Message, state: FSMContext):
    document = message.document
    mime = (document.mime_type or "").lower()
    if mime not in {"image/png", "image/webp"}:
        await message.answer("Для прозрачного фона отправьте PNG или WebP именно как документ. Другие форматы можно отправить обычным фото.")
        return
    data = await state.get_data()
    async with SessionLocal() as session:
        session.add(Product(
            name=data["name"], price=data["price"], category=data["category"],
            description=data["description"], details=data.get("details", ""), image_file_id=document.file_id, image_url=None
        ))
        await session.commit()
    await state.clear()
    await message.answer("✅ Изображение с прозрачностью сохранено. Товар добавлен в каталог.", reply_markup=admin_menu())


@router.message(AddProduct.image_url, F.text)
async def add_product_without_photo(message: Message, state: FSMContext):
    if message.text.strip() != "-":
        await message.answer("Пришлите фотографию как фото или отправьте - чтобы добавить товар без изображения.")
        return
    data = await state.get_data()
    async with SessionLocal() as session:
        session.add(Product(
            name=data["name"], price=data["price"], category=data["category"],
            description=data["description"], details=data.get("details", ""), image_url=None, image_file_id=None
        ))
        await session.commit()
    await state.clear()
    await message.answer("✅ Товар добавлен без фотографии.", reply_markup=admin_menu())


@router.message(EditProduct.value, F.text)
async def edit_product_value(message: Message, state: FSMContext):
    data = await state.get_data()
    field, product_id = data.get("field"), data.get("product_id")
    value = message.text.strip()
    if field == "name":
        if not 2 <= len(value) <= 160:
            await message.answer("Название должно содержать от 2 до 160 символов."); return
        parsed_value = value
    elif field == "price":
        if not value.isdigit() or not 1 <= int(value) <= 10_000_000:
            await message.answer("Цена должна быть целым числом от 1 до 10000000."); return
        parsed_value = int(value)
    elif field == "image_url":
        if value != "-":
            await message.answer("Отправьте фотографию как фото или - чтобы убрать изображение.")
            return
        parsed_value = None
    elif field == "category":
        parsed_value = value.lower()
    elif field == "description":
        await message.answer("Выберите бренд кнопкой в меню товара.")
        return
    elif field == "details":
        if len(value) > 4000:
            await message.answer("Описание не должно превышать 4000 символов."); return
        parsed_value = "" if value == "-" else value
    else:
        await state.clear(); await message.answer("Сессия редактирования завершена."); return
    async with SessionLocal() as session:
        product = await session.get(Product, int(product_id))
        if product is None:
            await state.clear(); await message.answer("Товар не найден."); return
        if field == "category":
            category = await session.scalar(select(Category).where(
                (Category.key == parsed_value) | (Category.name.ilike(parsed_value))
            ))
            if category is None:
                categories = (await session.scalars(select(Category).order_by(Category.name))).all()
                options = ", ".join(f"{item.name} ({item.key})" for item in categories)
                await message.answer(f"Категория не найдена. Доступные: {options}")
                return
            parsed_value = category.key
        setattr(product, field, parsed_value)
        if field == "image_url":
            product.image_file_id = None
        await session.commit()
    await state.clear()
    await message.answer(f"✅ Данные товара #{product_id} обновлены. Изменения применены к существующей карточке.", reply_markup=admin_menu())


@router.message(EditProduct.value, F.photo)
async def edit_product_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    if data.get("field") != "image_url":
        await message.answer("Для этого поля отправьте текстовое значение.")
        return
    async with SessionLocal() as session:
        product = await session.get(Product, int(data["product_id"]))
        if product is None:
            await state.clear()
            await message.answer("Товар не найден.")
            return
        product.image_file_id = message.photo[-1].file_id
        product.image_url = None
        await session.commit()
    await state.clear()
    await message.answer_photo(message.photo[-1].file_id, caption="✅ Фотография товара обновлена.", reply_markup=admin_menu())


@router.message(EditProduct.value, F.document)
async def edit_product_image_document(message: Message, state: FSMContext):
    data = await state.get_data()
    if data.get("field") != "image_url":
        await message.answer("Для этого поля отправьте текстовое значение.")
        return
    document = message.document
    mime = (document.mime_type or "").lower()
    if mime not in {"image/png", "image/webp"}:
        await message.answer("Для сохранения прозрачности отправьте PNG или WebP как документ.")
        return
    async with SessionLocal() as session:
        product = await session.get(Product, int(data["product_id"]))
        if product is None:
            await state.clear()
            await message.answer("Товар не найден.")
            return
        product.image_file_id = document.file_id
        product.image_url = None
        await session.commit()
    await state.clear()
    await message.answer("✅ Новое изображение с прозрачным фоном сохранено для существующего товара.", reply_markup=admin_menu())


@router.message(Command("add"))
async def add_command(message: Message, state: FSMContext):
    # В админ-группе /add НАЗВАНИЕ КОЛИЧЕСТВО добавляет позицию в список закупок.
    if message.chat.type in {"group", "supergroup"}:
        if message.chat.id != settings.admin_group_id:
            await message.reply("Эта команда доступна только в рабочей группе.")
            return
        parts = (message.text or "").split()
        if len(parts) < 3:
            await message.reply("Формат: /add название товара количество\nНапример: /add Waka 20000 5")
            return
        quantity_raw = parts[-1]
        if not quantity_raw.isdigit() or not 1 <= int(quantity_raw) <= 100000:
            await message.reply("Количество должно быть целым числом от 1 до 100000.")
            return
        name = " ".join(parts[1:-1]).strip()
        if not 1 <= len(name) <= 160:
            await message.reply("Укажите название товара (до 160 символов).")
            return
        quantity = int(quantity_raw)
        async with SessionLocal() as session:
            item = await session.scalar(
                select(GroupWishItem).where(
                    GroupWishItem.chat_id == message.chat.id,
                    func.lower(GroupWishItem.name) == name.lower(),
                )
            )
            if item is None:
                item = GroupWishItem(chat_id=message.chat.id, name=name, quantity=quantity)
                session.add(item)
                total = quantity
            else:
                item.quantity += quantity
                total = item.quantity
                item.name = name
            await session.commit()
        await message.reply(f"✅ Добавлено: {name} × {quantity}.\nВ списке теперь: {total} шт.")
        return

    # В личном чате сохраняем прежнее поведение админ-команды добавления товара в каталог.
    if not is_admin(message.from_user.id):
        await message.answer("Недостаточно прав."); return
    await state.set_state(AddProduct.name)
    await message.answer("Введите название нового товара:")


@router.message(Command("remove"))
async def remove_wishlist_command(message: Message):
    if message.chat.type not in {"group", "supergroup"} or message.chat.id != settings.admin_group_id:
        await message.reply("Удалять товары из списка можно только в рабочей группе.")
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        await message.reply("Формат: /remove название [количество]\nБез количества позиция удаляется целиком.")
        return
    quantity_raw = None
    # Последний числовой аргумент — количество; всё между командой и ним — название.
    if len(parts) >= 3 and parts[-1].isdigit():
        quantity_raw = int(parts[-1])
        name = " ".join(parts[1:-1]).strip()
    else:
        name = " ".join(parts[1:]).strip()
    if not name or len(name) > 160:
        await message.reply("Укажите корректное название товара (до 160 символов).")
        return
    if quantity_raw is not None and not 1 <= quantity_raw <= 100000:
        await message.reply("Количество должно быть целым числом от 1 до 100000.")
        return
    async with SessionLocal() as session:
        item = await session.scalar(
            select(GroupWishItem).where(
                GroupWishItem.chat_id == message.chat.id,
                func.lower(GroupWishItem.name) == name.lower(),
            )
        )
        if item is None:
            await message.reply(f"Товар «{name}» не найден в списке.")
            return
        if quantity_raw is None or quantity_raw >= item.quantity:
            removed = item.quantity
            await session.delete(item)
            result = f"🗑 Удалено: {item.name} — {removed} шт. Позиция убрана из списка."
        else:
            item.quantity -= quantity_raw
            result = f"➖ Уменьшено: {item.name} на {quantity_raw} шт. Осталось: {item.quantity} шт."
        await session.commit()
    await message.reply(result)


@router.message(Command("wishlist", "list"))
async def wishlist_command(message: Message):
    if message.chat.type not in {"group", "supergroup"} or message.chat.id != settings.admin_group_id:
        await message.reply("Список желаемого доступен в рабочей группе.")
        return
    async with SessionLocal() as session:
        items = (await session.scalars(
            select(GroupWishItem)
            .where(GroupWishItem.chat_id == message.chat.id, GroupWishItem.quantity > 0)
            .order_by(func.lower(GroupWishItem.name))
        )).all()
    if not items:
        await message.reply("📋 Список желаемого пока пуст.\nДобавить товар: /add название количество")
        return
    lines = [f"• {item.name} — {item.quantity} шт." for item in items]
    await message.reply("📋 Список желаемого / закупок:\n\n" + "\n".join(lines))

@router.message(F.chat.id == settings.admin_group_id, F.reply_to_message, F.text)
async def admin_reply(message: Message):
    if not is_admin(message.from_user.id): return
    # В группе отвечаем клиенту только если администратор отвечает именно
    # на сообщение, отправленное самим ботом с карточкой обращения.
    if not message.reply_to_message.from_user or message.reply_to_message.from_user.id != message.bot.id:
        return
    replied_text = message.reply_to_message.text or message.reply_to_message.caption or ""
    match = re.search(r"(?:ID пользователя|Telegram ID):\s*(\d+)", replied_text)
    if not match:
        await message.reply("Ответьте на сообщение бота, в котором указан ID пользователя."); return
    user_id = int(match.group(1))
    try:
        await message.bot.send_message(user_id, f"💬 Ответ поддержки:\n{message.text}")
        await message.reply("Ответ отправлен клиенту.")
    except Exception:
        logger.exception("Failed to send support reply to %s", user_id)
        await message.reply("Не удалось отправить сообщение клиенту.")


# Brand management and product brand selection
def _brand_keyboard(brands, prefix):
    rows = [[InlineKeyboardButton(text=b.name[:60], callback_data=prefix + str(b.id))] for b in brands]
    rows.append([InlineKeyboardButton(text="Без бренда", callback_data=prefix + "none")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

@router.callback_query(F.data == "brands:list")
async def brands_list(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    async with SessionLocal() as session:
        brands = (await session.scalars(select(Brand).order_by(Brand.name))).all()
    body = "\n".join(f"• {b.name}" for b in brands) or "Брендов пока нет."
    rows = [[InlineKeyboardButton(text="➕ Добавить бренд", callback_data="brands:add")], [InlineKeyboardButton(text="⬅️ В админ-панель", callback_data="admin:back")]]
    await callback.message.edit_text("🏷 Бренды каталога\n\n" + body, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()

@router.callback_query(F.data == "brands:add")
async def brand_add_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    await state.set_state(BrandAdmin.name); await callback.answer()
    await callback.message.answer("Введите название нового бренда (до 120 символов):")

@router.message(BrandAdmin.name, F.text)
async def brand_add_save(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): await state.clear(); return
    name = message.text.strip()
    if not 2 <= len(name) <= 120: await message.answer("Название бренда должно содержать от 2 до 120 символов."); return
    async with SessionLocal() as session:
        if await session.scalar(select(Brand.id).where(Brand.name.ilike(name))): await message.answer("Такой бренд уже добавлен."); return
        session.add(Brand(name=name)); await session.commit()
    await state.clear(); await message.answer(f"✅ Бренд «{name}» добавлен.", reply_markup=admin_menu())

@router.callback_query(F.data.startswith("brand:edit:"))
async def brand_edit_save(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): await callback.answer("Недостаточно прав", show_alert=True); return
    parts = callback.data.split(":")
    if len(parts) != 4 or not parts[2].isdigit(): await callback.answer("Некорректное действие", show_alert=True); return
    product_id, raw_brand = int(parts[2]), parts[3]
    async with SessionLocal() as session:
        product = await session.get(Product, product_id)
        if product is None: await callback.answer("Товар не найден", show_alert=True); return
        if raw_brand == "none": product.description = ""; selected = "без бренда"
        elif raw_brand.isdigit():
            brand = await session.get(Brand, int(raw_brand))
            if brand is None: await callback.answer("Бренд не найден", show_alert=True); return
            product.description = brand.name; selected = brand.name
        else: await callback.answer("Некорректный бренд", show_alert=True); return
        await session.commit()
    await state.clear(); await callback.answer("Бренд товара обновлён")
    await callback.message.edit_text(f"✅ Для товара #{product_id} установлен бренд: {selected}.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ К товару", callback_data=f"admin:product:{product_id}")]]))

@router.callback_query(F.data.startswith("brand:add_product:"))
async def brand_select_for_new_product(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    raw = callback.data.rsplit(":", 1)[-1]
    current_state = await state.get_state()
    if raw == "none": brand_name = ""
    elif raw.isdigit():
        async with SessionLocal() as session: brand = await session.get(Brand, int(raw))
        if brand is None: await callback.answer("Бренд не найден", show_alert=True); return
        brand_name = brand.name
    else: await callback.answer("Некорректный бренд", show_alert=True); return
    if current_state not in {AddProduct.description.state, CategoryProductAdd.description.state}:
        await callback.answer("Этап добавления товара завершён", show_alert=True); return
    await state.update_data(description=brand_name)
    await state.set_state(AddProduct.details if current_state == AddProduct.description.state else CategoryProductAdd.details)
    await callback.answer("Бренд выбран" if brand_name else "Товар без бренда")
    await callback.message.answer("📝 Отправьте подробное описание товара (до 4000 символов). Если описания нет, отправьте -:")

# Dynamic category administration
def admin_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📦 Заказы · изменить статус", callback_data="admin:orders")],
        [InlineKeyboardButton(text="📣 РАССЫЛКА", callback_data="broadcast:start")],
        [InlineKeyboardButton(text="➕ Добавить товар", callback_data="cats:add_product")],
        [InlineKeyboardButton(text="📦 Товары по категориям", callback_data="cats:products")],
        [InlineKeyboardButton(text="🗂 Управление категориями", callback_data="cats:manage")],
        [InlineKeyboardButton(text="🏷 Бренды", callback_data="brands:list")],
        [InlineKeyboardButton(text="🎟 Промокоды", callback_data="promo:list")],
        [InlineKeyboardButton(text="👥 Администраторы", callback_data="admins:list")],
    ])

def _category_keyboard(categories, prefix):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=c.name, callback_data=prefix + str(c.id))]
        for c in categories
    ])

@router.callback_query(F.data == "cats:manage")
async def categories_manage(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    async with SessionLocal() as session:
        categories = (await session.scalars(select(Category).order_by(Category.id))).all()
        counts = {}
        for category in categories:
            counts[category.id] = await session.scalar(select(__import__("sqlalchemy").func.count(Product.id)).where(Product.category == category.key))
    rows = [[InlineKeyboardButton(text=f"🗑 {c.name} · товаров: {counts[c.id]}", callback_data=f"cats:remove:{c.id}")] for c in categories]
    rows.append([InlineKeyboardButton(text="➕ Добавить категорию", callback_data="cats:add")])
    rows.append([InlineKeyboardButton(text="⬅️ В админ-панель", callback_data="admin:back")])
    await callback.message.edit_text("🗂 Категории каталога. Нажмите на категорию для удаления. Категорию с товарами удалить нельзя — сначала переместите товары.", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()

@router.callback_query(F.data == "cats:add")
async def category_add_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    await state.set_state(CategoryAdmin.name); await callback.answer()
    await callback.message.answer("Введите название новой категории:")

def _make_category_key(name: str) -> str:
    table = str.maketrans({"а":"a","б":"b","в":"v","г":"g","д":"d","е":"e","ё":"e","ж":"zh","з":"z","и":"i","й":"i","к":"k","л":"l","м":"m","н":"n","о":"o","п":"p","р":"r","с":"s","т":"t","у":"u","ф":"f","х":"h","ц":"ts","ч":"ch","ш":"sh","щ":"sch","ъ":"","ы":"y","ь":"","э":"e","ю":"yu","я":"ya"})
    return re.sub(r"[^a-z0-9]+", "-", name.lower().translate(table)).strip("-")[:36] or "category"

@router.message(CategoryAdmin.name, F.text)
async def category_add_save(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear(); return
    name = message.text.strip()
    if not 2 <= len(name) <= 80:
        await message.answer("Название должно содержать от 2 до 80 символов."); return
    key = _make_category_key(name)
    async with SessionLocal() as session:
        if await session.scalar(select(Category.id).where(Category.name.ilike(name))):
            await message.answer("Такая категория уже существует."); return
        base, suffix = key, 2
        while await session.scalar(select(Category.id).where(Category.key == key)):
            key = f"{base[:14]}-{suffix}"; suffix += 1
        session.add(Category(key=key, name=name)); await session.commit()
    await state.clear()
    await message.answer(f"✅ Категория «{name}» добавлена.", reply_markup=admin_menu())

@router.callback_query(F.data.startswith("cats:remove:"))
async def category_remove(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    raw = callback.data.rsplit(":", 1)[-1]
    if not raw.isdigit(): await callback.answer("Некорректный ID", show_alert=True); return
    async with SessionLocal() as session:
        category = await session.get(Category, int(raw))
        if category is None: await callback.answer("Категория не найдена", show_alert=True); return
        count = await session.scalar(select(__import__("sqlalchemy").func.count(Product.id)).where(Product.category == category.key))
        if count:
            await callback.answer(f"Сначала переместите или удалите товары ({count}).", show_alert=True); return
        await session.delete(category); await session.commit()
    await callback.answer("Категория удалена")
    await categories_manage(callback)

@router.callback_query(F.data == "cats:products")
async def category_product_groups(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    async with SessionLocal() as session:
        categories = (await session.scalars(select(Category).order_by(Category.id))).all()
        rows = []
        for category in categories:
            count = await session.scalar(select(__import__("sqlalchemy").func.count(Product.id)).where(Product.category == category.key))
            rows.append([InlineKeyboardButton(text=f"📁 {category.name} ({count})", callback_data=f"cats:group:{category.id}")])
    rows.append([InlineKeyboardButton(text="⬅️ В админ-панель", callback_data="admin:back")])
    await callback.message.edit_text("📦 Выберите категорию товаров:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()

@router.callback_query(F.data.startswith("cats:group:"))
async def category_group_products(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    raw = callback.data.rsplit(":", 1)[-1]
    if not raw.isdigit(): await callback.answer("Некорректный ID", show_alert=True); return
    async with SessionLocal() as session:
        category = await session.get(Category, int(raw))
        if category is None: await callback.answer("Категория не найдена", show_alert=True); return
        products = (await session.scalars(select(Product).where(Product.category == category.key).order_by(Product.id.desc()))).all()
    rows = [[InlineKeyboardButton(text=f"✏️ #{p.id} {p.name[:30]} · {p.price} ₽", callback_data=f"cats:product:{p.id}")] for p in products]
    rows.append([InlineKeyboardButton(text="⬅️ К категориям", callback_data="cats:products")])
    await callback.message.edit_text(f"📁 {category.name}\nВыберите товар для управления:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()

@router.callback_query(F.data.startswith("cats:product:"))
async def category_product_detail(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    raw = callback.data.rsplit(":", 1)[-1]
    if not raw.isdigit(): await callback.answer("Некорректный ID", show_alert=True); return
    async with SessionLocal() as session:
        product = await session.get(Product, int(raw))
        if product is None: await callback.answer("Товар не найден", show_alert=True); return
        category = await session.scalar(select(Category).where(Category.key == product.category))
        cat_name = category.name if category else product.category
    rows = [
        [InlineKeyboardButton(text="✏️ Изменить данные / фото", callback_data=f"admin:product:{raw}")],
        [InlineKeyboardButton(text="↔️ Переместить в категорию", callback_data=f"cats:move:{raw}")],
        [InlineKeyboardButton(text="🗑 Удалить товар", callback_data=f"admin:delete:{raw}")],
        [InlineKeyboardButton(text="⬅️ К списку товаров", callback_data="cats:products")],
    ]
    await callback.message.edit_text(f"📦 {product.name}\nЦена: {product.price} ₽\nКатегория: {cat_name}", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()

@router.callback_query(F.data.startswith("cats:move:"))
async def category_move_start(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    product_id = callback.data.rsplit(":", 1)[-1]
    if not product_id.isdigit(): await callback.answer("Некорректный ID", show_alert=True); return
    async with SessionLocal() as session:
        categories = (await session.scalars(select(Category).order_by(Category.id))).all()
    rows = [[InlineKeyboardButton(text=c.name, callback_data=f"cats:set:{product_id}:{c.id}")] for c in categories]
    rows.append([InlineKeyboardButton(text="Отмена", callback_data=f"cats:product:{product_id}")])
    await callback.message.edit_text("Выберите новую категорию:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()

@router.callback_query(F.data.startswith("cats:set:"))
async def category_move_save(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    parts = callback.data.split(":")
    if len(parts) != 4 or not parts[2].isdigit() or not parts[3].isdigit():
        await callback.answer("Некорректное действие", show_alert=True); return
    async with SessionLocal() as session:
        product = await session.get(Product, int(parts[2])); category = await session.get(Category, int(parts[3]))
        if product is None or category is None: await callback.answer("Товар или категория не найдены", show_alert=True); return
        product.category = category.key; await session.commit()
        product_name = product.name
    await callback.answer("Категория товара изменена")
    await callback.message.edit_text(f"✅ {product_name} перемещён в «{category.name}».", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ К товарам", callback_data="cats:group:" + str(category.id))]]))

@router.callback_query(F.data == "cats:add_product")
async def category_product_add_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    await state.set_state(CategoryProductAdd.name); await callback.answer()
    await callback.message.answer("Введите название нового товара:")

@router.message(CategoryProductAdd.name, F.text)
async def category_product_add_name(message: Message, state: FSMContext):
    name = message.text.strip()
    if not 2 <= len(name) <= 160: await message.answer("Название должно содержать от 2 до 160 символов."); return
    await state.update_data(name=name); await state.set_state(CategoryProductAdd.price)
    await message.answer("Введите цену целым числом в рублях:")

@router.message(CategoryProductAdd.price, F.text)
async def category_product_add_price(message: Message, state: FSMContext):
    raw = message.text.strip()
    if not raw.isdigit() or not 1 <= int(raw) <= 10000000: await message.answer("Введите цену от 1 до 10000000."); return
    await state.update_data(price=int(raw))
    async with SessionLocal() as session:
        categories = (await session.scalars(select(Category).order_by(Category.id))).all()
    if not categories:
        await state.clear(); await message.answer("Сначала создайте категорию.", reply_markup=admin_menu()); return
    await state.set_state(CategoryProductAdd.description)
    await message.answer("Выберите категорию:", reply_markup=_category_keyboard(categories, "cats:add_choose:"))

@router.callback_query(F.data.startswith("cats:add_choose:"))
async def category_product_add_choose(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True); return
    raw = callback.data.rsplit(":", 1)[-1]
    if not raw.isdigit(): await callback.answer("Некорректная категория", show_alert=True); return
    async with SessionLocal() as session: category = await session.get(Category, int(raw))
    if category is None: await callback.answer("Категория не найдена", show_alert=True); return
    async with SessionLocal() as session:
        brands = (await session.scalars(select(Brand).order_by(Brand.name))).all()
    await state.update_data(category=category.key); await state.set_state(CategoryProductAdd.description)
    await callback.answer(f"Выбрано: {category.name}")
    await callback.message.answer("Выберите бренд товара:", reply_markup=_brand_keyboard(brands, "brand:add_product:"))

@router.message(CategoryProductAdd.description, F.text)
async def category_product_add_description(message: Message, state: FSMContext):
    await message.answer("Выберите бренд кнопкой выше. Если бренда нет, нажмите «Без бренда».")

@router.message(CategoryProductAdd.details, F.text)
async def category_product_add_details(message: Message, state: FSMContext):
    value = message.text.strip()
    if len(value) > 4000:
        await message.answer("Подробное описание не должно превышать 4000 символов."); return
    await state.update_data(details="" if value == "-" else value)
    await state.set_state(CategoryProductAdd.image_url)
    await message.answer("📎 Теперь отправьте изображение как PNG/WebP-файл или обычное фото. Для товара без картинки отправьте -.")


@router.message(CategoryProductAdd.image_url, F.photo)
async def category_product_add_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    file_id = message.photo[-1].file_id
    async with SessionLocal() as session:
        session.add(Product(name=data["name"], price=data["price"], category=data["category"], description=data["description"], details=data.get("details", ""), image_file_id=file_id))
        await session.commit()
    await state.clear()
    await message.answer_photo(file_id, caption="✅ Товар с фотографией добавлен.", reply_markup=admin_menu())


@router.message(CategoryProductAdd.image_url, F.document)
async def category_product_add_image_document(message: Message, state: FSMContext):
    document = message.document
    mime = (document.mime_type or "").lower()
    if mime not in {"image/png", "image/webp"}:
        await message.answer("Поддерживаются PNG и WebP. Отправьте изображение через Скрепка → Файл, либо обычным фото.")
        return
    data = await state.get_data()
    async with SessionLocal() as session:
        session.add(Product(
            name=data["name"], price=data["price"], category=data["category"],
            description=data["description"], details=data.get("details", ""), image_file_id=document.file_id, image_url=None
        ))
        await session.commit()
    await state.clear()
    await message.answer("✅ Изображение PNG/WebP сохранено как файл. Товар добавлен с прозрачностью.", reply_markup=admin_menu())


@router.message(CategoryProductAdd.image_url, F.text)
async def category_product_add_without_photo(message: Message, state: FSMContext):
    if message.text.strip() != "-":
        await message.answer("Отправьте фотографию как фото или - без картинки.")
        return
    data = await state.get_data()
    async with SessionLocal() as session:
        session.add(Product(name=data["name"], price=data["price"], category=data["category"], description=data["description"], details=data.get("details", "")))
        await session.commit()
    await state.clear()
    await message.answer("✅ Товар добавлен без фотографии.", reply_markup=admin_menu())


# --- Dynamic administrator management ---
@router.callback_query(F.data == "admins:list")
async def admins_list(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    async with SessionLocal() as session:
        rows = (await session.scalars(select(AdminUser).order_by(AdminUser.telegram_user_id))).all()
    lines = [f"• {row.username and '@' + row.username or 'без username'} — <code>{row.telegram_user_id}</code>" for row in rows]
    fixed = [f"• <code>{uid}</code> — основной администратор (из настроек)" for uid in sorted(settings.admins)]
    body = "\n".join(fixed + lines) or "Администраторов пока нет."
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить по ID / username", callback_data="admins:add")],
        [InlineKeyboardButton(text="➖ Удалить администратора", callback_data="admins:remove")],
        [InlineKeyboardButton(text="⬅️ В админ-панель", callback_data="admin:back")],
    ])
    await callback.message.edit_text("👥 Администраторы\n\n" + body, reply_markup=keyboard, parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data.in_({"admins:add", "admins:remove"}))
async def admins_manage_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    action = "add" if callback.data == "admins:add" else "remove"
    await state.set_state(AdminManagement.identifier)
    await state.update_data(admin_action=action)
    await callback.answer()
    prompt = (
        "Отправьте Telegram ID или @username пользователя. Для добавления по username пользователь должен хотя бы один раз запустить бота командой /start."
        if action == "add"
        else "Отправьте Telegram ID или @username администратора, которого нужно удалить."
    )
    await callback.message.answer(prompt)


@router.message(AdminManagement.identifier, F.text)
async def admins_manage_apply(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
    raw = message.text.strip()
    data = await state.get_data()
    action = data.get("admin_action")
    async with SessionLocal() as session:
        if raw.isdigit():
            user = await session.get(TelegramUser, int(raw))
            user_id = int(raw)
            username = user.username if user else None
        else:
            username_key = raw.removeprefix("@").strip().lower()
            user = await session.scalar(
                select(TelegramUser).where(func.lower(TelegramUser.username) == username_key)
            )
            if user is None:
                await message.answer("Пользователь не найден. Попросите его открыть бота и отправить /start, затем повторите.")
                return
            user_id = user.telegram_user_id
            username = user.username

        if action == "add":
            if user_id in settings.admins:
                await state.clear()
                await message.answer("Этот пользователь уже является основным администратором.", reply_markup=admin_menu())
                return
            existing = await session.get(AdminUser, user_id)
            if existing is not None:
                await state.clear()
                await message.answer("Этот пользователь уже администратор.", reply_markup=admin_menu())
                return
            session.add(AdminUser(telegram_user_id=user_id, username=username, added_by=message.from_user.id))
            result = f"✅ Администратор добавлен: @{username}" if username else f"✅ Администратор добавлен: {user_id}"
        elif action == "remove":
            if user_id in settings.admins:
                await message.answer("Основного администратора из настроек удалить нельзя. Измените ADMIN_IDS в Amvera.")
                return
            record = await session.get(AdminUser, user_id)
            if record is None:
                await message.answer("Такой дополнительный администратор не найден.")
                return
            await session.delete(record)
            result = f"✅ Администратор удалён: @{username}" if username else f"✅ Администратор удалён: {user_id}"
        else:
            await state.clear()
            await message.answer("Действие не распознано.")
            return
        await session.commit()
    if action == "add":
        dynamic_admin_ids.add(user_id)
    else:
        dynamic_admin_ids.discard(user_id)
    await state.clear()
    await message.answer(result, reply_markup=admin_menu())




# --- Admin broadcast ---
@router.message(Command("broadcast"))
async def broadcast_command(message: Message, state: FSMContext):
    await state.clear()
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Команда доступна только администраторам.")
        return
    await state.set_state(Broadcast.waiting_message)
    await message.answer(
        "📣 Рассылка всем пользователям бота\n\n"
        "Отправьте одним сообщением текст, фото, видео или другой материал. "
        "Перед отправкой бот покажет подтверждение. Для отмены используйте /cancel."
    )


@router.callback_query(F.data == "broadcast:start")
async def broadcast_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    await state.set_state(Broadcast.waiting_message)
    await callback.answer()
    if callback.message:
        await callback.message.answer(
            "📣 Рассылка всем пользователям бота\n\n"
            "Отправьте одним сообщением текст, фото, видео или другой материал. "
            "Перед отправкой бот покажет подтверждение. Для отмены используйте /cancel."
        )


@router.message(Broadcast.waiting_message, Command("cancel"))
async def broadcast_cancel(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
    await state.clear()
    await message.answer("Рассылка отменена.", reply_markup=admin_menu())


@router.message(Broadcast.waiting_message)
async def broadcast_preview(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
    if message.text and message.text.startswith("/"):
        await message.answer("Отправьте сообщение для рассылки или /cancel для отмены.")
        return

    async with SessionLocal() as session:
        recipient_count = await session.scalar(select(func.count(TelegramUser.telegram_user_id)))
    recipient_count = int(recipient_count or 0)
    if recipient_count == 0:
        await state.clear()
        await message.answer(
            "Пока нет зарегистрированных пользователей. Сначала пользователи должны открыть бота через /start.",
            reply_markup=admin_menu(),
        )
        return

    # Store source identifiers in callback_data too: confirmation no longer depends
    # on the FSM state surviving between the preview and button click.
    callback_data = f"broadcast:confirm:{message.chat.id}:{message.message_id}"
    if len(callback_data.encode("utf-8")) > 64:
        await state.clear()
        await message.answer("Не удалось подготовить сообщение: превышен лимит Telegram. Попробуйте отправить его ещё раз.")
        return

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"✅ Отправить ({recipient_count})", callback_data=callback_data)],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="broadcast:cancel")],
    ])
    await message.answer(
        f"Предпросмотр рассылки подготовлен. Получателей сейчас: {recipient_count}.\n"
        "Подтвердите отправку — сообщение будет скопировано в личный чат каждому пользователю, "
        "который запускал бота.",
        reply_markup=keyboard,
    )


@router.callback_query(F.data == "broadcast:cancel")
async def broadcast_cancel_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    await state.clear()
    if callback.message:
        await callback.message.edit_text("Рассылка отменена.", reply_markup=admin_menu())
    await callback.answer("Отменено")


@router.callback_query(F.data.startswith("broadcast:confirm:"))
async def broadcast_confirm(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    try:
        _, _, source_chat_id_raw, source_message_id_raw = callback.data.split(":", 3)
        source_chat_id = int(source_chat_id_raw)
        source_message_id = int(source_message_id_raw)
        if source_message_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        await callback.answer("Некорректные данные сообщения. Начните рассылку заново.", show_alert=True)
        return

    # Remove the FSM state and buttons immediately to prevent stale drafts / duplicate sends.
    await state.clear()
    await callback.answer("Рассылка запущена")
    if callback.message:
        try:
            await callback.message.edit_text("📣 Рассылка выполняется…")
        except Exception:
            logger.exception("Could not update broadcast progress message")

    async with SessionLocal() as session:
        user_ids = list((await session.scalars(
            select(TelegramUser.telegram_user_id).order_by(TelegramUser.telegram_user_id)
        )).all())

    sent = 0
    failed = 0
    for user_id in user_ids:
        for attempt in range(2):
            try:
                await callback.bot.copy_message(
                    chat_id=user_id,
                    from_chat_id=source_chat_id,
                    message_id=source_message_id,
                )
                sent += 1
                break
            except Exception as exc:
                # Telegram may temporarily throttle large broadcasts. Wait for the
                # requested interval and retry once instead of dropping the recipient.
                try:
                    from aiogram.exceptions import TelegramRetryAfter
                    if isinstance(exc, TelegramRetryAfter) and attempt == 0:
                        await asyncio.sleep(float(exc.retry_after) + 0.25)
                        continue
                except ImportError:
                    pass
                failed += 1
                logger.warning("Broadcast delivery failed for Telegram user %s", user_id, exc_info=True)
                break
        await asyncio.sleep(0.05)

    report = (
        "✅ Рассылка завершена.\n\n"
        f"Успешно отправлено: {sent}\n"
        f"Не доставлено: {failed}\n"
        f"Всего пользователей в базе: {len(user_ids)}"
    )
    if callback.message:
        await callback.message.edit_text(report, reply_markup=admin_menu())
