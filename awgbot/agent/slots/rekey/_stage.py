"""_stage.py — начало смены ключей линка: новые ключи в .next обеих сторон."""
from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any

from awgbot.agent.slots.link._ports import Rec, log, refuse
from awgbot.agent.slots.model import FLEET, JOINING, LINK, OLD_AGENT, REKEY_ACTIVE
from awgbot.agent.slots.rekey._state import REKEY_CANCEL_KEY
from awgbot.agent.slots.rekey.live import _REKEY_LOCK

if TYPE_CHECKING:
    from awgbot.agent.slots.rekey.ops import Rekey


def stage(m: Rekey, slot_id: int, auto: str = "") -> Rec:
    """«🔑 Сменить» (auto пусто) или смена без вопроса (auto: i1 | join):
    новые ключи в .next обеих сторон, живые не тронуты; дальше link_next
    уходит шлюзу (сейчас, если на связи, иначе при подключении).
    Возвращает состояние."""
    with _REKEY_LOCK:                                 # двойное «🔑 Сменить» — одна стадия
        return stage_now(m, slot_id, auto)


def i1_for(m: Rekey, gw: Any, auto: str) -> str:
    """I1 шлюзовой стороне: интерфейса AWG сервера; не прочитан — ручная
    смена оставляет стоящий у линка (не снимать I1 случайно), смена ради
    I1 — отказ (менять не на что)."""
    ok, i1 = m.client_i1()
    if ok:
        return i1
    if auto == "i1":
        raise refuse("у интерфейса AWG сервера не прочитана строка I1", LINK)
    return m.p.h.gateway_link_i1(gw)[1]


def stage_now(m: Rekey, slot_id: int, auto: str = "") -> Rec:
    nb, h = m.p.nb, m.p.h
    gw = h.gw_slot(slot_id)
    if nb.gwlink_agent_outdated(gw.id):
        raise refuse("Нужен агент шлюза v3.3.0", OLD_AGENT)
    if h.gateway_rekey_active(gw.id):
        raise refuse("Смена ключей уже идёт", REKEY_ACTIVE)
    if auto != "join" and (nb.fleet_running() if nb.has("fleet_running") else False):
        # ход набора обновлений перезапускает агента — посреди переключения
        # ключей это сожгло бы смену; ход, в свою очередь, не начинается при ней
        raise refuse("Идёт обновление набора — смена ключей линка после его итога", FLEET)
    joining = nb.has("gwjoin")
    if auto != "join" and joining and nb.gwjoin(gw.id).get("state") in ("waiting", "connected",
                                                                        "accepted", "closing"):
        # слот в сопряжении (замена, «Настроить заново»): ключи линка ведёт оно
        raise refuse("Идёт подключение шлюза командой — дождись итога или отмени его", JOINING)
    for other in m.p.rows.gateways():
        # сопряжение (join) — новый линк, трафика ещё не несёт: чужая смена ему не помеха
        if auto != "join" and other.id != gw.id and h.gateway_rekey_active(other.id):
            raise refuse(f"Идёт смена ключей у {h.gw_display(other)} — дождись итога", REKEY_ACTIVE,
                         slot=int(other.id))
    i1 = m.i1_for(gw, auto)
    err = h.rekey_run(gw, "--rekey-stage", i1)
    if err:
        raise refuse(f"Новые ключи не сгенерированы: {err}", LINK)
    body = h.gateway_rekey_next_body(gw.id, stage=True)
    if body is None:
        h.rekey_run(gw, "--rekey-drop")
        raise refuse("Новые ключи не прочитаны", LINK)
    st = {"id": secrets.token_hex(6), "state": "staged", "fp": body["fp"],
          "at": m.clock.moment(), "auto": auto if auto in ("i1", "join") else "", "i1": i1}
    m.save(gw.id, st)
    m.store.put(m.slot_key(REKEY_CANCEL_KEY, gw.id), "")   # прежний отзыв — не о нём
    log.info("ключи линка: слот %s — новые ключи готовы (%s)", gw.id, st["fp"])
    return st
