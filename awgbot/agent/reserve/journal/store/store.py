"""store.py — фасад хранилища журнала: методы `api.JournalStore` по частям.

Части (строка эпохи, смена роли, свои события, триггеры, счётчики, применение, хвост, перенос хвоста, открытие, диск)
делят один контекст (`_ctx.Ctx`); фасад только раздаёт вызовы. Новая часть — новый атрибут и её методы здесь же.
"""
from __future__ import annotations

import sqlite3
from contextlib import AbstractContextManager
from typing import Final, Literal, Mapping, Sequence

from awgbot.agent.reserve.fsm.table import MachineKey, Row
from awgbot.agent.reserve.journal.store._ctx import Ctx
from awgbot.agent.reserve.journal.store.apply import ApplyPart
from awgbot.agent.reserve.journal.store.counts import CountsPart
from awgbot.agent.reserve.journal.store.meta import MetaPart
from awgbot.agent.reserve.journal.store.model import (EVENTS_PAGE, Applied, CntBatch, CounterOp, Epoch, Holder,
                                                     JrnEvent, JrnMeta, Num, Rearmed, Report, RoleWhy, TailCut,
                                                     TailState)
from awgbot.agent.reserve.journal.store.opener import OpenerPart
from awgbot.agent.reserve.journal.store.own import OwnPart
from awgbot.agent.reserve.journal.store.rebase import RebasePart
from awgbot.agent.reserve.journal.store.records import Sealer
from awgbot.agent.reserve.journal.store.role import RolePart
from awgbot.agent.reserve.journal.store.segments import SegDir
from awgbot.agent.reserve.journal.store.tail import TailPart
from awgbot.agent.reserve.journal.store.triggers import TriggerPart
from awgbot.agent.reserve.model import FenceWhy
from awgbot.agent.traffic.model import Delta
from awgbot.agent.wire.pair.jrn import JrnLine
from awgbot.proto.types import Moment


