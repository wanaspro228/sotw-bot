import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from bot.config import TOKEN, ADMIN_GROUP_ID, WEB_APP_URL, ADMIN_IDS
from bot.database import init_db, async_session
from bot.models import User, Order, Product

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

bot = Bot(token=TOKEN)
dp = Dispatcher()

# --- Состояния (FSM) ---
class HelpState(StatesGroup):
    waiting_question = State()

class AdminAddProduct(StatesGroup):
    waiting_name = State()
    waiting_price = State()
    waiting_category = State()
    waiting_desc = State()

# --- Инициализация FastAPI ---
@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    logger.info("База данных инициализирована")
    yield

app = FastAPI(lifespan=lifespan)

# --- API Роуты для Mini App ---
@app.get("/app")
async def serve_app():
    return FileResponse("bot/webapp/index.html")

@app.get("/api/products")
async def get_products():
    async with async_session() as session:
        result = await session.execute(select(Product))
        products = result.scalars().all()
        return [
            {
                "id": p.id,
                "name": p.name,
                "price": p.price,
                "category": p.category,
                "description": p.description,
                "photo_url": p.photo_url
            } for p in products
        ]

# Раздача статики (JS/CSS)
app.mount("/", StaticFiles(directory="bot/webapp", html=True), name="static")

# --- Хендлеры Бота ---

@dp.message(CommandStart())
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    # Регистрируем пользователя
    async with async_session() as session:
        user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        if not user:
            session.add(User(tg_id=message.from_user.id, username=message.from_user.username))
            await session.commit()

    text = "🌊 **Smoke on the Water**\n\nТвой вейп-шоп в кармане."
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛍 Открыть Каталог", web_app=WebAppInfo(url=WEB_APP_URL))]
    ])
    await message.answer(text, reply_markup=kb)

@dp.message(Command("help"))
async def cmd_help(message: types.Message, state: FSMContext):
    await message.answer("❓ Напишите ваш вопрос, и мы ответим:")
    await state.set_state(HelpState.waiting_question)

@dp.message(HelpState.waiting_question)
async def process_help(message: types.Message, state: FSMContext):
    await state.clear()
    msg_text = (
        f"🆕 **Новый вопрос**\n\n"
        f"👤 {message.from_user.full_name} (@{message.from_user.username})\n"
        f"ID: `{message.from_user.id}`\n\n"
        f"💬 {message.text}"
    )
    try:
        await bot.send_message(ADMIN_GROUP_ID, msg_text)
        await message.answer("✅ Вопрос отправлен!")
    except Exception as e:
        await message.answer(f"⚠️ Ошибка отправки: {e}")

# Обработка заказа из Mini App
@dp.message(F.web_app_data)
async def process_webapp_order(message: types.Message):
    try:
        data = json.loads(message.web_app_data.data)
        
        async with async_session() as session:
            order = Order(
                user_id=message.from_user.id,
                total_price=data['total'],
                address=data['address'],
                contact=data['contact'],
                delivery_time=data['time'],
                cart_data=json.dumps(data['items'])
            )
            session.add(order)
            await session.commit()
            await session.refresh(order)

            items_list = "\n".join([f"• {i['name']} x{i['qty']}" for i in data['items']])
            admin_msg = (
                f"📦 **НОВЫЙ ЗАКАЗ #{order.id}**\n\n"
                f"👤 @{message.from_user.username}\n"
                f"📞 {data['contact']}\n"
                f"🏠 {data['address']}\n"
                f"⏰ {data['time']}\n\n"
                f"{items_list}\n\n"
                f"💰 **Итого: {data['total']} ₽**"
            )
            
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [
                    InlineKeyboardButton(text="✅ Принять", callback_data=f"acc_{order.id}"),
                    InlineKeyboardButton(text="❌ Отклонить", callback_data=f"rej_{order.id}")
                ]
            ])
            
            sent = await bot.send_message(ADMIN_GROUP_ID, admin_msg, reply_markup=kb)
            order.group_msg_id = sent.message_id
            await session.commit()
            
            await message.answer("⏳ Заказ отправлен на подтверждение.")
            
    except Exception as e:
        logger.error(f"Ошибка заказа: {e}")
        await message.answer("⚠️ Произошла ошибка при оформлении.")

