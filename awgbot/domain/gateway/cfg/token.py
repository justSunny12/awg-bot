"""token.py — токен бота шлюза с сервера AWG: getMe новым токеном (токен живой), запись в env, перезапуск агента после ответа серверу.

Тела — у модуля документа агента шлюза (`agent/gw/cfg/_token.py`); здесь прежние
имена методов и то, что для модуля ходит наружу и пишет файл: getMe новым
токеном (через аплинк, как вся связь агента с Telegram) и строка BOT_TOKEN в
env агента.
"""
from __future__ import annotations

import json
import os
import urllib.error

from awgbot.agent.gw.cfg._token import CFG_TOKEN_NOTE_KEY as _NOTE_KEY  # noqa: F401 — прежнее имя
from awgbot.domain.gateway.agentmods import gw
from awgbot.util import net4

GETME_TIMEOUT = 10          # с — getMe новым токеном (через аплинк, как вся связь агента с Telegram)


class CfgTokenMixin:
    """Токен меняют аварийно: старый к этому моменту мёртв, новый может довезти
    только канал. Агент проверяет, что токен живой (getMe назвал тот же id, что
    в токене); записали — ответ серверу, затем перезапуск агента вне своего cgroup."""

    @staticmethod
    def _cfg_env_path() -> str:
        return os.environ.get("AWG_BOT_ENV", "/etc/awg-bot/env")

    def cfg_token_print(self) -> str:
        return gw(self).cfg.token_print()

    @staticmethod
    def _cfg_token_getme(token: str) -> tuple[str, int]:
        """("ok", id) | ("bad", 0) — Telegram токен не принял | ("net", 0) — не ответил."""
        try:
            with net4.urlopen(f"https://api.telegram.org/bot{token}/getMe",
                                        timeout=GETME_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        except urllib.error.HTTPError as e:
            return ("bad", 0) if e.code in (401, 404) else ("net", 0)
        except (OSError, ValueError):
            return "net", 0
        if not data.get("ok"):
            return "bad", 0
        try:
            return "ok", int((data.get("result") or {}).get("id") or 0)
        except (TypeError, ValueError):
            return "bad", 0

    def cfg_token_apply(self, value: dict) -> dict:
        """{"state": same | applied | failed | retry, "error"}. applied — env
        переписан, нужен перезапуск агента (его делает клиент канала после
        ответа серверу)."""
        return gw(self).cfg.token_apply(value)

    def _cfg_token_write(self, token: str) -> None:
        """BOT_TOKEN в env агента — атомарно, прочие строки как были."""
        from awgbot.util import kvfile
        kvfile.set_line(self._cfg_env_path(), "BOT_TOKEN", token)

    def _cfg_token_drop(self) -> None:
        """Шлюз без бота: строки BOT_TOKEN в env агента — прочь, прочие как были."""
        from awgbot.util import kvfile
        kvfile.set_line(self._cfg_env_path(), "BOT_TOKEN", None)

    def cfg_token_note_pending(self) -> bool:
        """После перезапуска: бот поднялся на токене с сервера — надо сказать."""
        return gw(self).cfg.token_note_pending()

    def cfg_token_note_clear(self) -> None:
        """Сказали — метку прочь (не дошло — останется до следующего старта)."""
        gw(self).cfg.token_note_clear()
