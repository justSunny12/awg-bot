"""_report.py — готовность и обзор переезда по замороженному составу.

Переехало устройство ⇔ у его двойника было рукопожатие; профиль переехал ⇔ переехали все его живые устройства
(«хотя бы одно» дало бы число, которое врёт). Реальность выглядит как «11 из 12» в течение недели, и
администратору нужно видеть не только что кто-то отстал, но и кто именно.
"""
from __future__ import annotations

from awgbot.agent.migration import _state
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._view import Names, handshakes, main, moved, pairs, prefix_of, seen_ts, window
from awgbot.agent.migration.model import (Change, DeviceName, DeviceRow, Overview, ProfileProgress, ProfileRow,
                                          Progress)


def _cohort_flags(c: Ctx) -> dict[int, list[bool]]:
    """Профиль → переехало ли каждое его устройство замороженного состава (удалённые в окне выбыли)."""
    cohort = c.store.cohort()
    if not cohort:
        return {}
    p = pairs(c)
    hs = handshakes(c, p.twins.values())
    out: dict[int, list[bool]] = {}
    for old in sorted(cohort):
        dev = p.by_id.get(old)
        if dev is None:
            continue
        out.setdefault(int(dev.profile), []).append(moved(p, hs, old))
    return out


def progress(c: Ctx) -> Progress:
    flags = _cohort_flags(c)
    done = sum(sum(f) for f in flags.values())
    total = sum(len(f) for f in flags.values())
    # пустой состав — завершённость, а не «ещё не начали»: живых пиров не было, переезжать некому
    return Progress(profiles_done=sum(1 for f in flags.values() if all(f)), profiles_total=len(flags),
                    devices_done=done, devices_total=total, complete=done >= total)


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
    """Что меняется (только известное: порт, подсеть — как в «🖥 Сервер AWG», поколение ядра) и профили состава."""
    m, win = main(c), window(c)
    port = subnet = gen = None
    if win is not None:
        was = m.port if m.port is not None else m.declared
        if win.port is not None and was is not None:
            port = Change(was=str(was), now=str(win.port))
        subnet = Change(was=f"{prefix_of(str(m.subnet))}.0/24", now=f"{prefix_of(str(win.subnet))}.0/24")
        g = c.host.awg_gen()
        target = _state.driven_target(g)
        if target is None:
            s = _state.supply(c)
            target = int(s.generation) if s.generation and s.generation > int(g.applied) else None
        if target is not None:
            gen = Change(was=str(g.applied), now=str(target))
    rows = [ProfileRow(profile=profile, moved=sum(f), live=len(f)) for profile, f in _cohort_flags(c).items()]
    return Overview(port=port, subnet=subnet, generation=gen, rows=rows)


def profile_devices(c: Ctx, profile: int) -> list[DeviceRow]:
    cohort = c.store.cohort()
    p = pairs(c)
    own = [d for d in p.by_id.values() if int(d.profile) == int(profile) and int(d.id) in cohort]
    ids = [int(d.id) for d in own] + [t for o, t in p.twins.items() if o in cohort]
    hs = handshakes(c, ids)
    out: list[DeviceRow] = []
    for old in sorted(own, key=lambda d: int(d.id)):
        twin = p.twin(int(old.id))
        went = twin is not None and hs.get(int(twin.id)) is not None
        at = hs.get(int(twin.id)) if went and twin is not None else hs.get(int(old.id))
        out.append(DeviceRow(device=int(old.id), moved=went, seen=seen_ts(c, at)))
    return out


def profile_progress(c: Ctx, profile: int) -> ProfileProgress:
    """«Всего» — по видимым записям, а не по строкам: в окне каждое устройство задвоено, и наивный счёт показал
    бы «всего 6» на трёхустройственном профиле; непарная старая запись (двойник не родился) видна человеку и
    обязана попасть в счёт."""
    cohort = c.store.cohort()
    p = pairs(c)
    own = [int(d.id) for d in p.by_id.values() if int(d.profile) == int(profile) and int(d.id) in cohort]
    hs = handshakes(c, [p.twins[o] for o in own if o in p.twins])
    done = sum(1 for o in own if moved(p, hs, o))
    return ProfileProgress(moved=done, live=len(own), visible=len(c.devices.of_profile(profile)))


def moved_devices(c: Ctx) -> list[int]:
    """Двойники, на которых уже было рукопожатие, — без оглядки на состояние переезда: подтверждение отмены
    обязано знать их число."""
    p = pairs(c)
    twins = [int(d.id) for d in p.by_id.values() if d.twin_of is not None]
    hs = handshakes(c, twins)
    return [t for t in twins if hs.get(t) is not None]


__all__ = ["moved_devices", "overview", "pending", "profile_devices", "profile_progress", "progress"]
