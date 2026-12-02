"""serves.py — исполнение портов, которые модуль gw.cfg ставит нижним.

Строятся только над `Api`, который отдала `gw/cfg/build.py` (над чужим объектом — `AssemblyError`).

- `Part` — порт `gw.channel.Part`: входящее `cfg` — проверить, применить, поставить `cfg_ack` в очередь канала;
  полей `hello` нет (отпечатки стоящего едут снимком — `prints`).
- `Asker` — порт `gw.ask.Asker`: вопросы разделов `uplink`, `admin`, `mail` и ответ человека на них.
"""
from __future__ import annotations

import logging
import re
from typing import Final, Mapping

from awgbot.agent.gw.ask.model import Answered, Question, Section
from awgbot.agent.gw.cfg import answer, apply, reply
from awgbot.agent.gw.cfg.api import Api
from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.ops import Cfg
from awgbot.agent.gw.cfg.store import MODULE
from awgbot.agent.gw.channel import needs as channel_needs
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire.gwchan.doc import Ack, Print
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.gw.cfg")

SECTIONS: Final[tuple[Section, ...]] = ("uplink", "admin", "mail")
_PRINT: Final = re.compile(r"[0-9a-f]{16}")              # отпечаток документа — форма `hex16` словаря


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
            gen, digest = body.get("gen"), body.get("hash")
            if not isinstance(digest, str) or _PRINT.fullmatch(digest) is None:
                return
            why = reply.refused(e) if isinstance(e, (HostRefused, ApiError)) else reply.reason("unknown")
            reply.queue(self._ctx, Ack(gen=gen if isinstance(gen, int) and not isinstance(gen, bool) else 0,
                                       hash=digest, applied=(), wait={}, declined={}, failed={"*": why}, retry=True))


class Asker:
    def __init__(self, cfg: Api) -> None:
        self._ctx: Final = _ctx(cfg)

    def sections(self) -> tuple[Section, ...]:
        return SECTIONS

    def pending(self) -> list[Question]:
        return answer.pending(self._ctx)

    def answer(self, section: Section, server_print: Print, accept: bool) -> Answered:
        return answer.answer(self._ctx, section, server_print, accept)


__all__ = ["Asker", "Part", "SECTIONS"]
