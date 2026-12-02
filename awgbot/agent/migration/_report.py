"""_report.py — готовность и обзор переезда по замороженному составу.

Переехало устройство ⇔ у его двойника было рукопожатие; профиль переехал ⇔ переехали все его живые устройства
(«хотя бы одно» дало бы число, которое врёт). Реальность выглядит как «11 из 12» в течение недели, и
администратору нужно видеть не только что кто-то отстал, но и кто именно.

Устройство в слоте шлюза — не устройство человека: в числах и строках профилей его нет, у шлюзов — свои числа и
строки. Из состава шлюз не выбывает — двойник ему нужен, и готовность ждёт его так же, как людей. Признак шлюза —
на момент чтения: слот могли занять или освободить, пока идёт переезд.
"""
from __future__ import annotations

from awgbot.agent.devices.model import Device
from awgbot.agent.migration import _state
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._view import (Names, Pairs, handshakes, main, moved, pairs, prefix_of, seen_ts,
                                          window)
from awgbot.agent.migration.model import (Change, DeviceName, DeviceRow, Overview, ProfileProgress, ProfileRow,
                                          Progress)
from awgbot.proto.types import Moment


def _row(c: Ctx, p: Pairs, hs: dict[int, Moment | None], old: int) -> DeviceRow:
    """Строка устройства: переехало ли и когда выходило на связь — двойник, иначе старая запись."""
    twin = p.twin(old)
    went = twin is not None and hs.get(int(twin.id)) is not None
    at = hs.get(int(twin.id)) if went and twin is not None else hs.get(old)
    return DeviceRow(device=old, moved=went, seen=seen_ts(c, at))


def _cohort(c: Ctx, *, rows: bool) -> tuple[dict[int, list[bool]], list[bool], list[DeviceRow]]:
    """Замороженный состав (удалённые в окне выбыли): профиль → переехало ли каждое его личное устройство,
    переехало ли каждое устройство шлюза и (`rows`) строки устройств шлюзов. Рукопожатия — одним чтением: двойники,
    а старые записи шлюзов — только под строки (строке шлюза нужен его выход на связь и до переезда)."""
    cohort = c.store.cohort()
    if not cohort:
        return {}, [], []
    p = pairs(c)
    members = [p.by_id[old] for old in sorted(cohort) if old in p.by_id]
    gateways = [int(d.id) for d in members if d.gateway]
    hs = handshakes(c, [*p.twins.values(), *(gateways if rows else [])])
    people: dict[int, list[bool]] = {}
    for dev in members:
        if not dev.gateway:
            people.setdefault(int(dev.profile), []).append(moved(p, hs, int(dev.id)))
    return (people, [moved(p, hs, old) for old in gateways],
            [_row(c, p, hs, old) for old in gateways] if rows else [])


def progress(c: Ctx) -> Progress:
    people, gateways, _ = _cohort(c, rows=False)
    done = sum(sum(f) for f in people.values())
    total = sum(len(f) for f in people.values())
    gw_done = sum(gateways)
    # пустой состав — завершённость, а не «ещё не начали»: живых пиров не было, переезжать некому
    return Progress(profiles_done=sum(1 for f in people.values() if all(f)), profiles_total=len(people),
                    devices_done=done, devices_total=total, gateways_done=gw_done, gateways_total=len(gateways),
                    complete=done >= total and gw_done >= len(gateways))


def pending(c: Ctx) -> list[DeviceName]:
    cohort = c.store.cohort()
    if not cohort:
        return []
    p = pairs(c)
    hs = handshakes(c, p.twins.values())
    names = Names(c)
    out: list[DeviceName] = []
    for old in sorted(cohort):
        dev = p.by_id.get(old)
        if dev is not None and not moved(p, hs, old):
            out.append(names.of(dev))
    return out


def overview(c: Ctx) -> Overview:
    """Что меняется (только известное: порт, подсеть — как в «🖥 Сервер AWG», поколение ядра), профили состава и
    устройства шлюзов."""
    m, win = main(c), window(c)
    port = subnet = gen = None
    if win is not None:
        was = m.port if m.port is not None else m.declared
        if win.port is not None and was is not None:
            port = Change(was=str(was), now=str(win.port))
        subnet = Change(was=f"{prefix_of(str(m.subnet))}.0/24", now=f"{prefix_of(str(win.subnet))}.0/24")
        # только цель окна: поколение поставки окну, поднятому прежней, обещало бы смену ядра, которой не будет
        g = c.host.awg_gen()
        target = _state.driven_target(g)
        if target is not None:
            gen = Change(was=str(g.applied), now=str(target))
    people, _, gateways = _cohort(c, rows=True)
    rows = [ProfileRow(profile=profile, moved=sum(f), live=len(f)) for profile, f in people.items()]
    return Overview(port=port, subnet=subnet, generation=gen, rows=rows, gateways=gateways)


def _own(p: Pairs, cohort: set[int], profile: int) -> list[Device]:
    """Личные устройства профиля в составе — без устройств шлюзов."""
    return [d for d in p.by_id.values()
            if int(d.profile) == int(profile) and int(d.id) in cohort and not d.gateway]


def profile_devices(c: Ctx, profile: int) -> list[DeviceRow]:
    cohort = c.store.cohort()
    p = pairs(c)
    own = _own(p, cohort, profile)
    hs = handshakes(c, [int(d.id) for d in own] + [p.twins[int(d.id)] for d in own if int(d.id) in p.twins])
    return [_row(c, p, hs, int(d.id)) for d in sorted(own, key=lambda d: int(d.id))]


def profile_progress(c: Ctx, profile: int) -> ProfileProgress:
    """«Всего» — по видимым записям, а не по строкам: в окне каждое устройство задвоено, и наивный счёт показал
    бы «всего 6» на трёхустройственном профиле; непарная старая запись (двойник не родился) видна человеку и
    обязана попасть в счёт. Видимость — из того же снимка устройств, что и состав (`Device.visible` уже несёт
    `show_new`): второе чтение могло бы разойтись с первым. Устройства шлюзов — ни в составе, ни во «всего»."""
    cohort = c.store.cohort()
    p = pairs(c)
    own = [int(d.id) for d in _own(p, cohort, profile)]
    hs = handshakes(c, [p.twins[o] for o in own if o in p.twins])
    done = sum(1 for o in own if moved(p, hs, o))
    visible = sum(1 for d in p.by_id.values() if int(d.profile) == int(profile) and d.visible and not d.gateway)
    return ProfileProgress(moved=done, live=len(own), visible=visible)


def moved_devices(c: Ctx) -> list[int]:
    """Двойники устройств людей, на которых уже было рукопожатие, — без оглядки на состояние переезда:
    подтверждение отмены обязано знать их число. Двойник шлюза не в счёт — ответ отмены считает так же."""
    p = pairs(c)
    twins = [int(d.id) for d in p.by_id.values() if d.twin_of is not None and not d.gateway]
    hs = handshakes(c, twins)
    return [t for t in twins if hs.get(t) is not None]


__all__ = ["moved_devices", "overview", "pending", "profile_devices", "profile_progress", "progress"]
