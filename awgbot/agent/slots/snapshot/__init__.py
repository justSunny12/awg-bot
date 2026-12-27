"""snapshot — состояние шлюза на сервере: что шлюз сообщает и что ему раздают.

Часть модуля (`_ports.GwPart` и `_ports.Words` слов `snap`, `delta`, `keep`, `own_ev`, `own_ack`, `svc`,
`peer_svc_ack`, `lists_ack`) — `Part(ctx)`. Устройство:
- `snapshot/take.py` — снимок и дельты, разрыв нумерации, непрочитанное; `snapshot/sess.py` — память о сессиях и
  ответы шлюза на доставки;
- `snapshot/srvep.py` — подстановка адреса сервера; `snapshot/keep.py` — копия настроек шлюза;
- `snapshot/own.py` — свои списки; `snapshot/svc.py` — службы соседних сетей; `snapshot/smb.py` — «SMB в
  туннеле»;
- `snapshot/feeds.py` — фиды локальной сети.

На открытии сессии (после `role`) шлюзу сразу: ответ на поля копии настроек (до документа: своя почта шлюза
ложится раньше раздела `mail`), фиды, записи соседей, канон своих списков. Принятый снимок — верхним модулям
(`Rider.snapshot`), части документа (`CfgPart.snapped`: сверить документ с новым стоящим) и записи соседей этому
шлюзу (подсети соседей применены — есть куда вести). Службы слота сменились — записи соседям на связи и записи
резолвера администратора; правки своих списков — канон этому шлюзу сразу и прочим на связи. Слоту чужой линии
ничего не раздаётся: сессии у него нет.
"""
from __future__ import annotations

import functools
import logging
from typing import Callable, Final, Sequence

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out
from awgbot.agent.slots.model import (Delivery, FeedsHeld, FeedText, Keep, KeepBlock, OwnLists, SlotId, Smb,
                                      SmbTunnel)
from awgbot.agent.slots.snapshot import feeds, keep, own, srvep, take
from awgbot.agent.slots.snapshot import smb as tunnel
from awgbot.agent.slots.snapshot.sess import Memory, Sess, ack_put
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.slots.snapshot import svc as peers
from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.proto.types import Addr4, Moment, Net4, WgKey

log = logging.getLogger("awgbot.agent.slots")

KINDS: Final = frozenset({"snap", "delta", "keep", "own_ev", "own_ack", "svc", "peer_svc_ack", "lists_ack"})


