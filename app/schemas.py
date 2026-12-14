from pydantic import BaseModel, Field, HttpUrl, field_validator
from typing import Literal

class ProductOut(BaseModel):
    id: int
    name: str
    price: int
    category: str
    description: str
    image_url: str | None = None

    class Config:
        from_attributes = True

class OrderItem(BaseModel):
    product_id: int
    name: str = Field(min_length=1, max_length=160)
    price: int = Field(ge=0)
    quantity: int = Field(ge=1, le=50)

class OrderPayload(BaseModel):
    customer_name: str = Field(min_length=2, max_length=160)
    address: str = Field(min_length=4, max_length=500)
    contact: str = Field(min_length=3, max_length=160)
    delivery_time: str = Field(min_length=2, max_length=160)
    items: list[OrderItem] = Field(min_length=1, max_length=50)
    total: int = Field(ge=0)

    @field_validator("items")
    @classmethod
    def no_duplicate_products(cls, items):
        ids = [item.product_id for item in items]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate products are not allowed")
        return items
