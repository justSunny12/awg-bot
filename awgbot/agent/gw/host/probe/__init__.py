"""probe — живой обход обвязки шлюза и самолечение после такта.

Обход читает хост по одному разу на факт (юнит, итог прогона, строки юнита, таблица, пересылка — ядро и цепочка
FORWARD одним ответом, маршрут по умолчанию и подсети его интерфейса, линк, конфиги линка и аплинка) и ничего
не сохраняет: факты такта запоминает `observed` по просьбе монитора. Таблицу, строки юнита и пир линка (из того же
`iface.show`, что и линк) обход отдаёт в `Probe` дальше (SSH-доступ, VPN-транзит, сервисы, свои списки) — второго
чтения нет; так же — несекретные факты `Plumbing` (интерфейс локальной сети и причина неприменённого раздела, при
отказе «порт 53 занят» — имя и адрес чужого слушателя, подсети
интерфейса маршрута по умолчанию, штамп договора, отпечаток раздела `link` и хост `Endpoint` стоящего конфига линка,
отпечаток раздела `uplink` стоящего конфига аплинка): у соседей своих чтений этих операций службы хоста в такте нет.
Конфиг аплинка обход читает и тогда, когда интерфейса аплинка не нашёл: отпечаток раздела называет то, что стоит в
файле, — так же, как раньше его считал снимок.

Интерфейс аплинка, заданный настройкой `app.gateway.uplink_interface`, сильнее всех правил определения (итог
прогона скрипта, хост второй стороны линка, единственный не-линк).

Автозапуск юнита помнится процессом: служба хоста не ответила — прежний ответ (отказ в память не кладётся),
без прежнего — «не узнать».

Юнита обвязки ещё нет (шлюз в сопряжении: юнит ставит постановка линка) — разошедшегося нет: таблицы и маскарада
нет потому, что обвязку не ставили, лечить нечего, а перевыставление несуществующего юнита только писало бы отказ
в журнал раз в окно. Состояние обвязки не прочиталось — судим по таблице, как прежде.
"""
from __future__ import annotations

import logging
from typing import Callable, Final, Literal

from awgbot.agent.gw.host._host import Ifaces, Rig, Routes
from awgbot.agent.gw.host.lock import HOLD, Reasserter, unit_state
from awgbot.agent.gw.host.model import HANDSHAKE_MAX_AGE, UPLINK_INTERFACE, Healed, Probe, ReassertWhy, Stale, Table
from awgbot.agent.gw.host.month import Month
from awgbot.agent.gw.host.probe import checks, marks, reads
from awgbot.agent.gw.host.store import Store
from awgbot.agent.gw.host.txn import envmap
from awgbot.agent.gw.model import Check
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.fw.model import Forward
from awgbot.core.route.model import DefaultRoute
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.gateway")


