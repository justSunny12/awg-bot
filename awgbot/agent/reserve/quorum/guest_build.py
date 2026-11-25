"""guest_build.py — сборка лидера кворума гостевого экземпляра: автомат `quorum_lead` в базе гостя, его сторона,
ответчик клона и оборот долгой задачи.

Таблица и правила — те же, что у сервера (`lead_table`); свои у гостя — сборщик фактов и сторона над машиной клона.
Эпоха и роль журнала приходят проекцией `JrnView`: хранилище журнала сборке не нужно. Потоков сборка не открывает,
шаг старта движка зовёт общая сборка гостя; она же объявляет ядру такт и долгую задачу — входы `tick` и `run`.

Службы хоста с сокетами у гостя нет: сокет ответчика он открывает сам (`open_udp`) на втором адресе клона линии.
Адрес кладёт на интерфейс процесс открытия; пока адреса нет, сокет не открывается — обычный отказ с повтором.
"""
from __future__ import annotations

import socket
import threading
from typing import Callable, Final, Literal, Sequence

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.guest.ctl.api import HostSide
from awgbot.agent.reserve.quorum import lead_table
from awgbot.agent.reserve.quorum.api import Dgram
from awgbot.agent.reserve.quorum.dgram import ifindex
from awgbot.agent.reserve.quorum.guest_facts import GuestReader
from awgbot.agent.reserve.quorum.guest_side import GuestSide
from awgbot.agent.reserve.quorum.lead_machine import LeadMachine
from awgbot.agent.reserve.quorum.lead_needs import ServerName
from awgbot.agent.reserve.quorum.responder import Responder
from awgbot.agent.reserve.quorum.sock_model import RespOpen
from awgbot.agent.reserve.quorum.sockets import Sockets
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.proto.types import Addr4, Fd, Port


def open_udp(addr: Addr4, port: Port) -> Fd:
    """Сокет UDP на адресе и порту без привязки к интерфейсу (`sock_model.RespOpen`); дескриптор отдан целиком."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind((str(addr), int(port)))
    except BaseException:
        sock.close()                             # не привязался — дескриптор не утекает до следующего повтора
        raise
    return Fd(sock.detach())


class GuestQuo:
    """`quorum.api.GuestQuorum`: входы стороны и оборот долгой задачи; `side` и `task` открыты общей сборке гостя
    (карточке — `side.count()`)."""

    def __init__(self, side: GuestSide, task: Sockets) -> None:
        self.side: Final = side
        self.task: Final = task

    def members_in(self, l: Side | None, members: Sequence[Node], timing: TimingDigits | None, port: int,
                   active: bool) -> None:
        self.side.members_in(l, members, timing, port, active)

    def tick(self) -> None:
        self.side.tick()

    def linked(self) -> None:
        self.side.linked()

    def run(self, stop: threading.Event) -> None:
        self.task.run(stop)

    def phase(self) -> Literal["", "waiting", "voting"]:
        return self.side.phase()


def build_guest_lead(engine: Engine, ctl: HostSide, clock: Clock, mono: Callable[[], float], *,
                     name: ServerName | None = None, peer_name: ServerName | None = None,
                     traffic: traffic_api.Api | None = None) -> GuestSide:
    reader = GuestReader(engine, name=name, peer_name=peer_name)
    engine.register(lead_table.spec(reader, clock), view=lead_table.view)
    return GuestSide(engine, ctl, clock, mono, reader, LeadMachine(clone=True), traffic=traffic)


def build_guest(engine: Engine, ctl: HostSide, net: Callable[[], Dgram], clock: Clock, mono: Callable[[], float], *,
                opener: RespOpen | None = None, name: ServerName | None = None,
                peer_name: ServerName | None = None, traffic: traffic_api.Api | None = None) -> GuestQuo:
    side = build_guest_lead(engine, ctl, clock, mono, name=name, peer_name=peer_name, traffic=traffic)
    responder = Responder(side, None, None, net, mono, ifindex, opener=opener or open_udp)
    return GuestQuo(side, Sockets(side, responder))


__all__ = ["GuestQuo", "build_guest", "build_guest_lead", "open_udp"]
