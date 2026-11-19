"""serves.py — порт, который gw.reserve исполняет нижнему: часть канала шлюза `gw.channel.Part`.

Входящие слова кандидата от своего сервера (`qask`, `qtake`, `qrel`, `qneed`, `qpause`, `qstate`) — голосующему,
мимо очереди обработки (`urgent`): медленный документ в работе не должен задержать голос дольше срока «нет». Своих
полей в `hello` у части нет; начало и конец сессии её не касаются. Слова своего сервера — о его клоне у резерва
(`qask`, `qtake`, `qrel`, `qneed`: их шлёт сервер в отъезде, сам будучи кандидатом своего возврата) либо о нём самом
(`qpause` — плановая пауза; `qstate` — эпоха линии, цель неважна). Исходящее слово `qview` часть шлёт сама через
`gw.channel.send`.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.gw.channel.api import Handler
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.reserve.api import Api
from awgbot.agent.gw.reserve.ops import Reserve
from awgbot.agent.gw.reserve.store import MODULE
from awgbot.agent.gw.reserve.voter.doc import Target
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.proto.types import Port

TARGETS: Final[Mapping[Kind, Target]] = {"qask": "r", "qtake": "r", "qrel": "r", "qneed": "r", "qpause": "h",
                                         "qstate": "h"}


def _own(api: Api) -> Reserve:
    if not isinstance(api, Reserve):
        raise AssemblyError("gw.reserve: исполнитель чужой сборки")
    return api


class Part:
    def __init__(self, reserve: Api) -> None:
        self._r: Final = _own(reserve)

    def name(self) -> str:
        return MODULE

    def hello(self) -> Mapping[HelloPart, Json]:
        return {}

    def words(self) -> Mapping[Kind, Handler]:
        return {kind: self._handler(kind, target) for kind, target in TARGETS.items()}

    def urgent(self) -> frozenset[Kind]:
        return frozenset(TARGETS)

    def opened(self, server: Server) -> None:
        return None

    def closed(self) -> None:
        return None

    def port(self) -> Port | None:
        return None

    def _handler(self, kind: Kind, target: Target) -> Handler:
        def handle(body: Body) -> None:
            self._r._word(kind, body, target)
        return handle


__all__ = ["Part", "TARGETS"]
