"""ops.py — исполнение договора модуля access: кто действует (`whoami`) и что ответ устарел
(`changed`).

Проверки прав для диспетчера — не методы исполнителя: они в `guard.py` над тем же общим
(`_core.Core`), исполнитель операций провода других публичных методов не имеет.

Ответ «кто я» интерфейс помнит короткое время, чтобы не спрашивать агента на каждое событие. Что
ответ устарел, интерфейс сам узнать не может: запись сделал другой актор, другой вход (терминал,
такт, вторая сторона пары). Поэтому пишущий зовёт `changed` в своей транзакции, а модуль
выпускает сигнал каталога: он уходит после коммита пишущего и не уходит при откате.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access._core import ROLE_ORDER, Core
from awgbot.agent.access.model import Standing, Who
from awgbot.proto.types import Actor

SIGNAL: Final = "sig_access_changed"
_NAME_MAX: Final = 128                                   # как поле `Who.name`


class Access:
    def __init__(self, core: Core) -> None:
        self._core: Final = core

    def whoami(self) -> Who:
        actor = self._core.actor()
        # без актора `whoami` не зовут: с провода отказ `denied{actor}` приходит раньше тела, свои вызывающие
        # (`blocks`, `devices`, `subscription`) при пустом акторе его не спрашивают
        assert actor is not None
        with self._core.snapshot():
            seen = self._core.look(actor)
        state: Standing = "active" if seen.profile is not None else ("invited" if seen.holder is not None else "none")
        return Who(actor=Actor(actor), participant=seen.participant,
                   roles=[r for r in ROLE_ORDER if r in seen.roles], profile=seen.profile, holder=seen.holder,
                   held=list(seen.held), name=seen.name[:_NAME_MAX], state=state)

    def changed(self, actor: Actor | None = None) -> None:
        self._core.events.signal(SIGNAL, {"actor": actor} if actor is not None else {})


__all__ = ["Access", "SIGNAL"]
