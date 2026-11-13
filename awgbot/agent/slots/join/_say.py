"""_say.py — что сопряжение говорит администратору само: подключение не доведено (срок вышел, код был
верный, а ключи не встали, линк на постоянных ключах без итога агента) и возврат линка не удался.

Прежде это было второе сообщение без звука рядом с правкой сообщения подключения; теперь — событие
очереди в той же транзакции, что факт (запись сопряжения снята или помечена «сказано»). Правку самого
сообщения подключения по-прежнему делает бот по ходу сопряжения: его сообщение правится по номеру.
Говорится там же, где прежде: после возврата по сроку и по «не доведено», при снятии записи без
итога агента и при первой неудаче возврата, замеченной слушателем канала или тактом (возврат после
отмены или кода из чата человек видит в самом сообщении — там не говорится, как и прежде).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.slots.join.ops import Join


def _fields(j: "Join", st: dict[str, Any]) -> dict[str, object]:
    """Поля события по записи `st`: имя слота — ссылкой, пока его строка есть; замена — своими словами."""
    slot = int(st.get("slot") or 0)
    return {"slot": {"id": slot, "name": str(st.get("name") or "")},
            "removed": j.p.slots.gateway(slot) is None,
            "replace": st.get("kind") in ("replace", "same")}


def expired(j: "Join", st: dict[str, Any]) -> None:
    """Срок заявки вышел, линк вернулся: до какого момента она действовала."""
    until = str(st.get("expires") or "")
    j.events.emit(ev.evt_gateway_join_failed, "expired", _fields(j, st) | ({"until": until} if until else {}))


def stuck(j: "Join", st: dict[str, Any]) -> None:
    """Код был верный, а шлюз за час не перешёл на постоянные ключи — подключение снято."""
    j.events.emit(ev.evt_gateway_join_failed, "stuck", _fields(j, st))


def stale(j: "Join", st: dict[str, Any]) -> None:
    """Линк на постоянных ключах, а агент за сутки не доложил конец — запись снята."""
    j.events.emit(ev.evt_gateway_join_failed, "stale", _fields(j, st))


def revert_failed(j: "Join", st: dict[str, Any], reason: str) -> None:
    """Возврат линка не удался (первый раз на запись): слова отказа."""
    j.events.emit(ev.evt_gateway_join_failed, "revert_failed", _fields(j, st) | {"reason": reason})


def after_revert(j: "Join", st: dict[str, Any], why: str) -> None:
    """Возврат по причине `why` сделан: срок вышел или «не доведено» — сказать; прочее — нет."""
    if why == "expired":
        expired(j, st)
    elif why == "stuck":
        stuck(j, st)
