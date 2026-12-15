# Smoke on the Water (SOTW)

Telegram shop starter project: Aiogram 3 bot + FastAPI + SQLAlchemy Async + SQLite + Telegram Mini App.

## Features
- `/start`: welcome instructions, optional configured image, and Mini App button.
- `/help`: explains support flow; next client message is forwarded to the admin group.
- Telegram profile (name, username, avatar) loaded from signed Mini App initData.
- Profile order count and a personal order list with statuses.
- Order lifecycle: pending → accepted → closed; rejected orders have rejected status.
- Admin order actions: Accept/Reject, then Delivered after acceptance.
- Client text messages are relayed to the admin group; admins can reply to the bot's group message.
- `/add`: admin-only FSM to add a product.
- `GET /api/products`, `GET /api/me`, and `GET /api/me/orders`.
- Database tables are created automatically; demo products are inserted when the catalog is empty.

## Setup
Use Python 3.11, install `requirements.txt`, configure environment variables, and run:

```bash
python -m app.main
```

The API serves the Mini App at `/` and catalog at `/api/products`.

## Persistent database on Amvera

The Amvera configuration mounts persistent storage at `/data`. SQLite databases configured with a relative path (including the existing `sqlite+aiosqlite:///./sotw.db` setting) are now stored under that mount as `/data/sotw.db`. On first startup after this update, if the old `./sotw.db` file is still present and the persistent copy does not exist, the application copies it once before opening the database. This preserves existing users, products, categories, promo codes, orders, and admin records instead of starting from an empty database.

Do not remove the Amvera persistence mount or point `DATABASE_URL` at a temporary container path. For a remote database, use a supported SQLAlchemy async URL and install its matching async driver.

Locally, relative SQLite paths are stored in `./data` instead.

## Environment variables
- `BOT_TOKEN`: Telegram bot token from BotFather.
- `ADMIN_GROUP_ID`: admin group chat ID.
- `ADMIN_IDS`: comma-separated numeric Telegram user IDs allowed to manage products and orders.
- `WEBAPP_URL`: public HTTPS URL serving the Mini App.
- `DATABASE_URL`: SQLAlchemy async database URL. Relative SQLite paths are redirected to persistent storage automatically.
- `API_HOST` and `API_PORT`: API bind address and port.
- `START_IMAGE_URL`: optional public HTTPS image URL sent with the /start welcome message.

## Telegram profile security
The Mini App sends its raw `Telegram.WebApp.initData` in the `X-Telegram-Init-Data` header. The API verifies Telegram's HMAC signature and auth timestamp before returning profile or order data. Never trust `initDataUnsafe` as authentication.

## Security and production limitations
- If a real bot token was ever committed, revoke it in @BotFather and issue a new one. Removing `.env` from the current branch does not erase it from earlier Git history.
- Telegram Mini Apps require HTTPS in production.
- This starter does not implement full age/identity verification. Before listing age-restricted products, implement legally compliant age verification, delivery restrictions, tax handling, and local regulatory checks for every market served.
