"""adopt.py — ход такта `slots.links` по линкам слотов: приём линков и сверка порта.

Приём: у слота есть конфиг линка (`peers.heads`), а интерфейса нет в ядре (`peers.live_addrs` пусто) — копия
восстановлена на пустом сервере, или приём при восстановлении не прошёл: `slot_put(adopt)` (шаблон, экземпляр,
подъём; идемпотентно). Повторяется на каждом такте и старте, пока линк не встанет; отказ одного линка (служба хоста
отказала, занята, исполнитель не справился) — строка журнала, прочие идут, слот не трогается. Линк слота чужой
линии принимается так же: шлюз должен прийти снова после обновления.

Порт: линк ведёт сервер, ручная смена порта (`ListenPort` в конфиге стороны сервера) не поддерживается — слот
держит согласованный порт (его знают шлюз и документ), а администратору — одно событие на каждое значение ручного
порта (отметка `gw_link_port_hand_N`); вернули согласованный — отметка снимается молча. Согласованный порт не
меняется, файервол не трогается. Конфиги не прочитаны — ни приёма, ни событий.

Переезда юнита первого линка на текущий шаблон здесь нет: признака «шаблон устарел» договор службы хоста не
даёт, а `slot_put(reassert)` без признака переподнимал бы линк обвязки на каждом такте.
"""
from __future__ import annotations

import logging
from typing import cast

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._host import ran_refused
from awgbot.agent.slots.link.read import heads
from awgbot.agent.slots.link.slotlink import slot_link
from awgbot.agent.slots.model import GW_INTERFACE, SlotId
from awgbot.agent.slots.store import SlotRow
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName

log = logging.getLogger("awgbot.agent.slots")

_PORT_CHANGED = "evt_gateway_link_port_changed_outside"


def _down(ctx: Ctx, link_if: str) -> bool | None:
    try:
        return not ctx.peers.live_addrs(IfName(link_if))
    except (ApiError, HostRefused) as e:
        log.warning("slots: поднят ли линк %s, не прочитано: %s", link_if, e)
        return None


def _adopt(ctx: Ctx, row: SlotRow) -> None:
    with ctx.live.lock:
        now = ctx.store.rows.get(row.id)
        if now is None or now.link_if != row.link_if:
            return                                       # слот сняли или сменили, пока шёл такт
        try:
            peers = ctx.parts.lan.peer_lan_nets(SlotId(row.id))
            ran = ctx.host.slot_put(slot_link(ctx, row.id, row.link_if, row.link_port, row.link_cidr, peers),
                                    "adopt")
        except (HostRefused, ApiError) as e:
            log.warning("slots: линк %s не принят: %s", row.link_if, e)
            return
    if ran.end != "ok":
        log.warning("slots: линк %s не принят: %s", row.link_if, ran_refused("link.slot_put", cast("Ran[object]", ran)))
        return
    log.info("slots: линк %s принят", row.link_if)


def _port(ctx: Ctx, row: SlotRow, port: int) -> None:
    st = ctx.store.state
    hand = st.text("gw_link_port_hand", row.id) or ""
    if port == row.link_port:
        if hand:
            with ctx.store.tx():
                st.drop("gw_link_port_hand", row.id)    # порт вернули — молча
        return
    if hand == str(port):
        return
    log.info("slots: порт линка слота %s изменён руками на %s (согласован %s)", row.id, port, row.link_port)
    name = _slot.device_name(ctx, row.device)
    with ctx.store.tx(immediate=True):                   # отметка «сказано» и событие — одной записью
        st.put("gw_link_port_hand", str(port), row.id)
        ctx.events.emit(_PORT_CHANGED, "", {"slot": _slot.ref(row.id, name), "port": int(port),
                                            "agreed": int(row.link_port), "iface": str(row.link_if)})


def tidy(ctx: Ctx) -> None:
    hd = heads(ctx)
    if hd is None:
        return
    rows = ctx.store.rows.all()
    for row in rows:
        if row.link_if not in hd:
            continue
        if _down(ctx, row.link_if):
            _adopt(ctx, row)
    if not str(ctx.conf.get(GW_INTERFACE) or "").strip():
        return
    for row in rows:
        head = hd.get(row.link_if)
        if head is None or head.port is None:
            continue
        try:
            _port(ctx, row, int(head.port))
        except (ApiError, HostRefused) as e:
            log.warning("slots: порт линка слота %s не сверен: %s", row.id, e)


__all__ = ["tidy"]
