"""serves.py — исполнение портов, которые модуль gw.cfg ставит нижним.

Строятся только над `Api`, который отдала `gw/cfg/build.py` (над чужим объектом — `AssemblyError`).

- `Part` — порт `gw.channel.Part`: входящее `cfg` — проверить, применить, поставить `cfg_ack` в очередь канала;
  полей `hello` нет (отпечатки стоящего едут снимком — `prints`).
- `Past` — порт `gw.join.Past`: новая команда подключения стирает присланный и не вставший аплинк прежнего сервера
  (иначе такт поставил бы его при мёртвом аплинке). Памятка применённого документа не трогается: она о стоящем на
  шлюзе, а не о сервере.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping

from awgbot.agent.gw.cfg import apply, held, reply
from awgbot.agent.gw.cfg.api import Api
from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.ops import Cfg
from awgbot.agent.gw.cfg.store import MODULE
from awgbot.agent.gw.channel import needs as channel_needs
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire.gwchan import forms
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.gw.cfg")

def _ctx(api: Api) -> Ctx:
    if not isinstance(api, Cfg):
        raise AssemblyError("исполнение порта gw.cfg — только над модулем gw.cfg этой сборки")
    return api._ctx                                      # общее исполнителя и исполнения порта — внутри пакета


class Part:
    def __init__(self, cfg: Api) -> None:
        self._ctx: Final = _ctx(cfg)

    def name(self) -> str:
        return MODULE

    def hello(self) -> Mapping[HelloPart, Json]:
        return {}

    def words(self) -> Mapping[Kind, channel_needs.Handler]:
        return {"cfg": self._cfg}

    def opened(self, server: Server) -> None:
        return None

    def closed(self) -> None:
        return None

    def port(self) -> Port | None:
        return None

    def _cfg(self, body: Body) -> None:
        """Сбой посреди документа (раздел, запись итога) — ответ всё равно: «не применён, повтори». Исход не узнан,
        а повтор безопасен — изменения считаются заново под замком применения; без ответа сервер ждал бы до своей
        сверки, не зная, что документ не дошёл. Номер и отпечаток — по форме тела, до разбора; годного отпечатка нет
        — отвечать не на что, только журнал."""
        try:
            apply.apply(self._ctx, body)
        except Exception as e:                            # noqa: BLE001 — любой сбой: ответ с повтором
            log.exception("шлюз: документ конфигурации не применён: %s", e)
            gen = body.get("gen")
            try:
                digest = str(forms.take("hex16", body.get("hash")))
            except forms.FormError:
                return
            why = reply.refused(e) if isinstance(e, (HostRefused, ApiError)) else reply.reason("unknown")
            reply.queue(self._ctx, reply.ack(gen if isinstance(gen, int) and not isinstance(gen, bool) else 0, digest,
                                             failed={"*": why}, retry=True))


class Past:
    def __init__(self, cfg: Api) -> None:
        self._ctx: Final = _ctx(cfg)

    def forget(self) -> None:
        """Запись — прочь в транзакции новой команды; записи нет — ничего не пишется."""
        held.drop(self._ctx)


__all__ = ["Part", "Past"]
