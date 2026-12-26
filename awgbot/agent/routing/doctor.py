"""doctor.py — послойная проверка тракта доступа через шлюзы (`routing.doctor`).

Зачем отдельная проверка. Отказы этой функции снаружи выглядят одинаково («не тот адрес» или «интернет
отвалился»), а причин у них штук десять на трёх слоях: сервер, линк-туннель, сам шлюз. По журналам их не
разобрать — агент видит только свой слой. Поэтому проверка идёт снизу вверх, и каждый слой отвечает
отдельно: первый упавший и есть место ремонта. Ничего не чинит и не меняет — только читает; запускать
можно в любой момент, включая момент отказа. Слова — у бота и терминала: здесь коды и данные.

Порядок принципиален. Маршрут и правило метки — до зонда: зонд ходит по метке, то есть через эту самую
таблицу, и проверять её после зонда бессмысленно (а измеритель, который сам доводит обвязку, отсутствия
правила не обнаружил бы никогда — поэтому политику здесь никто не ставит). Возраст рукопожатия — плохая мера
живости (рядом и стоит зонд), но протухшее рукопожатие — уже факт: туннель не пересогласуется, та сторона
не отвечает. Без подрезки MSS отказ обманчив: пинг и DNS ходят (пакеты мелкие), а страницы не грузятся.
Служба хоста не ответила — проверка `unknown`, и дальше не идём: «не узнать» — не «сломано».
"""
from __future__ import annotations

import ipaddress
from dataclasses import fields, replace
from datetime import datetime
from typing import Callable, TypeVar

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.routing import engine
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.live import active as act_mod
from awgbot.agent.routing.live import probes
from awgbot.agent.routing.model import (DOCTOR_PAUSE_S, DOCTOR_PORT, DOCTOR_SLOW_MS, DOCTOR_STALE_S, DOCTOR_TARGET,
                                        PROBE_TRY_S, Check, CheckCode, CheckNames, CheckNums, CheckOutcome, CheckWhy,
                                        Doctor, Verdict)
from awgbot.agent.routing.sync import BASE_SET, USER_PREFIX
from awgbot.core.fw.model import ACCT_DN, ACCT_RULES, ACCT_UP, AcctImage
from awgbot.core.route.model import ProbeTarget
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Port


T = TypeVar("T")


class _Stop(Exception):
    """Служба хоста не ответила на проверке `code`: дальше не проверяем."""

    def __init__(self, code: CheckCode, op: str, why: str) -> None:
        super().__init__(op)
        self.code, self.op, self.why = code, op, why


_NO_NUMS = CheckNums()
_NO_NAMES = CheckNames()


def _check(code: CheckCode, outcome: CheckOutcome, why: CheckWhy | None = None, *,
           nums: CheckNums = _NO_NUMS, names: CheckNames = _NO_NAMES) -> Check:
    """Каждое названное значение: число — не меньше нуля (у `Count` нижний предел — отрицательное провод отверг
    бы), имя — строкой."""
    clipped = {f.name: max(0, int(v)) for f in fields(nums) if (v := getattr(nums, f.name)) is not None}
    named = {f.name: str(v) for f in fields(names) if (v := getattr(names, f.name)) is not None}
    return Check(code=code, outcome=outcome, why=why, nums=replace(nums, **clipped), names=replace(names, **named))


class _Run:
    def __init__(self, c: Core, link: str, path: str) -> None:
        """`link` — линк обвязки (есть ли она), `path` — линк слота, несущего трафик: им ходит зонд, о нём и речь."""
        self.c, self.link, self.path = c, link, path
        self.out: list[Check] = []

    def add(self, check: Check) -> None:
        self.out.append(check)

    def ask(self, code: CheckCode, fn: Callable[[], T]) -> T:
        """Вызов к службе хоста или соседу; отказ — проверка `unknown` и конец списка."""
        try:
            return fn()
        except HostRefused as e:
            raise _Stop(code, str(e.refusal.op), str(e.refusal.code)) from e
        except ApiError as e:
            raise _Stop(code, str(e.data.get("op") or ""), str(e.data.get("code") or e.name)) from e


def _age(c: Core, handshake: str | None) -> int | None:
    if not handshake:
        return None
    try:
        return max(0, int(c.clock.now().timestamp() - datetime.fromisoformat(handshake).timestamp()))
    except ValueError:
        return None


def _peer(addrs: list[str]) -> str | None:
    """Адрес шлюза в линке: линк — /30, адресов ровно два, наш известен ядру — второй однозначен."""
    for tok in addrs:
        try:
            net = ipaddress.ip_interface(tok)
        except ValueError:
            continue
        if net.network.prefixlen != 30:
            return None
        hosts = [h for h in net.network.hosts() if h != net.ip]
        return str(hosts[0]) if hosts else None
    return None


def _handshake(r: _Run) -> None:
    c = r.c
    live = r.ask("handshake", lambda: c.peers.link_live(IfName(r.path)))
    addrs = r.ask("handshake", lambda: c.peers.live_addrs(IfName(r.path)))
    age = _age(c, live.handshake)
    peer = _peer([str(a) for a in addrs])
    names = CheckNames(peer=peer or None)
    if age is None:
        r.add(_check("handshake", "fail", "no_peer", names=names))
    elif age > DOCTOR_STALE_S:
        r.add(_check("handshake", "fail", "stale", nums=CheckNums(age=age), names=names))
    else:
        r.add(_check("handshake", "ok", nums=CheckNums(age=age), names=names))


