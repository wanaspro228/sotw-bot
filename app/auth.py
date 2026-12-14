import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

from fastapi import HTTPException, Request

from app.config import settings


def verify_telegram_init_data(init_data: str) -> dict:
    """Verify Telegram Mini App initData and return its signed user object."""
    if not init_data or len(init_data) > 16_384:
        raise HTTPException(status_code=401, detail="Telegram authentication required")

    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
        values = dict(pairs)
        received_hash = values.pop("hash")
        auth_date = int(values["auth_date"])
        user = json.loads(values["user"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise HTTPException(status_code=401, detail="Invalid Telegram initData")

    if not isinstance(user, dict) or not isinstance(user.get("id"), int):
        raise HTTPException(status_code=401, detail="Invalid Telegram user")

    now = int(time.time())
    if auth_date > now + 60 or now - auth_date > 86_400:
        raise HTTPException(status_code=401, detail="Telegram session expired")

    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(values.items())
    )
    secret_key = hmac.new(
        b"WebAppData",
        settings.bot_token.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    calculated_hash = hmac.new(
        secret_key,
        data_check_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(calculated_hash, received_hash):
        raise HTTPException(status_code=401, detail="Telegram signature mismatch")

    return user


async def require_telegram_user(request: Request) -> dict:
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    return verify_telegram_init_data(init_data)
