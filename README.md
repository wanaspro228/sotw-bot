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
4. Copy `.env.example` to `.env` and set `BOT_TOKEN`, `ADMIN_GROUP_ID`, `ADMIN_IDS`, and `WEBAPP_URL`.
5. Install dependencies and run:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
python -m app.main
```

The API serves the Mini App at `/` and catalog at `/api/products`.

## Telegram configuration
- Set the bot's Web App URL to the public HTTPS URL serving this app.
- `WEBAPP_URL` should be that same URL, for example `https://shop.example.com/`.
- Set `ADMIN_GROUP_ID` to the group chat ID (usually a negative number).
- `ADMIN_IDS` is a comma-separated list of numeric Telegram user IDs permitted to run `/add` and manage orders.
- The bot must be a member of the admin group.

## Important deployment/security notes
- Telegram Mini Apps require HTTPS in production.
- This starter validates incoming order JSON and checks that the sender is the Telegram user who submitted `web_app_data`. For production, also validate Telegram `initData` server-side for API requests and add rate limiting.
- Keep `.env` private. Do not commit bot tokens or database files.
- This project is a technical starter, not legal advice. Before listing age-restricted products, implement legally compliant age verification, delivery restrictions, tax handling, and local regulatory checks for every market you serve. Do not treat a client-side age checkbox as identity verification.
- Product image URLs are optional. Uploading and managing images is not included in this starter.
