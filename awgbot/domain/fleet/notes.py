"""notes.py — часть пакета fleet (см. __init__): что набор говорит администратору
по фактам модуля агента.

Шлюз догнал выпуск набора или последовал за сервером, догон не удался (вариант
«retry» или «final», с «🔁 Повторить» над «Скрыть» — не ждать расписания
повтора) — событием в очередь, слова — шаблоны интерфейса. Имя и подпись шлюза —
по его строке в момент выпуска; строки нет — нет и события. Откат сервера
сторожем — прежним уведомлением (`domain/notices/fleet.py`), без звука, первым в
итоге; доставлено — модуль снимает метку с моментом из факта (не доставлено —
метка цела, и факт повторит следующий старт или такт набора); отказ адресата не
по сети снимает её так же (крючок процесса, `runtime/main/client.py`) — у
очереди событий такого действия по отказу нет, поэтому откат идёт прежним путём.
"""
from __future__ import annotations

from awgbot.common import config
from awgbot.domain.notices import fleet as notes_
from awgbot.proto import events as ev

from .words import Words

_KINDS = ("gw_caught_up", "gw_followed_up", "gw_followed_down", "gw_catchup_failed", "gw_catchup_given_up")


def _ver(tag: object) -> str:
    """Версия поля события — без буквы «v» тега: её ставит шаблон."""
    return str(tag or "").strip().removeprefix("v")


def told(services, out):
    """Выпустить события по фактам `out.facts` о шлюзах вне хода (по порядку);
    факты, ставшие событиями (и факты о снятом слоте), из итога уходят."""
    words = Words()
    left = []
    for fact in out.facts:
        if fact.kind not in _KINDS:
            left.append(fact)                             # не о шлюзе вне хода — не отсюда
            continue
        gw = services.db.gateway(fact.slot) if fact.slot is not None else None
        if gw is None:
            continue
        fields = {"slot": {"id": int(fact.slot), "name": str(services._gw_name(gw))},
                  "label": str(gw.label or ""), "version": _ver(fact.version)}
        events = services.agent.events
        if fact.kind == "gw_caught_up":
            events.emit(ev.evt_gateway_caught_up, "", fields)
        elif fact.kind in ("gw_followed_up", "gw_followed_down"):
            events.emit(ev.evt_gateway_followed, "up" if fact.kind == "gw_followed_up" else "down", fields)
        else:
            # «🔁 Повторить» над «Скрыть» — действие события: не ждать расписания повтора
            reason = words.reason(fact.reason) if fact.reason is not None else ""
            events.emit(ev.evt_gateway_catchup_failed, "final" if fact.kind == "gw_catchup_given_up" else "retry",
                        {**fields, "reason": str(reason), "tries": int(fact.tries or 0)})
    out.facts = left
    return out


def rolled_back(services, out, told):
    """Уведомление об откате сервера сторожем из факта `server_rolled_back` — первым
    в `out.notes`; доставлено — `told(момент метки)`. Факт из итога уходит."""
    from awgbot.domain.services import Notification
    left = []
    for fact in out.facts:
        if fact.kind != "server_rolled_back":
            left.append(fact)
            continue
        out.notes.insert(0, Notification(config.ADMIN_ID, notes_.server_rolled_back(fact.version, fact.prev,
                                                                                    fact.minutes),
                                         silent=True,
                                         on_sent=_told_at(told, fact.mark),
                                         kind=ev.evt_softwareUpdate_rolled_back))
    out.facts = left
    return out


def _told_at(told, at: str):
    return lambda: told(at)
