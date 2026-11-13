"""peermenu.py — часть хранилища бота: срок «👤 Меню пользователя» у администратора второго сервера.

Он ещё и пользователь этого сервера: нажал «👤 Меню пользователя» — на время сессии охрана входа
ведёт его как пользователя (шаг роли пропускается), потом снова роль. Это отметка интерфейса бота,
а не факт агента: агент о ней не знает и роль аккаунта от неё не меняется.

Только память процесса: перезапуск бота сессию снимает — человек снова видит экран роли и
открывает меню заново. В файл хранилища, перенос и приём отметка не идёт.
"""
from __future__ import annotations

import time

TTL_SECONDS = 30 * 60.0


class PeerMenu:
    def __init__(self) -> None:
        self._until: dict[int, float] = {}

    def on(self, uid: int) -> None:
        self._until[int(uid)] = time.monotonic() + TTL_SECONDS

    def off(self, uid: int) -> None:
        self._until.pop(int(uid), None)

    def active(self, uid: int) -> bool:
        until = self._until.get(int(uid))
        if until is None:
            return False
        if until < time.monotonic():
            self._until.pop(int(uid), None)
            return False
        return True
