from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    price: int
    category: str
    category_name: str = ""
    brand: str = ""
    description: str = ""
    details: str = ""
    image_url: str | None = None
    image_file_id: str | None = None


class OrderItem(BaseModel):
    # The client sends only IDs and quantities. Names/prices are read from DB.
    product_id: int = Field(gt=0)
    quantity: int = Field(ge=1, le=50)


class OrderPayload(BaseModel):
    customer_name: str = Field(min_length=2, max_length=160)
    address: str = Field(min_length=4, max_length=500)
    contact: str = Field(min_length=3, max_length=160)
    delivery_time: str = Field(min_length=2, max_length=160)
    items: list[OrderItem] = Field(min_length=1, max_length=50)
    promo_code: str | None = Field(default=None, max_length=32)

    @field_validator("items")
    @classmethod
    def no_duplicate_products(cls, items):
        ids = [item.product_id for item in items]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate products are not allowed")
        return items
