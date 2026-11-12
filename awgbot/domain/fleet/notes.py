"""notes.py — часть пакета fleet (см. __init__): уведомления набора из фактов
модуля агента — прежними текстами (`domain/notices/fleet.py`), прежним адресатом
и признаками.

Шлюз догнал выпуск набора или последовал за сервером — без звука, событие
догона или следования; догон не удался — без звука, с «🔁 Повторить» над
«Скрыть» (не ждать расписания повтора), вариант «retry» или «final». Имя и
подпись шлюза — по его строке в момент сборки уведомления; строки нет — нет и
уведомления. Откат сервера сторожем — без звука, событие отката обновления,
первым в итоге; доставлено — модуль снимает метку с моментом из факта (не
доставлено — метка цела, и факт повторит следующий старт или такт набора).
"""
from __future__ import annotations

from awgbot.common import config
from awgbot.domain.notices import fleet as notes_
from awgbot.proto import events as ev

from .words import Words

_KINDS = ("gw_caught_up", "gw_followed_up", "gw_followed_down", "gw_catchup_failed", "gw_catchup_given_up")


def told(services, out):
    """Дописать в `out.notes` уведомления по фактам `out.facts` (по порядку);
    факты, ставшие уведомлениями (и факты о снятом слоте), из итога уходят."""
    from awgbot.domain.services import Notification
    words = Words()
    user = getattr(services, "bot_username", "") or ""
    left = []
    for fact in out.facts:
        if fact.kind not in _KINDS:
            left.append(fact)                             # не о шлюзе вне хода — не отсюда
            continue
        gw = services.db.gateway(fact.slot) if fact.slot is not None else None
        if gw is None:
            continue
        name, label = services._gw_name(gw), gw.label or ""
        kw = {"slot": fact.slot, "bot_username": user}
        if fact.kind == "gw_caught_up":
            text = notes_.gw_caught_up(name, label, fact.version, **kw)
            out.notes.append(Notification(config.ADMIN_ID, text, silent=True, kind=ev.evt_gateway_caught_up,
                                          variant=""))
        elif fact.kind in ("gw_followed_up", "gw_followed_down"):
            up = fact.kind == "gw_followed_up"
            text = (notes_.gw_followed_up if up else notes_.gw_followed_down)(name, label, fact.version, **kw)
            out.notes.append(Notification(config.ADMIN_ID, text, silent=True, kind=ev.evt_gateway_followed,
                                          variant="up" if up else "down"))
        elif fact.kind in ("gw_catchup_failed", "gw_catchup_given_up"):
            reason = words.reason(fact.reason) if fact.reason is not None else ""
            final = fact.kind == "gw_catchup_given_up"
            if final:
                text = notes_.gw_catchup_given_up(name, label, fact.version, reason, **kw)
            else:
                text = notes_.gw_catchup_failed(name, label, fact.version, reason, fact.tries, **kw)
            # «🔁 Повторить» над «Скрыть»: не ждать расписания повтора
            out.notes.append(Notification(config.ADMIN_ID, text, silent=True, action=("gw_retry", fact.slot),
                                          kind=ev.evt_gateway_catchup_failed,
                                          variant="final" if final else "retry"))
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
