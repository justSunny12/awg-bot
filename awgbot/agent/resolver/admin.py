"""admin.py — резолвер администратора: второй экземпляр резолвера на своём адресе в туннеле.

Отдаёт записи сервисов локальных сетей шлюзов устройствам администратора (какие — решает `slots`),
остальное — резолверу пользователей. Адрес годится только частный вне подсетей пользователей: адрес
из них (например, резолвер пользователей) правило «:53 — только администратору» отрезало бы от DNS
всех; иначе — умолчание со строкой журнала.

Поставлен — обязан отвечать: от него DNS всех устройств администратора с конфигом, выданным после
его установки. Тревога — обычным событием, не критическим (ломает DNS только администратору), со
второго такта молчания подряд; «сказано» — по доставке (действия `resolver.admin_alert_armed` /
`_disarmed`).
"""
from __future__ import annotations

import ipaddress
import logging
from typing import Final

from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers import api as peers_api
from awgbot.agent.resolver import _common
from awgbot.agent.resolver._host import Host
from awgbot.agent.resolver._net import Net
from awgbot.agent.resolver.model import ADMIN_DEFAULT, ADMIN_DNS, NOT_INSTALLED, RECORD, Admin, Digest, Record
from awgbot.agent.resolver.store import Store
from awgbot.core.dns.model import SmbService
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Net4

log = logging.getLogger("awgbot.agent.resolver")


class AdminDns:
    def __init__(self, *, store: Store, host: Host, conf: Conf, events: Emitter, peers: peers_api.Ifaces,
                 net: Net) -> None:
        self._store: Final = store
        self._host: Final = host
        self._conf: Final = conf
        self._events: Final = events
        self._peers: Final = peers
        self._net: Final = net

    def addr(self) -> Addr4:
        raw = str(self._conf.get(ADMIN_DNS) or ADMIN_DEFAULT).strip()
        try:
            ip = ipaddress.IPv4Address(raw)
        except ValueError:
            log.warning("app.client_config.admin_dns «%s» — не адрес, беру %s", raw, ADMIN_DEFAULT)
            return Addr4(ADMIN_DEFAULT)
        if not any(ip in n for n in _common.RFC1918) or any(ip in n for n in _common.nets_of(self._peers.ifaces())):
            log.warning("app.client_config.admin_dns %s — нужен частный адрес вне подсетей пользователей, беру %s",
                        ip, ADMIN_DEFAULT)
            return Addr4(ADMIN_DEFAULT)
        return Addr4(str(ip))

    def _installed(self) -> bool | None:
        try:
            return bool(self._host.admin_state().installed)
        except HostRefused as e:
            log.info("резолвер администратора: состояние не прочитано: %s", e)
            return None

    def admin(self) -> Admin:
        addr = self.addr()
        installed = self._installed()
        serving: bool | None = None
        if installed is not None:
            serving = installed and self._net.answers(addr)
        return Admin(addr=addr, installed=installed, serving=serving)

    def ensure(self) -> bool:
        """Поставить или подтянуть к адресу резолвера пользователей (переезд меняет его), к адресу из
        настройки и к юниту из поставки; служба хоста трогает демон только при изменении конфига или
        юнита."""
        users = self._host.users_state()
        if not users.installed or not users.listen:
            return False
        _common.ran_ok(self._host.admin_ensure(str(users.listen[0]), self.addr()))
        return True

    def records_put(self, records: list[Record], nets: list[Net4], digest: Digest) -> bool:
        # резолвера нет — это скажет сама служба хоста (`unavailable{why: admin_dns}`): лишнее чтение
        # состояния перед записью ничего не добавляет
        services = [SmbService(name=r.name, host=r.host, addr=r.addr, port=r.port) for r in records]
        try:
            return self._host.records_put(services, [str(n) for n in nets], str(digest))
        except HostRefused as e:
            if e.refusal.code == "invalid":
                raise ApiError("failed", {"why": RECORD}) from None
            if e.refusal.code == "unavailable" and e.refusal.why == "admin_dns":
                raise ApiError("failed", {"why": NOT_INSTALLED}) from None
            raise

    def intercept_refresh(self) -> bool:
        """Таблицу перехвата `:53` пользователей — заново: адрес резолвера пользователей мог смениться, а
        таблица называет его прямо (и выводит адрес резолвера администратора из-под перехвата). Где
        обвязка маршрутизации не закреплена, перехвата и не должно быть — `False`."""
        try:
            ran = self._host.intercept_apply()
        except HostRefused as e:
            if e.refusal.code == "unavailable" and e.refusal.why == "not_deployed":
                return False
            raise
        _common.ran_ok(ran)
        return True

    def tick(self) -> None:
        installed = self._installed()
        if installed is None:
            return                                   # не узнать — не «снят» и не «молчит»
        if not installed:
            self._store.admin_failed_put(False)      # снят и поставлен заново — счёт молчания с нуля
            return
        addr = self.addr()
        alive = self._net.answers(addr)
        with self._store.snapshot():
            said, failed = self._store.admin_alert(), self._store.admin_failed()
        if alive:
            self._store.admin_failed_put(False)
        elif not said and not failed:
            self._store.admin_failed_put(True)       # первый такт отказа — ждём второго
            log.warning("резолвер администратора не ответил — проверю на следующем такте")
            return
        if alive and said:
            self._events.emit(ev.evt_dns_admin_resolver_restored)
        elif not alive and not said:
            self._events.emit(ev.evt_dns_admin_resolver_down, "", {"address": str(addr)})


__all__ = ["AdminDns"]
