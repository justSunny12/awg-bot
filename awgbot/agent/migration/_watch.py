"""_watch.py — такт `migration.watch`: первое рукопожатие двойника («устройство переехало») и готовность состава.

Ядро о рукопожатиях не уведомляет — узнать можно только спросив; опрос трафика ходит по всем интерфейсам и
пишет отметки связи сам (`traffic`), такт будится его коммитом и читает отметки двойников, которых ещё не
поздравили. Поздравление решается по рукопожатию любой записи-двойника, на каком бы интерфейсе она ни
оказалась: двойник, ушедший не туда, куда смотрят часто, тоже найдёт своё «переехало». Жребий — своя запись
(отметка строки старой записи): переход «не было — стало» объявляется один раз, кто бы его ни увидел первым.
Когда переехали все (нормальное состояние почти всего окна), такт не задаёт ни одного вопроса.

Адресат — тот, у кого конфиг на руках: у переданного устройства держатель, иначе владелец; у кого нет привязки
чата, тому и прежде не писали. Двойнику шлюза жребий берётся, а слово нет: «ваше устройство переехало» — о
конфиге на руках у человека, а шлюз переводится на двойника при завершении, без человека; взятый жребий не даёт
сказать его позже, если слот за время переезда освободят. Готовность — доклад на смену состояния, а не на такт:
один раз за переезд, отметка сбрасывается следующим включением. Доклад ничего не завершает: снести старый
интерфейс — решение администратора.
"""
from __future__ import annotations

from awgbot.agent.devices.model import Device
from awgbot.agent.migration import _report, _state
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._view import handshakes, pairs
from awgbot.proto import events as ev
from awgbot.proto.eventq import To


def _to(c: Ctx, dev: Device) -> To | None:
    if dev.holder is not None:
        person = c.users.person(dev.holder)
        role = "holder"
    else:
        person = c.users.person(dev.profile)
        role = "user"
    if person.participant is None or not person.reachable:
        return None
    return To(role="holder" if role == "holder" else "user", participant=int(person.participant))


def greet(c: Ctx) -> int:
    """Поздравить переехавших с прошлого такта; ответ — сколько выпущено событий."""
    p = pairs(c)
    told = c.store.greeted()
    waiting = {o: t for o, t in p.twins.items() if o not in told}
    if not waiting:
        return 0
    hs = handshakes(c, waiting.values())
    said = 0
    for origin, twin_id in sorted(waiting.items()):
        if hs.get(twin_id) is None:
            continue
        twin = p.by_id[twin_id]
        with c.store.tx():
            if not c.store.greet_claim(origin) or twin.gateway:
                continue
            to = _to(c, twin)
            if to is not None:
                c.events.emit(ev.evt_migration_device_moved, "",
                              {"device": {"id": int(twin.id), "name": str(twin.name)}}, to=[to])
                said += 1
    return said


def ready(c: Ctx) -> bool:
    """Все живые устройства состава переехали — и людей, и шлюзов — сказать один раз; ответ — сказано этим
    вызовом. Состав из одних шлюзов — тоже переезд: его готовность говорится так же."""
    if c.store.ready_told():
        return False
    p = _report.progress(c)
    if (p.profiles_total == 0 and p.gateways_total == 0) or not p.complete:
        return False
    with c.store.tx():
        c.store.ready_put(True)
        c.events.emit(ev.evt_migration_ready, "", {"profiles_done": p.profiles_done,
                                                  "profiles_total": p.profiles_total,
                                                  "devices_done": p.devices_done,
                                                  "devices_total": p.devices_total,
                                                  "gateways_done": p.gateways_done,
                                                  "gateways_total": p.gateways_total,
                                                  "driven": c.store.driven()})
    return True


def tick(c: Ctx) -> None:
    if not _state.running(c):
        if c.store.ready_told():
            c.store.ready_put(False)
        return
    greet(c)
    ready(c)


__all__ = ["greet", "ready", "tick"]
