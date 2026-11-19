"""peers.py — службы соседних сетей: что шлюз назвал в своей сети, что раздать его соседям, ответы, чтение слотом.

Шлюз присылает службы своей локальной сети (`svc`) — сервер берёт только записи, целиком совпавшие с набором
провода, с адресом из подсетей слота по базе (не по снимку), и пишет при изменении (`gwlink_svc_N`). Соседу
раздаются службы других слотов на связи (не молчащих дольше суток) — в адресах в туннеле сети соседа (одинаковые
адреса за разными шлюзами так видны оба), после чистки по подсетям, которые сервер выдал получателю и которые на
нём уже применены по снимку: пока подсети соседа не встали, вести записи некуда. Отпечаток пустого списка пуст —
пустое к пустому не едет. Ответ шлюза на раздачу — `gwlink_peer_svc_N`.
"""
from __future__ import annotations

import ipaddress
import logging
from datetime import timedelta
from typing import Final, Sequence

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out
from awgbot.agent.slots.model import Delivery, SlotId, Twin
from awgbot.agent.slots.snapshot.sess import Memory, ack_put, delivery, hello_ack
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire.gwchan import services
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.services import Service

log = logging.getLogger("awgbot.agent.slots")

STALE_S: Final = 24 * 3600               # сосед молчит дольше — его службы не раздаются


def own(ctx: Ctx, slot: int) -> list[Service]:
    """Службы сети слота, как сервер их принял."""
    return services.clean(ctx.store.state.arr("gwlink_svc", int(slot)), ["0.0.0.0/0"], services.MAX_OWN)


def take(ctx: Ctx, row: SlotRow, items: Json) -> bool:
    """Службы сети слота от его шлюза: чистка по подсетям слота, запись только при изменении. Ответ — изменились."""
    cleaned = services.clean(items, row.lan_subnets, services.MAX_OWN)
    packed = services.pack(cleaned)
    if packed == ctx.store.state.arr("gwlink_svc", row.id):
        return False
    with ctx.store.tx(immediate=True):
        if ctx.store.rows.get(row.id) is None:
            return False
        ctx.store.state.put_json("gwlink_svc", packed, row.id)
    log.info("slots: слот %s назвал службы своей сети: %s", row.id, len(cleaned))
    return True


def seen_recent(ctx: Ctx, mem: Memory, slot: int) -> bool:
    """Слот на связи или был не дольше суток назад."""
    if mem.get(slot) is not None:
        return True
    raw = ctx.store.state.text("gwlink_seen", int(slot)) or ""
    try:
        return bool(raw) and ctx.clock.now() - ctx.clock.parse(raw) < timedelta(seconds=STALE_S)
    except ValueError:
        return False


def twins(ctx: Ctx, slot: int) -> list[Twin]:
    """Подсети слота и их адреса в туннеле; не узнать — пусто (раздавать некуда)."""
    try:
        return list(ctx.parts.lan.lan(SlotId(int(slot))).twins)
    except Exception as e:                                # noqa: BLE001 — адресов в туннеле нет: записей тоже
        if ctx.live.tell_once(f"{int(slot)}:svc_twins:{e}"):
            log.warning("slots: адреса в туннеле слота %s не прочитаны: %s", slot, e)
        return []


def twinned(pairs: Sequence[Twin], items: Sequence[Service]) -> list[Service]:
    """Записи сети слота — в адресах в туннеле его сети; адрес вне подсетей с адресом в туннеле — мимо."""
    out: list[Service] = []
    for s in items:
        try:
            a = ipaddress.IPv4Address(s.a)
        except ValueError:
            continue
        for t in pairs:
            real, twin = ipaddress.IPv4Network(str(t.real)), ipaddress.IPv4Network(str(t.twin))
            if a in real and real.prefixlen == twin.prefixlen:
                addr = ipaddress.IPv4Address(int(twin.network_address) + int(a) - int(real.network_address))
                out.append(Service(t=s.t, n=s.n, h=s.h, p=s.p, a=str(addr)))
                break
    return out


