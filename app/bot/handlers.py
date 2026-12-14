import json
import logging
import re

from aiogram import Router, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup,
    InlineKeyboardButton, WebAppInfo,
)
from app.config import settings
from app.db import SessionLocal
from app.models import Product, Order
from app.schemas import OrderPayload
from app.services import create_order
from app.bot.states import AddProduct, Support

router = Router()
logger = logging.getLogger(__name__)


def is_admin(user_id: int) -> bool:
    return user_id in settings.admins


def shop_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="Открыть каталог",
            web_app=WebAppInfo(url=settings.webapp_url),
        )
    ]])


def welcome_text() -> str:
    return (
        "Добро пожаловать в Smoke on the Water!\n\n"
        "🛍 /start — открыть магазин и каталог.\n"
        "🆘 /help — связаться с поддержкой.\n\n"
        "В каталоге выберите товары, добавьте их в корзину и оформите заказ. "
        "Статус заказа можно посмотреть в разделе «Мои заказы» внутри Mini App."
    )


@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    text = welcome_text()
    if settings.start_image_url:
        try:
            await message.answer_photo(
                photo=settings.start_image_url,
                caption=text,
                reply_markup=shop_keyboard(),
            )
            return
        except Exception:
            logger.exception("Could not send configured START_IMAGE_URL")
    await message.answer(text, reply_markup=shop_keyboard())


@router.message(Command("help"))
async def help_command(message: Message, state: FSMContext):
    await state.set_state(Support.waiting_question)
    await message.answer(
        "🆘 Поддержка Smoke on the Water\n\n"
        "Напишите вопрос следующим сообщением — он будет передан администраторам.\n"
        "Чтобы открыть магазин, используйте /start."
    )


async def send_to_admins(message: Message, heading: str):
    user = message.from_user
    username = f"@{user.username}" if user.username else "без username"
    text = (
        f"{heading}\nID пользователя: {user.id}\n{username}\n\n"
        f"{message.text or message.caption or ''}"
    )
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

        lines = "\n".join(
            f"• {item['name']} × {item['quantity']} — "
            f"{item['price'] * item['quantity']} ₽"
            for item in items
        )
        text = (
            f"🛒 Заказ #{order.id}\n"
            f"Клиент: {order.customer_name}\n"
            f"Telegram ID: {order.telegram_user_id}\n"
            f"Контакт: {order.contact}\n"
            f"Адрес: {order.address}\n"
            f"Время: {order.delivery_time}\n\n"
            f"{lines}\n\nИтого: {order.total} ₽\n"
            "Статус: ожидает подтверждения"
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
            raise ValueError("Invalid callback data")
    except ValueError:
        await callback.answer("Некорректное действие", show_alert=True)
        return

    async with SessionLocal() as session:
        order = await session.get(Order, int(order_id_raw))
        if order is None:
            await callback.answer("Заказ не найден", show_alert=True)
            return

        allowed = {
            "accept": order.status == "pending",
            "reject": order.status == "pending",
            "delivered": order.status == "accepted",
        }
        if not allowed[action]:
            await callback.answer("Это действие уже недоступно", show_alert=True)
            return

        order.status = {
            "accept": "accepted",
            "reject": "rejected",
            "delivered": "closed",
        }[action]
        await session.commit()
        user_id = order.telegram_user_id
        new_status = order.status

    if action == "accept":
        customer_message = f"✅ Заказ #{order_id_raw} принят. Ожидайте доставку."
        next_keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="🚚 Доставлено",
                callback_data=f"order:delivered:{order_id_raw}",
            )
        ]])
    elif action == "reject":
        customer_message = f"❌ Заказ #{order_id_raw} отклонён."
        next_keyboard = None
    else:
        customer_message = f"📦 Заказ #{order_id_raw} доставлен и закрыт."
        next_keyboard = None

    try:
        await callback.bot.send_message(user_id, customer_message)
    except Exception:
        logger.exception("Could not notify customer for order %s", order_id_raw)

    if callback.message:
        await callback.message.edit_reply_markup(reply_markup=next_keyboard)
    await callback.answer(
        "Заказ закрыт" if new_status == "closed" else "Статус обновлён"
    )


@router.message(Command("add"))
async def add_start(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("Недостаточно прав.")
        return
    await state.set_state(AddProduct.name)
    await message.answer("Введите название товара:")


@router.message(AddProduct.name, F.text)
async def add_name(message: Message, state: FSMContext):
    name = message.text.strip()
    if not 2 <= len(name) <= 160:
        await message.answer("Название должно содержать от 2 до 160 символов.")
        return
    await state.update_data(name=name)
    await state.set_state(AddProduct.price)
    await message.answer("Введите цену в рублях (целое положительное число):")


@router.message(AddProduct.price, F.text)
async def add_price(message: Message, state: FSMContext):
    raw = message.text.strip()
    if not raw.isdigit() or not 1 <= int(raw) <= 10_000_000:
        await message.answer("Введите целое число от 1 до 10000000.")
        return
    await state.update_data(price=int(raw))
    await state.set_state(AddProduct.category)
    await message.answer("Категория: pod, juice или ashka")


@router.message(AddProduct.category, F.text)
async def add_category(message: Message, state: FSMContext):
    category = message.text.strip().lower()
    if category not in {"pod", "juice", "ashka"}:
        await message.answer("Допустимые категории: pod, juice, ashka.")
        return
    await state.update_data(category=category)
    await state.set_state(AddProduct.description)
    await message.answer("Введите описание товара (или отправьте -):")


@router.message(AddProduct.description, F.text)
async def add_description(message: Message, state: FSMContext):
    description = "" if message.text.strip() == "-" else message.text.strip()
    data = await state.get_data()
    async with SessionLocal() as session:
        session.add(Product(
            name=data["name"],
            price=data["price"],
            category=data["category"],
            description=description[:2000],
        ))
        await session.commit()
    await state.clear()
    await message.answer("✅ Товар добавлен в каталог.")


@router.message(F.chat.type == "private", F.text, ~F.text.startswith("/"))
async def relay_client_message(message: Message):
    await send_to_admins(message, "💬 Сообщение от клиента")


@router.message(F.chat.id == settings.admin_group_id, F.reply_to_message, F.text)
async def admin_reply(message: Message):
    if not is_admin(message.from_user.id):
        return
    replied_text = message.reply_to_message.text or message.reply_to_message.caption or ""
    match = re.search(r"(?:ID пользователя|Telegram ID):\\s*(\\d+)", replied_text)
    if not match:
        await message.reply("Ответьте на сообщение бота, в котором указан ID пользователя.")
        return
    user_id = int(match.group(1))
    try:
        await message.bot.send_message(user_id, f"💬 Ответ поддержки:\\n{message.text}")
        await message.reply("Ответ отправлен клиенту.")
    except Exception:
        logger.exception("Failed to send support reply to %s", user_id)
        await message.reply("Не удалось отправить сообщение клиенту.")
