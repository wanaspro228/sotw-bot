import json
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import Product, Order

DEMO_PRODUCTS = [
    {"name": "Waka 20.000", "price": 1700, "category": "pod", "description": "Оригинал"},
    {"name": "Waka 60.000", "price": 2200, "category": "pod", "description": "Одноразовое устройство"},
    {"name": "Lost Mary", "price": 1900, "category": "ashka", "description": "Популярная линейка"},
    {"name": "Жидкость SOTW", "price": 900, "category": "juice", "description": "Каталожный пример"},
]

async def init_db(engine):
    from app.models import Base
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    from app.db import SessionLocal
    async with SessionLocal() as session:
        count = await session.scalar(select(Product.id).limit(1))
        if count is None:
            session.add_all(Product(**item) for item in DEMO_PRODUCTS)
            await session.commit()

async def create_order(session: AsyncSession, user, payload):
    # Re-check product IDs and prices server-side; never trust totals sent by the Web App.
    product_ids = [item.product_id for item in payload.items]
    rows = (await session.scalars(select(Product).where(Product.id.in_(product_ids)))).all()
    by_id = {p.id: p for p in rows}
    if len(by_id) != len(product_ids):
        raise ValueError("One or more products are no longer available")
    normalized = []
    total = 0
    for item in payload.items:
        product = by_id[item.product_id]
        line_total = product.price * item.quantity
        total += line_total
        normalized.append({
            "product_id": product.id, "name": product.name,
            "price": product.price, "quantity": item.quantity,
        })
    order = Order(
        telegram_user_id=user.id,
        username=user.username,
        customer_name=payload.customer_name,
        address=payload.address,
        contact=payload.contact,
        delivery_time=payload.delivery_time,
        items_json=json.dumps(normalized, ensure_ascii=False),
        total=total,
    )
    session.add(order)
    await session.commit()
    await session.refresh(order)
    return order, normalized
