"""_screen.py — состояние слотов для экранов: строки списка, сводка шапки
администратора, карточка слота."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.kernel.transit import ServiceError

if TYPE_CHECKING:
    from awgbot.agent.slots.link.ops import Link


def gateway_states(m: Link) -> list[dict[str, Any]]:
    """По слоту: gateway, device, active, preferred, link_ok, handshake_age,
    down_ticks, display, join. Порядок — предпочтительный, затем номер.
    Сетевых вызовов нет, кроме возраста хендшейка (один exec на слот)."""
    nb = m.p.nb
    active = m.active_gateway()
    out = []
    for g in m.p.rows.gateways():
        dev = m.p.rows.get_device(g.device_id)
        age = None
        if m.p.setup.gw_interface():
            try:
                age = m.p.host.handshake_age(g.link_if)
            except Exception:                             # noqa: BLE001
                age = None
        up = int(m.store.get(f"routing_gw_{g.id}_up_streak") or 0)
        unavailable = nb.rt_unavailable(g.id)
        is_active = active is not None and active.id == g.id
        link_ok = (nb.routing_link_ok() if is_active
                   else up >= nb.rt_up_streak() and not unavailable)
        out.append({
            "gateway": g, "device": dev, "active": is_active, "preferred": bool(g.preferred),
            "link_ok": link_ok, "handshake_age": age, "unavailable": unavailable,
            "down_ticks": nb.rt_bad_ticks(g.id), "up_ticks": up,
            "down_since": int(m.store.get(f"routing_gw_{g.id}_down_since") or 0),
            "display": m.p.h.gw_display(g),
            "rekey": m.p.h.gateway_rekey(g.id),
            "ping": m.ping_cached(g.id),
            "join": nb.gwjoin_card(g.id) if nb.has("gwjoin_card") else {},
        })
    return out


def routing_admin_status(m: Link) -> Optional[dict[str, Any]]:
    """Сводка для строки РФ-доступа в шапке админа: работает ли, кто несёт
    трафик, что с резервом. Без единого exec: шапка рисуется из кэша, а
    возраст хендшейка ей не нужен — живость слотов уже посчитал тик.
    None — слотов нет."""
    nb = m.p.nb
    slots = m.p.rows.gateways()
    if not slots:
        return None
    active = m.active_gateway()

    def _name(g: Any) -> str:
        if m.virtual(g):
            return g.label or f"шлюз {g.id}"             # «шлюзы «Beta»» — устройства нет
        dev = m.p.rows.get_device(g.device_id)
        name = dev.name if dev is not None else f"шлюз {g.id}"
        return f"{name} ({g.label})" if g.label else name

    standby = []
    for g in slots:
        if active is not None and g.id == active.id:
            continue
        unavailable = nb.rt_unavailable(g.id)
        up = int(m.store.get(f"routing_gw_{g.id}_up_streak") or 0)
        alive = up >= nb.rt_up_streak() and not unavailable
        standby.append({"name": _name(g), "slot": g.id,
                        "state": "alive" if alive else ("dead" if unavailable else "unknown")})
    return {"ok": nb.routing_link_ok(),
            "active": _name(active) if active is not None else "",
            "active_slot": active.id if active is not None else 0,
            "active_virtual": bool(active is not None and m.virtual(active)),
            "standby": standby}


def screen_state(m: Link, slot_id: int, *, lazy_ping: bool = True) -> dict[str, Any]:
    """Состояние слота для карточек: к строке gateway_states — пинг (лениво: пустой
    кэш заполняется замером при первом открытии экрана), подпись активного
    и состояния всех слотов для соседних строк."""
    nb, h = m.p.nb, m.p.h
    states = m.gateway_states()
    st = next((x for x in states if x["gateway"].id == int(slot_id)), None)
    if st is None:
        raise ServiceError("Такого шлюза нет")
    active = next((x for x in states if x.get("active")), None)
    st["active_display"] = active["display"] if active else ""
    st["states"] = states
    cached = st.get("ping")
    if cached is not None:
        st["ping_ms"] = cached[0]
    elif lazy_ping and not m.ping_failed_recently(slot_id):
        st["ping_ms"] = h.gateway_ping(slot_id)
    else:
        st["ping_ms"] = None
    st["ext_ip"] = h.gateway_external_ip(slot_id)
    # связь подсетей (часть VPN-транзита) и адреса в туннеле сети слота
    st["peer_nets"] = h.gateway_peer_nets(int(slot_id))
    # с кем связана сеть — именами-ссылками на карточки соседей
    st["peer_links"] = [nb.link(f"gw-{g.id}", m.gw_name(g)) for g in h.gateway_transit_slots()
                        if g.id != int(slot_id)] if st["peer_nets"] else []
    st["lan_space"] = h.lan_space_card(st["gateway"])
    st["lan_twins"] = h.lan_twins(st["gateway"])
    st["bot_username"] = nb.bot_username() or ""        # хвосты «и ещё N» карточки — ссылками
    # канал линка: только из state, без запросов
    st["channel"] = nb.gwlink_card(st["gateway"], st.get("handshake_age"))
    # бот шлюза — ссылкой в чат с ним: username и имя из кэша getMe
    st["agent_bot"] = h.gw_bot_identity(int(slot_id))
    # сервисы соседних сетей — числами, без имён
    st["services"] = nb.gwlink_services_card(st["gateway"])
    st["own_lists"] = nb.gwlink_own_card(st["gateway"])
    st["rekey"] = h.gateway_rekey(int(slot_id))   # смена ключей линка: строка карточки и кнопка
    if nb.has("gateway_i1_line"):
        st["i1"] = h.gateway_i1_line(int(slot_id))  # I1 линка: строка «не встало трижды» (или ничего)
    if nb.has("fleet_card"):
        st["fleet"] = nb.fleet_card(int(slot_id))   # набор обновлений: строка под каналом
    if nb.has("gwkeep_card"):
        # копия настроек шлюза для бэкапа: на дату, ждёт решения, агент не умеет
        st["keep"] = nb.gwkeep_card(int(slot_id), online=bool(nb.gwlink_session(int(slot_id))))
    return st
