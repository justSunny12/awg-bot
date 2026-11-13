"""
ownmove.py — часть пакета journal (см. __init__): свой перенос хвоста — один
раз.

Свой хвост переносится поверх своей базы тремя путями: хвост из открытия у
гостя (guestj_tail), хвост гостя при возврате ему права записи (guestj) и свой
хвост основы, который бот на резерве так и не принял (`reserve_tail_self`).
Перенос (rsvjrn.rebase) фиксируется одной транзакцией вместе со снятием
перенесённых записей хвоста — по их состоянию и номерам: хвост другого
состояния, положенный рядом (уступка, хвост из открытия), цел — и с отметкой
«перенесено» (`rsv_tail_moved`): с какого по какой номер события переноса (по
ним — пиры, сроки, отложенные ключи) и итог для сводки администратору (числа —
по всему спорному, сам список — в пределе ответа держателя `DISPUTED_MAX`).
Повтор переноса того же хвоста — это дубли профилей с живым кодом приглашения и
вторая сводка с ложными спорами, поэтому после фиксации всё делается по отметке:
побочные действия (`_own_moved_finish`, повтор безвреден) → сводка (у основы —
её отдаёт возврат и такт дома, `_own_moved_notes`; у гостя — такт журнала,
`guest_jrn_notes`) → отметка снимается последней, подтверждением доставки сводки.
Сводка числом — событием с номером отметки (`mid`): её снимает действие после
доставки события; пока событие ждёт в очереди, такт его не повторяет (очередь
доставит сама, и после перезапуска процесса тоже).
Такт, заставший отметку, доделывает начатое, а не переносит заново; отметка в
базе переживает гибель процесса — сводка с ней не теряется.

Перенос своего хвоста и снятие хвоста — под одним замком процесса (`LOCK`):
такт журнала гостя и разбор слов канала идут разными нитями. Замок состояния
резерва (pair/state) для этого не годится: он держится и внутри чужих
транзакций базы, а перенос держал бы его на всю свою.
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from typing import Any

from awgbot.agent.kernel import state as _state
from awgbot.agent.kernel.transit import Notification
from awgbot.agent.reserve.journal import tail
from awgbot.agent.reserve.journal.tail_notes import nothing_moved, replaced
from awgbot.proto import events

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
timeutil: Any = None                                # awgbot.util.timeutil
rt: Any = None                                      # awgbot.domain.notices.reserve_tail — в момент вызова
ReserveOwnMoveMixin: Any = None                     # прежний класс-примесь: собирает прежний путь

KEY = "rsv_tail_moved"
LOCK = threading.RLock()
NOTE_RESEND_S = 60                 # неподтверждённая сводка гостя — повтор не чаще
TAIL_SELF_TELL = 5                 # неудач переноса своего хвоста подряд у основы — до уведомления админу


def _own_moves(self) -> list[dict]:
    """Отметки переносов, не доделанных после фиксации, — по порядку."""
    return [m for m in self.rsv_get(KEY).get("moves") or [] if isinstance(m, dict) and m.get("id")]


def _own_moved_put(self, moves: list[dict]) -> None:
    self.rsv_put(KEY, {"moves": moves} if moves else None)


def _own_tail_mark_after(cur: dict, state: str) -> dict | None:
    """Отметка хвоста (`rsv_tail`) после снятия хвоста состояния `state`: у хвоста из открытия
    своя (в корне, с `open`), хвост уступки рядом с ним — под `y` (guestj_tail `_tail_mark_put`)."""
    if state == "open":
        y = cur.get("y")
        return dict(y) if isinstance(y, dict) and y else None
    if cur.get("open"):
        return {k: v for k, v in cur.items() if k != "y"}
    return None


def _own_moved_write(self, conn, variant: str, state: str, evs: list, rpt, before: int) -> None:
    """В транзакции переноса: перенесённые записи хвоста — прочь, отметка хвоста — без них,
    отметка «перенесено» — с тем, что доделать после фиксации."""
    self.db.jrn_tail_drop_in(conn, state, [ev.i for ev in evs])
    raw = _state.get(conn, "rsv_tail")
    try:
        cur = json.loads(raw) if raw else {}
    except ValueError:
        cur = {}
    after = _own_tail_mark_after(cur if isinstance(cur, dict) else {}, state)
    _state.put(conn, "rsv_tail", json.dumps(after, ensure_ascii=False) if after else "")
    row = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'jrn_events'").fetchone()
    last = int(row[0]) if row and row[0] is not None else before
    raw = _state.get(conn, KEY)
    try:
        moves = list((json.loads(raw) if raw else {}).get("moves") or [])
    except (ValueError, AttributeError):
        moves = []
    lost = replaced(rpt.disputed)                         # то же число, что в заголовке сводки (tail_notes)
    # список спорного — в пределе ответа держателя (tail.DISPUTED_MAX): отметка пишется в состояние
    # несколько раз за перенос; числа — по полному списку, сводка берёт их из отметки
    moves.append({"id": secrets.token_hex(4), "variant": variant, "range": [before + 1, last] if last > before else [],
                  "moved": rpt.moved, "disputed": rpt.disputed[:tail.DISPUTED_MAX], "total": len(rpt.disputed),
                  "lost": lost, "fx": False, "at": timeutil.now_iso()})
    _state.put(conn, KEY, json.dumps({"moves": moves}, ensure_ascii=False))


def _own_move(self, variant: str, state: str):
    """Свой хвост состояния `state` — поверх своей базы одним разом (шапка): (события хвоста,
    отчёт переноса); хвоста нет — None. Отказ базы — наружу, хвост на месте. Побочные действия —
    по отметке (`_own_moved_finish`), их зовущий делает сразу после."""
    with LOCK:
        self._own_moved_finish()                          # прошлый перенос, оборванный после фиксации
        evs = self.db.jrn_tail_rows((state,))
        if not evs:
            return None
        before = self.db.jrn_last_i()
        rpt = self.db.jrn_rebase(evs, before_commit=lambda conn, r: self._own_moved_write(
            conn, variant, state, evs, r, before), sender=bool(getattr(self, "guest", False)),
            now=timeutil.now_iso())                       # момент перенесённого решения — не позже переноса
        return evs, rpt


def _own_moved_finish(self) -> list[dict]:
    """Побочные действия переносов, зафиксированных, но не доделанных (пиры и блокировки по
    событиям переноса, пересчёт сроков, отложенные ключи — на место): по отметке, повтор
    безвреден; доделано — отметка «сделано». Ответ — отметки, чьи сводки ещё не отданы."""
    with LOCK:
        moves = self._own_moves()
        todo = [m for m in moves if not m.get("fx")]
        if not todo:
            return moves
        for m in todo:
            rng = [int(x) for x in m.get("range") or []][:2]
            if len(rng) == 2:
                self._tail_side_effects(rng[0] - 1, upto=rng[1])
        self.db.jrn_keys_restore()                        # вставки хвоста — без закрытого ключа: он отложен
        done = {m["id"] for m in todo}
        moves = [{**m, "fx": True} if m["id"] in done else m for m in self._own_moves()]
        self._own_moved_put(moves)
        return moves


def _own_moved_done(self, mid: str) -> None:
    """Сводка переноса отдана — его отметка прочь."""
    with LOCK:
        moves = self._own_moves()
        left = [m for m in moves if m.get("id") != mid]
        if len(left) != len(moves):
            self._own_moved_put(left)
        cache = self.__dict__.get("_gj_notes")
        if isinstance(cache, dict):
            cache.pop(mid, None)


def _own_moved_note(self, m: dict) -> list[Notification]:
    """Сводка одного переноса — из его отметки (одна на перенос); число заменённого — отметки:
    оно посчитано по полному списку, а в отметке список спорного может быть обрезан. Т-Ж5 числом
    уходит событием с номером отметки — ответ тогда пуст."""
    lost = m.get("lost")
    return self._tail_notes(str(m.get("variant") or ""), int(m.get("moved") or 0),
                            [d for d in m.get("disputed") or [] if isinstance(d, dict)], int(m.get("total") or 0),
                            lost=int(lost) if isinstance(lost, int) and not isinstance(lost, bool) else None,
                            mid=str(m["id"]))


def _own_moved_waiting(self, mid: str) -> bool:
    """Сводка переноса `mid` событием уже ждёт в очереди: её доставка и снимет отметку."""
    return any(e.kind == events.evt_reserveJournal_tail_moved and e.fields.get("mid") == mid
               for e in self.agent.events.pending())


def _own_moved_notes(self) -> list[Notification]:
    """Основа: переносы доделаны — их сводки тем же правилом, что у гостя (`guest_jrn_notes`):
    отметка снимается подтверждением доставки, не доставленная сводка отдаётся снова не чаще
    раза в NOTE_RESEND_S (её отдаёт и следующий такт дома — `reserve_tail_settle`, пока отметка
    на месте). Отказ сборки слов — наружу, отметка на месте: повторит такт."""
    with LOCK:
        return self._own_moved_out([m for m in self._own_moved_finish() if m.get("fx")], catch=False)


def guest_jrn_notes(self) -> list:
    """Сводки переносов своего хвоста гостя администратору — такту журнала (runtime/main/guest).
    Источник — отметка переноса (переживает перезапуск процесса); сводка снимается
    подтверждением доставки (`on_sent`) вместе с отметкой; не доставленная отдаётся снова не
    чаще раза в NOTE_RESEND_S — сбой отправки её не теряет. Собранная сводка живёт в памяти
    процесса до доставки: повтор — тот же объект (весь список спорного снимком пишется один раз
    на процесс)."""
    return self._own_moved_out([m for m in self._own_moved_finish() if m.get("fx")], catch=True)


def _own_moved_out(self, moves: list[dict], *, catch: bool) -> list:
    """Сводки отметок `moves` к доставке (общее правило основы и гостя, `guest_jrn_notes`).
    `catch` — отказ сборки слов не держит отметку (гость: строкой журнала, отметка прочь)."""
    if not moves:
        return []
    now = time.monotonic()
    if now < float(self.__dict__.get("_gj_notes_next") or 0):
        return []
    self.__dict__["_gj_notes_next"] = now + NOTE_RESEND_S
    cache = self.__dict__.get("_gj_notes")
    if not isinstance(cache, dict):
        cache = self.__dict__["_gj_notes"] = {}
    out: list = []
    for m in moves:
        mid = str(m["id"])
        notes = cache.get(mid)
        if notes is None:
            disputed = [d for d in m.get("disputed") or [] if isinstance(d, dict)]
            said = not nothing_moved(int(m.get("moved") or 0), disputed, int(m.get("total") or 0))
            if said and self._own_moved_waiting(mid):
                continue                                  # событие сводки ждёт доставки — второго не нужно
            try:
                notes = self._own_moved_note(m)
            except Exception as ex:                       # noqa: BLE001 — слова не держат право записи
                if not catch:
                    self.__dict__.pop("_gj_notes_next", None)   # отметка на месте — повтор с ближайшего такта
                    raise
                log.warning("гость: уведомление о переносе своего хвоста не собрано: %s", ex)
                notes = []
                said = False
            if said and not notes:
                continue                                  # Т-Ж5 ушло событием — отметку снимет его доставка
            cache[mid] = notes
        if not notes:
            self._own_moved_done(mid)                     # сказать нечего — отметка прочь
            continue
        for note in notes:
            note.on_sent = (lambda mid=mid: self._own_moved_done(mid))
        out += notes
    return out


def reserve_tail_self(self) -> list[Notification]:
    """Держатель здесь, а свой хвост бот на резерве так и не принял (после возврата или
    при становлении держателем без возврата) — перенести самой поверх своей базы;
    уведомление — вариант «self». Не вышло — хвост остаётся, зовущий повторит. Перенос,
    оборванный после фиксации, — доделать по отметке, а не переносить снова."""
    if self.db.jrn_meta()["role"] != "holder":
        return []
    if not self.reserve_tail_pending():
        return self._own_moved_notes()
    evs = self.db.jrn_tail_rows()
    meta_t = self.rsv_get("rsv_tail")
    log.warning("резерв: хвост эпохи %s (%d событий) бот на «%s» не принял — переношу здесь",
                meta_t.get("e"), len(evs), self.reserve_peer_name())
    try:
        got = self._own_move("self", "wait")                # хвост свой
    except Exception as ex:                                # noqa: BLE001
        fails = int(self.__dict__.get("_tail_self_fails") or 0) + 1
        self.__dict__["_tail_self_fails"] = fails
        log.error("резерв: свои изменения не перенесены (%d): %s", fails, ex)
        if fails == TAIL_SELF_TELL:                        # один раз на эпизод: дальше — строки журнала
            self.agent.events.emit(events.evt_reserveJournal_tail_self_failed, "",
                                   {"peer": self.reserve_peer_name(), "reason": str(ex)})
        return []
    self.__dict__.pop("_tail_self_fails", None)
    if got is not None:
        evs, rpt = got
        log.info("резерв: свой хвост: %d событий, перенесено %d, спорных %d, пропущено %d", len(evs), rpt.moved,
                 len(rpt.disputed), rpt.skipped)
        if rpt.disputed:
            log.info("резерв: свой хвост: спорные: %s", rpt.disputed)
    return self._own_moved_notes()


def _tail_answered(self) -> None:
    """Держатель перенёс мой хвост (его `jtail_ok`): хвост уступки — прочь, его отметка — тоже;
    хвост из открытия и его отметка, если лежат рядом, остаются (переносит их гость сам)."""
    with LOCK:
        self.db.jrn_tail_drop("wait")
        after = _own_tail_mark_after(self.rsv_get("rsv_tail"), "wait")
        self.rsv_put("rsv_tail", after)


def reserve_own_moved_pending(self) -> bool:
    """Перенос своего хвоста зафиксирован, а доделан не до конца (отметка на месте)."""
    return bool(self._own_moves())


__all__ = ["KEY", "LOCK", "NOTE_RESEND_S", "ReserveOwnMoveMixin", "TAIL_SELF_TELL"]
