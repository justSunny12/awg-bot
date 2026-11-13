"""ops.py — исполнение договора модуля resolver: свой резолвер пользователей.

Адреса DNS выдаваемых конфигов, подсеть пользователей и адрес двойников
переезда — настройки установки: их читает и пишет сборка портом, при каждом
обращении (правка из чата действует сразу). Резолвер на хосте — тоже порт
сборки: стоит ли он, отвечает ли адрес, жив ли юнит, просьбы поставить и
снять адрес. Отказ службы хоста порт отдаёт исключением `Refused` с её
ответом; модуль решает, что он значит для шага: на старте переезда — отказ
наверх (рождать двойников с мёртвым DNS нельзя), на финале и отмене —
строка журнала, шаг идёт дальше.

Решение администратора и отметки такта — в хранилище модуля. Слово такта
(резолвер молчит, снова отвечает) — событие очереди администратору тем же
шагом, что ставит отметку «сказано».
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Final, Protocol

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter, LogEmitter
from awgbot.agent.resolver.model import Decision, Mode, Prefix, ResolverInfo, ResolverNote
from awgbot.agent.resolver.store import Store
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Addr4

# строки журнала — под прежним именем: переезд кода в модуль журнал службы не меняет
log = logging.getLogger("awgbot.domain.privatedns")

DECISIONS: Final = ("", "pending", "dismissed")


class Refused(Exception):
    """Служба хоста не выполнила просьбу порта; текст — её ответ."""


class Host(Protocol):
    """Резолвер пользователей на хосте — порт сборки."""

    def installed(self) -> bool:
        """Резолвер на хосте поставлен (слушает хоть один адрес)."""

    def is_private(self, addr: str) -> bool:
        """Адрес из частного диапазона — отвечать на нём должен этот хост."""

    def addr_of(self, prefix: str) -> str:
        """Адрес резолвера в подсети пользователей; пустой префикс — пусто."""

    def probe(self, addr: str) -> bool:
        """Ответил ли адрес на запрос DNS с хоста (с повторами)."""

    def unit_active(self) -> bool | None:
        """Жив ли юнит резолвера; `None` — не узнать."""

    def listen(self, addr: str) -> None:
        """Слушать ещё и `addr`; резолвера нет — поставить с ним. Отказ — `Refused`."""

    def unlisten(self, addr: str) -> None:
        """Снять `addr`, если его слушают. Отказ — `Refused`."""

    def ensure_dropin(self) -> str:
        """Дополнение юнита — к версии поставки; ответ — вывод скрипта. Отказ — `Refused`."""


class Settings(Protocol):
    """Настройки установки — порт сборки (модулю они закрыты)."""

    def dns(self) -> tuple[str, str]:
        """Оба адреса DNS выдаваемых конфигов, без пробелов по краям."""

    def dns_put(self, addr: str) -> None:
        """Оба адреса DNS выдаваемых конфигов — `addr` (сначала первый, потом второй)."""

    def subnet_prefix(self) -> str:
        """Подсеть пользователей префиксом: «10.8.1»."""

    def migration_dns(self) -> str:
        """Адрес DNS двойников идущего переезда; пусто — переезд без своего DNS."""

    def migration_dns_put(self, addr: str) -> None: ...


def _nothing() -> None:
    return None


@dataclass(frozen=True)
class Ports:
    """Что модулю отдаёт сборка. `admin_follow` — резолвер администратора
    (сосед): после финала переезда он отдаёт остальное резолверу пользователей
    уже на новый адрес; не назван — шага нет."""
    host: Host
    settings: Settings
    admin_follow: Callable[[], None] = _nothing


class Resolver:
    def __init__(self, kernel: Kernel, *, ports: Ports, events: Emitter | None = None) -> None:
        self._store: Final = Store(kernel)
        self._host: Final = ports.host
        self._settings: Final = ports.settings
        self._admin_follow: Final = ports.admin_follow
        self._events: Final[Emitter] = events if events is not None else LogEmitter()

    def _mode(self, dns1: str, dns2: str) -> Mode:
        # свой — только когда оба поля на этом хосте: один публичный — утечка есть
        return "private" if self._host.is_private(dns1) and self._host.is_private(dns2) else "public"

    def _raw_decision(self) -> str:
        with self._store.snapshot():
            return self._store.decision()

    def _decision(self) -> Decision:
        # значение не из перечня (копия чужой версии) в ответ не идёт — договор его не знает
        got = self._raw_decision()
        if got == "pending":
            return "pending"
        return "dismissed" if got == "dismissed" else ""

    # ── состояние и решение ──────────────────────────────────────────────────

    def info(self) -> ResolverInfo:
        dns1, dns2 = self._settings.dns()
        return ResolverInfo(dns1=dns1, dns2=dns2, target=self._host.addr_of(self._settings.subnet_prefix()),
                            mode=self._mode(dns1, dns2), decision=self._decision(),
                            installed=self._host.installed())

    def decision_put(self, value: Decision) -> None:
        if value not in DECISIONS:
            raise invalid("$.value", "not_listed")
        with self._store.tx():
            self._store.decision_put(value)

    def offer_due(self) -> bool:
        # любое записанное решение гасит предложение
        return self._mode(*self._settings.dns()) == "public" and not self._raw_decision()

    def for_migration(self) -> bool:
        # «сейчас» и «при следующем переезде» оба пишут pending
        return self._mode(*self._settings.dns()) == "private" or self._raw_decision() == "pending"

    # ── переезд на новый интерфейс ───────────────────────────────────────────

    def on_migration_start(self, prefix: Prefix) -> Addr4 | None:
        if not self.for_migration():
            return None
        addr = self._host.addr_of(prefix)
        try:
            self._host.listen(addr)
        except Refused as e:
            raise ApiError("unavailable", {"via": "core", "detail": str(e)}) from None
        # адрес двойников — только после того, как на нём слушают: конфиг
        # двойника рождается с ним
        self._settings.migration_dns_put(addr)
        log.info("переезд: резолвер пользователей слушает %s", addr)
        return Addr4(addr)

    def on_promote(self, old_prefix: Prefix) -> Addr4 | None:
        addr = self._settings.migration_dns()
        if not addr:
            return None
        self._settings.dns_put(addr)
        self._settings.migration_dns_put("")
        with self._store.tx():
            self._store.decision_put("")                 # решение исполнено
        old = self._host.addr_of(old_prefix)
        if old and old != addr:
            try:
                self._host.unlisten(old)
            except Refused as e:
                log.warning("финал переезда: старый адрес резолвера %s не снят: %s", old, e)
        # резолвер администратора отдаёт остальное резолверу пользователей — на новый адрес
        # сразу, не при следующем старте (у устройств администратора иначе нет DNS); его
        # отказ финал не отменяет
        try:
            self._admin_follow()
        except Exception as e:                            # noqa: BLE001
            log.warning("финал переезда: резолвер админа не подтянут: %s", e)
        return Addr4(addr)

    def on_cancel(self) -> None:
        addr = self._settings.migration_dns()
        if not addr:
            return
        self._settings.migration_dns_put("")
        try:
            self._host.unlisten(addr)
        except Refused as e:
            log.warning("отмена переезда: адрес резолвера %s не снят: %s", addr, e)

    # ── такты ────────────────────────────────────────────────────────────────

    def ensure_dropin(self) -> None:
        if not self._host.installed():
            return
        try:
            out = self._host.ensure_dropin()
        except Refused as e:
            log.warning("резолвер: override юнита не обновлён: %s", e)
            return
        if out.strip():
            log.info("резолвер: %s", out.strip().splitlines()[-1])

    def tick(self) -> ResolverNote | None:
        # приватный DNS у пользователей — значит резолвер обязан отвечать; одна
        # неудачная проба людей без DNS не оставляет, а критичная тревога будит
        # администратора: тревога — только если молчал и прошлый такт
        dns1, dns2 = self._settings.dns()
        if self._mode(dns1, dns2) != "private":
            with self._store.tx():
                self._store.failed_put(False)        # иначе первый отказ после возврата в private — сразу тревога
            return None
        addrs = [Addr4(a) for a in dict.fromkeys((dns1, dns2)) if a]
        alive = all(self._host.probe(a) for a in addrs)
        with self._store.snapshot():
            said, failed = self._store.alerted(), self._store.failed()
        if alive:
            with self._store.tx():
                self._store.failed_put(False)
        elif not said and not failed:
            with self._store.tx():
                self._store.failed_put(True)
            log.warning("резолвер пользователей не ответил (%s) — проверю на следующем тике", ", ".join(addrs))
            return None
        if alive and said:
            with self._store.tx():
                self._store.alerted_put(False)
                self._events.emit(ev.evt_dns_resolver_restored, "", {"addresses": [str(a) for a in addrs]})
            return ResolverNote(what="restored", addrs=addrs, hint="")
        if not alive and not said:
            active = self._host.unit_active()
            with self._store.tx():
                self._store.alerted_put(True)
                if active is False:
                    self._events.emit(ev.evt_dns_resolver_down, "unit_inactive", {"addresses": [str(a) for a in addrs]})
                else:
                    self._events.emit(ev.evt_dns_resolver_down, "no_answer", {"addresses": [str(a) for a in addrs]})
            return ResolverNote(what="down", addrs=addrs, hint="unit_inactive" if active is False else "no_answer")
        return None
