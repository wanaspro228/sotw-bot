import json
from pathlib import Path

from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_telegram_user
from app.db import get_session
from app.models import Product, Order
from app.schemas import ProductOut


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = (BASE_DIR / "static").resolve()

app = FastAPI(title="SOTW API", version="1.2.0")


@app.get("/api/products", response_model=list[ProductOut])
async def get_products(
    category: str | None = None,
    q: str | None = Query(default=None, max_length=100),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(Product).order_by(Product.id.desc())
    if category:
        category = category.strip().lower()
        if category not in {"pod", "juice", "ashka"}:
            raise HTTPException(status_code=400, detail="Неизвестная категория")
        stmt = stmt.where(Product.category == category)
    if q:
        stmt = stmt.where(Product.name.ilike(f"%{q.strip()}%"))
    result = await session.scalars(stmt)
    return result.all()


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
