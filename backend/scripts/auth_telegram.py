"""Interactive one-time Telegram login helper. Generates local session + StringSession."""

from __future__ import annotations

import asyncio
from telethon import TelegramClient
from telethon.sessions import StringSession

from backend.app.config import get_settings


async def main() -> None:
    settings = get_settings()
    if not settings.telegram_api_id or not settings.telegram_api_hash:
        print("Error: Set TELEGRAM_API_ID and TELEGRAM_API_HASH in .env first (from https://my.telegram.org).")
        return

    settings.session_file_path.parent.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(str(settings.session_file_path), settings.telegram_api_id, settings.telegram_api_hash)
    await client.start()

    me = await client.get_me()
    print(f"\nLogged in as: {me.first_name} (@{me.username})")
    string_session = StringSession.save(client.session)
    print("\nLocal session file saved at:", settings.session_file_path)
    print("\nFor ₹0 cloud deployment (Render / GitHub Actions), copy this TELEGRAM_SESSION_STRING into your secrets:")
    print(string_session)

    print("\nYour recent groups/channels:")
    async for dialog in client.iter_dialogs(limit=25):
        if dialog.is_group or dialog.is_channel:
            print(f"  ID: {dialog.id:<16} | Name: {dialog.name}")

    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
