"""ops.py — исполнение команд модуля host: операции договора над частями модуля
(порт sshd — `sshd.py`)."""
from __future__ import annotations

from typing import Final

from awgbot.core.host.model import SshdOwner, Started
from awgbot.core.host.sshd import Sshd
from awgbot.core.os.host import Host
from awgbot.core.os.jobs import Jobs
from awgbot.proto.types import Port


class HostOps:
    def __init__(self, host: Host, jobs: Jobs) -> None:
        self._sshd: Final = Sshd(host, jobs)

    def port_busy(self, port: Port) -> str:
        return self._sshd.port_busy(port)

    def sshd_effective(self) -> tuple[Port, ...]:
        return self._sshd.effective()

    def sshd_listening(self) -> tuple[Port, ...]:
        return self._sshd.listening()

    def sshd_owner(self) -> SshdOwner:
        return self._sshd.owner()

    def omv_firewall_rules(self) -> int:
        return self._sshd.omv_firewall_rules()

    def sshd_port_put(self, port: Port) -> Started:
        return self._sshd.port_put(port)
