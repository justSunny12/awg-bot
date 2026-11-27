"""ops.py — исполнение команд модуля net: сокет по назначению — дескриптором.

Назначение (`model.Purpose`) — строка таблицы `RULES`: что из адреса, порта и
интерфейса вызывающий обязан назвать, а чего называть не вправе. Сокет — в
пространстве самой службы хоста, оно же хоста.

Интерфейс для привязки — только интерфейс AWG, поднятый в ядре (`awg show
interfaces`): привязать сокет агента к внешнему интерфейсу хоста этой
операцией нельзя. Сокет создаётся, настраивается и привязывается здесь;
дескриптор после ответа закрывает диспетчер (у вызывающего — копия).
"""
from __future__ import annotations

import errno
import logging
import socket
from dataclasses import dataclass
from typing import Final, Literal

from awgbot.common import timeouts
from awgbot.core.net.model import PORT_FLOOR, Purpose
from awgbot.core.os import netns
from awgbot.core.os.host import Host, errno_word
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Addr4, Fd, IfName, Port

log = logging.getLogger("awgbot.core")

Need = Literal["must", "never"]
SHOW_S: Final = timeouts.LOCAL_READ - 1.0        # `awg show interfaces`: ответ успевает уйти в класс «чтение»


@dataclass(frozen=True)
class Rule:
    addr: Need
    port: Need
    iface: Need


RULES: Final[dict[str, Rule]] = {
    "uplink_dns": Rule(addr="never", port="never", iface="must"),
}


class Net:
    def __init__(self, host: Host) -> None:
        self._host: Final = host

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
        try:
            sock = _make(addr, port, iface)
        except _DeviceError as e:
            raise ApiError("failed", {"why": "device", "detail": errno_word(e.cause)}) from None
        except OSError as e:
            raise ApiError("failed", {"why": "bind", "detail": errno_word(e)}) from None
        return Fd(sock.detach())

    def _awg_ifaces(self) -> frozenset[str]:
        done = self._host.run(["awg", "show", "interfaces"], timeout=SHOW_S)
        return frozenset(done.out.split())


def _make(addr: str | None, port: int | None, iface: str | None) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if iface is not None:
            try:
                netns.bind_device(s, iface)
            except OSError as e:
                raise _DeviceError(e) from None
        if addr is not None:
            s.bind((str(addr), int(port or 0)))
    except BaseException:
        s.close()
        raise
    return s


class _DeviceError(Exception):
    """Привязка к интерфейсу отказала — отдельно от отказа адреса и порта."""

    def __init__(self, cause: OSError) -> None:
        super().__init__(cause.errno or errno.EIO)
        self.cause = cause
