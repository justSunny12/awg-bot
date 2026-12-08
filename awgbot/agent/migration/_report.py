"""_report.py — готовность и состав переезда по замороженному составу.

Переехало устройство ⇔ у его двойника было рукопожатие; профиль переехал ⇔ переехали все его живые устройства
(«хотя бы одно» дало бы число, которое врёт). Реальность выглядит как «11 из 12» в течение недели, и
администратору нужно видеть не только что кто-то отстал, но и кто именно.

Устройство в слоте шлюза — не устройство человека: в числах людей его нет, у шлюзов — свои числа, в составе оно
помечено. Из состава шлюз не выбывает — двойник ему нужен, и готовность ждёт его так же, как людей. Признак шлюза —
на момент чтения: слот могли занять или освободить, пока идёт переезд. Счёт и пометка — из одного снимка устройств:
второе чтение могло бы разойтись с первым.
"""
from __future__ import annotations

from awgbot.agent.devices.model import Device
from awgbot.agent.migration import _state
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._view import handshakes, moved, pairs, shown
from awgbot.agent.migration.model import Member, Progress

_IDLE = Progress(profiles_done=0, profiles_total=0, devices_done=0, devices_total=0, gateways_done=0, gateways_total=0,
                 moved=0, complete=True)


def progress(c: Ctx, profile: int | None = None) -> Progress:
    """Переезд не идёт — нули без чтения устройств. Идёт — пустой состав значит завершённость, а не «ещё не начали»:
    живых пиров не было, переезжать некому; но переехавшие (`moved`) считаются и тогда — среди всех пар, а не только
    состава: устройство, молчавшее при включении или заведённое в окне, могло подключиться на двойнике, и
    подтверждение отмены обязано назвать то же число, что её ответ (`_view.moved_people`). Рукопожатия — одним
    чтением двойников."""
    if not _state.running(c):
        return _IDLE
    cohort = c.store.cohort()
    p = pairs(c)

    def mine(d: Device) -> bool:
        return profile is None or int(d.profile) == int(profile)
    twins = [t for t in p.twins.values() if mine(p.by_id[t])]
    hs = handshakes(c, twins)
    people: dict[int, list[bool]] = {}
    gateways: list[bool] = []
    for old in sorted(cohort):
        dev = p.by_id.get(old)
        if dev is None or not mine(dev):
            continue
        if dev.gateway:
            gateways.append(moved(p, hs, old))
        else:
            people.setdefault(int(dev.profile), []).append(moved(p, hs, old))
    done = sum(sum(f) for f in people.values())
    total = sum(len(f) for f in people.values())
    gw_done = sum(gateways)
    went = sum(1 for t in twins if not p.by_id[t].gateway and hs.get(t) is not None)
    return Progress(profiles_done=sum(1 for f in people.values() if all(f)), profiles_total=len(people),
                    devices_done=done, devices_total=total, gateways_done=gw_done, gateways_total=len(gateways),
                    moved=went, complete=done >= total and gw_done >= len(gateways))


def members(c: Ctx, profile: int | None = None) -> list[Member]:
    """Состав по порядку прежних записей — порядок строк экрана; удалённые в окне выбыли. Выход на связь — двойника,
    если устройство переехало, иначе прежней записи: строке нужен его выход на связь и до переезда."""
    cohort = c.store.cohort()
    if not cohort:
        return []
    p = pairs(c)
    rows = [p.by_id[old] for old in sorted(cohort)
            if old in p.by_id and (profile is None or int(p.by_id[old].profile) == int(profile))]
    olds = [int(d.id) for d in rows]
    hs = handshakes(c, [*olds, *(p.twins[o] for o in olds if o in p.twins)])
    out: list[Member] = []
    for d in rows:
        old = int(d.id)
        went = moved(p, hs, old)
        out.append(Member(device=shown(p, old), profile=int(d.profile), gateway=bool(d.gateway), moved=went,
                          seen=hs.get(p.twins[old]) if went else hs.get(old)))
    return out


__all__ = ["members", "progress"]
