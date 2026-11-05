"""ops.py — исполнение команд модуля iface на хосте."""
from __future__ import annotations

from typing import Final

from awgbot.common import timeouts
from awgbot.core.iface import dump
from awgbot.core.iface.model import PeerState
from awgbot.core.os.host import Host
from awgbot.proto.types import IfName

# программе — меньше, чем классу операции: отказ программы должен успеть уйти ответом
READ_S: Final = timeouts.LOCAL_READ - 1.0


class Iface:
    def __init__(self, host: Host) -> None:
        self._host: Final = host

    def show(self, iface: IfName) -> tuple[PeerState, ...]:
        return dump.parse(self._host.run(["awg", "show", iface, "dump"], timeout=READ_S).out)
