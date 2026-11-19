"""core.py — сторона хоста процесса открытия над клиентом службы хоста (класс `open`): `zone.store_mount`,
`zone.take` с итогом `job.wait`, `zone.webhook_cert`, `zone.guest_put("tg_take")`.

Отказ операции — `HostRefused` как есть; исход исполнения не `ok` (скрипт зоны отказал, срок) — `ProcRefused(код
причины или вид исхода, текст исполнителя)`. Содержимое `guest_put` уходит дескриптором временного файла (вне
хранилища: файл ложится закладкой у службы хоста).
"""
from __future__ import annotations

import tempfile
from typing import Callable, Final, Protocol

from awgbot.agent.kernel.host import HostClient, wait
from awgbot.agent.reserve.take.proc.api import ProcRefused
from awgbot.agent.reserve.take.proc.model import TakeSpec
from awgbot.core.zone import api as zone_api
from awgbot.core.zone.model import TAKE_S, CertHost, GuestFile, WebhookCert, ZoneNets
from awgbot.proto.types import Fd


class CoreProcHost:
    def __init__(self, client: HostClient, *, mono: Callable[[], float]) -> None:
        self._client: Final = client
        self._zone: Final = client.of("zone", zone_api.Api)
        self._mono: Final = mono

    def store_mount(self, nets: ZoneNets, size_mb: int) -> None:
        _ok(self._zone.store_mount(nets, size_mb))

    def take(self, nets: ZoneNets, spec: TakeSpec) -> None:
        started = self._zone.take(nets, spec.clone, spec.extras, spec.dns, spec.upstreams, spec.admin,
                                  spec.channel_port, spec.probe_addr, spec.probe_port, spec.memory_mb, spec.store_mb)
        job = wait(self._client, started, TAKE_S, monotonic=self._mono)
        if job.ran is None:
            raise ProcRefused("timeout")
        _ok(job.ran)

    def webhook_cert(self, host: CertHost) -> WebhookCert:
        return self._zone.webhook_cert(host)

    def guest_put(self, name: GuestFile, data: bytes) -> None:
        with tempfile.TemporaryFile() as f:
            f.write(data)
            f.flush()
            f.seek(0)
            self._zone.guest_put(name, Fd(f.fileno()))


class _Ran(Protocol):
    """Исход исполнения службы хоста (`core.model.Ran`): вид, причина, текст исполнителя."""
    @property
    def end(self) -> str: ...
    @property
    def why(self) -> str | None: ...
    @property
    def text(self) -> str: ...


def _ok(ran: _Ran) -> None:
    if ran.end != "ok":
        raise ProcRefused(str(ran.why or ran.end), str(ran.text or ""))


__all__ = ["CoreProcHost"]
