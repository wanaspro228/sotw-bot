import json
import logging
import re

from aiogram import Router, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    WebAppInfo,
)

from pydantic import ValidationError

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


async def send_to_admin_group(
    message: Message,
    heading: str,
):
    user = message.from_user

    if user is None:
        return

    username = (
        f"@{user.username}"
        if user.username
        else "без username"
    )

    text = (
        f"{heading}\n"
        f"ID пользователя: {user.id}\n"
        f"{username}\n\n"
        f"{message.text or message.caption or '[без текста]'}"
    )

    await message.bot.send_message(
        chat_id=settings.admin_group_id,
        text=text,
    )


@router.message(CommandStart())
async def start(
    message: Message,
    state: FSMContext,
):
    await state.clear()

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Открыть каталог",
                    web_app=WebAppInfo(
                        url=settings.webapp_url
                    ),
                )
            ]
        ]
    )

    await message.answer(
        "Добро пожаловать в Smoke on the Water.\n"
        "Откройте каталог, чтобы посмотреть ассортимент.",
        reply_markup=keyboard,
    )


@router.message(Command("help"))
async def help_command(
    message: Message,
    state: FSMContext,
):
    await state.set_state(Support.waiting_question)

    await message.answer(
        "Напишите ваш вопрос одним сообщением. "
        "Мы передадим его поддержке."
    )


@router.message(
    Support.waiting_question,
    F.text,
)
async def support_question(
    message: Message,
    state: FSMContext,
):
    try:
        await send_to_admin_group(
            message,
            "🆘 Новый вопрос",
        )

        await state.clear()

        await message.answer(
            "Ваш вопрос передан поддержке."
        )

    except Exception:
        logger.exception("Failed to forward support question")

        await message.answer(
            "Не удалось передать вопрос. "
            "Попробуйте немного позже."
        )


@router.message(F.web_app_data)
async def webapp_order(message: Message):
    try:
        raw_data = json.loads(
            message.web_app_data.data
        )

        payload = OrderPayload.model_validate(raw_data)

        async with SessionLocal() as session:
            order, items = await create_order(
                session,
                message.from_user,
                payload,
            )

        lines = "\n".join(
            (
                f"• {item['name']} × {item['quantity']} "
                f"— {item['price'] * item['quantity']} ₽"
            )
            for item in items
        )

        username = (
            f"@{order.username}"
            if order.username
            else "не указан"
        )

        admin_text = (
            f"🛒 Новый заказ #{order.id}\n\n"
            f"Клиент: {order.customer_name}\n"
            f"Telegram ID: {order.telegram_user_id}\n"
            f"Username: {username}\n"
            f"Контакт: {order.contact}\n"
            f"Адрес: {order.address}\n"
            f"Время доставки: {order.delivery_time}\n\n"
            f"{lines}\n\n"
            f"Итого: {order.total} ₽\n"
            f"Статус: ожидает подтверждения"
        )

        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✅ Принять",
                        callback_data=f"order:accept:{order.id}",
                    ),
                    InlineKeyboardButton(
                        text="❌ Отклонить",
                        callback_data=f"order:reject:{order.id}",
                    ),
                ]
            ]
        )

        await message.bot.send_message(
            chat_id=settings.admin_group_id,
            text=admin_text,
            reply_markup=keyboard,
        )

        await message.answer(
            f"Заказ №{order.id} отправлен. "
            "Ожидайте подтверждения."
        )

    except (ValidationError, ValueError, json.JSONDecodeError):
        logger.warning(
            "Invalid order payload from user %s",
            message.from_user.id,
            exc_info=True,
        )

        await message.answer(
            "Не удалось оформить заказ. "
            "Проверьте данные и попробуйте снова."
        )

    except Exception:
        logger.exception(
            "Order processing failed for user %s",
            message.from_user.id,
        )

        await message.answer(
            "Произошла ошибка при оформлении заказа. "
            "Попробуйте позже или напишите в поддержку."
        )


