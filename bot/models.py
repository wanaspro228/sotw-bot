from sqlalchemy import Column, Integer, String, Float, Text, DateTime
from sqlalchemy.sql import func
from bot.database import Base

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    tg_id = Column(Integer, unique=True, nullable=False)
    username = Column(String, nullable=True)
    role = Column(String, default="user")

class Product(Base):
    __tablename__ = "products"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    description = Column(Text, default="")
    price = Column(Float, nullable=False)
    category = Column(String, nullable=False)  # pod, juice, ashka
    photo_url = Column(String, default="")
    stock = Column(Integer, default=100)

class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False)
    total_price = Column(Float, nullable=False)
    address = Column(String, nullable=False)
    contact = Column(String, nullable=False)
    delivery_time = Column(String, nullable=False)
    status = Column(String, default="new")  # new, accepted, rejected
    cart_data = Column(Text, nullable=False)  # JSON строка
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    group_msg_id = Column(Integer, nullable=True)
