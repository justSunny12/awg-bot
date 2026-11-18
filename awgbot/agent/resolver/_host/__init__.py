"""_host — сторона хоста модуля resolver: резолверы пользователей и администратора у службы хоста.

Действия над резолвером пользователей — заданиями службы хоста (`dns.users_*`): сторона хоста
ставит задание и ждёт его итога (`job.wait` до `dns.model.USERS_DNS_S`), отвечает исходом `Ran`.
Резолвер администратора и перехват — исполнителем (`Ran` сразу). Отказ службы хоста —
`kernel.host.HostRefused` как есть. Исполнение — `core.Core` над клиентом службы хоста (одно на все
роли: у гостевого экземпляра модуля `dns` в сборке службы хоста нет — любой вызов отказывает).
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.core.dns.model import AdminDns, AdminHow, SmbService, UsersDns
from awgbot.core.job.model import JobHow
from awgbot.core.model import Ran


class Host(Protocol):
    def users_state(self) -> UsersDns: ...

    def users_install(self, addr: str) -> Ran[JobHow]: ...

    def users_listen_add(self, addr: str) -> Ran[JobHow]: ...

    def users_listen_drop(self, addr: str) -> Ran[JobHow]: ...

    def users_dropin(self) -> Ran[JobHow]: ...

    def admin_state(self) -> AdminDns: ...

    def admin_ensure(self, upstream: str, addr: str) -> Ran[AdminHow]: ...

    def records_put(self, services: Sequence[SmbService], nets: Sequence[str], digest: str) -> bool: ...

    def intercept_apply(self) -> Ran[AdminHow]: ...


__all__ = ["Host"]
