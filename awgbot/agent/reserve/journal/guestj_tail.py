"""
guestj_tail.py — часть пакета journal (см. __init__): свой хвост гостя —
перенос поверх его базы.

Свой хвост гость переносит сам в двух случаях: администратор резерва вернул ему
право записи (guestj: `_gj_rearm_tail`), и открытие по журналу отложило хвостом
его записи прежней эпохи, которые на диске резерва перекрыты историей основы
большей эпохи (util/rsvjrn/opener: в базу они не применены, лежат в `jrn_tail`,
отметка `rsv_tail` с `open`). Тело переноса одно (`_gj_tail_move`): спорное
решает общее правило переноса (rsvjrn.rebase: позднее решение главнее), пиры и
сроки — по итогу, хвост снимается, администратору — одно сводное уведомление на
перенос (его отдаёт такт журнала, `guest_jrn_notes`).

Хвост после открытия переносит такт журнала гостя (`_gj_open_tail`): держатель
здесь и пишет, возврата права записи нет. Это не возврат права записи: боту
резерва ничего не говорится, вебхук не запрашивается. Затем журнал на диске —
под номера новой эпохи (`_gj_rearm_disk`): её события одной атомарной записью
сегмента с точки + 1, записи прежних эпох после точки хвоста — уборкой; иначе
следующая перезагрузка резерва снова сочла бы их хвостом (до уборки их уже не
берёт правило открытия: на диске сегмент эпохи выше истории основы). Порядок,
чтобы обрыв не терял правок: отметка «перенос идёт» (`rsv_qlog.open_tail`: точка
хвоста, точка и эпоха) → перенос → диск → отметка прочь; обрыв после переноса —
первый такт следующего процесса доделывает диск по отметке. База отказала —
хвост на месте, повтор раз в RESEND_S. Пока хвост не перенесён, гость его основе
не шлёт (`_gj_open_tail_held`) и после уступки эпохи: тогда его переносит возврат
права записи, а отметка хвоста из открытия переживает подготовку нового хвоста
уступки (`_tail_mark_put`).
"""
from __future__ import annotations

import json
import logging
from typing import Any

from awgbot.agent.reserve.journal.ship import RESEND_S

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
timeutil: Any = None                                # awgbot.util.timeutil
ReserveGuestTailMixin: Any = None                   # прежний класс-примесь: собирает прежний путь

# после чего переносится хвост — словами строк журнала, по варианту уведомления
_WHEN = {"rearm": "после возврата права записи", "open": "после открытия"}


def _gj_tail_move(self, variant: str) -> tuple[bool, int]:
    """Свой хвост (ждущий отправки) — поверх своей базы тем же телом, что «перенести здесь» (tail:
    `reserve_tail_self`): спорное решает общее правило переноса (rsvjrn.rebase: позднее решение
    главнее — правка хвоста позже решения основы ложится поверх, иначе заменена; строкой журнала на
    каждую), разбора человеком нет. Основе `jtail` больше не идёт — хвоста нет, перенесённое уходит
    ей событиями эпохи. Администратору — одно уведомление на перенос (`variant`: `rearm` — возврат
    права записи, `open` — хвост после открытия), его отдаёт такт журнала (`guest_jrn_notes`).
    Ответ — (перенесён ли, сколько правок хвоста заменено); отказ базы — (False, 0), хвост как был."""
    if not self.reserve_tail_pending():
        return True, 0
    when = _WHEN[variant]
    evs = self.db.jrn_tail_rows()
    before = self.db.jrn_last_i()
    try:
        rpt = self.db.jrn_rebase(evs, sender=bool(getattr(self, "guest", False)))
    except Exception as ex:                                # noqa: BLE001 — замок и отказ базы: хвост на месте
        log.error("гость: свой хвост (%d событий) не перенесён %s: %s — повторю", len(evs), when, ex)
        return False, 0
    self._tail_self_done(before)
    at = {ev.i: ev.at for ev in evs}
    lost = 0
    for d in rpt.disputed:
        kept = str(d.get("won") or "holder") != "tail"
        lost += kept
        log.warning("гость: спорная правка хвоста %s %s (%s, момент хвоста %s) — %s", d.get("table"),
                    json.dumps(d.get("key") or {}, ensure_ascii=False, sort_keys=True), d.get("col") or d.get("kind"),
                    at.get(int(d.get("i") or 0), "—"), "заменена решением основы" if kept else "легла поверх")
    log.info("гость: свой хвост перенесён %s: %d событий, перенесено %d, заменено %d, пропущено %d", when,
             len(evs), rpt.moved, lost, rpt.skipped)
    try:
        self.__dict__.setdefault("_gj_notes", []).extend(
            self._tail_notes(variant, rpt.moved, rpt.disputed, len(rpt.disputed)))
    except Exception as ex:                                # noqa: BLE001 — слова не держат право записи
        log.warning("гость: уведомление о переносе своего хвоста не собрано: %s", ex)
    return True, lost


