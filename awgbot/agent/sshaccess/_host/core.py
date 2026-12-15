"""core.py — сторона хоста модуля sshaccess над клиентом службы хоста."""
from __future__ import annotations

import logging
import time
from typing import Callable, Final, Sequence

from awgbot.agent.kernel.host import HostClient, HostRefused, wait
from awgbot.agent.sshaccess.model import KIND
from awgbot.core.host import api as host_api
from awgbot.core.host.model import PORT_PUT_S, PortHolder, PortPut, SshdOwner
from awgbot.core.job import api as job_api
from awgbot.core.job.model import JobHow, Started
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

    def effective(self) -> Sequence[int]:
        return tuple(int(p) for p in self._host.sshd_effective())

    def port_busy(self, port: int) -> PortHolder | None:
        return self._host.port_busy(Port(int(port)))

    def port_start(self, port: int) -> str:
        return str(self._host.sshd_port_put(Port(int(port))).job)

    def port_wait(self, job: str) -> tuple[Ran[JobHow], PortPut | None]:
        ran = wait(self._client, Started(job=job), PORT_PUT_S, monotonic=self._monotonic)
        if ran.end == "ok":
            return ran, None
        try:
            return ran, self._host.port_put_result(job)
        except HostRefused as e:
            # итог задания уже есть: без его данных отказ всё равно назовёт причину кодом
            log.warning("sshd: данные итога смены порта не прочитаны: %s", e)
            return ran, None

    def changing(self) -> bool:
        return any(j.kind == KIND for j in self._client.of("job", job_api.Api).running())


__all__ = ["Core"]
