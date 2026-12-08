"""Manage the Telegram webhook manually.

    python scripts/set_webhook.py set [https://your-app.onrender.com]
    python scripts/set_webhook.py info
    python scripts/set_webhook.py delete
"""
import json
import sys

import _bootstrap  # noqa: F401
from bot.messages import COMMAND_DESCRIPTIONS
from bot.telegram_api import TelegramAPI
from config import Config


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else "info"
    cfg = Config.from_env()
    tg = TelegramAPI(cfg.telegram_bot_token)
    if action == "set":
        base = sys.argv[2] if len(sys.argv) > 2 else cfg.public_url
        if not base.startswith("https://"):
            print("Provide the public HTTPS URL: python scripts/set_webhook.py set https://your-app.onrender.com")
            return 1
        url = base.rstrip("/") + "/webhook"
        tg.set_webhook(url, cfg.telegram_webhook_secret)
        tg.set_my_commands(COMMAND_DESCRIPTIONS)
        print(f"Webhook set to {url} and command menu updated.")
    elif action == "delete":
        tg.delete_webhook()
        print("Webhook deleted.")
    info = tg.get_webhook_info()
    print(json.dumps({k: v for k, v in info.items() if k != "ip_address"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
