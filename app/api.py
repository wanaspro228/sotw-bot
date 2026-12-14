from pathlib import Path

from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import Product
from app.schemas import ProductOut


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = (BASE_DIR / "static").resolve()

app = FastAPI(
    title="SOTW API",
    version="1.1.0",
)


@app.get(
    "/api/products",
    response_model=list[ProductOut],
)
async def get_products(
    category: str | None = None,
    q: str | None = Query(default=None, max_length=100),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(Product).order_by(Product.id.desc())

    if category:
        category = category.strip().lower()

        if category not in {"pod", "juice", "ashka"}:
            raise HTTPException(
                status_code=400,
                detail="Неизвестная категория",
            )

        stmt = stmt.where(Product.category == category)

    if q:
        stmt = stmt.where(
            Product.name.ilike(f"%{q.strip()}%")
        )

    result = await session.scalars(stmt)
    return result.all()


@app.get(
    "/api/products/{product_id}",
    response_model=ProductOut,
)
async def get_product(
    product_id: int,
    session: AsyncSession = Depends(get_session),
):
    product = await session.get(Product, product_id)

    if product is None:
        raise HTTPException(
            status_code=404,
            detail="Товар не найден",
        )

    return product


@app.get("/", include_in_schema=False)
async def index():
    index_file = STATIC_DIR / "index.html"

    if not index_file.is_file():
        raise HTTPException(status_code=404)

    return FileResponse(index_file)


@app.get("/static/{filename}", include_in_schema=False)
async def static_file(filename: str):
    # Не разрешаем переходы в родительские директории
    if "/" in filename or "\\" in filename:
        raise HTTPException(status_code=404)

    path = (STATIC_DIR / filename).resolve()

    if path.parent != STATIC_DIR or not path.is_file():
        raise HTTPException(status_code=404)

    return FileResponse(path)
