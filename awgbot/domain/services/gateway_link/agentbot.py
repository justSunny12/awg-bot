"""agentbot.py — токен и имя бота агента по слотам.

Токен лежит в файле окружения установки — его читает и пишет этот пакет (порт
модуля слотов агента); кто такой бот слота — у модуля (`agent/slots/token/ops.py`).
"""

from __future__ import annotations

import os
import re
from typing import Optional
from awgbot.domain.services.types import ServiceError
from awgbot.util import kvfile
from .common import log


class AgentBotMixin:
    """Токен и имя бота агента по слотам."""
    # ── токен бота-агента: свой у каждого слота (два агента на одном токене
    # перехватывали бы апдейты друг у друга), спрашивается один раз на слот ──
    _GW_TOKEN_ENV = "GW_BOT_TOKEN"

    def _gw_token_env(self, slot_id: Optional[int]) -> str:
        return self._GW_TOKEN_ENV if not slot_id or int(slot_id) == 1 else f"{self._GW_TOKEN_ENV}_{int(slot_id)}"

    @staticmethod
    def _env_path() -> str:
        return os.environ.get("AWG_BOT_ENV", "/etc/awg-bot/env")

    def gw_token_env_info(self, slot_id: Optional[int]) -> tuple[str, str]:
        """(имя переменной, путь к env) токена бота слота — для строки о том,
        что убрать руками, когда запись env не удалась."""
        return self._gw_token_env(slot_id), self._env_path()

    def gw_bot_token(self, slot_id: Optional[int] = None) -> str:
        """Токен бота шлюза слота из env. Пусто — ещё не спрашивали."""
        return kvfile.get_line(self._env_path(), self._gw_token_env(slot_id))

    # ── кто такой бот шлюза: username и имя из getMe по токену слота ───────
    _GW_BOT_ME_KEY = "gw_bot_me"

    def gw_bot_identity(self, slot_id: Optional[int]) -> dict:
        """{'username', 'name'} бота шлюза слота: из кэша getMe по токену, а без
        него — из снимка канала. Пусто — не спрашивали, токен сменился или канал
        ещё не поднимался."""
        return self.agent.token.identity(slot_id)

    def set_gw_bot_identity(self, slot_id: Optional[int], username: str, name: str) -> None:
        self.agent.token.set_identity(slot_id, username, name)

    def gw_bot_identity_missing(self) -> list[int]:
        """Слоты, у которых токен есть, а ответа Telegram ещё нет."""
        return self.agent.token.identity_missing()

    def forget_gw_bot_token(self, slot_id: Optional[int] = None) -> None:
        """Убрать токен бота слота из env (снятие слота) и память getMe."""
        try:
            if not kvfile.set_line(self._env_path(), self._gw_token_env(slot_id), None):
                return                                    # env нет — убирать нечего
        except OSError as e:
            log.warning("gateway_remove: токен слота %s не убран из env: %s", slot_id, e)
        try:
            from awgbot.runtime import gwbotme
            gwbotme.forget(int(slot_id or 1))
        except Exception:                                 # noqa: BLE001
            pass

    def set_gw_bot_token(self, token: str, slot_id: Optional[int] = None) -> None:
        """Запомнить токен агента. Хранение осознанное: без него перевыпуск
        файла первого применения (переустановили машину-шлюз, сменили её)
        снова требовал бы идти в BotFather. Уровень доверия тот же, что у
        приватных ключей, которые в этом файле и так лежат."""
        token = str(token).strip()
        if not re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{20,}", token):
            raise ServiceError("это не похоже на токен бота — жду строку вида 123456789:AA…")
        path = self._env_path()
        try:
            # атомарно: усечение с последующей записью при ENOSPC оставляло
            # пустой env — и основной бот не стартовал
            kvfile.set_line(path, self._gw_token_env(slot_id), token)
        except OSError as e:
            raise ServiceError(f"не записать {path}: {e}")