def issued(ctx: Ctx, row: SlotRow) -> tuple[list[str], list[str]]:
    """(подсети соседей, которые сервер выдаёт слоту, — что из них применено на шлюзе по снимку)."""
    try:
        nets = [str(n) for n in ctx.parts.lan.lan(SlotId(row.id)).peer_nets]
    except Exception:                                     # noqa: BLE001 — выданного не узнать: раздавать некуда
        return [], []
    snap = ctx.store.state.snap(row.id)
    applied = set(str((snap.bundle if snap is not None and snap.bundle else {}).get("peer_lan_nets") or "").split())
    return nets, [n for n in nets if n in applied]


def neighbours(ctx: Ctx, mem: Memory, row: SlotRow, nets: Sequence[str]) -> list[Service]:
    """Службы других слотов на связи — в адресах в туннеле соседа, после чистки по `nets` (префиксам получателя)."""
    if not nets:
        return []
    out: list[Service] = []
    for other in ctx.store.rows.all():
        if other.id == row.id or not seen_recent(ctx, mem, other.id):
            continue
        out += twinned(twins(ctx, other.id), own(ctx, other.id))
    return services.clean(services.pack(out), nets, services.MAX_PEER)


def deliver(ctx: Ctx, mem: Memory, row: SlotRow) -> list[Out]:
    """Записи соседей слоту на связи — если их отпечаток не совпал ни с названным шлюзом своим, ни с ушедшим этой
    сессией. Снимка слота ещё нет — что применено на шлюзе, неизвестно: снимок придёт и позовёт доставку сам."""
    s = mem.get(row.id)
    if s is None or ctx.store.state.snap(row.id) is None:
        return []
    _nets, applied = issued(ctx, row)
    items = neighbours(ctx, mem, row, applied)
    digest = services.feed_hash(items)
    with mem.lock:
        if digest and digest == s.svc_have:
            have = True
        elif digest == s.svc_have or digest == s.svc_sent:
            return []
        else:
            have = False
            s.svc_sent = digest                            # отметка ДО отправки
    if have:
        hello_ack(ctx, "gwlink_peer_svc", "svc", row.id, digest)   # у шлюза уже это — подтверждение
        return []
    log.info("slots: слоту %s уходят службы соседей (%s)", row.id, len(items))
    return [("peer_svc", {"hash": digest, "items": services.pack(items)})]


def counts(ctx: Ctx, mem: Memory, row: SlotRow) -> tuple[int, int, Delivery]:
    """(служб у слота, служб, розданных ему по выданным подсетям, доставка). В счёт розданных — по ВЫДАННЫМ
    подсетям: до доставки они уже есть, просто ждут."""
    nets, applied = issued(ctx, row)
    digest = services.feed_hash(neighbours(ctx, mem, row, applied))
    peer = len(neighbours(ctx, mem, row, nets)) if nets else 0
    s = mem.get(row.id)
    got = delivery(ctx, "gwlink_peer_svc", "svc", row.id, digest, sent=s is not None and s.svc_sent == digest,
                   empty_ok=True)
    if got.state in ("ok", "failed") and not digest and nets and not applied:
        got = Delivery(state="none", why=None, at=None)   # подсети соседей ещё не на шлюзе: их довезёт документ
    return len(own(ctx, row.id)), peer, got


def ack(ctx: Ctx, mem: Memory, slot: int, body: dict[str, Json]) -> None:
    """Ответ шлюза на раздачу записей соседей: принял — это и есть «у шлюза уже это»."""
    s = mem.get(slot)
    if s is not None and body.get("ok") is True:
        with mem.lock:
            s.svc_have = str(body.get("hash") or "")[:64]
    ack_put(ctx, "gwlink_peer_svc", "svc", slot, body)


def usable_rows(ctx: Ctx) -> list[SlotRow]:
    return [r for r in ctx.store.rows.all() if _slot.usable(ctx, r.id)]


__all__ = ["STALE_S", "ack", "counts", "deliver", "issued", "neighbours", "own", "seen_recent", "take", "twinned",
           "twins", "usable_rows"]
