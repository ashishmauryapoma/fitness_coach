"""Flask entry point: health checks, Telegram webhook and the daily-report cron hook.

Run in production with:  gunicorn app:app  (see Procfile / render.yaml — 1 worker, several threads)
"""
from __future__ import annotations

import atexit
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from flask import Flask, jsonify, request

try:  # local development convenience; Render injects env vars directly
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

from config import Config, ConfigError
from container import Container, build_container
from database.sheets_client import StorageError
from utils.logging_setup import setup_logging
from utils.security import verify_secret

logger = logging.getLogger("app")
VERSION = "1.0.0"


def create_app(config: Config | None = None, container: Container | None = None,
               start_background: bool = True, synchronous: bool = False) -> Flask:
    if config is None:
        config = Config.from_env()
    setup_logging(config.log_level, config.log_json,
                  secrets=[config.telegram_bot_token, config.gemini_api_key, config.telegram_webhook_secret,
                           config.cron_secret])
    container = container or build_container(config)
    app = Flask(__name__)
    app.config["JSON_SORT_KEYS"] = False
    app.extensions["coach"] = container
    started_at = datetime.now(timezone.utc)
    executor = None if synchronous else ThreadPoolExecutor(max_workers=4, thread_name_prefix="update")

    def process(update: dict) -> None:
        try:
            container.ensure_ready()
            container.handler.handle_update(update)
        except Exception:  # noqa: BLE001 - background worker must never die
            logger.exception("Failed to process update", extra={"update_id": update.get("update_id")})

    @app.get("/")
    def root():
        return jsonify({"status": "ok", "service": "AI Fitness Coach", "version": VERSION})

    @app.get("/health")
    def health():
        storage = container.backend.health()
        body = {
            "status": "ok" if storage.get("ok") else "degraded",
            "version": VERSION,
            "uptime_seconds": int((datetime.now(timezone.utc) - started_at).total_seconds()),
            "storage": storage,
            "gemini": {"configured": bool(config.gemini_model), "model": config.gemini_model},
            "telegram": {"webhook_configured": bool(config.webhook_url)},
            "scheduler": {"enabled": config.enable_scheduler and config.daily_report_enabled,
                          "report_time": config.daily_report_time.strftime("%H:%M"),
                          "timezone": config.timezone},
            "authorized_users": len(config.authorized_user_ids),
        }
        return jsonify(body), (200 if storage.get("ok") else 503)

    @app.post("/webhook")
    def webhook():
        if not verify_secret(request.headers.get("X-Telegram-Bot-Api-Secret-Token"), config.telegram_webhook_secret):
            logger.warning("Rejected webhook call with invalid secret from %s", request.remote_addr)
            return jsonify({"ok": False}), 403
        update = request.get_json(silent=True)
        if not isinstance(update, dict) or not isinstance(update.get("update_id"), int):
            return jsonify({"ok": False, "error": "bad request"}), 400
        try:
            container.ensure_ready()
            if not container.dedup.claim(update["update_id"]):
                logger.info("Duplicate update ignored", extra={"update_id": update["update_id"]})
                return jsonify({"ok": True, "duplicate": True})
        except StorageError:
            # Telegram will retry later; nothing was processed.
            logger.exception("Storage unavailable during dedup")
            return jsonify({"ok": False}), 503
        if executor is None:
            process(update)
        else:
            executor.submit(process, update)
        return jsonify({"ok": True})

    @app.post("/tasks/daily-report")
    def daily_report_task():
        if not config.cron_secret or not verify_secret(request.headers.get("X-Cron-Secret"), config.cron_secret):
            return jsonify({"ok": False}), 403
        container.ensure_ready()
        force = request.args.get("force") == "1"
        result = container.notifications.run_due_reports(force=force)
        return jsonify({"ok": True, "sent": len(result["sent"]), "skipped": len(result["skipped"]),
                        "failed": len(result["failed"])})

    @app.errorhandler(404)
    def not_found(_):
        return jsonify({"ok": False, "error": "not found"}), 404

    @app.errorhandler(500)
    def server_error(_):
        return jsonify({"ok": False, "error": "internal error"}), 500

    if start_background:
        _startup(container)
        if executor is not None:
            atexit.register(executor.shutdown, wait=False)
    return app


def _startup(container: Container) -> None:
    config = container.config
    try:
        container.ensure_ready()
    except Exception:  # noqa: BLE001 - retried lazily on the first request
        logger.exception("Storage initialisation failed at startup; will retry on first request")
    if config.auto_set_webhook and config.webhook_url:
        try:
            container.telegram.set_webhook(config.webhook_url, config.telegram_webhook_secret)
            from bot.messages import COMMAND_DESCRIPTIONS

            container.telegram.set_my_commands(COMMAND_DESCRIPTIONS)
            logger.info("Telegram webhook registered at %s", config.webhook_url)
        except Exception:  # noqa: BLE001
            logger.exception("Webhook registration failed; run scripts/set_webhook.py manually")
    elif not config.webhook_url:
        logger.warning("PUBLIC_URL/RENDER_EXTERNAL_URL not set — webhook not registered automatically")
    if not config.authorized_user_ids:
        logger.warning("AUTHORIZED_USER_IDS is empty: the bot will refuse everyone and reply with their user ID")
    if config.enable_scheduler and config.daily_report_enabled:
        container.notifications.start_scheduler()
        atexit.register(container.notifications.shutdown)


def _module_app() -> Flask | None:
    if os.environ.get("FITNESS_COACH_SKIP_APP_INIT") == "1":
        return None
    try:
        return create_app()
    except ConfigError as exc:
        print(f"Configuration error:\n{exc}", file=sys.stderr)
        raise


app = _module_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    app.run(host="0.0.0.0", port=port)  # type: ignore[union-attr]
