"""api.py — договор gw.svc.

Модуль объявляет ядру (`gw/svc/build.py` → `Built`): такт `gw.svc.scan` (раз в `SCAN_EVERY_S`, сдвиг 40 %, первый —
через 2–5 мин). Часть канала (`gw/svc/serves.py::Part`): исходящее `svc`, входящее `peer_svc`, ответ `peer_svc_ack`
(причина — `wire.gwchan.reasons.SvcWhy`), поле `hello.svc_hash`. Событий не выпускает; проверки группы `svc`
уведомлений не дают.

Свои серверы обзор mDNS отдаёт записями типом (`dns.mdns_browse`); записи соседей перед применением чистятся по
подсетям соседей (`wire.gwchan.services.clean`: запись с адресом вне подсетей соседей не проходит). Помощника записей
нет — ответ `host` с `k="no_helper"` (своего кода в `SvcWhy` нет), записи откладываются до такта. Записи не
применились из-за поломки на шлюзе — шлюз просит прислать их снова сам, свой список `svc` заново, когда канал говорит,
что пора (`gw.channel.retry_due("peer_svc")`).
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.gw.host.model import Probe
from awgbot.agent.gw.mon.model import Check
from awgbot.agent.gw.svc.model import Smb
from awgbot.proto.ops import act, read


class Api(Protocol):
    @read
    @rule(ADMINS, via=ON_HOST)
    def state(self) -> Smb | None:
        """SMB в туннеле по последнему такту (обзора или монитора); такта ещё не было — `None`. Мгновенная."""

    @act(time="script")
    @internal
    def scan(self) -> bool:
        """Обзор mDNS своей сети: появление — сразу, исчезновение — после `GONE_AFTER` обзоров подряд. Список
        изменился — серверу, если сессия открыта. Ответ — изменился ли. Зовут такт и `gw.mon.repair`. Хост."""

    @act(time="script")
    @internal
    def observe(self, probe: Probe) -> tuple[Smb | None, tuple[Check, ...]]:
        """Шаг такта монитора: отложенные записи соседей (помощник появился) — применить и ответить серверу;
        состояние и проверки группы `svc` по строкам юнита из обхода `gw.host` того же такта (`probe.env`; своего
        чтения в такте нет). Не прочитаны — прежнее состояние и проверка `smb_own` `ok=None` (`unread`). Хост."""


_ALL: Final = frozenset({"state", "scan", "observe"})
SERVED: Final = {"gateway": _ALL}
