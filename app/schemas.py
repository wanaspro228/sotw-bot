class OrderItem(BaseModel):
    product_id: int
    name: str = Field(min_length=1, max_length=160)
    price: int = Field(ge=0)
    quantity: int = Field(ge=1, le=50)
