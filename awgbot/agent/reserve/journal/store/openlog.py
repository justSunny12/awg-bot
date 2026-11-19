"""openlog.py — что процесс открытия берёт из двух хранилищ журнала: история основы после снимка, хвост основы, хвост
гостя.

Эпохи двух хранилищ. На каждый номер после снимка главная та эпоха, которая началась не позже него, — наибольшая из
начавшихся в обоих (то же правило, что у досылки резерва). Начала — по записям обоих хранилищ и по сегментам журнала
гостя: в том числе по сегменту-метке без записей, который возврат права записи гостю кладёт, когда событий новой
эпохи ещё нет, — номер с его начала держит эпоха метки, и записи меньших эпох на нём ни история, ни хвост. Записи
меньшей эпохи после начала большей — хвост своей стороны, а не история:

- хвост основы — её события эпохи ниже той, что держит их номер (основа писала, не зная о госте): в базу не идут, а
  её события эпохи, которая свой номер держит, после них — идут; номера между ними держат записи гостя (основа
  писала поверх них, взяв эпоху после следования) — история линии собирается поштучно из обоих хранилищ;
- хвост гостя — его записи эпохи ниже эпохи истории основы (взятых её событий и снимка; отметка резерва сюда не
  входит) с номером не раньше её начала. Эпоха истории уже в снимке — начала не знать, а правки гостя после номера
  снимка могли войти в снимок под другими номерами (основа переносила их своим хвостом): тогда журнал гостя
  читается как есть. Хвост в базу не применяется: он ложится в `jrn_tail` к переносу (состоянием `open`), гость
  переносит его сам после старта. Исключение — у гостя на диске сегмент эпохи выше истории основы: прежние его
  записи уже перенесены (возврат права записи), их отрезает правило чтения.

Метка снимка (`SnapMarks.moved_e`, `moved_upto`: основа уже перенесла журнал гостя этой эпохи по этот номер — своим
хвостом или после возврата без резерва): записи гостя этой эпохи по отмеченный номер не берутся — они в снимке,
возможно под другими номерами; после него — хвост гостя к переносу, где бы ни был номер снимка. Метки нет — как
прежде. Запись, которая не открылась (порча, чужой ключ), — разрыв: дальше неё не берётся.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from awgbot.agent.reserve.journal.store.model import JrnEvent, RecordBroken
from awgbot.agent.reserve.journal.store.records import Sealer, head_at
from awgbot.agent.reserve.journal.store.segments import SegDir
from awgbot.agent.wire.pair.jrn import JrnLine

Moved = tuple[int, int] | None                           # (эпоха, номер) метки снимка


@dataclass
class Reader:
    """Записи хранилища под ключом журнала одной линии."""
    store: SegDir
    k: bytes
    line: JrnLine
    seal: Sealer = field(default_factory=Sealer)

    def run_from(self, after: int) -> tuple[list[JrnEvent], int]:
        """События с номером больше `after` подряд с `after + 1`; (события, первый недостающий или 0)."""
        out: list[JrnEvent] = []
        nxt = after + 1
        for raw in self.store.events(after=after):
            try:
                ev = self.seal.open_event(self.k, raw, self.line)
            except RecordBroken:
                return out, nxt
            if ev.i != nxt:
                return out, nxt
            out.append(ev)
            nxt += 1
        return out, 0

    def run(self, after: int) -> tuple[list[JrnEvent], int]:
        """Записи с номером больше `after` подряд от первой из них (журнал гостя начинается со своей точки)."""
        out: list[JrnEvent] = []
        for raw in self.store.events(after=after):
            nxt = out[-1].i + 1 if out else 0
            try:
                ev = self.seal.open_event(self.k, raw, self.line)
            except RecordBroken:
                return out, nxt or head_at(raw).n
            if nxt and ev.i != nxt:
                return out, nxt
            out.append(ev)
        return out, 0

    def opened(self, after: int) -> list[JrnEvent]:
        """Все записи, что открываются, с номером больше `after` — по ним видно, какие эпохи у хранилища и где каждая
        началась."""
        out: list[JrnEvent] = []
        for raw in self.store.events(after=after):
            try:
                out.append(self.seal.open_event(self.k, raw, self.line))
            except RecordBroken:
                continue
        return out


def kept(ev: JrnEvent, moved: Moved) -> bool:
    """Запись гостя не перенесена основой до снимка (по метке снимка)."""
    return moved is None or ev.e != moved[0] or ev.i > moved[1]


def epoch_at(n: int, starts: Mapping[int, int]) -> int | None:
    """Эпоха, которая держит номер `n`: старшая из начавшихся не позже него; ни одна — `None`."""
    return max((e for e, first in starts.items() if first <= n), default=None)


def starts_of(*evs: list[JrnEvent], segs: Mapping[int, int] | None = None) -> dict[int, int]:
    out: dict[int, int] = {}
    for got in evs:
        for ev in got:
            out[ev.e] = min(out.get(ev.e, ev.i), ev.i)
    for e, first in (segs or {}).items():
        out[e] = min(out.get(e, first), first)
    return out


def line_after(base_ev: list[JrnEvent], seen: list[JrnEvent], snap_i: int,
               segs: Mapping[int, int] | None = None) -> list[JrnEvent]:
    """История линии после снимка по правилу эпох поштучно: на каждый номер — запись той эпохи, что его держит, из
    хранилища основы или из журнала гостя, по последнюю запись основы, которая свой номер держит. Номер, который держит
    запись, которой нет ни там, ни там, — конец истории."""
    starts = starts_of(base_ev, seen, segs=segs)
    held = [ev for ev in base_ev if ev.e >= (epoch_at(ev.i, starts) or 0)]
    if not held:
        return []
    have = {ev.i: ev for ev in held}
    guest = {ev.i: ev for ev in seen if ev.e >= (epoch_at(ev.i, starts) or 0)}
    out: list[JrnEvent] = []
    for n in range(snap_i + 1, held[-1].i + 1):
        got = have.get(n) or guest.get(n)
        if got is None:
            break
        out.append(got)
    return out


@dataclass
class Split:
    hist: list[JrnEvent]                                  # история основы: события, которые ложатся в базу
    hist_e: int                                           # её эпоха (взятые события и снимок)
    tail: list[JrnEvent] | None                           # хвост гостя; `None` — хвоста нет
    tail_f: int                                           # точка хвоста: номер перед началом эпохи истории
    tail_gap: int                                         # первый недостающий номер в журнале гостя с точки хвоста
    tail_run: list[JrnEvent]                              # записи гостя с точки хвоста подряд
    moved: Moved = None


def split(mine: Reader, snap_i: int, snap_e: int, base_ev: list[JrnEvent], moved: Moved) -> Split:
    """Правило эпох (шапка): история основы без её хвоста и хвост гостя."""
    seen = [ev for ev in mine.opened(snap_i) if kept(ev, moved)]
    guest_e = max((ev.e for ev in seen), default=0)
    segs = mine.store.epoch_starts()                      # и сегмент-метка без записей
    hist = line_after(base_ev, seen, snap_i, segs) if guest_e or segs else base_ev
    hist_e = max([snap_e] + [ev.e for ev in hist])
    start = next((ev.i for ev in hist if ev.e == hist_e), snap_i + 1)
    out = Split(hist, hist_e, None, start - 1, 0, [], moved)
    if any(e > hist_e for e in segs):
        return out                                        # прежние записи гостя уже перенесены — отрезаны чтением
    # метка снимка: записи гостя её эпохи после отмеченного основа не переносила — его хвост, где бы ни был номер
    # снимка (в снимке их нет)
    left = moved is not None and moved[0] < hist_e and any(
        ev.e == moved[0] and kept(ev, moved) for ev in mine.opened(moved[1]))
    late = hist_e > snap_e and any(ev.e < hist_e and ev.i >= start for ev in seen)
    if not (left or late):
        return out
    after = min(([start - 1] if late else []) + ([moved[1]] if left and moved is not None else []))
    out.tail_f = after
    run, out.tail_gap = mine.run(after)
    out.tail_run = [ev for ev in run if kept(ev, moved)]
    out.tail = [ev for ev in out.tail_run if ev.e < hist_e and (
        (late and ev.i >= start) or (left and moved is not None and ev.e == moved[0]))]
    return out


def guest_epochs(mine: Reader, moved: Moved) -> set[int]:
    """Эпохи, которые держал гость: его журнал на диске и метка снимка о перенесённом журнале гостя."""
    return {ev.e for ev in mine.opened(0)} | ({moved[0]} if moved is not None else set())


__all__ = ["Moved", "Reader", "Split", "epoch_at", "guest_epochs", "kept", "line_after", "split", "starts_of"]
