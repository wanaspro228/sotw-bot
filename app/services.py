import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Product, Order, PromoCode, Category, Brand, CompetitionState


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
        from sqlalchemy import inspect, text
        columns = await conn.run_sync(lambda c: {x["name"] for x in inspect(c).get_columns("orders")})
        product_columns = await conn.run_sync(lambda c: {x["name"] for x in inspect(c).get_columns("products")})
        promo_columns = await conn.run_sync(lambda c: {x["name"] for x in inspect(c).get_columns("promo_codes")})
        if "assigned_user_id" not in promo_columns:
            await conn.execute(text("ALTER TABLE promo_codes ADD COLUMN assigned_user_id INTEGER"))
        if "image_file_id" not in product_columns:
            await conn.execute(text("ALTER TABLE products ADD COLUMN image_file_id VARCHAR(512)"))
        if "details" not in product_columns:
            await conn.execute(text("ALTER TABLE products ADD COLUMN details TEXT NOT NULL DEFAULT ''"))
        for name, ddl in (("subtotal", "INTEGER NOT NULL DEFAULT 0"), ("discount_amount", "INTEGER NOT NULL DEFAULT 0"), ("promo_code", "VARCHAR(32)"), ("reschedule_requested_date", "VARCHAR(10)")):
            if name not in columns:
                await conn.execute(text(f"ALTER TABLE orders ADD COLUMN {name} {ddl}"))

    async with SessionLocal() as session:
        competition = await session.get(CompetitionState, 1)
        if competition is None:
            started_at = datetime.now(timezone.utc).replace(tzinfo=None)
            ends_at = datetime(2027, 1, 1, 0, 0, tzinfo=ZoneInfo("Europe/Helsinki")).astimezone(timezone.utc).replace(tzinfo=None)
            session.add(CompetitionState(id=1, started_at=started_at, ends_at=ends_at))
            await session.commit()

    async with SessionLocal() as session:
        legacy_brands = (await session.scalars(select(Product.description).where(Product.description.is_not(None), Product.description != "").distinct())).all()
        for legacy_name in legacy_brands:
            clean_name = str(legacy_name).strip()
            if clean_name and not await session.scalar(select(Brand.id).where(Brand.name.ilike(clean_name))):
                session.add(Brand(name=clean_name[:120]))
        await session.flush()
        await session.commit()
        has_categories = await session.scalar(select(Category.id).limit(1))
        if has_categories is None:
            session.add_all(Category(key=key, name=name) for key, name in (("pod", "Поды"), ("ashka", "Одноразки"), ("juice", "Жидкости")))
            await session.commit()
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

    promo_code = (getattr(payload, "promo_code", None) or "").strip().upper()
    discount_amount = 0
    if promo_code:
        promo = await session.scalar(select(PromoCode).where(PromoCode.code == promo_code, PromoCode.active.is_(True)))
        if promo is None:
            raise ValueError("Промокод не найден или отключён")
        if promo.assigned_user_id is not None and promo.assigned_user_id != user.id:
            raise ValueError("Этот промокод выдан другому пользователю")
        if promo.max_uses is not None and promo.uses >= promo.max_uses:
            raise ValueError("Лимит использований промокода исчерпан")
        discount_amount = total * promo.discount_percent // 100
        promo.uses += 1
    subtotal = total
    total -= discount_amount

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
        subtotal=subtotal,
        discount_amount=discount_amount,
        promo_code=promo_code or None,
        status="pending",
    )

    session.add(order)
    await session.commit()
    await session.refresh(order)

    return order, normalized_items