def _gj_open_tail(self, now: float) -> None:
    """Такт журнала: хвост, отложенный открытием, — перенести и привести журнал на диске (шапка).
    Смотрит на первом такте процесса (хвост кладёт только открытие — до старта гостя), при отказе
    базы и пока держатель не пишет (огорожен) — раз в RESEND_S; сделано или нечего — больше не
    смотрит. Возврат права записи идёт — хвост переносит он."""
    nxt = self.__dict__.get("_gj_open_next", 0.0)
    if nxt is None or now < nxt:
        return
    if self.__dict__.get("_gj_rearm_retry") is not None:
        self.__dict__["_gj_open_next"] = now + RESEND_S
        return
    got = self._gj_open_tail_do()
    self.__dict__["_gj_open_next"] = None if got else now + RESEND_S


def _gj_open_tail_do(self) -> bool:
    """Хвост из открытия — перенести и привести журнал на диске (шапка); True — сделано или нечего,
    False — писать сейчас нельзя (возврат права записи, не держатель) или база отказала."""
    qlog = self.rsv_get("rsv_qlog")
    mark = qlog.get("open_tail") or {}
    pending = bool(self.rsv_get("rsv_tail").get("open")) and self.reserve_tail_pending()
    if not pending and not mark:
        return True
    if pending:
        meta = self.db.jrn_meta()
        if qlog.get("rearm") or meta["holder"] != "self" or meta["role"] != "holder":
            return False                                              # писать сейчас нельзя — позже
        if not mark:
            mark = {"F": int(self.rsv_get("rsv_tail").get("F") or 0), "fork": int(meta["fork_i"]),
                    "e": int(meta["epoch"]), "at": timeutil.now_iso()}
            self.rsv_update("rsv_qlog", open_tail=mark)
        ok, _lost = self._gj_tail_move("open")
        if not ok:
            return False
    self._gj_rearm_disk(self._gj(), int(mark["fork"]), int(mark["e"]), drop_after=int(mark["F"]))
    self.rsv_update("rsv_qlog", open_tail=None)
    return True


def _gj_open_tail_held(self, meta: dict) -> bool:
    """Хвост, отложенный открытием, ещё не перенесён: основе его не слать никогда — переносит его
    только сам гость, когда держатель. Уступил эпоху (её `jstale`, проба кворума) — хвост ждёт, как
    отложенный: основа его не примет (её точка — не точка хвоста), а переносит его возврат права
    записи (`takeover{rearm}`: переносится весь свой хвост) или следующий первый такт держателем."""
    return bool(self.rsv_get("rsv_tail").get("open"))


def _tail_mark_put(self, e: int, fork: int) -> None:
    """Отметка хвоста, готового к отправке (tail: `reserve_tail_finalize`). Хвост из открытия уже
    лежит в той же таблице: его отметку (точка хвоста, «из открытия») не снимать — иначе весь хвост
    ушёл бы основе, а она его не примет; эпоха — наибольшая из двух."""
    prev = self.rsv_get("rsv_tail")
    if prev.get("open"):
        self.rsv_put("rsv_tail", {**prev, "e": max(int(prev.get("e") or 0), int(e))})
        return
    self.rsv_put("rsv_tail", {"e": e, "F": fork, "at": timeutil.now_iso()})