@router.callback_query(F.data.startswith("order:"))
async def order_status(
    callback: CallbackQuery,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Недостаточно прав",
            show_alert=True,
        )
        return

    parts = (callback.data or "").split(":")

    if len(parts) != 3:
        await callback.answer(
            "Некорректное действие",
            show_alert=True,
        )
        return

    _, action, order_id_raw = parts

    if action not in {"accept", "reject"}:
        await callback.answer(
            "Неизвестное действие",
            show_alert=True,
        )
        return

    if not order_id_raw.isdigit():
        await callback.answer(
            "Некорректный номер заказа",
            show_alert=True,
        )
        return

    order_id = int(order_id_raw)

    async with SessionLocal() as session:
        order = await session.get(Order, order_id)

        if order is None:
            await callback.answer(
                "Заказ не найден",
                show_alert=True,
            )
            return

        if order.status != "pending":
            await callback.answer(
                "Статус заказа уже изменён",
                show_alert=True,
            )
            return

        new_status = (
            "accepted"
            if action == "accept"
            else "rejected"
        )

        order.status = new_status

        user_id = order.telegram_user_id

        await session.commit()

    customer_text = (
        "✅ Ваш заказ принят!"
        if action == "accept"
        else "❌ К сожалению, ваш заказ отклонён."
    )

    try:
        await callback.bot.send_message(
            chat_id=user_id,
            text=customer_text,
        )
    except Exception:
        logger.exception(
            "Could not notify customer %s about order %s",
            user_id,
            order_id,
        )

    if callback.message:
        try:
            await callback.message.edit_reply_markup(
                reply_markup=None
            )
        except Exception:
            logger.exception(
                "Could not remove order buttons"
            )

    await callback.answer(
        "Статус заказа обновлён"
    )


@router.message(Command("add"))
async def add_start(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await message.answer(
            "У вас нет доступа к этой команде."
        )
        return

    await state.clear()
    await state.set_state(AddProduct.name)

    await message.answer(
        "Введите название товара:"
    )


@router.message(AddProduct.name, F.text)
async def add_name(
    message: Message,
    state: FSMContext,
):
    name = message.text.strip()

    if not 2 <= len(name) <= 160:
        await message.answer(
            "Название должно содержать от 2 до 160 символов."
        )
        return

    await state.update_data(name=name)
    await state.set_state(AddProduct.price)

    await message.answer(
        "Введите цену целым положительным числом:"
    )


@router.message(AddProduct.price, F.text)
async def add_price(
    message: Message,
    state: FSMContext,
):
    raw = message.text.strip()

    if not raw.isdigit():
        await message.answer(
            "Цена должна быть целым числом."
        )
        return

    price = int(raw)

    if not 1 <= price <= 10_000_000:
        await message.answer(
            "Цена должна быть от 1 до 10000000."
        )
        return

    await state.update_data(price=price)
    await state.set_state(AddProduct.category)

    await message.answer(
        "Введите категорию: pod, juice или ashka."
    )


@router.message(AddProduct.category, F.text)
async def add_category(
    message: Message,
    state: FSMContext,
):
    category = message.text.strip().lower()

    if category not in {"pod", "juice", "ashka"}:
        await message.answer(
            "Допустимые категории: pod, juice, ashka."
        )
        return

    await state.update_data(category=category)
    await state.set_state(AddProduct.description)

    await message.answer(
        "Введите описание товара или отправьте -:"
    )


@router.message(AddProduct.description, F.text)
async def add_description(
    message: Message,
    state: FSMContext,
):
    description = message.text.strip()

    if description == "-":
        description = ""

    data = await state.get_data()

    try:
        async with SessionLocal() as session:
            product = Product(
                name=data["name"],
                price=data["price"],
                category=data["category"],
                description=description[:2000],
            )

            session.add(product)
            await session.commit()

        await state.clear()

        await message.answer(
            "✅ Товар добавлен в каталог."
        )

    except Exception:
        logger.exception("Failed to add product")

        await message.answer(
            "Не удалось добавить товар. "
            "Попробуйте ещё раз."
        )


@router.message(
    F.chat.type == "private",
    F.text,
    ~F.text.startswith("/"),
)
async def relay_client_message(message: Message):
    try:
        await send_to_admin_group(
            message,
            "💬 Сообщение от клиента",
        )

    except Exception:
        logger.exception(
            "Failed to forward client message"
        )

        await message.answer(
            "Не удалось отправить сообщение. "
            "Попробуйте позже."
        )


@router.message(
    F.chat.id == settings.admin_group_id,
    F.reply_to_message,
    F.text,
)
async def admin_reply(message: Message):
    if not is_admin(message.from_user.id):
        return

    replied_text = (
        message.reply_to_message.text
        or message.reply_to_message.caption
        or ""
    )

    match = re.search(
        r"(?:ID пользователя|Telegram ID):\s*(\d+)",
        replied_text,
    )

    if not match:
        await message.reply(
            "Не удалось найти ID клиента. "
            "Ответьте на сообщение бота, "
            "в котором указан ID пользователя."
        )
        return

    user_id = int(match.group(1))

    try:
        await message.bot.send_message(
            chat_id=user_id,
            text=f"💬 Ответ поддержки:\n{message.text}",
        )

        await message.reply(
            "✅ Ответ отправлен клиенту."
        )

    except Exception:
        logger.exception(
            "Failed to send support reply to %s",
            user_id,
        )

        await message.reply(
            "Не удалось отправить сообщение клиенту."
        )
