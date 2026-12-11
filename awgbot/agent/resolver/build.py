"""build.py — сборка модуля resolver.

    resolver = resolver_build.build(base, host=resolver_core.Core(host), peers=peers.api, net=resolver_net.Udp53())

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста; тестам — по протоколу
  `_host.Host`; у `Core` есть `monotonic` — часы срока ожидания задания);
- `peers` — договор `peers` (интерфейсы: подсети пользователей, интерфейс окна переезда);
- `net` — проба `UDP :53` (`_net.Udp53()`; тестам — по протоколу `_net.Net`).

Модуль объявляет ядру: такт `resolver.watch` (период `monitor`, только сервер: резолвер пользователей,
затем администратора, затем привязка своего экземпляра), шаги старта `resolver.offer`, затем `resolver.admin` (сервер),
замечания `users_silent` (данные `addrs` — адреса через запятую, `hint` — `model.Hint`; место строки —
`USERS_SILENT_RANK`) и `bind_failed` (данные `why` — `model.BindWhy`, `addrs`, `proc`; место — `BIND_FAILED_RANK`),
действия «после доставки» `resolver.admin_alert_armed` / `_disarmed`, проверки настроек
`app.client_config.dns1` / `dns2` (`Built.setting_checks`).
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.kernel.sched import Job, Period
from awgbot.agent.kernel.wiring import Base, Built, Remark, Start
from awgbot.agent.peers import api as peers_api
from awgbot.agent.resolver import checks
from awgbot.agent.resolver import events as resolver_events
from awgbot.agent.resolver._host import Host
from awgbot.agent.resolver._net import Net
from awgbot.agent.resolver.admin import AdminDns
from awgbot.agent.resolver.api import Api
from awgbot.agent.resolver.bind import BindWatch, Problem, covered, judge
from awgbot.agent.resolver.model import DNS1, DNS2
from awgbot.agent.resolver.ops import Resolver
from awgbot.agent.resolver.store import Store
from awgbot.agent.resolver.users import UsersDns

NAME = "resolver"
WATCH_JOB: Final = "resolver.watch"
USERS_SILENT: Final = "users_silent"
# место строки в перечне замечаний при запуске — по порядку замечаний сервера выпуска 4.2
USERS_SILENT_RANK: Final = 100
BIND_FAILED: Final = "bind_failed"
BIND_FAILED_RANK: Final = 101                   # беды привязки в 4.2 не было: сразу за молчанием резолвера
SERVER: Final = frozenset({"server"})


def build(base: Base, *, host: Host, peers: peers_api.Ifaces, net: Net) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict)
    users = UsersDns(store=store, host=host, conf=base.conf, events=base.events, peers=peers, net=net)
    admin = AdminDns(store=store, host=host, conf=base.conf, events=base.events, peers=peers, net=net)
    bind = BindWatch(store=store, host=host, events=base.events, told_down=users.told_down)
    ops = Resolver(users=users, admin=admin)

    def watch() -> None:
        # порядок прежний: сначала свой резолвер пользователей, затем резолвер администратора; привязка — после
        # резолвера пользователей: его тревога этого же такта о незапущенном юните гасит второе слово о тех же адресах
        # привязка читается один раз в начале такта: её «ждём» (экземпляр только что запущен) снимает и пробу резолвера
        # пользователей — молчит он по той же причине
        fact = bind.fact()
        try:
            users.tick(settling=fact is not None and judge(fact) == "wait")
        finally:
            try:
                admin.tick()
            finally:
                bind.tick(fact)

    def offer() -> None:
        users.offer()

    def admin_ensure_step() -> None:
        # живые хосты установщик заново не проходит: юнит и конфиг резолвера администратора из новой поставки
        # доезжают только так, иначе — лишь финалом ближайшего переезда; отказ — строка журнала, старт идёт дальше
        admin.ensure()

    def remarks() -> tuple[Remark, ...]:
        out: list[Remark] = []
        fact = bind.fact()
        verdict = None if fact is None else judge(fact, start=True)
        # экземпляр только что запущен и ещё занимает адреса или ещё поднимается: молчание пробы — не беда, замечания нет
        found = None if verdict == "wait" else users.silent()
        if found is not None:
            addrs, hint = found
            out.append(Remark(USERS_SILENT, USERS_SILENT_RANK, {"addrs": ", ".join(addrs), "hint": hint}))
        problem = verdict if isinstance(verdict, Problem) else None
        # незапущенный юнит на адресах пользователей уже назван подсказкой их молчания (`silent` — только в private)
        down = tuple(found[0]) if found is not None and found[1] == "unit_inactive" else ()
        if problem is not None and not covered(problem, down):
            out.append(Remark(BIND_FAILED, BIND_FAILED_RANK, {"why": problem.why, "addrs": ", ".join(problem.addrs),
                                                              "proc": problem.proc or ""}))
        return tuple(out)

    return Built[Api](NAME, Api, ops,
                      jobs=(Job(WATCH_JOB, Period("monitor"), watch, roles=SERVER),),
                      starts=(Start("resolver.offer", offer, after_listen=True),
                              Start("resolver.admin", admin_ensure_step, after_listen=True)),
                      remarks=remarks, acks=resolver_events.acks(store), once=resolver_events.ONCE,
                      setting_checks={DNS1.key: checks.dns_first, DNS2.key: checks.dns_second})


__all__ = ["BIND_FAILED", "BIND_FAILED_RANK", "NAME", "USERS_SILENT", "USERS_SILENT_RANK", "WATCH_JOB", "build"]
