"""sync.py — сверка: строки переключателей новых устройств, наборы и правила маркировки, списки доменов
резолвера; слова «обвязка не применяется / снова».

Единственная точка, где состояние доступа проецируется на хост: тумблеры, выдача, правка списков и такт
зовут её же. Два состава профилей. «Включённые» (у кого включено хоть одно устройство) — меняются от каждого
тумблера и задевают только наборы устройств (дёшево). «Известные» (кому разрешено, и у кого есть личный
список) — держат конфиг резолвера, а его применение стоит перезапуска резолвера (на секунды без DNS у
всех): правило маркировки требует обоих совпадений (источник в наборе устройств И назначение в наборе
назначений), поэтому наборы назначений можно держать прогретыми.

Раскладка наборов: общий список учится в один набор (`vpn_base`), метится по нему трафик устройств всех
включённых профилей (`rt_src`); свои наборы (`vpn_u<N>`, `rt_src_u<N>`) — только у профиля с личным
списком: строка домена в конфиге резолвера перечисляла бы иначе наборы всех профилей и упиралась бы в его
предел длины строки. Сироты (`*_u<N>` без личного списка) снимаются: со временем номер совпал бы с новым
профилем, и чужие домены достались бы ему. Наборы назначений только заводятся (наполняет их резолвер), состав
наборов устройств пишется целиком и только при расхождении.

Отказ применения (главный случай — резолвер не поднялся после правки конфига: у пользователей умирает DNS
целиком) — ключ `rt_infra_bad` (операция, вид отказа, текст системы) и слово администратору раз на эпизод.
"""
from __future__ import annotations

import json
import logging
from typing import Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.routing import engine
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.access.roster import Roster, load
from awgbot.agent.routing.domains.parse import plain
from awgbot.agent.routing.model import ENABLED
from awgbot.agent.routing.store import INFRA_BAD, INFRA_TOLD
from awgbot.core.route.model import DomainList, Rule
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import OS_TEXT_MAX, sys_text

log = logging.getLogger("awgbot.agent.routing")

BASE_SET: Final = "vpn_base"
SRC_ALL: Final = "rt_src"
USER_PREFIX: Final = "vpn_u"
SRC_PREFIX: Final = "rt_src_u"


def rows(c: Core, r: Roster) -> Roster:
    """Строки переключателей записей, у которых их нет: значение «владельцу разрешено сейчас» (двойнику —
    значение пары). Ответ — снимок с ними."""
    missing = [d for d in r.devices if int(d.id) not in r.switches]
    if not missing:
        return r
    got = dict(r.switches)
    with c.store.tx():
        for d in missing:
            on = r.value(d)
            c.store.switch_put(int(d.id), on)
            got[int(d.id)] = on
    return Roster(admin=r.admin, granted=r.granted, switches=got, devices=r.devices)


def addresses(r: Roster) -> dict[int, list[str]]:
    """Субъект → адреса его записей с включённым доступом при разрешении владельца, кроме слотов шлюзов
    (обе записи пары: в окне переезда трафик идёт и со старого адреса)."""
    out: dict[int, list[str]] = {}
    for d in r.devices:
        if d.gateway or not r.allowed(d.profile) or not r.value(d):
            continue
        out.setdefault(r.subject_of(d), []).append(str(d.address))
    return {k: sorted(set(v)) for k, v in out.items()}


def _stand_down(c: Core) -> None:
    """Выключатель выключает и уже размеченный трафик: рубильник и правила прочь, база цела."""
    c.host.hooks_put(())
    c.host.rules_put((), c.fwmark())


def _dim(c: Core) -> None:
    """Доступ выключен, а самопроверка обвязки не прошла: стоящее гасится и при ней, иначе размеченный трафик шёл бы
    в таблицу доступа, пока обвязку не починят. Таблица не прочитана — ничего: на хосте без неё гасить нечего, а
    служба хоста, которая молчит, ответит следующему такту."""
    if c.on() or c.slots.base_link() is None:
        return
    try:
        with c.mutation:
            st = c.host.state()
            if st.hooks or st.rules:
                _stand_down(c)
    except HostRefused as e:
        log.info("routing: выключенный доступ при непрошедшей самопроверке не погашен: %s", e)