def _probe(r: _Run) -> tuple[Verdict, int | None]:
    """Зонд наружу с меткой доступа — тем путём, которым ходят пользователи; не прошёл — где чинить, уточняет
    рукопожатие линка несущего слота (свежее — шлюз отвечает, а наружу нет)."""
    c = r.c
    target = [ProbeTarget(host=DOCTOR_TARGET, port=Port(DOCTOR_PORT))]
    for _ in range(probes.ATTEMPTS):
        got = r.ask("probe", lambda: c.host.probe(target, PROBE_TRY_S, c.fwmark()))
        if got.ok:
            return "ok", None if got.ms is None else int(got.ms)
    live = r.ask("probe", lambda: c.peers.link_live(IfName(r.path)))
    age = _age(c, live.handshake)
    return ("path" if age is not None and age <= probes.HANDSHAKE_MAX_S else "down"), None


def _policy(r: _Run) -> tuple[bool, bool]:
    c = r.c
    pol = r.ask("table_route", c.host.policy_state)
    route = pol.route
    r.add(_check("table_route", "ok" if route else "fail", None if route else "missing",
                 nums=CheckNums(table=c.table()), names=CheckNames(link=str(route) if route else None)))
    rule = bool(pol.rule)
    r.add(_check("rule", "ok" if rule else "fail", None if rule else "missing",
                 nums=CheckNums(table=c.table(), mark=c.fwmark())))
    st = r.ask("clamp", c.host.state)
    clamp = r.path in {str(x) for x in st.clamps}
    r.add(_check("clamp", "ok" if clamp else "fail", None if clamp else "missing", names=CheckNames(link=r.path)))
    return bool(route), rule


def _outward(r: _Run, route: bool, rule: bool) -> None:
    verdict, ms = _probe(r)
    names = CheckNames(target=DOCTOR_TARGET)
    if verdict == "ok":
        slow = ms is not None and ms > DOCTOR_SLOW_MS
        r.add(_check("probe", "warn" if slow else "ok", "slow" if slow else None, nums=CheckNums(ms=ms), names=names))
    elif not (route and rule):
        r.add(_check("probe", "warn", "no_policy", names=names))
    elif verdict == "path":
        addrs = r.ask("probe", lambda: r.c.peers.live_addrs(IfName(r.path)))
        src = str(addrs[0]).split("/")[0] if addrs else ""
        r.add(_check("probe", "fail", "path", names=replace(names, source=src or None)))
    else:
        r.add(_check("probe", "fail", "down", names=names))


def _sets(r: _Run) -> None:
    st = r.ask("hook", r.c.host.state)
    hook = bool(st.hooks)
    r.add(_check("hook", "ok" if hook else "warn", None if hook else "off"))
    names = {str(s.name) for s in st.sets}
    if BASE_SET not in names:
        r.add(_check("base_set", "warn", "missing", names=CheckNames(set=BASE_SET)))
    learned = [BASE_SET] if BASE_SET in names else []
    learned += sorted(n for n in names if n.startswith(USER_PREFIX) and n[len(USER_PREFIX):].isdigit())
    # размеры читают элементы наборов — отдельным чтением и только названных; `state` их не несёт
    counts: dict[str, int] = r.ask("set", lambda: r.c.host.sizes(learned)) if learned else {}
    for name in learned:
        n = counts.get(name, 0)                    # набор пропал между чтениями — пуст для проверки
        r.add(_check("set", "ok" if n else "warn", None if n else "empty", nums=CheckNums(count=n),
                     names=CheckNames(set=name)))


def _totals(image: AcctImage) -> tuple[int, int, int]:
    devices = sum(1 for k in image.counters if k.startswith("d") and k.endswith("_up"))
    return devices, int(image.counters.get(ACCT_UP, 0)), int(image.counters.get(ACCT_DN, 0))


def _acct(r: _Run) -> None:
    """Учёт — только чтение: два чтения с паузой — растёт ли итог прямо сейчас. Неполная цепочка — не отказ
    тракта (трафик идёт, опрос учёта перепишет правила)."""
    c = r.c
    image = r.ask("acct", c.host.acct)
    if image is None:
        r.add(_check("acct", "warn", "no_table"))
        return
    devices, up, dn = _totals(image)
    nums = CheckNums(devices=devices, up=up, down=dn, rules=int(image.rules), want=ACCT_RULES)
    c.sleep(float(DOCTOR_PAUSE_S))
    try:
        again = c.host.acct()
    except HostRefused:
        again = None
    if again is not None:
        _d, up2, dn2 = _totals(again)
        nums = replace(nums, grown=max(0, (up2 + dn2) - (up + dn)))
    whole = int(image.rules) == ACCT_RULES
    r.add(_check("acct", "ok" if whole else "warn", None if whole else "rules", nums=nums))


def doctor(c: Core) -> Doctor:
    link = c.slots.base_link()
    if link is None:
        return Doctor(checks=[_check("link", "warn", "asleep")])
    act = act_mod.active(c, act_mod.cands(c))
    r = _Run(c, str(link), str(link) if act is None else act.link)
    r.add(_check("link", "ok", names=CheckNames(link=r.link)))
    try:
        ok, layer, net = r.ask("selfcheck", lambda: engine.selfcheck(c, force=True))
        if not ok:
            names = CheckNames(layer=str(layer or "unknown"), net=str(net) if net else None)
            r.add(_check("selfcheck", "fail", "selfcheck", names=names))
            return Doctor(checks=r.out)
        r.add(_check("selfcheck", "ok"))
        _handshake(r)
        route, rule = _policy(r)
        _outward(r, route, rule)
        _sets(r)
        _acct(r)
    except _Stop as e:
        r.add(_check(e.code, "unknown", "core", names=CheckNames(op=e.op, code=e.why)))
    return Doctor(checks=r.out)


__all__ = ["doctor"]
