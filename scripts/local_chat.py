"""Chat with the bot in your terminal — real Gemini + your configured storage, no Telegram needed.

    STORAGE_BACKEND=memory python scripts/local_chat.py      # quick try, nothing persisted
    python scripts/local_chat.py                             # uses Google Sheets from .env

Type messages or commands exactly as in Telegram (e.g. "/today"). Ctrl+C to quit.
Buttons are shown as [callback_data]; type "!<callback_data>" to press one, e.g. "!dup:save".
"""
import itertools
import re

import _bootstrap  # noqa: F401
from config import Config
from container import build_container


class ConsoleTelegram:
    def send_message(self, chat_id, text, reply_markup=None, parse_mode="HTML"):
        plain = re.sub(r"<[^>]+>", "", text).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
        print("\n🤖 " + plain.replace("\n", "\n   "))
        if reply_markup:
            buttons = [f"{b['text']} [{b['callback_data']}]" for row in reply_markup["inline_keyboard"] for b in row]
            print("   Buttons: " + " | ".join(buttons))

    def send_photo(self, chat_id, png, caption=""):
        with open("chart.png", "wb") as fh:
            fh.write(png)
        print(f"\n🖼  Chart saved to chart.png — {caption}")

    def send_chat_action(self, *a, **k):
        pass

    def answer_callback_query(self, *a, **k):
        pass

    def clear_inline_keyboard(self, *a, **k):
        pass


def main() -> None:
    cfg = Config.from_env()
    user_id = next(iter(sorted(cfg.authorized_user_ids)), None)
    if user_id is None:
        raise SystemExit("Set AUTHORIZED_USER_IDS in .env first (your Telegram user ID).")
    c = build_container(cfg, telegram=ConsoleTelegram())
    c.ensure_ready()
    ids = itertools.count(1)
    print(f"Local chat as user {user_id}. Storage: {cfg.storage_backend}. Try: 'did 3 sets of 15 pushups'")
    while True:
        try:
            text = input("\n🧑 ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not text:
            continue
        uid = next(ids)
        chat = {"id": user_id, "type": "private"}
        if text.startswith("!"):
            c.handler.handle_update({"update_id": uid, "callback_query": {
                "id": str(uid), "from": {"id": user_id}, "data": text[1:], "message": {"message_id": uid, "chat": chat}}})
        else:
            c.handler.handle_update({"update_id": uid, "message": {
                "message_id": uid, "from": {"id": user_id}, "chat": chat, "text": text}})


if __name__ == "__main__":
    main()