def _apply(c: Core, r: Roster) -> None:
    addrs = addresses(r)
    domains = c.store.by_profile()
    known = sorted(set(r.subjects()) | set(domains))
    personal = [p for p in known if domains.get(p)]
    owned = [SRC_ALL, *(f"{SRC_PREFIX}{p}" for p in personal)]
    names: set[str] | None
    try:
        names = {str(s.name) for s in c.host.state().sets}
        live = c.host.members([n for n in owned if n in names])
    except HostRefused as e:
        log.info("routing: состав наборов не прочитан — пишу всё: %s", e)
        names, live = None, {}

    def ensure_dst(name: str) -> None:
        if names is None or name not in names:
            c.host.dst_ensure(name)

    def put_src(name: str, members: list[str]) -> None:
        cur = live.get(name) if names is not None and name in names else None
        if cur is None or set(cur) != set(members):
            c.host.src_put(name, members)

    ensure_dst(BASE_SET)
    put_src(SRC_ALL, sorted({a for p in known for a in addrs.get(p, ())}))
    for p in personal:
        put_src(f"{SRC_PREFIX}{p}", addrs.get(p, []))
        ensure_dst(f"{USER_PREFIX}{p}")
    c.host.rules_put([Rule(src=SRC_ALL, dst=BASE_SET),
                      *(Rule(src=f"{SRC_PREFIX}{p}", dst=f"{USER_PREFIX}{p}") for p in personal)], c.fwmark())
    keep = {int(p) for p in personal}
    for name in sorted(names or ()):
        for pref in (SRC_PREFIX, USER_PREFIX):          # сначала устройства, потом назначения
            tail = name[len(pref):] if name.startswith(pref) else ""
            if tail.isdigit() and int(tail) not in keep:
                try:
                    c.host.set_del(name)
                except HostRefused as e:
                    log.info("routing: набор %s не снят: %s", name, e)
    c.host.domains_put([DomainList(name=BASE_SET, domains=tuple(plain(c.lists_held() or ()))),
                        *(DomainList(name=f"{USER_PREFIX}{p}", domains=tuple(plain(domains[p]))) for p in personal)])


def reconcile(c: Core) -> None:
    """Привести хост к базе. Идемпотентно; обвязки нет — трогать нечего, самопроверка не прошла — только погасить
    выключенный доступ (`_dim`)."""
    if not engine.available(c):
        _dim(c)
        return
    try:
        with c.mutation:
            # состав читается под замком: правка списка между чтением и применением иначе откатилась бы этой сверкой
            r = rows(c, load(c))
            if not c.on():
                _stand_down(c)
            else:
                _apply(c, r)
    except HostRefused as e:
        log.warning("routing: сверка не применилась: %s", e)
        rf = e.refusal
        c.store.put(INFRA_BAD, json.dumps({"op": rf.op, "code": rf.code, "os": rf.detail}, ensure_ascii=False,
                                          sort_keys=True))
        return
    c.store.put(INFRA_BAD, "")


def told(c: Core) -> None:
    """Отказ применения — администратору раз на эпизод; применилось снова — отбой."""
    raw = c.store.get(INFRA_BAD)
    announced = c.store.get(INFRA_TOLD) == "1"
    if not raw:
        if announced:
            with c.store.tx():
                c.store.put(INFRA_TOLD, "0")
                c.events.emit(ev.evt_regionalRouting_apply_restored, "", {})
        return
    if announced:
        return
    try:
        got = json.loads(raw)
    except ValueError:
        got = {}
    op = str(got.get("op") or "") if isinstance(got, dict) else ""
    code = str(got.get("code") or "") if isinstance(got, dict) else ""
    if "." not in op or not code:
        return                                           # отметка без операции (не наш вид): слово не по форме
    fields: dict[str, object] = {"op": op, "reason": code}
    detail = str(got.get("os") or "") if isinstance(got, dict) else ""
    if detail:
        fields["os"] = sys_text(" ".join(detail.split()), OS_TEXT_MAX)
    with c.store.tx():
        c.store.put(INFRA_TOLD, "1")
        c.events.emit(ev.evt_regionalRouting_apply_failed, "", fields)


def idle_off(c: Core) -> None:
    """Доступ включён, а слотов нет ни одного — выключить: трафик нести некому, а следующий шлюз не должен понести
    его сам, пока администратор не включит. Действие `enabled_put` без слотов отказывает, уход последнего слота
    выключает сам (`live.active.release`); сюда доходит остальное: включили, пока последний слот уходил; настройка
    приехала из копии, а слоты сняты после неё; файл правили руками. Не записалось — следующим тактом."""
    if not c.on() or c.slots.list():
        return
    try:
        c.conf.put(ENABLED, False)
    except (ApiError, OSError) as e:
        log.warning("routing: слотов нет, а доступ не выключен: %s", e)
        return
    log.info("routing: слотов нет ни одного — доступ через шлюзы выключен")


def tick(c: Core) -> None:
    """Такт `routing.sync`: доступ без слотов — выключить; строки новых устройств — и без обвязки (чтение без строки
    отдаёт то же значение), затем сверка хоста и слова."""
    idle_off(c)
    if not engine.available(c):
        rows(c, load(c))
    reconcile(c)
    told(c)


__all__ = ["BASE_SET", "SRC_ALL", "SRC_PREFIX", "USER_PREFIX", "addresses", "reconcile", "rows", "tick", "told"]
