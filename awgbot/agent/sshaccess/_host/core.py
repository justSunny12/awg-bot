"""core.py — сторона хоста модуля sshaccess над клиентом службы хоста."""
from __future__ import annotations

import logging
import time
from typing import Callable, Final, Sequence

from awgbot.agent.kernel.host import HostClient, HostRefused, wait
from awgbot.core.host import api as host_api
from awgbot.core.host.model import PORT_PUT_S, PortHolder, PortPut, SshdOwner
from awgbot.core.job.model import JobHow
from awgbot.core.model import Ran
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.sshaccess")


class Core:
    def __init__(self, host: HostClient, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._client: Final = host
        self._host: Final = host.of("host", host_api.Api)
        self._monotonic: Final = monotonic

    def listening(self) -> Sequence[int]:
        return tuple(int(p) for p in self._host.sshd_listening())

    def owner(self) -> SshdOwner:
        return self._host.sshd_owner()

    def port_busy(self, port: int) -> PortHolder | None:
        return self._host.port_busy(Port(int(port)))

    def port_put(self, port: int) -> tuple[Ran[JobHow], PortPut | None]:
        started = self._host.sshd_port_put(Port(int(port)))
        job = wait(self._client, started, PORT_PUT_S, monotonic=self._monotonic)
        ran = job.ran if job.ran is not None else Ran[JobHow](end="timeout")
        if ran.end == "ok":
            return ran, None
        try:
            return ran, self._host.port_put_result(started.job)
        except HostRefused as e:
            # итог задания уже есть: без его данных отказ всё равно назовёт причину кодом
            log.warning("sshd: данные итога смены порта не прочитаны: %s", e)
            return ran, None


__all__ = ["Core"]
