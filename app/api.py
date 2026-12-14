from pathlib import Path
from fastapi import FastAPI, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.db import get_session
from app.models import Product
from app.schemas import ProductOut

BASE_DIR = Path(__file__).resolve().parent
app = FastAPI(title="SOTW API", version="1.0.0")

@app.get("/api/products", response_model=list[ProductOut])
async def products(category: str | None = None, q: str | None = None, session: AsyncSession = Depends(get_session)):
    stmt = select(Product).order_by(Product.id.desc())
    if category and category in {"pod", "juice", "ashka"}:
        stmt = stmt.where(Product.category == category)
    if q:
        stmt = stmt.where(Product.name.ilike(f"%{q[:100]}%"))
    return (await session.scalars(stmt)).all()

@app.get("/api/products/{product_id}", response_model=ProductOut)
async def product_detail(product_id: int, session: AsyncSession = Depends(get_session)):
    product = await session.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    return product

@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(BASE_DIR / "static" / "index.html")

@app.get("/static/{filename}", include_in_schema=False)
async def static_file(filename: str):
    path = (BASE_DIR / "static" / filename).resolve()
    if path.parent != (BASE_DIR / "static").resolve() or not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path)
