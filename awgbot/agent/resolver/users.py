"""users.py — резолвер пользователей: выдаваемые адреса, решение администратора, окно переезда, проба.

Адреса DNS выдаваемых конфигов — настройки модуля, читаются при каждом обращении (правка из чата
действует сразу). Свой резолвер слушает первый адрес подсети пользователей (`peers.ifaces`). Зачем
адрес частный: публичный резолвер в поле DNS браузер молча переводит на DoH мимо любого перехвата,
и условная маршрутизация у такого пользователя работает «через раз».

Окно переезда: перед рождением двойников резолвер слушает адрес подсети нового интерфейса — адрес
в настройку `app.awg.migration_dns` пишется только после того, как на нём слушают (конфиг двойника
рождается с ним); не вышло — отказ наверх (рождать двойников с мёртвым DNS нельзя). На финале адреса не
прочитаны или прежний не снят — отказ наверх: «не узнать» — не «снято», и переезд держит прежний интерфейс до
повтора. Отказ исполнителя `last_addr` — ответ, а не незнание: адрес последний, снимать его нельзя никогда, и повтор
шёл бы вечно, — строка журнала, шаг пройден. Отмены у резолвера нет:
двойники с людьми живут дальше, и адрес их DNS остаётся слушаться.

Тревога — по факту, не по одной пробе: первый такт молчания только запоминается, второй подряд —
тревога (одна неудачная проба людей без DNS не оставляет, а критичная тревога будит
администратора); восстановление — одно слово. Пока свой экземпляр в льготе после запуска (вердикт привязки «ждём»),
проба не судится вовсе. В режиме `public` резолвер не проверяется, а тревога, сказанная в
`private`, снимается без слов. Отметка «сказано» помнит подсказку: по ней привязка экземпляра решает, назван ли уже
незапущенный юнит.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers import api as peers_api
from awgbot.agent.resolver import _common
from awgbot.agent.resolver._host import Host
from awgbot.agent.resolver._net import Net
from awgbot.agent.resolver.model import DNS1, DNS2, MOVING_DNS, Decision, Dns, Hint, Mode, Users
from awgbot.agent.resolver.store import Store
from awgbot.core.job.model import JobHow
from awgbot.core.model import Ran, Warn
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Addr4, IfName

log = logging.getLogger("awgbot.agent.resolver")

DECISIONS: Final[frozenset[str]] = frozenset({"none", "pending", "dismissed"})
DNSMASQ_OFF: Final[Warn] = "dnsmasq_disabled"     # предупреждение скрипта: системный dnsmasq выключен
THREAD: Final = "dns_resolver"                    # нить тревоги резолвера пользователей (`events.toml`)
LAST_ADDR: Final = "last_addr"                    # отказ исполнителя: адрес последний, снять — оставить без DNS


class UsersDns:
    def __init__(self, *, store: Store, host: Host, conf: Conf, events: Emitter, peers: peers_api.Ifaces,
                 net: Net) -> None:
        self._store: Final = store
        self._host: Final = host
        self._conf: Final = conf
        self._events: Final = events
        self._peers: Final = peers
        self._net: Final = net

    # ── адреса и режим ───────────────────────────────────────────────────────

    def dns(self) -> tuple[Addr4, Addr4]:
        return Addr4(str(self._conf.get(DNS1) or "").strip()), Addr4(str(self._conf.get(DNS2) or "").strip())

    @staticmethod
    def mode(dns1: str, dns2: str) -> Mode:
        # свой — когда на этом хосте всё, что выдаётся: публичный рядом со своим — утечка есть, а пустое второе поле
        # никакого адреса не выдаёт
        given = [a for a in (dns1, dns2) if a]
        return "private" if given and all(_common.private(a) for a in given) else "public"

    def own(self) -> Addr4:
        main = _common.main_of(self._peers)
        return _common.first_addr(main) if main is not None else Addr4("")

    def _decision(self) -> Decision:
        with self._store.snapshot():
            return self._store.decision()

    def users(self) -> Users:
        dns1, dns2 = self.dns()
        installed: bool | None = None
        listen: list[Addr4] | None = None
        active: bool | None = None
        try:
            got = self._host.users_state()
            installed, listen, active = bool(got.installed), [Addr4(a) for a in got.listen], got.active
        except HostRefused as e:
            log.info("резолвер пользователей: состояние не прочитано: %s", e)
        return Users(dns1=dns1, dns2=dns2 or None, own=self.own(), mode=self.mode(dns1, dns2), decision=self._decision(),
                     installed=installed, listen=listen, active=active)

    def dns_for(self, iface: IfName) -> Dns:
        # у двойников окна свой резолвер на новом интерфейсе: старый адрес умрёт вместе со старым
        # интерфейсом, а конфиг двойника переживёт финал; оба поля на один адрес — публичный вторым
        # номером вернул бы утечку DoH
        moving = str(self._conf.get(MOVING_DNS) or "").strip()
        if moving and any(i.name == iface and i.role == "moving" for i in self._peers.ifaces()):
            return Dns(dns1=Addr4(moving), dns2=Addr4(moving))
        dns1, dns2 = self.dns()
        return Dns(dns1=dns1, dns2=dns2 or None)

    def offer_due(self) -> bool:
        # любое записанное решение гасит предложение
        return self.mode(*self.dns()) == "public" and self._decision() == "none"

    def decision_put(self, value: Decision) -> None:
        if value not in DECISIONS:
            raise invalid("$.value", "not_listed")
        self._store.decision_put(value)

    def for_moving(self) -> bool:
        """Получат ли двойники переезда свой резолвер: выдаваемый адрес уже свой (он умрёт со старым интерфейсом)
        или администратор решил перейти."""
        # «сейчас» и «при следующем переезде» оба пишут pending
        return self.mode(*self.dns()) == "private" or self._decision() == "pending"

    # ── окно переезда ────────────────────────────────────────────────────────

    def _done(self, ran: Ran[JobHow]) -> None:
        """Исход задания резолвера: отказ — наверх; удача с предупреждением «системная служба dnsmasq выключена» —
        уведомление администратору (чужая служба на хосте выключена, он должен это знать). Предупреждение приходит
        с тем прогоном, который службу выключил, — одно уведомление на одно выключение."""
        _common.ran_ok(ran)
        if DNSMASQ_OFF in ran.warns:
            self._events.emit(ev.evt_dns_system_dnsmasq_disabled)

    def _drop(self, addr: str, why: str) -> None:
        """Снять адрес, если его слушают. Адреса не прочитаны или снятие отказало — отказ наверх; последний адрес
        служба хоста снять откажется (`last_addr`) — строка журнала: это ответ, и повтор его не изменит."""
        if addr not in [str(a) for a in self._host.users_state().listen]:
            return
        try:
            self._done(self._host.users_listen_drop(addr))
        except ApiError as e:
            if e.data.get("ran_why") != LAST_ADDR:
                raise
            log.warning("%s: адрес резолвера %s последний — не снимается: %s", why, addr, e)

    def moving_start(self, iface: IfName) -> Addr4 | None:
        if not self.for_moving():
            # адрес двойников прошлого включения (отмена его не снимает) выдал бы двойникам свой резолвер, а
            # финал переписал бы выбор администратора «публичный»
            if str(self._conf.get(MOVING_DNS) or "").strip():
                self._conf.put(MOVING_DNS, "")
            self._window_listen(iface)
            return None
        found = _common.iface_of(self._peers, iface)
        if found is None:
            raise invalid("$.iface", "unknown")
        addr = _common.first_addr(found)
        state = self._host.users_state()
        if state.installed:
            self._done(self._host.users_listen_add(addr))
        else:
            self._done(self._host.users_install(addr))
        self._conf.put(MOVING_DNS, str(addr))
        log.info("переезд: резолвер пользователей слушает %s", addr)
        return addr

    def _window_listen(self, iface: IfName) -> None:
        """Переезд без своего DNS, а резолвер стоит: адрес окна всё равно слушается (в настройку не пишется) —
        иначе после финала он слушал бы только адрес погашенного интерфейса, и устройства администратора
        остались бы без DNS. Не вышло — строка журнала: двойникам этот адрес не выдаётся."""
        found = _common.iface_of(self._peers, iface)
        if found is None:
            return
        try:
            if self._host.users_state().installed:
                self._done(self._host.users_listen_add(_common.first_addr(found)))
        except Exception as e:                              # noqa: BLE001 — включение идёт дальше
            log.warning("переезд: резолвер не слушает адрес окна %s: %s", iface, e)

    def moving_promote(self, old: IfName) -> Addr4 | None:
        """Повторяемая: настройки пишутся, пока есть адрес двойников; адрес подсети `old` снимается и при повторе.
        `old` ищется среди `peers.former()` (подсеть — по префиксу его строки, без службы хоста): финал и
        `migration.retire_old` зовут её до гашения (повтор после отказа снятия — уже после него), пока строка `old`
        стоит. Адреса не прочитаны или прежний не снят — отказ наверх, настройки к этому
        мигу уже записаны."""
        addr = str(self._conf.get(MOVING_DNS) or "").strip()
        prev = _common.iface_of(self._peers, old)
        if addr:
            self._conf.put(DNS1, addr)
            self._conf.put(DNS2, addr)
            self._conf.put(MOVING_DNS, "")
            self._store.decision_put("none")             # решение исполнено
        if prev is not None:
            was = str(_common.first_addr(prev))
            if was not in {addr, *(str(a) for a in self.dns())}:
                self._drop(was, "финал переезда")
        return Addr4(addr) if addr else None

    # ── такт, шаг старта, замечание ──────────────────────────────────────────

    def _hint(self) -> Hint:
        try:
            active = self._host.users_state().active
        except HostRefused:
            active = None
        return "unit_inactive" if active is False else "no_answer"

    def tick(self, *, settling: bool) -> None:
        """`settling` — свой экземпляр только что запущен и ещё занимает адреса (вердикт привязки «ждём»): проба
        молчит не от беды, такт не в счёт — ни первым тактом молчания, ни восстановлением."""
        dns1, dns2 = self.dns()
        if self.mode(dns1, dns2) != "private":
            self._store.failed_put(False)                # иначе первый отказ после возврата в private — сразу тревога
            with self._store.snapshot():
                said = self._store.alerted()
            if said:
                # людям резолвер больше не нужен: сказанное в private снимается без слов, иначе залежавшееся
                # «сказано» гасило бы тревоги привязки и молчало бы при возврате в private
                with self._store.tx():
                    self._store.alerted_put(None)
                    self._events.withdraw(THREAD)
            return
        if settling:
            return
        addrs = [a for a in dict.fromkeys((dns1, dns2)) if a]
        alive = all(self._net.answers(a) for a in addrs)
        with self._store.snapshot():
            said, failed = self._store.alerted(), self._store.failed()
        if alive:
            self._store.failed_put(False)
        elif not said and not failed:
            self._store.failed_put(True)
            log.warning("резолвер пользователей не ответил (%s) — проверю на следующем такте", ", ".join(addrs))
            return
        fields = {"addresses": [str(a) for a in addrs]}
        if alive and said:
            with self._store.tx():
                self._store.alerted_put(None)
                self._events.emit(ev.evt_dns_resolver_restored, "", fields)
        elif not alive and not said:
            hint = self._hint()
            with self._store.tx():
                self._store.alerted_put(hint)
                if hint == "unit_inactive":
                    self._events.emit(ev.evt_dns_resolver_down, "unit_inactive", fields)
                else:
                    self._events.emit(ev.evt_dns_resolver_down, "no_answer", fields)

    def told_down(self) -> tuple[str, ...]:
        """Адреса, о которых сказана тревога «служба не активна» (режим `private`); иначе пусто."""
        dns1, dns2 = self.dns()
        if self.mode(dns1, dns2) != "private":
            return ()
        with self._store.snapshot():
            hint = self._store.alerted_hint()
        return tuple(a for a in dict.fromkeys((dns1, dns2)) if a) if hint == "unit_inactive" else ()

    def offer(self) -> None:
        """Шаг старта: предложение перейти на свой резолвер, пока решения нет."""
        if self.offer_due():
            own = self.own()
            if own:
                self._events.emit(ev.evt_dns_private_offered, "", {"address": str(own)})

    def silent(self) -> tuple[list[str], Hint] | None:
        """Свой резолвер молчит: (адреса, подсказка); режим `public` или все отвечают — `None`."""
        dns1, dns2 = self.dns()
        if self.mode(dns1, dns2) != "private":
            return None
        dead = [str(a) for a in dict.fromkeys((dns1, dns2)) if a and not self._net.answers(a)]
        return (dead, self._hint()) if dead else None


__all__ = ["DECISIONS", "UsersDns"]
