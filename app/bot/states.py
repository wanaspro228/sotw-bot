from aiogram.fsm.state import State, StatesGroup

class AddProduct(StatesGroup):
    name = State()
    price = State()
    category = State()
    description = State()

class Support(StatesGroup):
    waiting_question = State()
