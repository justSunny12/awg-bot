"""notes.py — часть пакета fleet (см. __init__): что набор говорит администратору
по фактам модуля агента.

Шлюз догнал выпуск набора или последовал за сервером, догон не удался (вариант
«retry» или «final», с «🔁 Повторить» над «Скрыть» — не ждать расписания
повтора) — событием в очередь, слова — шаблоны интерфейса. Имя и подпись шлюза —
по его строке в момент выпуска; строки нет — нет и события. Откат сервера
сторожем — тоже событием, с моментом метки отката (`mark`): доставлено — модуль
снимает метку с этим моментом (действие после доставки `updates.rolled_told`);
адресату не доставить (Telegram отказал не по сети) — снимает так же, повтор
этого не исправит; не доставлено по сети — метка цела, факт повторит следующий
старт или такт набора, а склейка по метке второго события не даёт.
"""
from __future__ import annotations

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


def rolled_back(services, out):
    """Событие об откате сервера сторожем из факта `server_rolled_back`; метку
    снимает его доставка (или исход «адресату не доставить»). Факт из итога уходит."""
    left = []
    for fact in out.facts:
        if fact.kind != "server_rolled_back":
            left.append(fact)
            continue
        minutes = fact.minutes
        if minutes is None:                               # окна в метке нет — из своих настроек, как прежде
            from awgbot.domain.selfupdate.marks import guard_minutes
            minutes = guard_minutes()
        services.agent.events.emit(ev.evt_softwareUpdate_rolled_back, "", {
            "version": _ver(fact.version), "prev": _ver(fact.prev), "window": int(minutes) * 60,
            "mark": str(fact.mark or "")})
    out.facts = left
    return out
