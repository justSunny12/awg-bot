"""store.py — хранилище модуля notify.mail: учётная запись ящика и итог проверки.

Всё лежит ключами состояния модуля: логин, пароль и отметка последней проверки. Серверы ящика здесь
не хранятся — это настройки модуля (`model.IMAP_HOST` …), их пишет и читает модуль через `Conf`.

Отметка проверки — строка `ok|<момент>` или `fail|<момент>|<что ответил сервер>`, пустая — проверки
не было. Вид строки прежний: её читают экраны и копия, а у второго сервера пары она своя (местный
ключ).
"""
from __future__ import annotations

from typing import ContextManager, Final

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners

OWNER: Final = "agent.notify.mail"
MODULE: Final = "notify.mail"
LOGIN: Final = "email_login"
PASSWORD: Final = "email_password"
CHECK: Final = "email_check"


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict)

    def tx(self, *, immediate: bool = False) -> ContextManager[object]:
        return self._kernel.tx(immediate=immediate, owner=MODULE)

    def snapshot(self) -> ContextManager[None]:
        """Пачка чтений одного ответа — состояние базы на вход."""
        return self._kernel.snapshot()

    def _get(self, key: str) -> str:
        return self._state.get(key) or ""

    def _put(self, key: str, value: str) -> None:
        # то же значение не пишется вовсе: запись того же — всё равно событие журнала пары и страница на диск
        self._state.put(key, value, skip_same=True)

    # ── учётная запись ───────────────────────────────────────────────────────

    def login(self) -> str:
        return self._get(LOGIN)

    def password(self) -> str:
        return self._get(PASSWORD)

    def creds_put(self, login: str, password: str) -> None:
        self._put(LOGIN, login)
        self._put(PASSWORD, password)

    def forget(self) -> None:
        """Учётная запись и отметка проверки — пустыми строками, как прежде: ключ остаётся, у второго
        сервера пары пустое значение доезжает журналом."""
        self._put(LOGIN, "")
        self._put(PASSWORD, "")
        self._put(CHECK, "")

    # ── отметка проверки ─────────────────────────────────────────────────────

    def check(self) -> tuple[str, str, str]:
        """(`ok`|`fail`|"", момент, что ответил сервер); отметки нет — три пустых."""
        parts = self._get(CHECK).split("|", 2)
        if len(parts) < 2:
            return "", "", ""
        return parts[0], parts[1], (parts[2] if len(parts) > 2 else "")

    def check_put(self, ok: bool, at: str, said: str = "") -> None:
        self._put(CHECK, f"ok|{at}" if ok else f"fail|{at}|{said}")

    def check_drop(self) -> None:
        self._put(CHECK, "")


__all__ = ["Store", "table_of"]
