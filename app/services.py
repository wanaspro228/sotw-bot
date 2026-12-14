import json
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Product, Order


DEMO_PRODUCTS = [
    {
        "name": "Waka 20.000",
        "price": 1700,
        "category": "pod",
        "description": "Пример товара",
    },
    {
        "name": "Waka 60.000",
        "price": 2200,
        "category": "pod",
        "description": "Пример товара",
    },
    {
        "name": "Lost Mary",
        "price": 1900,
        "category": "ashka",
        "description": "Пример товара",
    },
    {
        "name": "Жидкость SOTW",
        "price": 900,
        "category": "juice",
        "description": "Пример товара",
    },
]


async def init_db(engine):
    from app.models import Base
    from app.db import SessionLocal

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with SessionLocal() as session:
        product_id = await session.scalar(
            select(Product.id).limit(1)
        )

        if product_id is None:
            session.add_all(
                Product(**item) for item in DEMO_PRODUCTS
            )
            await session.commit()


async def create_order(
    session: AsyncSession,
    user,
    payload,
):
    product_ids = [
        item.product_id for item in payload.items
    ]

    result = await session.scalars(
        select(Product).where(
            Product.id.in_(product_ids)
        )
    )

    products = result.all()
    products_by_id = {
        product.id: product for product in products
    }

    if len(products_by_id) != len(product_ids):
        raise ValueError(
            "Один или несколько товаров больше недоступны"
        )

    normalized_items = []
    total = 0

    for item in payload.items:
        product = products_by_id.get(item.product_id)

        if product is None:
            raise ValueError("Товар не найден")

        if product.price <= 0:
            raise ValueError("Некорректная цена товара")

        if item.quantity < 1 or item.quantity > 50:
            raise ValueError("Некорректное количество товара")

        line_total = product.price * item.quantity
        total += line_total

        normalized_items.append({
            "product_id": product.id,
            "name": product.name,
            "price": product.price,
            "quantity": item.quantity,
        })

    order = Order(
        telegram_user_id=user.id,
        username=user.username,
        customer_name=payload.customer_name,
        address=payload.address,
        contact=payload.contact,
        delivery_time=payload.delivery_time,
        items_json=json.dumps(
            normalized_items,
            ensure_ascii=False,
        ),
        total=total,
        status="pending",
    )

    session.add(order)
    await session.commit()
    await session.refresh(order)

    return order, normalized_items
