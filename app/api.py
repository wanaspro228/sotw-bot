import json
from pathlib import Path

import logging
from types import SimpleNamespace

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_telegram_user
from app.db import get_session
from app.models import Product, Order, PromoCode, Category
from app.config import settings
from app.services import create_order
from app.schemas import OrderPayload, ProductOut


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = (BASE_DIR / "static").resolve()

app = FastAPI(title="SOTW API", version="1.3.0")
logger = logging.getLogger(__name__)


@app.get("/api/products", response_model=list[ProductOut])
async def get_products(
    category: str | None = None,
    q: str | None = Query(default=None, max_length=100),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(Product).order_by(Product.id.desc())
    if category:
        category = category.strip().lower()
        stmt = stmt.where(Product.category == category)
    if q:
        stmt = stmt.where(Product.name.ilike(f"%{q.strip()}%"))
    result = await session.scalars(stmt)
    return result.all()


@app.get("/api/categories")
async def get_categories(session: AsyncSession = Depends(get_session)):
    rows = await session.scalars(select(Category).order_by(Category.id.asc()))
    return [{"key": row.key, "name": row.name} for row in rows]


@app.post("/api/promo/validate")
async def validate_promo(payload: dict, user: dict = Depends(require_telegram_user), session: AsyncSession = Depends(get_session)):
    code = str(payload.get("code", "")).strip().upper()
    if not code or len(code) > 32:
        raise HTTPException(status_code=400, detail="Введите промокод")
    promo = await session.scalar(select(PromoCode).where(PromoCode.code == code, PromoCode.active.is_(True)))
    if promo is None or (promo.max_uses is not None and promo.uses >= promo.max_uses):
        raise HTTPException(status_code=400, detail="Промокод недействителен или лимит использований исчерпан")
    return {"code": promo.code, "discount_percent": promo.discount_percent}


@app.post("/api/orders")
async def submit_order(
    payload: OrderPayload,
    user: dict = Depends(require_telegram_user),
    session: AsyncSession = Depends(get_session),
):
    """Create an order through authenticated HTTPS; works for inline-launched Mini Apps."""
    try:
        order, items = await create_order(session, SimpleNamespace(
            id=user["id"], username=user.get("username")
        ), payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    lines = "\n".join(
        f"• {item['name']} × {item['quantity']} — {item['price'] * item['quantity']} ₽"
        for item in items
    )
    admin_text = (
        f"🛒 Новый заказ #{order.id}\n"
        f"Клиент: {order.customer_name}\n"
        f"Telegram ID: {order.telegram_user_id}\n"
        f"Контакт: {order.contact}\n"
        f"Адрес: {order.address}\n"
        f"Желаемая дата: {order.delivery_time}\n\n"
        f"{lines}\n\nИтого: {order.total} ₽\n"
        "Статус: ожидает подтверждения"
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Принять", callback_data=f"order:accept:{order.id}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"order:reject:{order.id}"),
    ]])

    notification_sent = False
    bot = Bot(token=settings.bot_token)
    try:
        await bot.send_message(settings.admin_group_id, admin_text, reply_markup=keyboard)
        notification_sent = True
    except Exception:
        logger.exception("Order #%s was saved but admin group notification failed", order.id)
    finally:
        await bot.session.close()

    return {
        "id": order.id,
        "status": order.status,
        "total": order.total,
        "notification_sent": notification_sent,
    }


@app.get("/api/products/{product_id}", response_model=ProductOut)
async def get_product(product_id: int, session: AsyncSession = Depends(get_session)):
    product = await session.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Товар не найден")
    return product


@app.get("/api/me")
async def get_me(
    user: dict = Depends(require_telegram_user),
    session: AsyncSession = Depends(get_session),
):
    orders_count = await session.scalar(
        select(func.count(Order.id)).where(Order.telegram_user_id == user["id"])
    )
    return {
        "id": user["id"],
        "first_name": user.get("first_name", ""),
        "last_name": user.get("last_name", ""),
        "username": user.get("username"),
        "photo_url": user.get("photo_url"),
        "orders_count": orders_count or 0,
    }


@app.get("/api/me/orders")
async def get_my_orders(
    user: dict = Depends(require_telegram_user),
    session: AsyncSession = Depends(get_session),
):
    result = await session.scalars(
        select(Order)
        .where(Order.telegram_user_id == user["id"])
        .order_by(Order.created_at.desc(), Order.id.desc())
    )
    orders = []
    for order in result.all():
        try:
            items = json.loads(order.items_json)
            if not isinstance(items, list):
                items = []
        except (TypeError, json.JSONDecodeError):
            items = []
        orders.append({
            "id": order.id,
            "created_at": order.created_at.isoformat() if order.created_at else None,
            "total": order.total,
            "status": order.status,
            "items": items,
        })
    return orders


@app.get("/", include_in_schema=False)
async def index():
    index_file = STATIC_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(index_file)


@app.get("/static/{filename}", include_in_schema=False)
async def static_file(filename: str):
    if "/" in filename or "\\\\" in filename:
        raise HTTPException(status_code=404)
    path = (STATIC_DIR / filename).resolve()
    if path.parent != STATIC_DIR or not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path)
