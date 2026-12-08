"""Dependency wiring. Tests inject fakes for the backend, Gemini and Telegram."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Any

from ai.exercise_parser import ExerciseParser
from ai.fitness_analyzer import FitnessAnalyzer
from ai.gemini_client import GeminiClient
from ai.workout_planner import WorkoutPlanner
from bot.telegram_api import TelegramAPI
from config import Config
from database.exercise_repository import ExerciseRepository
from database.profile_repository import ProfileRepository
from database.progress_repository import ProgressRepository
from database.sheets_client import GoogleSheetsBackend, InMemoryBackend
from database.state_repository import StateRepository, UpdateDeduplicator
from services.notification_service import NotificationService
from services.recommendation_service import RecommendationService
from services.workout_service import WorkoutService

logger = logging.getLogger(__name__)


@dataclass
class Container:
    config: Config
    backend: Any
    gemini: Any
    telegram: Any
    exercises: ExerciseRepository
    profiles: ProfileRepository
    progress: ProgressRepository
    state: StateRepository
    dedup: UpdateDeduplicator
    workout: WorkoutService
    recommendations: RecommendationService
    notifications: NotificationService
    handler: Any = None
    _ready: bool = field(default=False, repr=False)
    _ready_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def ensure_ready(self) -> bool:
        """Create/verify the spreadsheet schema once. Safe to call repeatedly."""
        if self._ready:
            return True
        with self._ready_lock:
            if not self._ready:
                self.backend.ensure_schema()
                self._ready = True
        return True


def build_container(config: Config, backend=None, gemini=None, telegram=None) -> Container:
    tz = config.tz
    if backend is None:
        if config.storage_backend == "memory":
            logger.warning("STORAGE_BACKEND=memory: data is NOT persistent (local testing only)")
            backend = InMemoryBackend()
        else:
            backend = GoogleSheetsBackend(config.google_service_account_info or {}, config.google_sheets_id,
                                          config.spreadsheet_title, config.share_spreadsheet_with)
    gemini = gemini or GeminiClient(config.gemini_api_key, config.gemini_model, config.gemini_timeout_seconds)
    telegram = telegram or TelegramAPI(config.telegram_bot_token)

    exercises = ExerciseRepository(backend, tz)
    profiles = ProfileRepository(backend, tz)
    progress_repo = ProgressRepository(backend, tz)
    state = StateRepository(backend, tz)
    dedup = UpdateDeduplicator(backend, tz)

    analyzer = FitnessAnalyzer(gemini)
    parser = ExerciseParser(gemini, config.max_log_age_days)
    planner = WorkoutPlanner(gemini)
    workout = WorkoutService(parser, exercises, progress_repo, profiles, state, tz,
                             config.duplicate_window_minutes, config.max_log_age_days, analyzer)
    recs = RecommendationService(planner, analyzer, exercises, progress_repo, profiles, tz)
    notifications = NotificationService(config, telegram, state, recs, analyzer)

    container = Container(config=config, backend=backend, gemini=gemini, telegram=telegram, exercises=exercises,
                          profiles=profiles, progress=progress_repo, state=state, dedup=dedup, workout=workout,
                          recommendations=recs, notifications=notifications)
    from bot.handlers import BotHandler  # local import avoids a cycle (handlers -> commands -> services)

    container.handler = BotHandler(container)
    return container
