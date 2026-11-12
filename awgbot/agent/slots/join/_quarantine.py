"""_quarantine.py — признак сопряжения для остального сервера.

Новый слот до кода строки в `gateways` не имеет — его нет нигде. Слот в
замене строку имеет, поэтому: для автомата недоступен, политики маршрута нет
(снята при выпуске команды), в VPN-транзит и подсети соседей не входит,
ручная смена ключей и прочие доставки до него не доходят (сессии на прежних
ключах не будет — ключи токена у другого устройства).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from awgbot.agent.slots.join.live import LIVE, OPEN, OPEN_OR_CLOSING, PAIRING

if TYPE_CHECKING:
    from awgbot.agent.slots.join.ops import Join

Rec = dict[str, Any]


def active(j: "Join") -> bool:
    """Идёт сопряжение (команда жива или смена ключей после кода не
    зафиксирована) — переход линков на I1 и прочие автоматические смены
    ключей ждут."""
    return busy_slot(j) is not None


def slot_busy(j: "Join", slot_id: int) -> bool:
    """Слот в сопряжении (команда жива, код принят, возврат ещё идёт): смена
    ключей ради I1 этого слота — не неудача, а снятая сопряжением."""
    return j.get(slot_id).get("state") in LIVE


def busy_slot(j: "Join") -> tuple[int, str] | None:
    """(слот, имя) первого живого сопряжения — и нового слота, у которого
    строки ещё нет, и слота в замене; нет — None. Копия сервера ждёт его
    конца: линк на ключах токена, прежние — в .join-prev, которого в копии нет."""
    for st in j.hook_all():
        if st.get("state") in LIVE:
            slot = int(st.get("slot") or 0)
            gw = j.p.slots.gateway(slot)
            return slot, (j.p.slots.name(gw) if gw is not None else str(st.get("name") or "") or f"шлюз {slot}")
    return None


def replacing(j: "Join", slot_id: int | None) -> bool:
    """Слот в замене устройства до фиксации смены ключей после кода."""
    if slot_id is None:
        return False                                      # слотов нет: линк обвязки без строки
    st = j.get(slot_id)
    return st.get("kind") in ("replace", "same") and st.get("state") in PAIRING


def session_barred(j: "Join", slot_id: int) -> bool:
    """Обычная сессия слота (hello без join) не открывается: слот в
    сопряжении — любой, и новый, и в замене или «Настроить заново» (ключ
    канала уже из ключей токена). Можно только после переключения ВПС на
    постоянные ключи (смена после кода зафиксирована ВПС): hello новым
    ключом и есть фиксация. Без записи — по штампу линка (запись снята
    сроком, а ключи токена стоят)."""
    st = j.get(slot_id)
    state = st.get("state")
    if state in OPEN_OR_CLOSING:
        return True
    if state == "accepted":
        rk = j.p.slots.rekey(slot_id)
        return not (rk.get("state") == "switched" and rk.get("committed"))
    gw = j.p.slots.gateway(slot_id)
    link_if = gw.link_if if gw is not None else st.get("link_if", "")
    return bool(link_if) and j.p.host.stamped(link_if)


def new_cards(j: "Join") -> list[Rec]:
    """Новые слоты в сопряжении (строки в `gateways` у них нет) — для
    экрана «🛰 Шлюзы»: [{"slot", "name", "state", "until"}]."""
    out = []
    for st in j.hook_all():
        if st.get("kind") != "new":
            continue
        got = card(j, int(st["slot"]))
        if got:
            out.append({"slot": int(st["slot"]), "name": str(st.get("name") or ""), "id": st.get("id", ""),
                        **got})
    return out


def card(j: "Join", slot_id: int) -> Rec:
    """Для карточки и списка шлюзов: {"state": waiting | code | replace,
    "until": ISO} или пусто."""
    st = j.get(slot_id)
    if st.get("state") not in OPEN:
        return {}
    try:
        if j.age(str(st.get("expires") or "")) >= 0:
            return {}
    except ValueError:
        return {}
    if st.get("kind") in ("replace", "same") and st.get("state") == "waiting":
        return {"state": "replace", "until": st["expires"]}
    return {"state": "code" if st.get("state") == "connected" else "waiting", "until": st["expires"]}
