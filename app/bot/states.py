from aiogram.fsm.state import State, StatesGroup


class AddProduct(StatesGroup):
    name = State()
    price = State()
    category = State()
    description = State()
    details = State()
    image_url = State()


class EditProduct(StatesGroup):
    value = State()


class Support(StatesGroup):
    waiting_question = State()


class PromoAdmin(StatesGroup):
    code = State()
    discount = State()
    limit = State()


class CategoryAdmin(StatesGroup):
    name = State()

class CategoryProductAdd(StatesGroup):
    name = State()
    price = State()
    description = State()
    details = State()
    image_url = State()


class CourierMessage(StatesGroup):
    waiting_text = State()


class CourierReschedule(StatesGroup):
    waiting_date = State()


class AdminManagement(StatesGroup):
    identifier = State()


class Broadcast(StatesGroup):
    waiting_message = State()


class PersonalPromoAdmin(StatesGroup):
    code = State()
    discount = State()
    limit = State()
    user = State()


class BrandAdmin(StatesGroup):
    name = State()
