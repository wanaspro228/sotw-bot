# Smoke on the Water (SOTW)

Telegram shop starter project: Aiogram 3 bot + FastAPI + SQLAlchemy Async + SQLite + Telegram Mini App.

## Features
- `/start`: opens the Mini App.
- `/help`: next client message is forwarded to the admin group.
- Client text messages are relayed to the admin group; admins can reply to the bot's group message to answer the client.
- Mini App orders arrive through Telegram `web_app_data`, are stored in SQLite, and receive admin Accept/Reject buttons.
- `/add`: admin-only FSM to add a product.
- `GET /api/products` and `GET /api/products/{id}`.
- Database tables are created automatically; demo products are inserted when the catalog is empty.

## Setup

1. Use Python 3.11.
2. Create a bot with BotFather and configure its Mini App URL.
3. Create an admin group, add the bot, and allow it to send messages.
4. Copy `.env.example` to `.env` and fill in the values locally.
5. Install dependencies and run:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
python -m app.main
```

The API serves the Mini App at `/` and catalog at `/api/products`.

## Environment variables

- `BOT_TOKEN`: Telegram bot token from BotFather.
- `ADMIN_GROUP_ID`: admin group chat ID (usually negative).
- `ADMIN_IDS`: comma-separated numeric Telegram user IDs allowed to manage products and orders.
- `WEBAPP_URL`: public HTTPS URL serving the Mini App.
- `DATABASE_URL`: SQLAlchemy async database URL; defaults to local SQLite.
- `API_HOST` and `API_PORT`: API bind address and port.

For Amvera or another host, add these values in the service's environment-variable settings. Do not upload the real `.env` file or paste secrets into chat/issues/logs.

## Telegram configuration

- Set the bot's Web App URL to the public HTTPS URL serving this app.
- `WEBAPP_URL` should be that same URL, for example `https://shop.example.com/`.
- The bot must be a member of the admin group.

## Security and production limitations

- **If a real bot token was ever committed to this repository, revoke it in @BotFather and issue a new one immediately.** Removing `.env` in this branch does not erase the token from earlier Git history; that history must be rewritten separately.
- Telegram Mini Apps require HTTPS in production.
- Presence of `initData` in browser JavaScript is not authentication. Verify Telegram Mini App `initData` on the server before trusting user identity or exposing user-specific operations.
- Add request rate limiting and server-side order idempotency before production use.
- This starter does not implement full age/identity verification. Before listing age-restricted products, implement legally compliant age verification, delivery restrictions, tax handling, and local regulatory checks for every market served. A client-side age checkbox is not identity verification.
- Product image upload/management is not included in this starter.