class Part:
    """`_ports.GwPart`, `_ports.Words`."""

    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._mem: Final = Memory()
        self._resolver: Final = srvep.Resolver(ctx)
        self._fail: Final = tunnel.Fail()
        self._feeds: Final = feeds.Held()

    # ── чтения ───────────────────────────────────────────────────────────────
    def _row(self, slot: SlotId) -> SlotRow:
        return _slot.row_of(self._ctx, slot)

    def smb(self, slot: SlotId) -> Smb:
        c = self._ctx
        row = self._row(slot)
        n_own, n_peer, got = peers.counts(c, self._mem, row)
        return Smb(slot=SlotId(row.id), own=n_own, peer=n_peer, delivery=got,
                   tunnel=tunnel.slot_on(c, self._mem, row))

    def smb_tunnel(self) -> SmbTunnel:
        return tunnel.state(self._ctx)

    def own_lists(self, slot: SlotId) -> OwnLists:
        return own.read(self._ctx, self._mem, self._row(slot))

    def keep(self, slot: SlotId) -> Keep:
        return keep.read(self._ctx, self._row(slot).id)

    def keep_block(self, slot: SlotId) -> KeepBlock | None:
        return keep.block_of(self._ctx, self._row(slot).id)

    def feeds(self) -> FeedsHeld:
        return feeds.held_of(self._ctx, self._feeds)

    def lists(self, slot: SlotId) -> Delivery:
        return feeds.lists(self._ctx, self._feeds, self._mem, self._row(slot))

    def srv_ep(self, slot: SlotId) -> Addr4 | None:
        return srvep.host(self._ctx, int(slot))

    # ── действия ─────────────────────────────────────────────────────────────
    def smb_sync(self) -> bool:
        return tunnel.sync(self._ctx, self._mem, self._fail)

    def smb_tick(self) -> None:
        tunnel.sync(self._ctx, self._mem, self._fail)

    def keep_device_moved(self, slot: SlotId, old_pub: WgKey, new_pub: WgKey) -> None:
        keep.device_moved(self._ctx, self._row(slot).id, str(old_pub), str(new_pub))

    def keep_settings_drop(self, slot: SlotId) -> None:
        keep.drop_settings(self._ctx, int(slot))

    def feeds_put(self, domains: FeedText, nets: list[Net4], checked_at: Moment | None) -> bool:
        changed = feeds.put(self._ctx, self._feeds, str(domains), nets, checked_at)
        for slot in self._mem.slots():
            self._step(f"фиды слоту {slot}", functools.partial(self._send_lists, SlotId(slot)))
        return changed

    def srv_ep_reset(self) -> int:
        return srvep.reset(self._ctx)

    def removed(self, slot: SlotId) -> None:
        self._mem.close(int(slot))
        self._step("записи резолвера администратора после снятия слота",
                   lambda: tunnel.sync(self._ctx, self._mem, self._fail, force=True))

    # ── доставки ─────────────────────────────────────────────────────────────
    def _usable(self, slot: int) -> SlotRow | None:
        row = self._ctx.store.rows.get(int(slot))
        return row if row is not None and _slot.usable(self._ctx, row.id) else None

    def _send(self, slot: int, outs: Sequence[Out]) -> None:
        for kind, body in outs:
            if not self._ctx.parts.channel.send(SlotId(slot), kind, body):
                return

    def _send_lists(self, slot: SlotId) -> None:
        row = self._usable(int(slot))
        if row is not None:
            self._send(row.id, feeds.deliver(self._ctx, self._feeds, self._mem, row))

    def _outs(self, row: SlotRow) -> list[Out]:
        c = self._ctx
        return [*feeds.deliver(c, self._feeds, self._mem, row), *peers.deliver(c, self._mem, row),
                *own.deliver(c, self._mem, row)]

    def deliver(self, slot: SlotId | None) -> None:
        targets = self._mem.slots() if slot is None else [int(slot)]
        for n in targets:
            row = self._usable(n)
            if self._mem.get(n) is not None and row is not None:
                self._step(f"доставки слоту {n}", functools.partial(self._deliver_row, row))

    def resend(self, slot: SlotId) -> None:
        s = self._mem.get(int(slot))
        if s is None:
            return
        with self._mem.lock:
            # раздел env мог выключить транзит и включить снова, а с ним стёрлось и принятое прежде: что шлюз назвал в
            # приветствии, больше не факт («ничего нет» — факт и дальше)
            s.lists_have, s.lists_sent, s.svc_sent, s.own_sent = "", "", None, None
            s.svc_have = "" if s.svc_have == "" else None
        self.deliver(slot)

    def _deliver_row(self, row: SlotRow) -> None:
        self._send(row.id, self._outs(row))

    def _others(self, slot: int, fn: Callable[[SlotRow], list[Out]]) -> None:
        for n in self._mem.slots():
            row = self._usable(n)
            if n != slot and row is not None:
                self._step(f"доставка слоту {n}", functools.partial(self._send_fn, row, fn))

    def _send_fn(self, row: SlotRow, fn: Callable[[SlotRow], list[Out]]) -> None:
        self._send(row.id, fn(row))

    def _step(self, what: str, fn: Callable[[], object]) -> None:
        try:
            fn()
        except Exception as e:                            # noqa: BLE001 — один слот не роняет прочие
            log.warning("slots: %s: %s", what, e)

    # ── слова канала ─────────────────────────────────────────────────────────
    def words(self) -> "Part":
        return self

    def kinds(self) -> frozenset[str]:
        return KINDS

    def opened(self, slot: SlotId, hello: Message) -> Sequence[Out]:
        b = hello.body
        self._mem.open(int(slot), Sess(agent=str(b.get("agent") or "")[:32], lists_have=str(b.get("lists_hash") or ""),
                                       svc_have=str(b.get("svc_hash") or ""), own_have=str(b.get("own_hash") or "")))
        row = self._usable(int(slot))
        if row is None:
            return ()
        return [*keep.hello(self._ctx, row.id, hello), *self._outs(row)]

    def word(self, slot: SlotId, msg: Message) -> Sequence[Out]:
        c = self._ctx
        row = c.store.rows.get(int(slot))
        if row is None:
            return ()                                     # слот сняли при живой сессии: слова прежнего не нужны
        k, body = msg.kind, dict(msg.body)
        if k in ("snap", "delta"):
            return self._snapshot(row, msg)
        if k == "keep":
            s = self._mem.get(row.id)
            return keep.take(c, row.id, msg, s.agent if s is not None else "")
        if k == "lists_ack":
            feeds.ack(c, self._mem, row.id, body)
        elif k == "peer_svc_ack":
            peers.ack(c, self._mem, row.id, body)
        elif k == "own_ack":
            s = self._mem.get(row.id)
            if s is not None and body.get("ok") is True:
                with self._mem.lock:
                    s.own_have = str(body.get("hash") or "")[:64]
            ack_put(c, "gwlink_own_ack", "own", row.id, body)
        elif k == "own_ev":
            return self._own_ev(row, msg)
        elif k == "svc":
            return self._svc(row, msg)
        return ()

    def _snapshot(self, row: SlotRow, msg: Message) -> Sequence[Out]:
        c = self._ctx
        if not take.take(c, self._resolver, row, msg.body, msg.kind == "snap"):
            return [("ask", {"what": "snap"})]            # разрыв нумерации: полный снимок, счёт заново
        snap = c.store.state.snap(row.id)
        if snap is not None:
            take.riders(c, row.id, snap)
        moved = msg.kind == "snap" or "cfg" in msg.body
        self._step(f"документ слоту {row.id} по снимку", lambda: c.parts.cfg.snapped(SlotId(row.id), moved))
        return peers.deliver(c, self._mem, row)           # подсети соседей применены — есть куда вести записи

    def _own_ev(self, row: SlotRow, msg: Message) -> Sequence[Out]:
        c = self._ctx
        ev = msg.body.get("ev")
        changed = own.take(c, row.id, str(msg.body.get("run") or ""), ev if isinstance(ev, list) else [])
        s = self._mem.get(row.id)
        if s is not None:
            with self._mem.lock:
                s.own_sent = None                         # ответ с `upto` его правок — ему сразу
        if changed:
            self._others(row.id, lambda r: own.deliver(c, self._mem, r))
        return own.deliver(c, self._mem, row)

    def _svc(self, row: SlotRow, msg: Message) -> Sequence[Out]:
        c = self._ctx
        if peers.take(c, row, msg.body.get("items")):
            self._others(row.id, lambda r: peers.deliver(c, self._mem, r))
            self._step("записи «SMB в туннеле»", lambda: tunnel.sync(c, self._mem, self._fail))
        got = c.store.state.obj("gwlink_peer_svc", row.id)
        s = self._mem.get(row.id)
        if got and got.get("ok") is not True and s is not None:
            with self._mem.lock:
                s.svc_sent = None                         # прошлые записи шлюз не принял — его список и просьба
            return peers.deliver(c, self._mem, row)
        return ()

    def closed(self, slot: SlotId) -> None:
        self._mem.close(int(slot))


__all__ = ["KINDS", "Part"]
