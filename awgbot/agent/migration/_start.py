"""_start.py — состав переезда, включение и двойники.

Включение идемпотентно. Рождение N двойников — это N раз «ключи → адрес → запись → пир», а не одна транзакция:
сбой на середине (сервер моргнул, адреса кончились) лечится повторным включением — досоздаются те, у кого
двойника ещё нет, ничего не задваивая. Состав замораживается первым делом и только при первом включении:
повторный заход после сбоя не пересобирает его по свежим рукопожатиям — за это время кто-то мог ожить или
замолчать, и знаменатель поехал бы.

Двойник — копия устройства по всему, кроме транспорта (`devices.twin_add`: свои ключи и адрес из подсети
второго интерфейса, те же владелец, держатель, имя, признак слота; строки соседей — портом жизни устройства).
Живой код передачи переходит к двойнику (`identity.code_retarget`): человеку в окне видна новая запись, и
ссылка, выданная до включения, должна открыть её; при отмене невыбранный код возвращается старой записи. Двойники,
пережившие отмену, повторное включение берёт как есть.

Цель поколения включение не трогает: её задала подготовка окна (`_state.prepare`), и окно, поднятое прежней
поставкой, после обновления на новое поколение остаётся переездом без смены ядра.
"""
from __future__ import annotations

import logging

from awgbot.agent.devices.model import Device
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.host.errors import host_part
from awgbot.agent.migration._ctx import RESTART, Ctx, busy
from awgbot.agent.migration._view import failed, handshakes, live, migratable, pairs, window, window_name
from awgbot.agent.migration._state import driven_target, host_of, refused, supply
from awgbot.agent.migration.model import NOT_PREPARED, RESOLVER, SUPPLY, Started, StartPlan
from awgbot.agent.peers.model import Iface
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName

log = logging.getLogger("awgbot.agent.migration")


def birth(c: Ctx, origin: int, win: Iface) -> int:
    """Двойник одной старой записи на интерфейсе окна (есть — он) и код передачи — ему. Отказ — как есть:
    `ApiError` соседа либо `HostRefused` (пир не встал — запись двойника убрана)."""
    twin = int(c.devices.twin_add(origin, IfName(str(win.name))))
    c.identity.code_retarget("holder", origin, twin)
    return twin


def _live_origins(c: Ctx, origins: list[Device]) -> list[Device]:
    hs = handshakes(c, [int(d.id) for d in origins])
    return [d for d in origins if live(c, hs.get(int(d.id)))]


def _counts(chosen: list[Device]) -> tuple[int, int, int]:
    """(профилей, устройств людей, устройств шлюзов) состава: устройство в слоте шлюза — не устройство человека,
    профиль в счёте — по личным устройствам."""
    people = [d for d in chosen if not d.gateway]
    return len({int(d.profile) for d in people}), len(people), len(chosen) - len(people)


def start_plan(c: Ctx) -> StartPlan:
    """Считается ровно так же, как состав заморозит включение, — иначе подтверждение обещало бы один
    знаменатель, а готовность показывала другой. Уже замороженный (повтор после сбоя) берётся как есть."""
    p = pairs(c)
    origins = migratable(c, p, window_name(c))
    frozen = c.store.cohort()
    chosen = [d for d in origins if int(d.id) in frozen] if frozen else _live_origins(c, origins)
    create = sum(1 for d in origins if int(d.id) not in p.twins)
    profiles, devices, gateways = _counts(chosen)
    return StartPlan(profiles=profiles, devices=devices, gateways=gateways, create=create)


def _resolver_refused(e: Exception) -> ApiError:
    r = host_of(e)
    if r is not None:
        return failed(RESOLVER, host=host_part(r))
    assert isinstance(e, ApiError)
    return failed(RESOLVER, refused=refused(e))


def _supply_ok(c: Ctx) -> bool:
    """Ответ — переезд затеян сменой ядра. Цель окна новее поколения поставки (код откатился после подготовки) — переезд не включается: двойники
    родились бы под ядро, которого эта поставка не несёт, а финал взял бы её идентификатор протокола. Поставка не
    прочитана (0) — тот же отказ: «не узнать» — не «нет». Файл поколения не прочитан — отказ как есть."""
    target = driven_target(c.host.awg_gen())
    if target is None:
        return False
    have = int(supply(c).generation)
    if target > have:
        raise failed(SUPPLY, generation=target, supply=have)
    return True


def start(c: Ctx) -> Started:
    with c.lever("starting"):
        if c.store.restart():
            # до перезапуска процесс считает основным прежний интерфейс: двойники родились бы не туда
            raise busy(RESTART)
        win = window(c)
        if win is None:
            raise failed(NOT_PREPARED)
        driven = _supply_ok(c)
        # свой DNS двойников — до рождения: конфиг двойника рождается с этим адресом, и выдать его раньше,
        # чем на нём кто-то отвечает, нельзя
        try:
            c.resolver.moving_start(IfName(str(win.name)))
        except (ApiError, HostRefused) as e:
            raise _resolver_refused(e) from None
        return _births(c, win, driven)


def _births(c: Ctx, win: Iface, driven: bool) -> Started:
    p = pairs(c)
    origins = migratable(c, p, str(win.name))
    frozen = c.store.cohort()
    froze_now = not frozen
    if froze_now:
        chosen = _live_origins(c, origins)
        c.store.cohort_put(int(d.id) for d in chosen)
    else:
        chosen = [d for d in origins if int(d.id) in frozen]
    born = already = 0
    failed_ids: list[int] = []
    for dev in origins:
        if int(dev.id) in p.twins:
            already += 1
            continue
        try:
            birth(c, int(dev.id), win)
            born += 1
        except (ApiError, HostRefused) as e:
            log.warning("переезд: двойник устройства %s не создан: %s", dev.id, e)
            failed_ids.append(int(dev.id))
    profiles, devices, gateways = _counts(chosen)
    if born == 0 and already == 0 and failed_ids:
        # не родился ни один, и опереться не на что — переезд не включается; состав размораживается: к
        # следующей попытке состав живых мог измениться
        c.store.cohort_drop()
        return Started(started=False, born=0, already=0, devices=devices, profiles=profiles, gateways=gateways,
                       failed=failed_ids)
    with c.store.tx():
        c.store.running_put(True, driven=driven)
        c.store.ready_put(False)                             # следующий переезд доложит о себе сам
    return Started(started=True, born=born, already=already, devices=devices, profiles=profiles, gateways=gateways,
                   failed=failed_ids, driven=driven)


__all__ = ["birth", "start", "start_plan"]
