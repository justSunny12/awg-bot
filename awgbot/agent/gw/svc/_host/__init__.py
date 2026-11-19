"""_host — сторона хоста модуля gw.svc: обзор mDNS своей сети (`dns.mdns_ready`, `dns.mdns_browse`), записи
серверов соседних сетей в резолвер шлюза (`lan.services_put` → ожидание задания), отдаёт ли их свой резолвер
(`dns.query_local`), юнит avahi (`unit.state`).

Шаблона файла резолвера в агенте нет: записи едут типом, файл собирает служба хоста. Отказ службы хоста —
`kernel.host.HostRefused` как есть: обзор, не удавшийся вовсе, — не «серверов нет». Исполнение — `core.Core` над
клиентом службы хоста.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.core.dns.model import MdnsFound, Qtype, SmbService
from awgbot.core.job.model import JobHow
from awgbot.core.model import Ran
from awgbot.core.unit.model import UnitState


class Host(Protocol):
    def browse_ready(self) -> bool:
        """Есть ли программа обзора mDNS (пакет avahi-utils)."""
        ...

    def browse(self) -> Sequence[MdnsFound]:
        """Серверы SMB, объявленные в своей сети."""
        ...

    def put(self, services: Sequence[SmbService], nets: Sequence[str]) -> Ran[JobHow]:
        """Записи соседей в резолвер шлюза заданием и его исход (пусто — записи снимаются)."""
        ...

    def query(self, name: str, qtype: Qtype) -> Sequence[str]:
        """Что отдаёт свой резолвер по имени (запрос наружу не уходит); записи нет — пусто."""
        ...

    def avahi(self) -> UnitState:
        """Юнит avahi-daemon."""
        ...


__all__ = ["Host"]
