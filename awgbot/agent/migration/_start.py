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
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._view import Names, failed, handshakes, live, migratable, pairs, window
from awgbot.agent.migration._state import driven_target, supply
from awgbot.agent.migration.model import NOT_PREPARED, RESOLVER, SUPPLY, DeviceName, Started, StartPreview
from awgbot.agent.peers.model import Iface
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, sys_text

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


def start_preview(c: Ctx) -> StartPreview:
    """Считается ровно так же, как состав заморозит включение, — иначе подтверждение обещало бы один
    знаменатель, а готовность показывала другой. Уже замороженный (повтор после сбоя) берётся как есть."""
    win = window(c)
    p = pairs(c)
    origins = migratable(c, p, win)
    frozen = c.store.cohort()
    chosen = [d for d in origins if int(d.id) in frozen] if frozen else _live_origins(c, origins)
    create = sum(1 for d in origins if int(d.id) not in p.twins)
    profiles, devices, gateways = _counts(chosen)
    return StartPreview(profiles=profiles, devices=devices, gateways=gateways, create=create)


def _resolver_refused(e: Exception) -> ApiError:
    if isinstance(e, HostRefused):
        r = e.refusal
        return failed(RESOLVER, code=r.code, cause=r.why, detail=r.detail)
    assert isinstance(e, ApiError)
    return failed(RESOLVER, code=e.name, cause=e.data.get("why") or "", detail=sys_text(e.data.get("detail") or ""))


def _supply_ok(c: Ctx) -> None:
    """Цель окна новее поколения поставки (код откатился после подготовки) — переезд не включается: двойники
    родились бы под ядро, которого эта поставка не несёт, а финал взял бы её идентификатор протокола. Поставка не
    прочитана (0) — тот же отказ: «не узнать» — не «нет». Файл поколения не прочитан — отказ как есть."""
    target = driven_target(c.host.awg_gen())
    if target is None:
        return
    have = int(supply(c).generation)
    if target > have:
        raise failed(SUPPLY, generation=target, supply=have)


def start(c: Ctx) -> Started:
    with c.lever("starting"):
        win = window(c)
        if win is None:
            raise failed(NOT_PREPARED)
        _supply_ok(c)
        # свой DNS двойников — до рождения: конфиг двойника рождается с этим адресом, и выдать его раньше,
        # чем на нём кто-то отвечает, нельзя
        try:
            c.resolver.moving_start(IfName(str(win.name)))
        except (ApiError, HostRefused) as e:
            raise _resolver_refused(e) from None
        return _births(c, win)


def _births(c: Ctx, win: Iface) -> Started:
    p = pairs(c)
    origins = migratable(c, p, win)
    frozen = c.store.cohort()
    froze_now = not frozen
    if froze_now:
        chosen = _live_origins(c, origins)
        c.store.cohort_put(int(d.id) for d in chosen)
    else:
        chosen = [d for d in origins if int(d.id) in frozen]
    names = Names(c)
    born = already = 0
    failed_names: list[DeviceName] = []
    for dev in origins:
        if int(dev.id) in p.twins:
            already += 1
            continue
        try:
            birth(c, int(dev.id), win)
            born += 1
        except (ApiError, HostRefused) as e:
            log.warning("переезд: двойник устройства %s не создан: %s", dev.id, e)
            failed_names.append(names.of(dev))
    profiles, devices, gateways = _counts(chosen)
    if born == 0 and already == 0 and failed_names:
        # не родился ни один, и опереться не на что — переезд не включается; состав размораживается: к
        # следующей попытке состав живых мог измениться
        c.store.cohort_drop()
        return Started(started=False, born=0, already=0, devices=devices, profiles=profiles, gateways=gateways,
                       failed=failed_names)
    with c.store.tx():
        c.store.running_put(True)
        c.store.ready_put(False)                             # следующий переезд доложит о себе сам
    return Started(started=True, born=born, already=already, devices=devices, profiles=profiles, gateways=gateways,
                   failed=failed_names)


def dedup_twins(c: Ctx) -> int:
    """Лишние двойники одного устройства — след гонки включения: остаётся двойник с самым свежим
    рукопожатием (при равенстве — старший), лишний без рукопожатия снимается (`devices.twin_drop` его
    записью: на нём никого не было). Лишний с рукопожатием — на нём кто-то сидит: его не роняем, строка
    журнала поимённо — человек решает, какой из двух оставить."""
    groups: dict[int, list[Device]] = {}
    for d in c.devices.all():
        if d.twin_of is not None:
            groups.setdefault(int(d.twin_of), []).append(d)
    dups = {k: v for k, v in groups.items() if len(v) > 1}
    if not dups:
        return 0
    hs = handshakes(c, [int(t.id) for v in dups.values() for t in v])
    fixed = 0
    for origin, twins in dups.items():
        keep = max(twins, key=lambda t: (_ts(c, hs.get(int(t.id))), -int(t.id)))
        for extra in twins:
            if int(extra.id) == int(keep.id):
                continue
            if hs.get(int(extra.id)) is not None:
                log.warning("переезд: лишний двойник %s устройства %s с рукопожатием оставлен; двойник пары — %s",
                            extra.id, origin, keep.id)
                continue
            try:
                if c.devices.twin_drop(int(extra.id)):
                    fixed += 1
            except HostRefused as e:
                log.warning("переезд: лишний двойник %s не снят — до следующего раза: %s", extra.id, e)
    return fixed


def _ts(c: Ctx, at: str | None) -> float:
    if at is None:
        return 0.0
    try:
        return c.clock.parse(at).timestamp()
    except ValueError:
        return 0.0


__all__ = ["birth", "dedup_twins", "start", "start_preview"]
