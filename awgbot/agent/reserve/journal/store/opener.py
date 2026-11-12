"""
opener.py — часть пакета rsvjrn (см. __init__): база гостя
по журналу — для процесса открытия (tools/rsvopen).

База гостя = снимок (`pkg3`, его отметки `jrn`) + события основы после
снимка из хранилища резерва (подряд по номерам, пока не разрыв) + журнал
данных гостя (его собственные события, если резерв перезагружался посреди
обслуживания) + пачки счётчиков основы (сторона a) и гостя (b). Применение —
одной транзакцией применителя (apply), сырое соединение. Затем строка эпохи:

- журнал гостя есть — гость продолжает свою эпоху держателем;
- переезд кнопкой — гость следует за основой (её эпоха, держатель — основа),
  пока она не передаст бота;
- аварийный переезд — эпоха основы + 1, гость держатель.

Линия базы гостя — линия основы (его события и пачки помечены ею); месяц
сброса — основы (метка её дельт). Эпоха основы — наибольшая из снимка, её
событий и отметки резерва (`meta.json`: смена роли без событий её поднимает).
Запись, которая не открылась (порча, чужой ключ), — разрыв: дальше её не
берётся, открытие идёт по тому, что до неё. Пачки основы — с номером после
`cb` снимка (раньше — учтены в нём).

Эпохи двух хранилищ. На каждый номер после снимка главная та эпоха, которая
началась не позже него, — наибольшая из начавшихся в обоих (то же правило, что
у досылки резерва, route._keep_need_epoch). Начала — по записям обоих хранилищ
и, как у досылки, по сегментам журнала гостя: в том числе по сегменту-метке без
записей, который возврат права записи гостю кладёт, когда событий новой эпохи
ещё нет (journal/guestj) — номер с его начала держит эпоха метки, и записи
меньших эпох на нём ни история, ни хвост. Записи меньшей эпохи после начала
большей — хвост своей стороны, а не история:

- хвост основы — её события эпохи ниже той, что держит их номер (основа писала, не
  зная о госте): в базу не идут, а её события эпохи, которая свой номер держит,
  после них — идут; номера между ними держат записи гостя (основа писала поверх
  них, взяв эпоху после следования) — история линии собирается поштучно из обоих
  хранилищ; число хвоста — в отчёт;
- хвост гостя — его записи эпохи ниже эпохи истории основы (взятых её событий и
  снимка; отметка резерва сюда не входит) с номером не раньше её начала — номера
  первого её события здесь. Эпоха истории уже в снимке — начала не знать, а
  правки гостя после номера снимка могли войти в снимок под другими номерами
  (основа переносила их своим хвостом): тогда журнал гостя читается как прежде.
  Хвост в базу не применяется: он ложится в `jrn_tail` к переносу (своим
  состоянием `open`), а гость переносит его сам после старта
  общим правилом переноса (journal/guestj_tail). Без этого записи гостя по точку
  пропускались бы молча, а остальные ложились бы поверх чужой истории и уходили
  основе как его решения. Исключение — у гостя на диске сегмент эпохи выше
  истории основы: прежние его записи уже перенесены (возврат права записи), их
  отрезает правило чтения — журнал читается как прежде.

Метка снимка (moved: основа уже перенесла журнал гостя такой-то эпохи по
такой-то номер — своим хвостом или после «вернуть без резерва»): записи гостя
этой эпохи по отмеченный номер не берутся — они в снимке, возможно под другими
номерами; после него — хвост гостя к переносу, где бы ни был номер снимка. Метки
нет — как прежде.

Сторона события при приёме — по его эпохе: эпоха, которую держал гость (его
журнал на диске, метка снимка), — событие гостя, каким бы хранилищем оно ни
пришло (основа после следования досылает резерву историю линии вместе с
применёнными событиями гостя), и приём у него — правилом гостя.

Пока хвостов нет, открытие собирает базу ровно как без этого правила.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from awgbot.agent.kernel import state as _state

from . import apply as _apply, counts, event, moved
from .segments import Store

# Соседи прежнего слоя: имена ставит сборка прежнего пути (awgbot/util/rsvjrn) при импорте —
# модуль их не импортирует.
jsonfile: Any = None                                # awgbot.util.jsonfile
timeutil: Any = None                                # awgbot.util.timeutil


# Ключ строки хвоста из открытия в `jrn_tail` — номер записи плюс это число (infra/db jrntail): уступка
# эпохи кладёт свои события туда же по их номерам, а номера новой эпохи совпадают с номерами хвоста
TAIL_OPEN_KEY = 1 << 48


@dataclass
class Opened:
    epoch: int = 0
    role: str = "holder"
    fork: int = 0                                # последний номер события основы в базе гостя
    events: int = 0                              # события основы после снимка
    guest_events: int = 0
    counts: int = 0
    lost: int = 0                                # события, которые не встали (таблицы нет, уникальность)
    gap: int = 0                                 # первый недостающий номер (события после него не взяты)
    gap_n: int = 0                               # сколько записей хранилища за разрывом не взято
    guest_tail: int = 0                          # записи гостя, отложенные хвостом к переносу
    base_tail: int = 0                           # события основы, не применённые как её хвост
    guest_gap_n: int = 0                         # записи гостя за разрывом в его журнале — не взяты


def _events(store: Store, k: bytes, line: str, after: int) -> tuple[list[_apply.Event], int]:
    """События хранилища с номером больше after подряд; (события, первый недостающий или 0).
    Не открылась — тоже разрыв."""
    out, nxt = [], after + 1
    for raw in store.events(after=after):
        try:
            ev = event.open_event(k, raw, line)
        except event.RecordError:
            return out, nxt
        if ev.i != nxt:
            return out, nxt
        out.append(ev)
        nxt += 1
    return out, 0


def _run(store: Store, k: bytes, line: str, after: int) -> tuple[list[_apply.Event], int]:
    """Записи с номером больше after подряд от первой из них (журнал гостя начинается со своей
    точки, а не с after + 1); (записи, первый недостающий или 0)."""
    out: list[_apply.Event] = []
    for raw in store.events(after=after):
        nxt = out[-1].i + 1 if out else 0
        try:
            ev = event.open_event(k, raw, line)
        except event.RecordError:
            return out, nxt or event.head(raw).n
        if nxt and ev.i != nxt:
            return out, nxt
        out.append(ev)
    return out, 0


def _opened(store: Store, k: bytes, line: str, after: int) -> list[_apply.Event]:
    """Все записи, что открываются, с номером больше after — по ним видно, какие эпохи
    у хранилища и где каждая началась."""
    out: list[_apply.Event] = []
    for raw in store.events(after=after):
        try:
            out.append(event.open_event(k, raw, line))
        except event.RecordError:
            continue
    return out


@dataclass
class _Split:
    hist: list[_apply.Event]                     # история основы: события, которые ложатся в базу
    hist_e: int                                  # её эпоха (взятые события и снимок)
    tail: list[_apply.Event] | None              # хвост гостя; None — хвоста нет, журнал гостя — как прежде
    tail_f: int                                  # точка хвоста: номер перед началом эпохи истории
    tail_gap: int                                # первый недостающий номер в журнале гостя с точки хвоста
    tail_run: list[_apply.Event]                 # записи гостя с точки хвоста подряд (хвост и то, что после)
    moved: tuple[int, int] | None = None         # метка снимка (moved): записи гостя этой эпохи по номер — в нём


def _kept(ev: _apply.Event, moved: tuple[int, int] | None) -> bool:
    """Запись гостя не перенесена основой до снимка (по метке снимка)."""
    return moved is None or ev.e != moved[0] or ev.i > moved[1]


def epoch_at(n: int, starts: dict[int, int]) -> int | None:
    """Эпоха, которая держит номер n: старшая из начавшихся не позже него (`starts` — эпоха → первый
    номер); ни одна не начиналась — None. То же правило, что у досылки резерва (route._keep_need_epoch)."""
    return max((e for e, first in starts.items() if first <= n), default=None)


def _starts(*evs: list[_apply.Event], segs: dict[int, int] | None = None) -> dict[int, int]:
    """Эпоха → первый номер: по записям и по началам сегментов `segs` (журнал гостя, `epoch_starts` —
    и сегмент-метка без записей), как у досылки резерва."""
    out: dict[int, int] = {}
    for got in evs:
        for ev in got:
            out[ev.e] = min(out.get(ev.e, ev.i), ev.i)
    for e, first in (segs or {}).items():
        out[e] = min(out.get(e, first), first)
    return out


def _line(base_ev: list[_apply.Event], seen: list[_apply.Event], snap_i: int,
          segs: dict[int, int] | None = None) -> list[_apply.Event]:
    """История линии после снимка по правилу эпох поштучно: на каждый номер — запись той эпохи, что
    его держит, из хранилища основы или из журнала гостя (основа, взявшая эпоху после следования,
    писала поверх его записей), по последнюю запись основы, которая свой номер держит. Номер, который
    держит запись, которой нет ни там, ни там, — конец истории: дальше её не собрать. `segs` — начала
    сегментов журнала гостя (шапка)."""
    starts = _starts(base_ev, seen, segs=segs)
    held = [ev for ev in base_ev if ev.e >= (epoch_at(ev.i, starts) or 0)]
    if not held:
        return []
    have = {ev.i: ev for ev in held}
    guest = {ev.i: ev for ev in seen if ev.e >= (epoch_at(ev.i, starts) or 0)}
    out: list[_apply.Event] = []
    for n in range(snap_i + 1, held[-1].i + 1):
        got = have.get(n) or guest.get(n)
        if got is None:
            break
        out.append(got)
    return out


def _split(mine: Store, k: bytes, line: str, snap_i: int, snap_e: int, base_ev: list[_apply.Event],
           moved: tuple[int, int] | None = None) -> _Split:
    """Правило эпох (шапка): история основы без её хвоста и хвост гостя."""
    seen = [ev for ev in _opened(mine, k, line, snap_i) if _kept(ev, moved)]
    guest_e = max((ev.e for ev in seen), default=0)
    segs = mine.epoch_starts()                       # и сегмент-метка без записей (шапка)
    hist = _line(base_ev, seen, snap_i, segs) if guest_e or segs else base_ev
    hist_e = max([snap_e] + [ev.e for ev in hist])
    start = next((ev.i for ev in hist if ev.e == hist_e), snap_i + 1)
    out = _Split(hist, hist_e, None, start - 1, 0, [], moved)
    if any(e > hist_e for e in segs):
        return out                                   # прежние записи гостя уже перенесены — отрезаны правилом чтения
    # метка снимка: записи гостя её эпохи после отмеченного основа не переносила — его хвост, где бы
    # ни был номер снимка (в снимке их нет)
    left = moved is not None and moved[0] < hist_e and any(
        ev.e == moved[0] and _kept(ev, moved) for ev in _opened(mine, k, line, moved[1]))
    # эпоха истории — уже в снимке: где она началась, не знать, а правки гостя после номера снимка могли
    # войти в снимок под другими номерами (основа переносила их хвостом) — без метки журнал гостя как прежде
    late = hist_e > snap_e and any(ev.e < hist_e and ev.i >= start for ev in seen)
    if not (left or late):
        return out
    after = min(([start - 1] if late else []) + ([moved[1]] if left and moved else []))
    out.tail_f = after
    run, out.tail_gap = _run(mine, k, line, after)
    out.tail_run = [ev for ev in run if _kept(ev, moved)]
    out.tail = [ev for ev in out.tail_run if ev.e < hist_e and (
        (late and ev.i >= start) or (left and moved is not None and ev.e == moved[0]))]
    return out


def _guest_epochs(mine: Store, k: bytes, line: str, moved: tuple[int, int] | None) -> set[int]:
    """Эпохи, которые держал гость: его журнал на диске и метка снимка о перенесённом журнале гостя."""
    return {ev.e for ev in _opened(mine, k, line, 0)} | ({moved[0]} if moved is not None else set())


def _gap_n(store: Store, gap: int) -> int:
    """Записей журнала гостя с номера разрыва — их открытие не взяло."""
    return len(store.events(after=gap - 1)) if gap else 0


def _meta_e(keep_dir: Path, line: str) -> int:
    """Эпоха линии, известная резерву (его отметка в хранилище); не та линия или нет — 0."""
    data = jsonfile.read_dict(keep_dir / "meta.json")
    try:
        return int(data.get("e") or 0) if str(data.get("line") or "") == line else 0
    except (ValueError, TypeError):
        return 0


def build(db_path: str | Path, k: bytes, marks: dict, keep_dir: str | Path, guest_dir: str | Path,
          *, button: bool) -> Opened:
    line = str(marks.get("line") or "")
    snap_i, snap_e, cb = int(marks.get("i") or 0), int(marks.get("e") or 0), int(marks.get("cb") or 0)
    res = Opened()
    # журнал гостя — на его диске, в каталоге его пользователя: читается без доверия к каталогу
    keep, mine = Store(keep_dir), Store(guest_dir, epoch_cut=True, foreign=True)
    base_ev, res.gap = _events(keep, k, line, snap_i)
    if res.gap:
        res.gap_n = max(1, keep.last()[1] - res.gap + 1)   # от разрыва до последнего у резерва: всё это не взято
    sp = _split(mine, k, line, snap_i, snap_e, base_ev, moved.parse(marks))
    hist, tail = sp.hist, sp.tail or []
    from_base = {id(ev) for ev in base_ev}
    n_base = sum(id(ev) in from_base for ev in hist)            # в истории могут быть и записи гостя (_line)
    res.base_tail, res.guest_tail = len(base_ev) - n_base, len(tail)
    fork = hist[-1].i if hist else snap_i
    covered = 0                                                 # последний номер записей гостя, уже бывших в снимке
    if sp.tail is None:
        guest_ev, g_gap = _events(mine, k, line, fork)          # пустое хранилище — пусто и без разрыва
        covered = max((ev.i for ev in guest_ev if not _kept(ev, sp.moved)), default=0)
        guest_ev = [ev for ev in guest_ev if _kept(ev, sp.moved)]
    else:
        # после хвоста — только записи эпохи истории (свои поверх неё); хвост ляжет переносом
        guest_ev, g_gap = [ev for ev in sp.tail_run if ev.e >= sp.hist_e and ev.i > fork], sp.tail_gap
    res.guest_gap_n = _gap_n(mine, g_gap)
    con = sqlite3.connect(str(db_path))
    try:
        if not _state.laid_out(con):
            raise sqlite3.DatabaseError(_state.PEER_FORMER)
        con.execute("INSERT OR IGNORE INTO jrn_meta (id) VALUES (1)")
        con.execute("UPDATE jrn_meta SET applied = ?, applying = 0 WHERE id = 1", (snap_i,))
        for key, val in (("db_line", line), ("last_monthly_reset", str(marks.get("month") or ""))):
            if val:
                _state.put(con, key, val)
        con.commit()
        # приём — по стороне каждого события, а сторона — по эпохе: событие эпохи гостя — его, каким бы
        # хранилищем оно ни пришло (после следования основа досылает резерву историю линии вместе с
        # применёнными событиями гостя — приём основы их историю не пропустил бы, а она не потеряна)
        guest_es = _guest_epochs(mine, k, line, sp.moved)
        done = _apply.apply(con, hist + guest_ev,
                            sender=lambda ev: id(ev) not in from_base or ev.e in guest_es)
        res.lost = len(done.lost)
        res.events, res.guest_events, res.fork = n_base, len(guest_ev) + len(hist) - n_base, fork
        month = counts.current_month(con)
        con.execute("INSERT INTO jrn_seen (host, s) VALUES (?, ?) ON CONFLICT(host) DO UPDATE SET s = excluded.s",
                    (f"{line}:a", cb))                          # пачки основы по cb — в снимке
        con.commit()
        last_b = 0
        for side, store, after in (("a", keep, cb), ("b", mine, 0)):
            for raw in store.counts(side, after=after):
                try:
                    got_side, batch = event.open_counts(k, raw, line)
                except event.RecordError:
                    continue
                if got_side == side and counts.apply(con, batch, month):
                    res.counts += 1
                if side == "b":
                    last_b = max(last_b, batch.bn)
        known_e = _meta_e(Path(keep_dir), line)
        base_e = max([snap_e, known_e] + [ev.e for ev in base_ev])
        guest_e = max([ev.e for ev in guest_ev], default=0)
        if sp.tail is not None:
            # хвост гостя — к переносу, как после возврата ему права записи: держатель — гость, эпоха выше всех
            # известных (история основы, журнал гостя, отметка резерва), точка — последнее событие истории
            res.epoch, res.role, holder = max([base_e, guest_e] + [ev.e for ev in tail]) + 1, "holder", "self"
        elif guest_e:
            # журнал гостя на диске — он продолжает держателем. Эпоху линии после него могла взять основа
            # (отметка резерва, её события): тогда гость открывается с эпохой больше известной, а не под
            # своей прежней — иначе два держателя под номером меньше уже выданного
            res.epoch, res.role, holder = (guest_e if guest_e >= base_e else base_e + 1), "holder", "self"
        elif button:
            res.epoch, res.role, holder = base_e, "follower", "peer"
        else:
            res.epoch, res.role, holder = base_e + 1, "holder", "self"
        if guest_e and res.epoch != guest_e:
            # гость открыт под эпохой выше своей прежней: его события после точки расхождения — под неё же
            # (эпоха — метка периода писателя, как при подъёме эпохи держателем): отправка основе и «всё
            # отдано» считают только события своей эпохи — под прежней они не ушли бы никогда
            con.execute("UPDATE jrn_events SET e = ? WHERE i > ? AND e = ?", (res.epoch, fork, guest_e))
        # номера записей на диске не переиспользуются и у тех, что уже в снимке: события, взявшие их номер,
        # гость не дописал бы на диск (его журнал там уже есть)
        last_guest = max([guest_ev[-1].i if guest_ev else fork, covered])
        if last_b:                                             # счёт пачек гостя — после записанных им
            con.execute("UPDATE jrn_meta SET cnt_bn = ?, cnt_ack = ? WHERE id = 1", (last_b, last_b))
        con.execute("UPDATE jrn_meta SET epoch = ?, holder = ?, role = ?, capture = 1, applied = ?, acked = ?, "
                    "fork_i = ?, why = ? WHERE id = 1",
                    (res.epoch, holder, res.role, fork, fork, fork,
                     "открытие по журналу" + (" (журнал гостя)" if guest_ev or tail else "")))
        if last_guest > fork:                                   # номера гостя не переиспользуются
            con.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'jrn_events' AND seq < ?",
                        (last_guest, last_guest))
        if tail:
            # счётчик номеров — на точке: перенесённое ляжет событиями новой эпохи с точки + 1 подряд (основа
            # применяет строго так); отметка хвоста — его эпоха, точка, момент и «из открытия» (переносит гость сам)
            con.executemany("INSERT OR REPLACE INTO jrn_tail (i, e, t, op, k, c, o, at, state) "
                            "VALUES (? + ?, ?, ?, ?, ?, ?, ?, ?, 'open')",
                            [(r[0], TAIL_OPEN_KEY, *r[1:]) for r in (ev.row() for ev in tail)])
            _state.put(con, "rsv_tail", json.dumps({"e": max(ev.e for ev in tail), "F": sp.tail_f,
                                                    "at": timeutil.now_iso(), "open": True}, ensure_ascii=False))
        con.commit()
    finally:
        con.close()
    return res
