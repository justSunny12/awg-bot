"""store.py — хранилище модуля notify.mail: учётная запись ящика и итог проверки.

Всё лежит ключами состояния модуля (`st_mail`): логин, пароль и отметка
последней проверки. Серверы ящика здесь не хранятся — это настройки
установки, их читает и пишет сборка.

Отметка проверки — строка `ok|<момент>` или `fail|<момент>|<что ответил
сервер>`, пустая — проверки не было. Вид строки прежний: её читают экраны и
копия, а у второго сервера пары она своя (местный ключ).
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final

from awgbot.agent.kernel import state, storebase
from awgbot.agent.kernel.db import Kernel

LOGIN: Final = "email_login"
PASSWORD: Final = "email_password"
CHECK: Final = "email_check"


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        """Пачка чтений одного ответа — состояние базы на вход."""
        return self._kernel.snapshot()

    def _get(self, key: str) -> str:
        return state.get(self._db.conn(), key) or ""

    def _put(self, key: str, value: str) -> None:
        # то же значение не пишется вовсе: запись того же — всё равно событие
        # журнала пары и страница на диск
        state.put(self._db.conn(), key, value, skip_same=True)

    # ── учётная запись ───────────────────────────────────────────────────────

    def login(self) -> str:
        return self._get(LOGIN)

    def password(self) -> str:
        return self._get(PASSWORD)

    def creds_put(self, login: str, password: str) -> None:
        self._put(LOGIN, login)
        self._put(PASSWORD, password)

    def forget(self) -> None:
        """Учётная запись и отметка проверки — пустыми строками, как прежде:
        ключ остаётся, у второго сервера пары пустое значение доезжает журналом."""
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

    def check_put(self, ok: bool, at: str, detail: str = "") -> None:
        self._put(CHECK, f"ok|{at}" if ok else f"fail|{at}|{detail}")

    def check_drop(self) -> None:
        self._put(CHECK, "")
