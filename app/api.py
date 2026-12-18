import json
import mimetypes
from pathlib import Path
from io import BytesIO

import logging
from datetime import date
from types import SimpleNamespace

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_telegram_user
from app.db import get_session
from app.models import Product, Order, PromoCode, Category, Brand, CompetitionState
from app.config import settings
from app.services import create_order
from app.schemas import OrderPayload, ProductOut
from app.delivery_schedule import refresh_daily_delivery_schedule


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = (BASE_DIR / "static").resolve()

app = FastAPI(title="SOTW API", version="1.3.0")
logger = logging.getLogger(__name__)


def delivery_window(day_text: str) -> str:
    try:
        day = date.fromisoformat(day_text)
    except (TypeError, ValueError):
        return "время согласуется отдельно"
    return "14:00–16:00" if day.weekday() >= 5 else "16:00–18:00"


@app.get("/api/products", response_model=list[ProductOut])
async def get_products(
    category: str | None = None,
    brand: str | None = Query(default=None, max_length=120),
    q: str | None = Query(default=None, max_length=100),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(Product).order_by(Product.id.desc())
    if category:
        category = category.strip().lower()
        stmt = stmt.where(Product.category == category)
    if brand:
        stmt = stmt.where(Product.description.ilike(brand.strip()))
    if q:
        term = f"%{q.strip()}%"
        stmt = stmt.where((Product.name.ilike(term)) | (Product.description.ilike(term)))
    result = await session.scalars(stmt)
    products = result.all()
    categories = {row.key: row.name for row in (await session.scalars(select(Category))).all()}
    return [
        {
            "id": p.id, "name": p.name, "price": p.price, "category": p.category,
            "category_name": categories.get(p.category, p.category), "brand": p.description or "",
            "description": p.description or "",
            "details": p.details or "",
            "image_url": f"/api/products/{p.id}/image?v={p.image_file_id[-12:]}" if p.image_file_id else p.image_url,
            "image_file_id": p.image_file_id,
        }
        for p in products
    ]


@app.get("/api/categories")
async def get_categories(session: AsyncSession = Depends(get_session)):
    rows = await session.scalars(select(Category).order_by(Category.id.asc()))
    return [{"key": row.key, "name": row.name} for row in rows]


@app.get("/api/brands")
async def get_brands(session: AsyncSession = Depends(get_session)):
    rows = (await session.scalars(select(Brand).order_by(Brand.name))).all()
    names = {row.name for row in rows}
    legacy = (await session.scalars(select(Product.description).where(Product.description.is_not(None), Product.description != "").distinct())).all()
    names.update(str(name).strip() for name in legacy if str(name).strip())
    return [{"name": name} for name in sorted(names, key=str.casefold)]


@app.post("/api/promo/validate")
async def validate_promo(payload: dict, user: dict = Depends(require_telegram_user), session: AsyncSession = Depends(get_session)):
    code = str(payload.get("code", "")).strip().upper()
    if not code or len(code) > 32:
        raise HTTPException(status_code=400, detail="Введите промокод")
    promo = await session.scalar(select(PromoCode).where(PromoCode.code == code, PromoCode.active.is_(True)))
    if promo is None or (promo.max_uses is not None and promo.uses >= promo.max_uses):
        raise HTTPException(status_code=400, detail="Промокод недействителен или лимит использований исчерпан")
    if promo.assigned_user_id is not None and promo.assigned_user_id != user["id"]:
        raise HTTPException(status_code=400, detail="Этот промокод выдан другому пользователю")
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
        f"Telegram: @{user.get('username')}" + ("\n" if user.get("username") else " (username не указан)\n") +
        f"Telegram ID: {order.telegram_user_id}\n"
        f"Контакт: {order.contact}\n"
        f"Адрес: {order.address}\n"
        f"Желаемая дата: {order.delivery_time}\n"
        f"🚚 Ориентировочное время: {delivery_window(order.delivery_time)}\n\n"
        f"{lines}\n\n"
        f"Сумма: {order.subtotal} ₽\n"
        f"Промокод: {order.promo_code or 'не использован'}\n"
        f"Скидка: {order.discount_amount} ₽\n"
        f"Итого: {order.total} ₽\n"
        "Статус: ожидает подтверждения"
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Принять", callback_data=f"order:accept:{order.id}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"order:reject:{order.id}"),
    ], [
        InlineKeyboardButton(text="✉️ Написать клиенту", callback_data=f"courier:message:{order.id}"),
        InlineKeyboardButton(text="📅 Перенести", callback_data=f"courier:reschedule:{order.id}"),
    ]])

    notification_sent = False
    bot = Bot(token=settings.bot_token)
    try:
        await bot.send_message(settings.admin_group_id, admin_text, reply_markup=keyboard)
        notification_sent = True
        await refresh_daily_delivery_schedule(bot)
    except Exception:
        logger.exception("Order #%s was saved but admin group notification failed", order.id)
    finally:
        await bot.session.close()

    return {
        "id": order.id,
        "status": order.status,
        "total": order.total,
        "delivery_date": order.delivery_time,
        "delivery_window": delivery_window(order.delivery_time),
        "notification_sent": notification_sent,
    }


