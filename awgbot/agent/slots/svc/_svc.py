"""_svc.py — сервисы соседних сетей: приём, раздача, ответы, строка карточки."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from awgbot.agent.slots.chan import _acks
from awgbot.agent.slots.chan._ports import Gw
from awgbot.agent.slots.chan.live import PEER_SVC, SEEN, SVC, SVC_NEIGHBOUR_STALE_S, key, log
from awgbot.common.gwchan import gwservices

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]


def services_in(c: "Chan", slot_id: int, items: Any) -> bool:
    """Список SMB-серверов сети слота от его агента: чистка по подсетям
    слота из базы (не из снимка), запись только при изменении. True — изменился."""
    gw = c.p.slots.gateway(slot_id)
    if gw is None:
        return False
    cleaned = gwservices.clean(items, gw.lan_subnets, gwservices.MAX_OWN)
    raw = json.dumps(cleaned, ensure_ascii=False)
    k = key(SVC, slot_id)
    if (c.store.get(k) or "[]") == raw:
        return False
    c.store.put(k, raw)
    log.info("канал линка: слот %s назвал SMB-серверы своей сети: %s", slot_id, len(cleaned))
    return True


def services(c: "Chan", slot_id: int) -> list[Rec]:
    data = c.store.json(key(SVC, slot_id), [])
    return [r for r in data if isinstance(r, dict)]


def seen_recent(c: "Chan", slot_id: int, within_s: int) -> bool:
    if c.p.hooks.session(slot_id):
        return True
    raw = c.store.get(key(SEEN, slot_id)) or ""
    try:
        return bool(raw) and c.age(raw) < within_s
    except ValueError:
        return False


def peer_nets_applied(c: "Chan", gw: Gw) -> tuple[list[str], list[str]]:
    """(подсети соседей, которые сервер выдаёт слоту — префиксы в туннеле
    других слотов с VPN-транзитом, что из этого применено на шлюзе по
    снимку): пока не применено, маршрута к соседу нет."""
    issued = c.p.slots.peer_nets(gw.id)
    snap = c.p.hooks.snapshot(gw.id)
    applied = str((snap.get("bundle") or {}).get("peer_lan_nets") or "").split()
    return issued, [n for n in issued if n in applied]


def peer_services_for(c: "Chan", gw: Gw, allowed: list[str] | None = None) -> tuple[str, list[Rec]]:
    """Что раздать слоту: сервисы других слотов с адресами в пересечении
    «выдано по B» ∩ «применено на шлюзе» (allowed — если уже посчитано).
    Сосед молчит дольше суток — его сервисы не раздаются. (отпечаток,
    записи); пусто — («», [])."""
    if allowed is None:
        _issued, allowed = peer_nets_applied(c, gw)
    items = neighbour_services(c, gw, allowed)
    return gwservices.feed_hash(items), items


def neighbour_services(c: "Chan", gw: Gw, nets: list[str]) -> list[Rec]:
    """Сервисы других слотов на связи (не молчащих дольше суток) — в
    адресах в туннеле соседа, после чистки по nets (префиксам, применённым
    на получателе): одинаковые адреса за разными шлюзами больше не
    сливаются, а записи слота без VPN-транзита отсеивает чистка."""
    if not nets:
        return []
    out: list[Rec] = []
    for other in c.p.slots.gateways():
        if other.id == gw.id or not seen_recent(c, other.id, SVC_NEIGHBOUR_STALE_S):
            continue
        out += c.p.slots.twinned(other, services(c, other.id))
    return gwservices.clean(out, nets, gwservices.MAX_PEER)


def peer_ack_in(c: "Chan", slot_id: int, body: Rec) -> None:
    _acks.ack_put(c, PEER_SVC, slot_id, body)


def peer_ack(c: "Chan", slot_id: int) -> Rec:
    return _acks.ack_get(c, PEER_SVC, slot_id)


def peer_hello_ack(c: "Chan", slot_id: int, digest: str) -> None:
    _acks.hello_ack_in(c, PEER_SVC, slot_id, digest)


def card(c: "Chan", gw: Gw) -> Rec:
    """Строка карточки слота: сколько SMB у слота, сколько ему раздано и что
    с ними на шлюзе. Имена на экраны сервера не идут — только числа."""
    own = services(c, gw.id)
    issued, applied = peer_nets_applied(c, gw)
    digest, _items = peer_services_for(c, gw, applied)
    ack = peer_ack(c, gw.id)
    # в счёт — сервисы по ВЫДАННЫМ подсетям: до доставки они уже есть,
    # просто ждут, и строка обязана это сказать, а не «не найдены»
    peer = neighbour_services(c, gw, issued) if issued else []
    acked = bool(ack) and ack.get("hash") == digest
    if acked and digest:
        state = "applied" if ack.get("ok") else "failed"
    elif issued and not applied:
        # подсети соседей ещё не на шлюзе: их довезёт документ (ожидание)
        state = "pending"
    elif acked:
        # пустое к пустому: шлюз подтвердил снятие записей
        state = "applied" if ack.get("ok") else "failed"
    else:
        state = "pending"
    return {"own": len(own), "peer": len(peer), "state": state, "error": (ack.get("error") or "") if ack else "",
            "tunnel": c.smb.slot(gw)}