class Store:
    def __init__(self, ctx: Ctx, *, meta: MetaPart, role: RolePart, own: OwnPart, triggers: TriggerPart,
                 counts: CountsPart, apply: ApplyPart, tail: TailPart, rebase: RebasePart,
                 opener: OpenerPart) -> None:
        self.ctx: Final = ctx
        self.meta_part: Final = meta
        self.role_part: Final = role
        self.own_part: Final = own
        self.triggers: Final = triggers
        self.counts_part: Final = counts
        self.apply_part: Final = apply
        self.tail_part: Final = tail
        self.rebase_part: Final = rebase
        self.opener_part: Final = opener
        self._sealer: Final = Sealer()

    # ── строка эпохи ─────────────────────────────────────────────────────────
    def meta(self, cur: sqlite3.Cursor | None = None) -> JrnMeta:
        return self.meta_part.meta(cur)

    def line(self) -> JrnLine:
        return self.meta_part.line()

    def load(self, cur: sqlite3.Cursor, key: MachineKey) -> Row | None:
        return self.meta_part.load(cur, key)

    def save(self, cur: sqlite3.Cursor, row: Row) -> None:
        self.meta_part.save(cur, row)

    # ── смена роли ───────────────────────────────────────────────────────────
    def pass_(self, cur: sqlite3.Cursor, *, holder: Holder, role: Literal["holder", "following"], why: RoleWhy,
              fork: Num | None = None, epoch: Epoch | None = None, keep_own: bool = False) -> JrnMeta | None:
        return self.role_part.pass_(cur, holder=holder, role=role, why=why, fork=fork, epoch=epoch, keep_own=keep_own)

    def adopt(self, cur: sqlite3.Cursor, epoch: Epoch, *, why: RoleWhy, fork: Num | None = None) -> JrnMeta | None:
        return self.role_part.adopt(cur, epoch, why=why, fork=fork)

    def hand_over(self, cur: sqlite3.Cursor, *, why: RoleWhy) -> JrnMeta | None:
        return self.role_part.hand_over(cur, why=why)

    def lift(self, cur: sqlite3.Cursor, epoch: Epoch, *, why: RoleWhy) -> JrnMeta | None:
        return self.role_part.lift(cur, epoch, why=why)

    def follow_epoch(self, cur: sqlite3.Cursor, epoch: Epoch) -> None:
        self.role_part.follow_epoch(cur, epoch)

    def repoint(self, cur: sqlite3.Cursor, fork: Num, *, why: RoleWhy) -> bool:
        return self.role_part.repoint(cur, fork, why=why)

    def fence(self, cur: sqlite3.Cursor, why: FenceWhy) -> JrnMeta | None:
        return self.role_part.fence(cur, why)

    def unfence(self, cur: sqlite3.Cursor, why: FenceWhy) -> JrnMeta | None:
        return self.role_part.unfence(cur, why)

    def rearm(self, cur: sqlite3.Cursor, *, why: RoleWhy, finalize_at: Num | None = None) -> Rearmed:
        return self.role_part.rearm(cur, why=why, finalize_at=finalize_at)

    def aside(self) -> AbstractContextManager[sqlite3.Cursor]:
        return self.role_part.aside()

    # ── свои события ─────────────────────────────────────────────────────────
    def durable(self) -> None:
        self.own_part.durable()

    def last_i(self) -> Num:
        return self.own_part.last_i()

    def first_i(self) -> Num:
        return self.own_part.first_i()

    def copy_marks(self, cur: sqlite3.Cursor) -> tuple[Num, Num]:
        return self.own_part.copy_marks(cur)

    def bump(self, upto: Num) -> None:
        self.own_part.bump(upto)

    def events_after(self, after: Num, limit: int = EVENTS_PAGE, epoch: Epoch | None = None) -> tuple[JrnEvent, ...]:
        return self.own_part.events_after(after, limit, epoch)

    def acked_put(self, i: Num, *, drop: bool = True) -> None:
        self.own_part.acked_put(i, drop=drop)

    def capture_put(self, on: bool) -> bool:
        return self.own_part.capture_put(on)

    def seen_reset(self, host: str) -> None:
        self.own_part.seen_reset(host)

    # ── счётчики ─────────────────────────────────────────────────────────────
    def counts_note(self, cur: sqlite3.Cursor, rows: Sequence[Delta]) -> None:
        self.counts_part.note(cur, rows)

    def counter_op(self, cur: sqlite3.Cursor, op: CounterOp, args: Mapping[str, int | str]) -> None:
        self.counts_part.op(cur, op, args)

    def counts_out(self, host: str) -> CntBatch | None:
        return self.counts_part.out(host)

    def counts_acked(self, bn: Num) -> bool:
        return self.counts_part.acked(bn)

    def counts_cover(self, cs: Num, cb: Num) -> None:
        self.counts_part.cover(cs, cb)

    def counts_raise(self, bn: Num) -> None:
        self.counts_part.lift(bn)

    def counts_bn(self) -> Num:
        return self.counts_part.bn()

    def counts_apply(self, batch: CntBatch) -> bool | None:
        return self.counts_part.apply(batch)

    # ── применение событий держателя ─────────────────────────────────────────
    def apply(self, batch: Sequence[JrnEvent], *, from_guest: bool) -> Applied:
        return self.apply_part.apply(batch, from_guest=from_guest)

    # ── хвост старой эпохи ───────────────────────────────────────────────────
    def tail_held(self) -> bool:
        return self.tail_part.held()

    def tail_finalize(self, cur: sqlite3.Cursor, *, fork: Num, cut: Moment | None, e: Epoch) -> TailCut:
        return self.tail_part.finalize(cur, fork=fork, cut=cut, e=e)

    def tail_rows(self, states: tuple[TailState, ...] = ("wait",)) -> tuple[JrnEvent, ...]:
        return self.tail_part.rows(states)

    def tail_drop(self, cur: sqlite3.Cursor | None, state: TailState, numbers: Sequence[Num] | None = None) -> Num:
        return self.tail_part.drop(cur, state, numbers)

    def keys_restore(self) -> Num:
        return self.tail_part.keys_restore()

    def rebase(self, cur: sqlite3.Cursor, tail: Sequence[JrnEvent], *, from_guest: bool, now: Moment) -> Report:
        return self.rebase_part.rebase(cur, tail, from_guest=from_guest, now=now)

    # ── диск и процесс открытия ──────────────────────────────────────────────
    def segments(self, where: str = "", *, foreign: bool = False) -> SegDir:
        """Без `where` — хранилище второй стороны (`keep_dir`): у основы журнал основы — без правила эпох, у гостя
        — его собственный журнал на диске, правилом эпох. Названный каталог — журнал гостя: правилом эпох."""
        if not where:
            return SegDir(self.ctx.keep_dir, epoch_cut=self.ctx.guest, foreign=foreign)
        return SegDir(where, epoch_cut=True, foreign=foreign)

    def records(self) -> Sealer:
        return self._sealer

    def opener(self) -> OpenerPart:
        return self.opener_part


__all__ = ["Store"]