# Чат поддержки: Пользователь -> Группа
@dp.message(F.text, lambda m: m.from_user.id not in ADMIN_IDS)
async def user_relay(message: types.Message):
    if message.text.startswith("/"): return
    
    text = f"👤 **Клиент** @{message.from_user.username} (ID `{message.from_user.id}`):\n{message.text}"
    await bot.send_message(ADMIN_GROUP_ID, text)

# Чат поддержки: Админ -> Пользователь (через Reply)
@dp.message(lambda m: m.chat.id == ADMIN_GROUP_ID and m.reply_to_message)
async def admin_reply(message: types.Message):
    match = re.search(r"\(ID `(\d+)`\)", message.reply_to_message.text)
    if match:
        uid = int(match.group(1))
        await bot.send_message(uid, f"🌊 **SOTW Support:**\n{message.text}")

# Кнопки принятия/отклонения заказа
@dp.callback_query(F.data.regexp(r"^(acc|rej)_\d+"))
async def handle_order_action(callback: types.CallbackQuery):
    action, oid = callback.data.split("_")
    oid = int(oid)
    
    async with async_session() as session:
        order = (await session.execute(select(Order).where(Order.id == oid))).scalar_one_or_none()
        if not order:
            return await callback.answer("Заказ не найден")
        
        if action == "acc":
            order.status = "accepted"
            await bot.send_message(order.user_id, "✅ Ваш заказ принят! Ожидайте курьера.")
            await callback.message.edit_text(callback.message.text + "\n\n✅ **ПРИНЯТ**")
        else:
            order.status = "rejected"
            await bot.send_message(order.user_id, "❌ Заказ отклонен.")
            await callback.message.edit_text(callback.message.text + "\n\n❌ **ОТКЛОНЕН**")
            
        await session.commit()
        await callback.message.edit_reply_markup(reply_markup=None)
        await callback.answer()

# --- Админка: Добавление товара ---
@dp.message(Command("add"), lambda m: m.from_user.id in ADMIN_IDS)
async def cmd_add_product(message: types.Message, state: FSMContext):
    await message.answer("Введите название товара:")
    await state.set_state(AdminAddProduct.waiting_name)

@dp.message(AdminAddProduct.waiting_name)
async def add_name(message: types.Message, state: FSMContext):
    await state.update_data(name=message.text)
    await message.answer("Введите цену (число):")
    await state.set_state(AdminAddProduct.waiting_price)

@dp.message(AdminAddProduct.waiting_price)
async def add_price(message: types.Message, state: FSMContext):
    try:
        price = float(message.text.replace(",", "."))
        await state.update_data(price=price)
        await message.answer("Введите категорию (pod / juice / ashka):")
        await state.set_state(AdminAddProduct.waiting_category)
    except ValueError:
        await message.answer("⚠️ Введите корректную цену.")

@dp.message(AdminAddProduct.waiting_category)
async def add_category(message: types.Message, state: FSMContext):
    cat = message.text.lower().strip()
    if cat not in ["pod", "juice", "ashka"]:
        return await message.answer("⚠️ Категория должна быть: pod, juice или ashka")
    
    await state.update_data(category=cat)
    await message.answer("Введите описание (или '-' если нет):")
    await state.set_state(AdminAddProduct.waiting_desc)

@dp.message(AdminAddProduct.waiting_desc)
async def add_desc(message: types.Message, state: FSMContext):
    data = await state.get_data()
    desc = "-" if message.text == "-" else message.text
    
    async with async_session() as session:
        product = Product(
            name=data['name'],
            price=data['price'],
            category=data['category'],
            description=desc
        )
        session.add(product)
        await session.commit()
        
    await message.answer(f"✅ Товар '{data['name']}' добавлен!")
    await state.clear()

# Запуск
async def main():
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
