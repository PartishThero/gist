"""List joined Telegram groups and their exact numeric IDs."""

from __future__ import annotations

import asyncio
from backend.app.config import get_settings
from backend.app.telegram_sync import _build_client


async def main() -> None:
    settings = get_settings()
    client = _build_client(settings)
    await client.connect()
    if not await client.is_user_authorized():
        print("Not logged in yet. Run: python -m backend.scripts.auth_telegram")
        await client.disconnect()
        return

    print("\nJoined groups & channels:")
    async for dialog in client.iter_dialogs(limit=40):
        if dialog.is_group or dialog.is_channel:
            print(f"  TELEGRAM_GROUP_ID={dialog.id:<16} | {dialog.name}")
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
