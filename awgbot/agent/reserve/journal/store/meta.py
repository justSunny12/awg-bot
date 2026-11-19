"""meta.py — строка эпохи: чтение (`meta`, `line`) и строка автомата `jrn_meta` движка (`load`, `save`).

Строка одна (`id = 1`): роль журнала, эпоха линии, держатель, причины ограждения, применённое, подтверждённое, точка
расхождения, граница `cut`, отброшенное — и рядом строка автомата (подшаг, срок, счётчик, код срыва, тело). `save`
пишет только строку автомата; роль, эпоху, держателя и ограждение меняет часть смены роли (`role.py`) той же
транзакцией перехода. `load` отдаёт роль и эпоху журнала как они записаны (`Row.state`, `Row.epoch`), а поля строки
эпохи в теле автомата (`holder`, `fence`, `applied`, …) заполняет из строки: строка автомата и строка эпохи не
расходятся.
"""
from __future__ import annotations

import dataclasses
import sqlite3
from typing import Final, get_args

from awgbot.agent.kernel import schema as kschema
from awgbot.agent.kernel import state as kstate
from awgbot.agent.reserve.fsm import codec
from awgbot.agent.reserve.fsm.table import Due, MachineKey, Row
from awgbot.agent.reserve.journal.store._ctx import Ctx
from awgbot.agent.reserve.journal.store.model import Holder, JrnMeta
from awgbot.agent.reserve.journal.store.schema import META
from awgbot.agent.reserve.model import FenceWhy
from awgbot.agent.reserve.res.model import JrnRole
from awgbot.agent.wire.pair.jrn import JrnLine
from awgbot.proto.types import Moment

KEY: Final[MachineKey] = "jrn_meta"
ROLES: Final[tuple[JrnRole, ...]] = get_args(JrnRole)
FENCES: Final[tuple[FenceWhy, ...]] = get_args(FenceWhy)
HOLDERS: Final[tuple[Holder, ...]] = get_args(Holder)

_COLS: Final = ("epoch, holder, role, fence, changed_at, why, capture, applied, acked, fork_i, cut, dropped_e, "
                "dropped_n")
_MACHINE: Final = "step, episode, rev, entered_at, due_at, due_mono, due_boot, tries, fail, data"

# поля строки эпохи, которые тело автомата несёт только чтением
_OVERLAY: Final = ("holder", "fence", "applied", "acked", "capture", "dropped_e", "dropped_n", "cut")

EMPTY: Final = JrnMeta(epoch=0, holder="self", role="holder", fence=(), changed_at=None, why="", capture=False,
                       applied=0, acked=0, fork=0)


def fence_text(fence: tuple[FenceWhy, ...]) -> str:
    """Причины ограждения в строке: по порядку перечня, без повторов."""
    return ",".join(w for w in FENCES if w in fence)


def _fence(raw: str) -> tuple[FenceWhy, ...]:
    out: list[FenceWhy] = []
    for part in raw.split(",") if raw else ():
        if part not in FENCES:
            raise ValueError(f"{META}.fence: причина {part!r} вне перечня")
        out.append(FENCES[FENCES.index(part)])            # значение перечня, а не строка из базы
    return tuple(out)


def _role(raw: object) -> JrnRole:
    if raw not in ROLES:
        raise ValueError(f"{META}.role: {raw!r} вне перечня")
    return ROLES[ROLES.index(str(raw))]


def _holder(raw: object) -> Holder:
    if raw not in HOLDERS:
        raise ValueError(f"{META}.holder: {raw!r} вне перечня")
    return HOLDERS[HOLDERS.index(str(raw))]


def parse(row: tuple[object, ...] | sqlite3.Row) -> JrnMeta:
    """Строка `SELECT {_COLS}` → строка эпохи; значение вне перечня — отказ (`ValueError`), не «как получится»."""
    epoch, holder, role, fence, changed, why, capture, applied, acked, fork, cut, dropped_e, dropped_n = tuple(row)
    return JrnMeta(epoch=int(str(epoch)), holder=_holder(holder), role=_role(role), fence=_fence(str(fence or "")),
                   changed_at=Moment(str(changed)) if changed else None, why=str(why or ""),
                   capture=bool(capture), applied=int(str(applied)), acked=int(str(acked)), fork=int(str(fork)),
                   cut=Moment(str(cut)) if cut else None, dropped_e=int(str(dropped_e)),
                   dropped_n=int(str(dropped_n)))


def read(con: sqlite3.Cursor | sqlite3.Connection) -> JrnMeta:
    """Строка эпохи на этом соединении или курсоре; таблицы журнала есть, а строки нет — по умолчанию."""
    got = con.execute(f"SELECT {_COLS} FROM {META} WHERE id = 1").fetchone()
    return EMPTY if got is None else parse(got)


class MetaPart:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def meta(self, cur: sqlite3.Cursor | None = None) -> JrnMeta:
        con = self._ctx.reader(cur)
        if not self._ctx.has_journal(con):
            return dataclasses.replace(EMPTY, absent=True)
        return read(con)

    def line(self) -> JrnLine:
        return kstate.get(self._ctx.kernel.conn(), kschema.DB_LINE) or ""

    def load(self, cur: sqlite3.Cursor, key: MachineKey) -> Row | None:
        if key != KEY or not self._ctx.has_journal(cur):
            return None
        got = cur.execute(f"SELECT {_COLS}, {_MACHINE} FROM {META} WHERE id = 1").fetchone()
        if got is None:
            return None
        values = tuple(got)
        m = parse(values[:13])
        step, episode, rev, entered, due_at, due_mono, due_boot, tries, fail, data = values[13:]
        if not data:
            return None                                   # строка эпохи есть, строки автомата ещё нет: начальная
        due = None
        if due_at is not None and due_mono is not None and due_boot is not None:
            due = Due(at=Moment(str(due_at)), mono=float(str(due_mono)), boot=str(due_boot))
        return Row(machine=KEY, state=m.role, step=str(step), episode=str(episode), epoch=m.epoch, rev=int(str(rev)),
                   entered=Moment(str(entered)), due=due, tries=int(str(tries)), why=str(fail),
                   data=_overlay(codec.load(str(data)), m))

    def save(self, cur: sqlite3.Cursor, row: Row) -> None:
        if row.machine != KEY:
            raise ValueError(f"строка автомата {row.machine!r} не живёт в {META}")
        due = row.due
        cur.execute(
            f"INSERT INTO {META} (id, step, episode, rev, entered_at, due_at, due_mono, due_boot, tries, fail, data) "
            "VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET step = excluded.step, "
            "episode = excluded.episode, rev = excluded.rev, entered_at = excluded.entered_at, "
            "due_at = excluded.due_at, due_mono = excluded.due_mono, due_boot = excluded.due_boot, "
            "tries = excluded.tries, fail = excluded.fail, data = excluded.data",
            (row.step, row.episode, int(row.rev), str(row.entered), None if due is None else str(due.at),
             None if due is None else float(due.mono), None if due is None else str(due.boot), int(row.tries),
             row.why, codec.dump(row.data)))


def _overlay(data: object, m: JrnMeta) -> object:
    """Поля строки эпохи в теле автомата — из строки эпохи (тело их только читает)."""
    if not dataclasses.is_dataclass(data) or isinstance(data, type):
        return data
    names = {f.name for f in dataclasses.fields(data)}
    return dataclasses.replace(data, **{n: getattr(m, n) for n in _OVERLAY if n in names})


__all__ = ["EMPTY", "FENCES", "KEY", "MetaPart", "fence_text", "parse", "read"]