class Prober:
    def __init__(self, *, rig: Rig, routes: Routes, ifaces: Ifaces, store: Store, month: Month, conf: Conf,
                 clock: Clock, reasserter: Reasserter, monotonic: Callable[[], float]) -> None:
        self._rig: Final = rig
        self._routes: Final = routes
        self._ifaces: Final = ifaces
        self._store: Final = store
        self._month: Final = month
        self._conf: Final = conf
        self._clock: Final = clock
        self._rs: Final = reasserter
        self._monotonic: Final = monotonic
        self._enabled: bool | None = None          # последний прочитанный автозапуск юнита обвязки

    def forget(self) -> None:
        """Обвязку переставили (транзакция зафиксирована): автозапуск перечитается живьём."""
        self._enabled = None

    def max_age(self) -> int:
        return int(self._conf.get(HANDSHAKE_MAX_AGE))

    def _forward(self) -> Forward | None:
        try:
            return self._routes.gw_forward()
        except HostRefused:
            return None

    def _route(self) -> DefaultRoute | None:
        try:
            return self._routes.default_route()
        except HostRefused:
            return None

    def link_if(self) -> str:
        return reads.link_if(reads.env(self._rig))

    def uplink_named(self) -> str:
        """Интерфейс аплинка, заданный настройкой; не задан — пусто (читается на каждом обращении)."""
        return reads.forced(self._conf.get(UPLINK_INTERFACE))

    def uplink_if(self, *, link: str | None = None) -> str:
        """Интерфейс аплинка; не нашли или не узнать — пусто. `link` — имя линка, уже прочитанное вызывающим
        (такт перерезолва читает окружение обвязки один раз на оба интерфейса); нет — читается здесь."""
        return self.uplink_found(link=link)[0]

    def uplink_found(self, *, link: str | None = None) -> tuple[str, reads.Found]:
        """Интерфейс аплинка и как он найден (`reads.uplink_found`); не нашли или не узнать — ("", "")."""
        named = self.uplink_named()
        if named:
            return named, "named"
        if link is None:
            link = reads.link_if(reads.env(self._rig))
        return reads.uplink_found(self._ifaces, reads.state(self._rig), link)

    # ── обход ───────────────────────────────────────────────────────────────
    def probe(self) -> Probe:
        rig, routes, ifaces = self._rig, self._routes, self._ifaces
        st, env = reads.state(rig), reads.env(rig)
        link_if = reads.link_if(env)
        unit = self._rs.unit()
        if unit is not None:
            self._enabled = reads.enabled_of(unit)
        tab, unread = reads.table(routes)
        route = self._route()
        link, link_peer = reads.link(ifaces, link_if, self._clock, self.max_age(), self._month.current())
        up_read = reads.uplink_read(rig)            # одно чтение: и аплинку такта, и отпечатку раздела `uplink`
        up = reads.uplink(up_read[0] if up_read[1] else None, routes, ifaces,
                          reads.uplink_if(ifaces, st, link_if, self.uplink_named()), self._clock)
        fwd = self._forward()                       # одно чтение: пересылка ядра и чужая цепочка FORWARD
        out: list[Check] = [checks.ip_forward(fwd)]
        g = checks.guard(tab, unread, unit)
        if g is not None:
            out.append(g)
        if tab is not None:
            out += [checks.isolation(tab, env), checks.chains(tab), checks.forward_policy(fwd, link_if)]
        out.append(checks.autostart(self._enabled))
        out += checks.uplink_checks(up, tab)
        client, client_stale = checks.client_masq(tab, route, up, link_if)
        if client is not None:
            out.append(client)
        router, router_stale = marks.router_check(tab, st, env, route)
        if router is not None:
            out.append(router)
        out += [marks.tg_check(tab), marks.gh_check(tab, unread)]
        peer = marks.peer_nets_check(tab, unread, env)
        if peer is not None:
            out.append(peer)
        out.append(checks.link_check(link))
        bare = st is not None and not st.installed
        # пересылку ядра выключает и чужое: сторонний файл sysctl, сортирующийся после нашего, при любом
        # `sysctl --system` — тогда транзит стоял бы до следующего прогона обвязки. «Не узнать» — не повод:
        # перевыставление вслепую на каждый отказ чтения только гоняло бы юнит. Слот помечен другому устройству или
        # шлюз не подтверждён — прогон обвязки выходит раньше, чем включает пересылку: перезапуск был бы впустую
        held = st is not None and st.mark in ("foreign", "unconfirmed")
        stale = Stale() if bare else Stale(tg_missing=marks.tg_missing(tab),
                                           client_masq=client_stale, router_masq=router_stale,
                                           ip_forward=fwd is not None and fwd.ip_forward is False and not held)
        plumbing = reads.plumbing(st, unit_state(unit), self._enabled, lan=reads.lan_nets(routes, route),
                                  link=reads.link_facts(rig), uplink_print=reads.uplink_print_seen(up_read, env))
        return Probe(link=link, uplink=up, table=tab, plumbing=plumbing, checks=tuple(out), stale=stale,
                     env=None if env is None else envmap.model_env(env), peer=link_peer)

    def table(self) -> Table:
        """Одна таблица обвязки живьём (`gw.host.table`); отказ службы хоста — дальше вызывающему: «не прочиталась»
        не становится «нет»."""
        got = self._routes.gw_table()
        return reads.table_of(got) if got.present else reads.NO_TABLE

    # ── самолечение ─────────────────────────────────────────────────────────
    def heal(self, stale: Stale) -> Healed:
        """Политика аплинка — каждый такт, но только недостающие части по факту такта; остальное —
        перевыставлением не чаще `REASSERT_GAP_S`, общим окном. Один прогон обвязки закрывает все поводы такта:
        повод после прогона этого же вызова не перевыставляет второй раз, а называется в ответе вместе с первым
        (скрипт заново включает пересылку ядра в своём файле sysctl и берёт и диапазоны, и интерфейс маршрута, и
        адрес роутера). Долг перевыставления (транзакция документа не подтвердила прогон по новым строкам) — тем же
        окном, поводом `repair`; юнит запускается или не прочитан — не перевыставляем (`reassert` отвечает «занято»),
        долг ждёт следующего такта. Пересылку, которую чужое выключает снова и снова, тоже возвращаем не чаще окна:
        чужие файлы sysctl не правим и не ищем. Отказ «занято» (идёт применение, юнит запускается или не прочитан)
        помнится до конца вызова: следующий повод того же такта получил бы тот же ответ, а каждая попытка — лишнее
        чтение юнита у службы хоста."""
        done: list[ReassertWhy] = []
        busy = False

        def throttled(why: ReassertWhy) -> bool:
            nonlocal busy
            if busy:
                return False
            try:
                return self._rs.reassert(why, throttled=True).state == "done"
            except ApiError:                          # идёт применение или юнит запускается — следующим тактом
                busy = True
                return False

        if self._rs.owed() and throttled("repair"):
            done.append("repair")
        if stale.ip_forward and (done or throttled("ip_forward")):
            done.append("ip_forward")
        if stale.tg_missing and (done or throttled("tg_ranges")):
            done.append("tg_ranges")
        policy = self._policy()
        if stale.client_masq and (done or throttled("client_masq")):
            done.append("client_masq")
        if stale.router_masq:
            if done:
                done.append("router_masq")
            # перепроверка — чтения nft и ip: только когда перевыставление вообще не под троттлингом и не занято
            elif not busy and self._rs.due() and self._router_stale_now() and throttled("router_masq"):
                done.append("router_masq")
        return Healed(policy=policy, reasserted=tuple(done))

    def _policy(self) -> tuple[Literal["rule", "route"], ...]:
        """Недостающие части политики «Telegram → аплинк» — по факту такта (без такта — живым чтением): обе на
        месте — ничего не пишется; не узнать — не лечим (отказ чтения — не «пропала»). Такт был и аплинка не нашёл —
        лечить нечего, к службе хоста не ходим."""
        seen = self._store.seen()
        if seen is not None:
            if not seen.uplink.iface:
                return ()
            iface = str(seen.uplink.iface)
            rule, route = seen.uplink.rule, seen.uplink.route
        else:
            iface = self.uplink_if()
            if not iface:
                return ()
            try:
                now = self._routes.gw_policy(reads.UPLINK_TABLE, reads.TG_MARK, iface)
            except HostRefused:
                return ()
            rule, route = bool(now.rule), bool(now.route)
        if rule is None or route is None or (rule and route):
            return ()
        try:
            got = self._routes.gw_policy_put(reads.UPLINK_TABLE, reads.TG_MARK, iface)
        except HostRefused as e:
            log.warning("gateway: политика аплинка не перевыставлена: %s", e)
            return ()
        parts: tuple[tuple[Literal["rule", "route"], bool], ...] = (("rule", got.rule), ("route", got.route))
        fixed = tuple(n for n, v in parts if v)
        if fixed:
            log.warning("gateway: политика аплинка перевыставлена: %s", ", ".join(fixed))
        return fixed

    def _router_stale_now(self) -> bool:
        """Перепроверка маскарада к роутеру перед перевыставлением — на свежем состоянии: флаг ставился по обходу
        начала такта, а прогон обвязки (после обновления, применения документа) мог закончиться посреди такта и
        уже всё поправить. Прогон идёт сейчас или ждёт очереди (`activating`), юнит не прочитан или хост не
        ответил (таблица или маршрут не прочитаны) — не перевыставляем: итог увидит следующий такт."""
        if self._rs.unit_active() in HOLD:
            return False
        tab, unread = reads.table(self._routes)
        route = self._route()
        if unread or route is None:
            log.warning("gateway: перепроверка маскарада к роутеру не удалась")
            return False
        _check, stale = marks.router_check(tab, reads.state(self._rig), reads.env(self._rig), route)
        return stale


__all__ = ["Prober"]
