"""parts.py — общее тела записи: имя записи, настройка провайдера из ключа, провайдер по настройке, чтение у
авторитетного сервера, своя строка автомата `record`, правка ключа одной транзакцией с замком записи."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Final, cast

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.model import Host
from awgbot.agent.reserve.record import dnsapi
from awgbot.agent.reserve.record.addr import is_ip
from awgbot.agent.reserve.record.api import DnsProvider, Http
from awgbot.agent.reserve.record.model import DnsConf
from awgbot.agent.reserve.record.needs import Configs
from awgbot.agent.reserve.record.store import PROVIDERS, Rec, Store
from awgbot.agent.reserve.record.table_model import RecordData
from awgbot.agent.reserve.res.model import Provider
from awgbot.common.dnsauth import BUDGET_S, Names

OWNER: Final = "reserve"                 # рамка записи ключа и переходов
MACHINE: Final = "record"


def provider_of(rec: Rec) -> Provider:
    """Провайдер записи: не задан или не из перечня — «вручную»."""
    return cast(Provider, rec.provider) if rec.provider in PROVIDERS else "manual"


@dataclass(frozen=True)
class Parts:
    kernel: Kernel
    engine: Engine
    store: Store
    configs: Configs
    names: Names
    http: Http
    clock: Clock
    monotonic: Callable[[], float]

    def name(self) -> Host:
        """Имя записи — адрес сервера для пользователей; адрес вместо имени — пусто (записи нет)."""
        host = str(self.configs.server_host() or "").strip().strip(".")
        return "" if not host or is_ip(host) else host

    def conf(self, rec: Rec, name: Host) -> DnsConf:
        return DnsConf(provider=provider_of(rec), name=name, token=rec.token, user=rec.user, server=rec.server)

    def auth(self, name: str, budget_s: float = BUDGET_S) -> tuple[tuple[str, ...], int]:
        """Запись A у авторитетного сервера: адреса и наименьший TTL; не прочитано — `dnsauth.DnsFault`. Итог —
        значением вызова, общего поля причины нет: такт надзора, исполнитель действий и «🧪 Проверить» читают из
        разных потоков."""
        return self.names.read(name, budget_s=budget_s)

    def provider(self, code: Provider) -> DnsProvider:
        return dnsapi.make(code, http=self.http, auth=self.auth, monotonic=self.monotonic)

    def data(self) -> RecordData:
        """Своя строка автомата `record` (последняя проба, свой адрес); строки ещё нет — начальная."""
        data = self.engine.row(MACHINE).data
        if not isinstance(data, RecordData):
            raise TypeError(f"данные строки record — {type(data).__name__}, не RecordData")
        return data

    def change(self, edit: Callable[[Rec], Rec | None]) -> Rec | None:
        """Правка ключа: чтение и запись одной транзакцией с замком записи с первой строки (вне транзакции
        вызывающего — своей); `edit` вернул `None` — ничего не пишется."""
        with self.kernel.tx(immediate=True, owner=OWNER):
            new = edit(self.store.get())
            if new is not None:
                self.store.put(new)
            return new


__all__ = ["MACHINE", "OWNER", "Parts", "provider_of"]
