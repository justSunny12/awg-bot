"""ops.py — исполнение команд модуля net: сокет по назначению — дескриптором.

Назначение (`model.Purpose`) — строка таблицы `RULES`: в каком пространстве
сокет (`None` — в пространстве самой службы хоста, оно же хоста), какого вида,
что из адреса, порта и интерфейса вызывающий обязан назвать, а чего называть
не вправе. Имена пространств служба хоста знает сама (их же поднимают скрипты
зоны и зондов модуля zone; задаёт окружение юнита, `Paths`) — от вызывающего их нет.

Интерфейс для привязки — только интерфейс AWG, поднятый в ядре (`awg show
interfaces`): привязать сокет агента к внешнему интерфейсу хоста этой
операцией нельзя. Сокет создаётся, настраивается и привязывается здесь;
дескриптор после ответа закрывает диспетчер (у вызывающего — копия).
"""
from __future__ import annotations

import errno
import logging
import re
import socket
from dataclasses import dataclass
from typing import Callable, Final, Literal

from awgbot.common import timeouts
from awgbot.core.net.model import LISTEN_BACKLOG, PORT_FLOOR, Purpose
from awgbot.core.os import netns
from awgbot.core.os.host import Host, errno_word
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Addr4, Fd, IfName, Port

log = logging.getLogger("awgbot.core")

Space = Literal["host", "quorum", "zone"]
Kind = Literal["udp", "tcp_listen"]
Need = Literal["must", "never"]
SHOW_S: Final = timeouts.LOCAL_READ - 1.0        # `awg show interfaces`: ответ успевает уйти в класс «чтение»
_NAME: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")   # имя пространства — та же форма, что у модуля zone


@dataclass(frozen=True)
class Rule:
    space: Space
    kind: Kind
    addr: Need
    port: Need
    iface: Need


RULES: Final[dict[str, Rule]] = {
    "quo_probe": Rule("quorum", "udp", addr="must", port="never", iface="never"),
    "quo_responder": Rule("host", "udp", addr="must", port="must", iface="must"),
    "guest_channel": Rule("zone", "tcp_listen", addr="never", port="must", iface="never"),
    "uplink_dns": Rule("host", "udp", addr="never", port="never", iface="must"),
}


class Net:
    def __init__(self, host: Host, *, quo_ns: str, zone_ns: str) -> None:
        """`quo_ns` и `zone_ns` — имена пространств зондов кворума и гостевой зоны
        (те, что поднимают скрипты модуля zone)."""
        for name in (quo_ns, zone_ns):
            if _NAME.fullmatch(name) is None:
                raise ValueError(f"имя пространства {name!r} не по форме")
        self._host: Final = host
        self._spaces: Final[dict[str, str | None]] = {"host": None, "quorum": quo_ns, "zone": zone_ns}

    def socket(self, purpose: Purpose, addr: Addr4 | None = None, port: Port | None = None,
               iface: IfName | None = None) -> Fd:
        rule = RULES.get(purpose)
        if rule is None:                                 # кодек пускает только перечень; второй рубеж
            raise invalid("purpose", "unknown")
        for name, value, need in (("addr", addr, rule.addr), ("port", port, rule.port), ("iface", iface, rule.iface)):
            if need == "must" and value is None:
                raise invalid(name, "missing")
            if need == "never" and value is not None:
                raise invalid(name, "extra")
        if port is not None and port < PORT_FLOOR:
            raise invalid("port", "privileged")
        if iface is not None and iface not in self._awg_ifaces():
            raise ApiError("failed", {"why": "no_iface"})
        space = self._spaces[rule.space]
        make = _maker(rule, addr, port, iface)
        try:
            sock = make() if space is None else netns.listen_in(netns.path_of(space), make)
        except netns.NetnsError as e:
            if e.why == "netns":
                raise ApiError("unavailable", {"why": "netns"}) from None
            if e.why == "no_ns":
                raise ApiError("failed", {"why": "no_ns"}) from None
            raise ApiError("failed", {"why": "ns", "detail": errno_word(e)}) from None
        except _DeviceError as e:
            raise ApiError("failed", {"why": "device", "detail": errno_word(e.cause)}) from None
        except OSError as e:
            raise ApiError("failed", {"why": "bind", "detail": errno_word(e)}) from None
        return Fd(sock.detach())

    def _awg_ifaces(self) -> frozenset[str]:
        done = self._host.run(["awg", "show", "interfaces"], timeout=SHOW_S)
        return frozenset(done.out.split())


def _maker(rule: Rule, addr: str | None, port: int | None, iface: str | None) -> Callable[[], socket.socket]:
    def make() -> socket.socket:
        if rule.kind == "udp":
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        else:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if iface is not None:
                try:
                    netns.bind_device(s, iface)
                except OSError as e:
                    raise _DeviceError(e) from None
            if rule.kind == "tcp_listen":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(("0.0.0.0", int(port or 0)))
                s.listen(LISTEN_BACKLOG)
            elif addr is not None:
                s.bind((str(addr), int(port or 0)))
        except BaseException:
            s.close()
            raise
        return s
    return make


class _DeviceError(Exception):
    """Привязка к интерфейсу отказала — отдельно от отказа адреса и порта."""

    def __init__(self, cause: OSError) -> None:
        super().__init__(cause.errno or errno.EIO)
        self.cause = cause
