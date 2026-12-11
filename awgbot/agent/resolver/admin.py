"""admin.py — резолвер администратора: второй экземпляр резолвера на своём адресе в туннеле.

Отдаёт записи сервисов локальных сетей шлюзов устройствам администратора (какие — решает `slots`),
остальное — резолверу пользователей. Адрес годится только частный вне подсетей пользователей: адрес
из них (например, резолвер пользователей) правило «:53 — только администратору» отрезало бы от DNS
всех; иначе — умолчание со строкой журнала.

Поставлен — обязан отвечать: от него DNS всех устройств администратора с конфигом, выданным после
его установки. Тревога — обычным событием, не критическим (ломает DNS только администратору), со
второго такта молчания подряд; «сказано» — по доставке (действия `resolver.admin_alert_armed` /
`_disarmed`). Ждущее слово, переставшее быть правдой, снимается с нити на переходе: ответил при несказанной
тревоге — ждущая тревога; перестал отвечать при сказанной — ждущий отбой. Отметка первого отказа ставится и при
сказанной тревоге: по ней виден переход «отвечал → не ответил».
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
from awgbot.agent.resolver.model import (ADMIN_DEFAULT, ADMIN_DNS, NOT_INSTALLED, RECORD, Admin, AdminState, Digest,
                                         Record)
from awgbot.agent.resolver.store import Store
from awgbot.core.dns.model import SmbService
from awgbot.proto import events as ev
from awgbot.proto import events_load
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
        self._warned: str | None = None                   # о каком негодном значении строка уже есть

    def addr(self) -> Addr4:
        raw = str(self._conf.get(ADMIN_DNS) or ADMIN_DEFAULT).strip()
        try:
            ip = ipaddress.IPv4Address(raw)
        except ValueError:
            return self._fallback(f"«{raw}» — не адрес")
        # подсеть прежнего основного занята, пока его строка стоит: адрес в ней резолверу администратора не годится
        users = _common.nets_of([*self._peers.ifaces(), *self._peers.former()])
        if not any(ip in n for n in _common.RFC1918) or any(ip in n for n in users):
            return self._fallback(f"{ip} — нужен частный адрес вне подсетей пользователей")
        self._warned = None
        return Addr4(str(ip))

    def _fallback(self, why: str) -> Addr4:
        # адрес спрашивают каждая сборка таблицы файервола, значения обвязки и такт: строка журнала — раз
        # на негодное значение, а не на каждое обращение
        if self._warned != why:
            self._warned = why
            log.warning("app.client_config.admin_dns %s, беру %s", why, ADMIN_DEFAULT)
        return Addr4(ADMIN_DEFAULT)

    def _installed(self) -> bool | None:
        try:
            return bool(self._host.admin_state().installed)
        except HostRefused as e:
            log.info("резолвер администратора: состояние не прочитано: %s", e)
            return None

    def state(self) -> AdminState:
        return AdminState(addr=self.addr(), installed=self._installed())

    def admin(self) -> Admin:
        st = self.state()
        serving: bool | None = None
        if st.installed is not None:
            serving = st.installed and self._net.answers(st.addr, refusal_is_answer=True)
        return Admin(addr=st.addr, installed=st.installed, serving=serving)

    def ensure(self) -> bool:
        """Поставить или подтянуть к адресу резолвера пользователей (переезд меняет его), к адресу из
        настройки и к юниту из поставки; служба хоста трогает демон только при изменении конфига или
        юнита. Поставлен впервые — запись своей отметки: до сверки файервола «:53 из туннеля» пускало бы
        к нему любое устройство. Прежнее состояние не узнать — тоже запись: лишняя сверка дешевле
        пропущенной."""
        users = self._host.users_state()
        if not users.installed or not users.listen:
            return False
        before = self._installed()
        # апстрим — адрес в подсети основного, если его слушают: первый слушаемый мог умереть с прежним
        main = _common.main_of(self._peers)
        own = str(_common.first_addr(main)) if main is not None else ""
        listen = [str(a) for a in users.listen]
        _common.ran_ok(self._host.admin_ensure(own if own in listen else listen[0], self.addr()))
        if before is not True:
            self._store.admin_fresh()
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

    def tick(self) -> None:
        installed = self._installed()
        if installed is None:
            return                                   # не узнать — не «снят» и не «молчит»
        if not installed:
            self._store.admin_failed_put(False)      # снят и поставлен заново — счёт молчания с нуля
            return
        addr = self.addr()
        # пересыльщик к резолверу пользователей: его отказ — отказ апстримов, о котором тревожит резолвер пользователей
        alive = self._net.answers(addr, refusal_is_answer=True)
        # отметка края, снятие и слово — одной транзакцией: снятие на краю разовое, и если оно отказало (замок
        # записи занят), отметка не должна остаться записанной — иначе края больше нет и ждущее слово дойдёт
        with self._store.tx():
            said, failed = self._store.admin_alert(), self._store.admin_failed()
            if alive:
                self._store.admin_failed_put(False)
                if failed and not said:
                    self._withdraw()                 # ждущая тревога уже не правда
            elif not failed:
                self._store.admin_failed_put(True)
                if said:
                    self._withdraw()                 # ждущий отбой уже не правда
                else:
                    log.warning("резолвер администратора не ответил — проверю на следующем такте")
                    return                           # первый такт отказа — ждём второго
            if alive and said:
                self._events.emit(ev.evt_dns_admin_resolver_restored)
            elif not alive and not said:
                self._events.emit(ev.evt_dns_admin_resolver_down, "", {"address": str(addr)})

    def _withdraw(self) -> None:
        self._events.withdraw(events_load.thread_key(ev.evt_dns_admin_resolver_down))


__all__ = ["AdminDns"]