@app.post("/api/orders/{order_id}/reschedule")
async def request_reschedule(
    order_id: int,
    payload: dict,
    user: dict = Depends(require_telegram_user),
    session: AsyncSession = Depends(get_session),
):
    new_date = str(payload.get("date", "")).strip()
    try:
        parsed = date.fromisoformat(new_date)
        if parsed < date.today():
            raise ValueError
    except ValueError:
        raise HTTPException(status_code=400, detail="Выберите сегодняшнюю или будущую дату")
    order = await session.get(Order, order_id)
    if order is None or order.telegram_user_id != user["id"]:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    if order.status not in {"pending", "accepted"}:
        raise HTTPException(status_code=400, detail="Для этого заказа перенос недоступен")
    order.reschedule_requested_date = new_date
    await session.commit()
    bot = Bot(token=settings.bot_token)
    try:
        await bot.send_message(
            settings.admin_group_id,
            f"📅 Запрос переноса заказа #{order.id} от клиента\n"
            f"Текущая дата: {order.delivery_time} ({delivery_window(order.delivery_time)})\n"
            f"Новая дата: {new_date} ({delivery_window(new_date)})",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Подтвердить перенос", callback_data=f"reschedule:approve:{order.id}"),
                InlineKeyboardButton(text="❌ Отклонить", callback_data=f"reschedule:reject:{order.id}"),
            ]]),
        )
    except Exception:
        logger.exception("Could not notify admins about reschedule for order %s", order.id)
        raise HTTPException(status_code=503, detail="Не удалось передать запрос администраторам")
    finally:
        await bot.session.close()
    return {"ok": True, "date": new_date, "delivery_window": delivery_window(new_date)}


@app.get("/api/products/{product_id}", response_model=ProductOut)
async def get_product(product_id: int, session: AsyncSession = Depends(get_session)):
    product = await session.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Товар не найден")
    return {
        "id": product.id, "name": product.name, "price": product.price,
        "category": product.category, "category_name": (await session.scalar(select(Category.name).where(Category.key == product.category))) or product.category, "brand": product.description or "", "description": product.description or "",
        "image_url": f"/api/products/{product.id}/image?v={product.image_file_id[-12:]}" if product.image_file_id else product.image_url,
        "image_file_id": product.image_file_id,
    }


@app.get("/api/products/{product_id}/image", include_in_schema=False)
async def get_product_image(product_id: int, session: AsyncSession = Depends(get_session)):
    product = await session.get(Product, product_id)
    if product is None or not product.image_file_id:
        raise HTTPException(status_code=404, detail="Изображение не найдено")
    bot = Bot(token=settings.bot_token)
    try:
        telegram_file = await bot.get_file(product.image_file_id)
        buffer = BytesIO()
        await bot.download_file(telegram_file.file_path, destination=buffer)
        buffer.seek(0)
        media_type = mimetypes.guess_type(telegram_file.file_path or "")[0] or "application/octet-stream"
        if media_type not in {"image/png", "image/webp", "image/jpeg", "image/gif"}:
            media_type = "image/jpeg"
        return StreamingResponse(buffer, media_type=media_type, headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"})
    except Exception as exc:
        logger.exception("Could not load Telegram product image %s", product_id)
        raise HTTPException(status_code=502, detail="Не удалось загрузить изображение") from exc
    finally:
        await bot.session.close()


@app.get("/api/me")
async def get_me(
    user: dict = Depends(require_telegram_user),
    session: AsyncSession = Depends(get_session),
):
    orders_count = await session.scalar(
        select(func.count(Order.id)).where(Order.telegram_user_id == user["id"])
    )
    competition = await session.get(CompetitionState, 1)
    competition_toys = 0
    if competition is not None:
        completed_orders = await session.scalars(select(Order).where(
            Order.telegram_user_id == user["id"],
            Order.status == "closed",
            Order.created_at >= competition.started_at,
            Order.created_at < competition.ends_at,
        ))
        for order in completed_orders.all():
            try:
                items = json.loads(order.items_json)
                if isinstance(items, list):
                    competition_toys += sum(
                        max(0, int(item.get("quantity", 1) or 0))
                        for item in items
                        if isinstance(item, dict)
                    )
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
    return {
        "id": user["id"],
        "first_name": user.get("first_name", ""),
        "last_name": user.get("last_name", ""),
        "username": user.get("username"),
        "photo_url": user.get("photo_url"),
        "orders_count": orders_count or 0,
        "competition_toys": competition_toys,
        "competition_ends_at": competition.ends_at.isoformat() if competition else "2027-01-01T00:00:00",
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
            "delivery_date": order.delivery_time,
            "delivery_window": delivery_window(order.delivery_time),
            "reschedule_requested_date": order.reschedule_requested_date,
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
