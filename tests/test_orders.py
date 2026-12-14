from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import Base, Product
from app.schemas import OrderPayload
from app.services import create_order


@pytest.mark.asyncio
async def test_create_order_uses_database_price_and_product_name():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as session:
        product = Product(
            name="Test product",
            price=1250,
            category="pod",
            description="Test",
        )
        session.add(product)
        await session.commit()
        await session.refresh(product)

        payload = OrderPayload(
            customer_name="Test Customer",
            address="Test address 123",
            contact="@test",
            delivery_time="Tomorrow",
            items=[{"product_id": product.id, "quantity": 2}],
        )
        order, items = await create_order(
            session,
            SimpleNamespace(id=123456, username="tester"),
            payload,
        )

        assert order.total == 2500
        assert items == [{
            "product_id": product.id,
            "name": "Test product",
            "price": 1250,
            "quantity": 2,
        }]
        assert order.telegram_user_id == 123456

    await engine.dispose()


@pytest.mark.asyncio
async def test_create_order_rejects_unknown_product():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as session:
        payload = OrderPayload(
            customer_name="Test Customer",
            address="Test address 123",
            contact="@test",
            delivery_time="Tomorrow",
            items=[{"product_id": 9999, "quantity": 1}],
        )
        with pytest.raises(ValueError, match="недоступны"):
            await create_order(
                session,
                SimpleNamespace(id=123456, username=None),
                payload,
            )

    await engine.dispose()


def test_order_payload_rejects_duplicate_products():
    with pytest.raises(ValidationError):
        OrderPayload(
            customer_name="Test Customer",
            address="Test address 123",
            contact="@test",
            delivery_time="Tomorrow",
            items=[
                {"product_id": 1, "quantity": 1},
                {"product_id": 1, "quantity": 2},
            ],
        )
