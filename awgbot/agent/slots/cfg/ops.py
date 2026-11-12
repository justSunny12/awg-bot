"""ops.py — документ конфигурации слота и порт канала: исполнитель с прежними именами.

Часть исполнителя канала (`chan/ops.py`): то же хранилище, часы и порты; тела —
`_desired` (желаемое по разделам), `_doc` (поколение, доставка, ответ шлюза,
строка карточки), `_chport` (смена порта канала без обрыва, забыть документ).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.kernel.transit import Notification
from awgbot.agent.slots.cfg import _chport, _desired, _doc
from awgbot.agent.slots.chan._ports import Gw

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]


class Cfg:
    def __init__(self, chan: "Chan") -> None:
        self.c: Final = chan

    # ── желаемое ────────────────────────────────────────────────────────────
    def env(self, gw: Gw) -> Rec:
        return _desired.env(self.c, gw)

    def link_conf(self, gw: Gw, env: Rec) -> str:
        return _desired.link_conf(self.c, gw, env)

    def link_error_set(self, slot_id: int, text: str) -> None:
        _desired.link_error_set(self.c, slot_id, text)

    def link_error(self, slot_id: int) -> str:
        return _desired.link_error(self.c, slot_id)

    def uplink(self, gw: Gw) -> Rec | None:
        return _desired.uplink(self.c, gw)

    def old_uplink(self) -> list[tuple[str, Any, int]]:
        return _desired.old_uplink(self.c)

    def token(self, gw: Gw) -> Rec | None:
        return _desired.token(self.c, gw)

    def mail(self) -> Rec | None:
        return _desired.mail(self.c)

    def server(self) -> Rec | None:
        return _desired.server(self.c)

    def desired(self, gw: Gw) -> Rec:
        return _desired.desired(self.c, gw)

    # ── документ и ответ ────────────────────────────────────────────────────
    def doc(self, gw: Gw) -> Rec:
        return _doc.doc(self.c, gw)

    def ack(self, slot_id: int) -> Rec:
        return _doc.ack(self.c, slot_id)

    def ack_in(self, slot_id: int, body: Rec) -> Rec:
        return _doc.ack_in(self.c, slot_id, body)

    def ack_take(self, slot_id: int, body: Rec) -> tuple[Rec, list[Notification]]:
        return _doc.ack_take(self.c, slot_id, body)

    def due(self, gw: Gw) -> Rec | None:
        return _doc.due(self.c, gw)

    def diff(self, gw: Gw, doc: Rec, have: Rec) -> list[str]:
        return _doc.diff(self.c, gw, doc, have)

    def card(self, gw: Gw, snap: Rec) -> Rec:
        return _doc.card(self.c, gw, snap)

    # ── порт канала и забыть документ ───────────────────────────────────────
    def channel_port_tick(self, cur: int | None = None) -> None:
        _chport.tick(self.c, cur)

    def channel_ports(self, cur: int | None = None) -> list[int]:
        return _chport.ports(self.c, cur)

    def forget(self, slot_id: int) -> None:
        _chport.forget(self.c, slot_id)
