"""part.py — часть смены ключей линка (`_ports.RekeyPart`) и её слова в обычной сессии (`_ports.Words`).

Смена одна на сервер; не идёт при сопряжении слота, наборе обновлений и пока служба хоста отвечает «идёт
установка»; слоту чужой линии — `failed{line}`. Шлюз не на связи — предложение уйдёт первой доставкой его новой
сессии. На открытии сессии часть зовётся первой: незавершённая смена фиксируется до любого слова сервера.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping, Sequence

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out, Words
from awgbot.agent.slots.model import I1, Rekey as RekeyView, RekeyStarted, SlotId
from awgbot.agent.slots.rekey import _flow, _i1, _rec, _terms
from awgbot.agent.wire.gwchan.kinds import Json, Message

log = logging.getLogger("awgbot.agent.slots")

KINDS: Final = frozenset({"link_ack", "link_done"})


class Rekey:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._mem: Final = _flow.Mem()
        self._words: Final = _Words(ctx, self._mem)

    # ── договор ──────────────────────────────────────────────────────────────
    def rekey_state(self, slot: SlotId) -> RekeyView:
        _slot.row_of(self._ctx, slot)
        return _rec.view(self._ctx, slot)

    def rekey_slots(self) -> list[SlotId]:
        return _terms.slots(self._ctx)

    def rekey(self, slot: SlotId) -> RekeyStarted:
        _flow.stage(self._ctx, self._mem, slot)
        # шлюзу на связи — сейчас; не на связи (или не принял) — ключи ждут его новой сессии
        sent = _flow.deliver(self._ctx, self._mem, slot)
        return RekeyStarted(rekey=_rec.view(self._ctx, slot), sent=sent)

    def rekey_cancel(self, slot: SlotId) -> None:
        _terms.cancel(self._ctx, self._mem, slot)

    # ── шаги основы, канала и тактов ─────────────────────────────────────────
    def abort(self, slot: SlotId) -> None:
        _terms.abort(self._ctx, self._mem, slot)

    def boot(self) -> None:
        _terms.boot(self._ctx)

    def tick(self) -> None:
        _terms.tick(self._ctx, self._mem)

    def i1_tick(self) -> None:
        _i1.tick(self._ctx, self._mem)

    def commit_due(self) -> None:
        _flow.commit_due(self._ctx)

    def i1(self, slot: SlotId) -> I1:
        return _i1.state(self._ctx, slot)

    def words(self) -> Words:
        return self._words

    # ── смена после верного кода сопряжения ──────────────────────────────────
    def busy(self, slot: SlotId) -> bool:
        return _rec.active(self._ctx, slot)

    def recorded(self, slot: SlotId) -> bool:
        return bool(_rec.get(self._ctx, slot))

    def committed(self, slot: SlotId) -> bool:
        rec = _rec.get(self._ctx, slot)
        return rec.get("state") == "switched" and bool(rec.get("committed"))

    # Память этих шагов — своя на вызов, а не память части: неудачное чтение I1 при сопряжении не сдвигает паузу
    # довоза I1, а `link_go` сессии сопряжения, не ушедший в сокет, не снимает отметку `link_next` обычной сессии.
    def join_stage(self, slot: SlotId) -> None:
        _flow.stage(self._ctx, _flow.Mem(), slot, auto="join")

    def join_next(self, slot: SlotId) -> dict[str, Json] | None:
        return _flow.next_body(self._ctx, slot)

    def join_ack(self, slot: SlotId, body: Mapping[str, Json]) -> None:
        _flow.ack(self._ctx, _flow.Mem(), slot, body)


class _Words:
    def __init__(self, ctx: Ctx, mem: _flow.Mem) -> None:
        self._ctx: Final = ctx
        self._mem: Final = mem

    def kinds(self) -> frozenset[str]:
        return KINDS

    def opened(self, slot: SlotId, hello: Message) -> Sequence[Out]:
        return _flow.opened(self._ctx, self._mem, slot)

    def word(self, slot: SlotId, msg: Message) -> Sequence[Out]:
        if msg.kind == "link_ack":
            _flow.ack(self._ctx, self._mem, slot, msg.body)
        elif msg.kind == "link_done":
            # подтверждение шлюза — для журнала: фиксирует переход `hello` новым ключом
            log.info("slots: слот %s сообщил итог перехода ключей: %s, ключи %s", slot,
                     "удача" if msg.body.get("ok") else "отказ", str(msg.body.get("keys") or "")[:8])
        return ()

    def closed(self, slot: SlotId) -> None:
        self._mem.sent.pop(int(slot), None)


__all__ = ["KINDS", "Rekey"]
