"""opener.py — база гостя по журналу для процесса открытия (`api.Opener`).

База гостя = снимок (его отметки `SnapMarks`) + события основы после снимка из хранилища резерва (подряд по номерам,
пока не разрыв) + журнал гостя (его собственные события, если резерв перезагружался посреди обслуживания) + пачки
счётчиков основы (сторона `a`, после `cb` снимка — раньше учтены в нём) и гостя (`b`). Что из двух хранилищ история,
а что хвост — `openlog.py`. Всё — одной транзакцией применителя на соединении ядра сборки (процесс открытия собирает
хранилище и сторону счётчиков над базой гостя: пачки и операции над счётчиками идут её портом в той же транзакции),
под отметкой применения — триггеры молчат. Затем строка эпохи той же транзакцией:

- хвост гостя есть — держатель гость, эпоха выше всех известных, хвост — в `jrn_tail` состоянием `open`, гость
  переносит его сам;
- журнал гостя есть — гость продолжает держателем; эпоху линии после него могла взять основа (отметка резерва, её
  события) — тогда гость открывается эпохой больше известной, а не своей прежней: иначе два держателя под одним
  номером;
- переезд кнопкой — гость следует за основой её эпохой, пока она не передаст бота;
- иначе (аварийный переезд) — эпоха основы + 1, гость держатель с правом записи.

Линия базы гостя — линия основы (его события и пачки помечены ею); месяц сброса — основы (метка её дельт). Эпоха
основы — наибольшая из снимка, её событий и отметки резерва (`meta.json` в каталоге хранилища: смена роли без событий
её поднимает). Сторона события при приёме — по его эпохе: эпоха, которую держал гость, — событие гостя, каким бы
хранилищем оно ни пришло. Граница `cut` — в строку эпохи гостя той же транзакцией.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Final, Literal

from awgbot.agent.kernel import schema as kschema
from awgbot.agent.kernel import state as kstate
from awgbot.agent.reserve.journal.store._ctx import Ctx
from awgbot.agent.reserve.journal.store._rows import Ev, ev_of
from awgbot.agent.reserve.journal.store.apply import ApplyPart
from awgbot.agent.reserve.journal.store.counts import LAST_RESET, CountsPart, reset_month
from awgbot.agent.reserve.journal.store.model import JrnEvent, Opened, OpenerFailed, RecordBroken, SnapMarks
from awgbot.agent.reserve.journal.store.openlog import Moved, Reader, guest_epochs, kept, split
from awgbot.agent.reserve.journal.store.schema import EVENTS, META, SEEN, TAIL
from awgbot.agent.reserve.journal.store.segments import SegDir
from awgbot.agent.reserve.journal.store.tail import OPEN_KEY
from awgbot.proto.types import Moment

# отметка эпохи линии, известной резерву, в каталоге его хранилища: {"line": …, "e": …}
KEEP_MARK: Final = "meta.json"
_MARK_MAX: Final = 4096


def _keep_e(keep_dir: str, line: str) -> int:
    """Эпоха линии, известная резерву; не та линия, нет или не разобралась — 0."""
    try:
        raw = (Path(keep_dir) / KEEP_MARK).read_bytes()[:_MARK_MAX]
        data = json.loads(raw)
    except (OSError, ValueError):
        return 0
    if not isinstance(data, dict) or str(data.get("line") or "") != line:
        return 0
    e = data.get("e")
    return e if isinstance(e, int) and not isinstance(e, bool) and e >= 0 else 0


def _same(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


class OpenerPart:
    """Исполнение `api.Opener` на ядре сборки."""

    def __init__(self, ctx: Ctx, apply: ApplyPart, counts: CountsPart) -> None:
        self._ctx: Final = ctx
        self._apply: Final = apply
        self._counts: Final = counts

    def build(self, db: str, k: bytes, marks: SnapMarks, keep_dir: str, guest_dir: str, *, button: bool,
              cut: Moment | None) -> Opened:
        kernel = self._ctx.kernel
        if not _same(db, kernel.path):
            raise OpenerFailed("store")                   # база гостя — база ядра этой сборки
        con = kernel.conn()
        names = {str(r[0]) for r in con.execute("SELECT name FROM main.sqlite_master WHERE type = 'table'")}
        if not self._ctx.has_journal(con) or not kstate.present(names):
            raise OpenerFailed("store")
        line, snap_i, snap_e, cb = marks.line, int(marks.i), int(marks.e), int(marks.cb)
        moved: Moved = (int(marks.moved_e), int(marks.moved_upto)) if marks.moved_upto > 0 else None
        # журнал гостя — на его диске, в каталоге его пользователя: читается без доверия к каталогу
        keep = Reader(SegDir(keep_dir), k, line)
        mine = Reader(SegDir(guest_dir, epoch_cut=True, foreign=True), k, line)
        base_ev, gap = keep.run_from(snap_i)
        gap_n = max(1, keep.store.last()[1] - gap + 1) if gap else 0      # от разрыва до последнего у резерва
        sp = split(mine, snap_i, snap_e, base_ev, moved)
        hist, tail = sp.hist, sp.tail or []
        from_base = {id(ev) for ev in base_ev}
        n_base = sum(id(ev) in from_base for ev in hist)  # в истории могут быть и записи гостя
        fork = hist[-1].i if hist else snap_i
        covered = 0                                       # последний номер записей гостя, уже бывших в снимке
        if sp.tail is None:
            guest_ev, g_gap = mine.run_from(fork)         # пустое хранилище — пусто и без разрыва
            covered = max((ev.i for ev in guest_ev if not kept(ev, moved)), default=0)
            guest_ev = [ev for ev in guest_ev if kept(ev, moved)]
        else:
            # после хвоста — только записи эпохи истории (свои поверх неё); хвост ляжет переносом
            guest_ev, g_gap = [ev for ev in sp.tail_run if ev.e >= sp.hist_e and ev.i > fork], sp.tail_gap
        guest_gap_n = len(mine.store.events(after=g_gap - 1)) if g_gap else 0
        guest_es = guest_epochs(mine, moved)
        known_e = _keep_e(keep_dir, line)
        try:
            with kernel.tx(immediate=True) as cur:
                cur.execute(f"INSERT OR IGNORE INTO {META} (id) VALUES (1)")
                cur.execute(f"UPDATE {META} SET applied = ?, applying = 0 WHERE id = 1", (snap_i,))
                for key, val in ((kschema.DB_LINE, line), (LAST_RESET, marks.month)):
                    if val:
                        kstate.put(cur, key, str(val))
                # приём — по стороне каждого события, а сторона — по эпохе (шапка)
                done = self._apply.run(cur, hist + guest_ev,
                                       lambda ev: id(ev) not in from_base or ev.e in guest_es)
                cur.execute(f"INSERT INTO {SEEN} (host, s) VALUES (?, ?) ON CONFLICT(host) DO UPDATE SET "
                            "s = excluded.s", (f"{line}:a", cb))   # пачки основы по `cb` — в снимке
                counts, last_b = self._batches(cur, keep, mine, cb, reset_month(cur))
                base_e = max([snap_e, known_e] + [ev.e for ev in base_ev])
                guest_e = max([ev.e for ev in guest_ev], default=0)
                role: Literal["holder", "following"] = "holder"
                if sp.tail is not None:
                    epoch = max([base_e, guest_e] + [ev.e for ev in tail]) + 1
                elif guest_e:
                    epoch = guest_e if guest_e >= base_e else base_e + 1
                elif button:
                    epoch, role = base_e, "following"
                else:
                    epoch = base_e + 1
                if guest_e and epoch != guest_e:
                    # гость открыт эпохой выше прежней: его события после точки — под неё же (эпоха — метка
                    # периода писателя): отправка основе считает только события своей эпохи
                    cur.execute(f"UPDATE {EVENTS} SET e = ? WHERE i > ? AND e = ?", (epoch, fork, guest_e))
                # номера записей на диске не переиспользуются и у тех, что уже в снимке
                last_guest = max([guest_ev[-1].i if guest_ev else fork, covered])
                if last_b:                                # счёт пачек гостя — после записанных им
                    cur.execute(f"UPDATE {META} SET cnt_bn = ?, cnt_ack = ? WHERE id = 1", (last_b, last_b))
                cur.execute(f"UPDATE {META} SET epoch = ?, holder = ?, role = ?, capture = 1, applied = ?, acked = ?, "
                            "fork_i = ?, cut = ?, why = ? WHERE id = 1",
                            (epoch, "peer" if role == "following" else "self", role, fork, fork, fork,
                             None if cut is None else str(cut), "opened_guest" if guest_ev or tail else "opened"))
                if last_guest > fork:
                    cur.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = ? AND seq < ?",
                                (last_guest, EVENTS, last_guest))
                    if not cur.rowcount and not cur.execute("SELECT 1 FROM sqlite_sequence WHERE name = ?",
                                                            (EVENTS,)).fetchone():
                        cur.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (EVENTS, last_guest))
                if tail:
                    # счётчик номеров — на точке: перенесённое ляжет событиями новой эпохи с точки + 1 подряд
                    cur.executemany(f"INSERT OR REPLACE INTO {TAIL} (i, e, t, op, k, c, o, at, state) "
                                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open')", [self._open_row(ev) for ev in tail])
        except OpenerFailed:
            raise
        except Exception as e:                            # noqa: BLE001 — пачка не легла: базы гостя по журналу нет
            raise OpenerFailed("journal") from e
        return Opened(epoch=epoch, role=role, fork=fork, events=n_base,
                      guest_events=len(guest_ev) + len(hist) - n_base, counts=counts, lost=len(done.lost), gap=gap,
                      gap_n=gap_n, guest_tail=len(tail), base_tail=len(base_ev) - n_base, guest_gap_n=guest_gap_n,
                      cut=cut)

    @staticmethod
    def _open_row(je: JrnEvent) -> tuple[object, ...]:
        try:
            ev: Ev | None = ev_of(je)
        except ValueError:
            ev = None
        if ev is None:
            return (je.i + OPEN_KEY, je.e, je.t, je.op, je.k, je.c, je.o, je.at)
        row = ev.row()
        return (int(je.i) + OPEN_KEY, *row[1:])

    def _batches(self, cur: sqlite3.Cursor, keep: Reader, mine: Reader, cb: int, month: str) -> tuple[int, int]:
        """Пачки основы после `cb` и пачки гостя; (сколько легло, последний номер пачки гостя)."""
        n = last_b = 0
        for side, rd, after in (("a", keep, cb), ("b", mine, 0)):
            for raw in rd.store.counts(side, after=after):
                try:
                    got_side, batch = rd.seal.open_counts(rd.k, raw, rd.line)
                except RecordBroken:
                    continue
                if got_side == side and self._counts.apply_in(cur, batch, month):
                    n += 1
                if side == "b":
                    last_b = max(last_b, int(batch.bn))
        return n, last_b


__all__ = ["KEEP_MARK", "OpenerPart"]
