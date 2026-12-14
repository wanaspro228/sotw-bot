import json
import re
from aiogram import Router, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from sqlalchemy import select
from app.config import settings
from app.db import SessionLocal
from app.models import Product, Order
from app.schemas import OrderPayload
from app.services import create_order
from app.bot.states import AddProduct, Support

router = Router()

def is_admin(user_id: int) -> bool:
    return user_id in settings.admins

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Открыть каталог", web_app=WebAppInfo(url=settings.webapp_url))
    ]])
    await message.answer(
        "Добро пожаловать в Smoke on the Water.\nОткройте каталог, чтобы посмотреть ассортимент.",
        reply_markup=keyboard,
    )

@router.message(Command("help"))
async def help_command(message: Message, state: FSMContext):
    await state.set_state(Support.waiting_question)
    await message.answer("Напишите ваш вопрос одним сообщением — передадим его поддержке.")

@router.message(Support.waiting_question, F.text)
async def support_question(message: Message, state: FSMContext):
    await settings_admin_message(message, "🆘 Новый вопрос")
    await state.clear()
    await message.answer("Ваш вопрос передан поддержке.")

async def settings_admin_message(message: Message, heading: str):
    text = f"{heading}\nID пользователя: {message.from_user.id}\n@{message.from_user.username or 'без username'}\n\n{message.text or ''}"
    await message.bot.send_message(settings.admin_group_id, text)

@router.message(F.web_app_data)
async def webapp_order(message: Message):
    try:
        raw = json.loads(message.web_app_data.data)
        payload = OrderPayload.model_validate(raw)
        async with SessionLocal() as session:
            order, items = await create_order(session, message.from_user, payload)
        lines = "\n".join(f"• {x['name']} × {x['quantity']} — {x['price'] * x['quantity']} ₽" for x in items)
        text = (
            f"🛒 Заказ #{order.id}\nКлиент: {order.customer_name}\n"
            f"Telegram ID: {order.telegram_user_id}\nКонтакт: {order.contact}\n"
            f"Адрес: {order.address}\nВремя: {order.delivery_time}\n\n"
            f"{lines}\n\nИтого: {order.total} ₽\nСтатус: ожидает подтверждения"
        )
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Принять", callback_data=f"order:accept:{order.id}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"order:reject:{order.id}"),
        ]])
        await message.bot.send_message(settings.admin_group_id, text, reply_markup=keyboard)
        await message.answer("Заказ отправлен. Ожидайте подтверждения.")
    except Exception as exc:
        await message.answer("Не удалось оформить заказ. Проверьте данные и попробуйте снова.")
        # Details are intentionally logged server-side, not exposed to the client.
        print(f"Order processing error: {exc!r}")

@router.callback_query(F.data.startswith("order:"))
async def order_status(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    _, action, order_id_raw = callback.data.split(":")
    if action not in {"accept", "reject"} or not order_id_raw.isdigit():
        await callback.answer("Некорректное действие", show_alert=True)
        return
    async with SessionLocal() as session:
        order = await session.get(Order, int(order_id_raw))
        if not order:
            await callback.answer("Заказ не найден", show_alert=True)
            return
        if order.status != "pending":
            await callback.answer("Статус уже изменён", show_alert=True)
            return
        order.status = "accepted" if action == "accept" else "rejected"
        await session.commit()
        user_id = order.telegram_user_id
    new_status = "✅ Заказ принят" if action == "accept" else "❌ Заказ отклонён"
    try:
        await callback.bot.send_message(user_id, new_status)
    except Exception:
        pass
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Статус обновлён")

@router.message(Command("add"))
async def add_start(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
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
        await message.answer("Некорректная цена. Введите целое число от 1 до 10000000.")
        return
    await state.update_data(price=int(raw))
    await state.set_state(AddProduct.category)
    await message.answer("Категория: pod, juice или ashka")

@router.message(AddProduct.category, F.text)
async def add_category(message: Message, state: FSMContext):
    category = message.text.strip().lower()
    if category not in {"pod", "juice", "ashka"}:
        await message.answer("Выберите одну из категорий: pod, juice, ashka.")
        return
    await state.update_data(category=category)
    await state.set_state(AddProduct.description)
    await message.answer("Введите описание товара (или отправьте -):")

@router.message(AddProduct.description, F.text)
async def add_description(message: Message, state: FSMContext):
    description = "" if message.text.strip() == "-" else message.text.strip()
    data = await state.get_data()
    async with SessionLocal() as session:
        product = Product(
            name=data["name"], price=data["price"],
            category=data["category"], description=description[:2000],
        )
        session.add(product)
        await session.commit()
    await state.clear()
    await message.answer("✅ Товар добавлен в каталог.")

@router.message(F.text, ~F.text.startswith("/"))
async def relay_client_message(message: Message):
    # Replies in the admin group are handled by the group handler below.
    if message.chat.type != "private":
        return
    await settings_admin_message(message, "💬 Сообщение от клиента")

@router.message(F.chat.id == settings.admin_group_id, F.reply_to_message, F.text)
async def admin_reply(message: Message):
    if not is_admin(message.from_user.id):
        return
    replied_text = message.reply_to_message.text or message.reply_to_message.caption or ""
    match = re.search(r"(?:ID пользователя|Telegram ID):\s*(\d+)", replied_text)
    if not match:
        await message.reply("Не удалось определить ID клиента. Ответьте на сообщение бота с ID пользователя.")
        return
    user_id = int(match.group(1))
    try:
        await message.bot.send_message(user_id, f"💬 Ответ поддержки:\n{message.text}")
        await message.reply("Ответ отправлен клиенту.")
    except Exception:
        await message.reply("Не удалось отправить сообщение клиенту.")
