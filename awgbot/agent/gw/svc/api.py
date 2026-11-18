"""api.py — договор gw.svc.

Модуль объявляет ядру (`gw/svc/build.py` → `Built`): такт `gw.svc.scan` (раз в `SCAN_EVERY_S`, сдвиг 40 %, первый —
через 2–5 мин). Часть канала (`gw/svc/serves.py::Part`): исходящее `svc`, входящее `peer_svc`, ответ `peer_svc_ack`
(причина — `wire.gwchan.reasons.SvcWhy`), поле `hello.svc_hash`. Событий не выпускает; проверки группы `svc`
уведомлений не дают.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.gw.mon.model import Check
from awgbot.agent.gw.svc.model import Smb
from awgbot.proto.ops import act, read


class Api(Protocol):
    @read
    @rule(ADMINS, via=ON_HOST)
    def state(self) -> Smb | None:
        """SMB в туннеле по последнему такту; такта ещё не было — `None`. Мгновенная."""

    @act(time="script")
    @internal
    def scan(self) -> bool:
        """Обзор mDNS своей сети: появление — сразу, исчезновение — после `GONE_AFTER` обзоров подряд. Список
        изменился — серверу, если сессия открыта. Ответ — изменился ли. Зовут такт и `gw.mon.repair`. Хост."""

    @act(time="script")
    @internal
    def observe(self) -> tuple[Smb | None, tuple[Check, ...]]:
        """Шаг такта монитора: отложенные записи соседей (помощник появился) — применить и ответить серверу;
        состояние и проверки группы `svc`. Хост."""


_ALL: Final = frozenset({"state", "scan", "observe"})
SERVED: Final = {"gateway": _ALL}
