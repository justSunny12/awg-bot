"""
guestj_tail.py — часть пакета journal (см. __init__): свой хвост гостя —
перенос поверх его базы.

Свой хвост гость переносит сам в двух случаях: администратор резерва вернул ему
право записи (guestj: `_gj_rearm_tail`), и открытие по журналу отложило хвостом
его записи прежней эпохи, которые на диске резерва перекрыты историей основы
большей эпохи (util/rsvjrn/opener: в базу они не применены, лежат в `jrn_tail`
своим состоянием `open`, отметка `rsv_tail` с `open`). Тело переноса одно
(`_gj_tail_move` над ownmove: перенос один раз — снятие хвоста и отметка
«перенесено» той же транзакцией): спорное решает общее правило переноса
(rsvjrn.rebase: позднее решение главнее), пиры и сроки — по итогу, администратору
— одно сводное уведомление на перенос (его отдаёт такт журнала по отметке,
`guest_jrn_notes`). Пока свой хвост ждёт своего переноса, события новой эпохи не
уходят ни на диск, ни основе (`_gj_own_tail_unmoved`); поэтому перенос, который
не вышел, — после возврата права записи и после открытия (отказ базы или писать
сейчас нельзя) — огораживает базу: гость решений не пишет (`_gj_own_fence`), правка
отказывает человеку, а не пропадает с перезагрузкой резерва.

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
хвост на месте, повтор раз в RESEND_S. Хвост из открытия основе не шлётся никогда
(её точка — не точка хвоста) и после уступки эпохи: тогда его переносит сам гость,
когда снова держатель (возврат права записи переносит оба своих хвоста). Хвост
уступки лежит рядом под своим состоянием и своей отметкой (`_tail_mark_put`: `y`
рядом с отметкой хвоста из открытия) и уходит основе по её точке, как обычно.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from awgbot.agent.reserve.journal.ship import RESEND_S

from awgbot.agent.reserve.journal.tail_notes import replaced
log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
timeutil: Any = None                                # awgbot.util.timeutil
ReserveGuestTailMixin: Any = None                   # прежний класс-примесь: собирает прежний путь

OWN_FENCE_WHY = "свой хвост после возврата права записи не перенесён"

# после чего переносится хвост — словами строк журнала, по варианту уведомления
_WHEN = {"rearm": "после возврата права записи", "open": "после открытия"}


def _gj_tail_move(self, variant: str) -> tuple[bool, int]:
    """Свой хвост — поверх своей базы тем же телом, что «перенести здесь» (ownmove: один раз,
    снятие хвоста и отметка «перенесено» — транзакцией переноса): спорное решает общее правило
    переноса (rsvjrn.rebase: позднее решение главнее — правка хвоста позже решения основы ложится
    поверх, иначе заменена; строкой журнала на каждую), разбора человеком нет. Основе `jtail`
    больше не идёт — хвоста нет, перенесённое уходит ей событиями эпохи. `variant`: `rearm` —
    возврат права записи (хвост уступки, `wait`), `open` — хвост после открытия (`open`).
    Администратору — одно уведомление на перенос, его отдаёт такт журнала (`guest_jrn_notes`)
    по отметке переноса. Ответ — (перенесён ли, сколько правок хвоста заменено); отказ базы —
    (False, 0), хвост как был."""
    state = "open" if variant == "open" else "wait"
    when = _WHEN[variant]
    evs = self.db.jrn_tail_rows((state,))
    try:
        got = self._own_move(variant, state)
    except Exception as ex:                                # noqa: BLE001 — замок и отказ базы: хвост на месте
        log.error("гость: свой хвост (%d событий) не перенесён %s: %s — повторю", len(evs), when, ex)
        return False, 0
    if got is None:                                       # переносить нечего — или перенос уже зафиксирован
        moves = self._own_moved_finish()
        return True, sum(int(m.get("lost") or 0) for m in moves if m.get("variant") == variant)
    evs, rpt = got
    at = {ev.i: ev.at for ev in evs}
    lost = replaced(rpt.disputed)                         # число всплывашки — то же, что в заголовке сводки
    for d in rpt.disputed:
        kept = str(d.get("won") or "holder") != "tail"
        log.warning("гость: спорная правка хвоста %s %s (%s, момент хвоста %s) — %s", d.get("table"),
                    json.dumps(d.get("key") or {}, ensure_ascii=False, sort_keys=True), d.get("col") or d.get("kind"),
                    at.get(int(d.get("i") or 0), "—"), "заменена решением основы" if kept else "легла поверх")
    log.info("гость: свой хвост перенесён %s: %d событий, перенесено %d, заменено %d, пропущено %d", when,
             len(evs), rpt.moved, lost, rpt.skipped)
    self._own_moved_finish()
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
    got = self._gj_open_tail_try()
    self.__dict__["_gj_open_next"] = None if got else now + RESEND_S


def _gj_open_tail_try(self) -> bool:
    """Хвост из открытия — перенести (такт журнала, возврат) под своим ограждением: пока он не
    перенесён, события новой эпохи не уходят ни на диск, ни основе (`_gj_own_tail_unmoved`), и правка,
    принятая в это окно, пропала бы с перезагрузкой резерва. На время переноса своё ограждение снято
    (перенос пишет в базу; чужое и ограждение уступки не трогаются); не вышел — отказ базы или писать
    сейчас нельзя (огорожен другим) — своё ограждение снова, отметка «своё нужно» живёт до переноса
    (строка журнала — одна на эпизод); перенёс — ограждение снимает сам перенос (`_gj_open_tail_do`)."""
    meta = self.db.jrn_meta()
    if self._gj_own_fenced_by_me(meta) and not self._gj_yield_foreign_fence() and \
            not self._gj_yield_fenced_by_me(meta):
        self.db.jrn_unfence(why="перенос своего хвоста — повтор")
    if self._gj_open_tail_do():
        return True
    if self.db.jrn_tail_rows(("open",)):
        self._gj_own_fence(True, "open")
    return False


def _gj_open_tail_do(self, in_rearm: bool = False) -> bool:
    """Хвост из открытия — перенести и привести журнал на диске (шапка); True — сделано или нечего,
    False — писать сейчас нельзя (возврат права записи, не держатель) или база отказала.
    `in_rearm` — зовёт сам возврат права записи: он переносит оба своих хвоста."""
    qlog = self.rsv_get("rsv_qlog")
    mark = qlog.get("open_tail") or {}
    pending = bool(self.db.jrn_tail_rows(("open",)))
    if not pending and not mark:
        return True
    if pending:
        meta = self.db.jrn_meta()
        if (qlog.get("rearm") and not in_rearm) or meta["holder"] != "self" or meta["role"] != "holder":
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
    if self.rsv_get("rsv_qlog").get("own_fence") and not self._gj_own_tail_unmoved():
        self._gj_own_fence(False)                         # свой хвост больше ничего не ждёт — решения снова здесь
    return True


def _gj_own_tail_unmoved(self) -> bool:
    """Свой хвост ждёт своего же переноса (хвост из открытия; хвост уступки после возврата права
    записи, перенос которого отказал): события новой эпохи — ни на диск, ни основе. На диске под
    номерами новой эпохи ещё лежат прежние записи — единственная копия хвоста (сегмент новой
    эпохи отрезал бы их при чтении), а событие, ушедшее основе без диска, перезагрузка резерва
    потеряла бы только здесь. После переноса журнал на диске приводится под эпоху, и события
    уходят обычным порядком."""
    if self.db.jrn_tail_rows(("open",)):
        return True
    return bool(self.rsv_get("rsv_qlog").get("rearm")) and self.reserve_tail_pending()


def _gj_own_fence(self, on: bool, variant: str = "rearm") -> None:
    """Ограждение «свой хвост не перенесён» — после возврата права записи (`variant` rearm) и после
    открытия (open, `_gj_open_tail_try`), как у уступки, ждущей переноса хвоста из открытия
    (guestj_yield): `on` — перенос отказал или писать сейчас нельзя, решений не пишу (база
    огорожена, эпоха та же); иначе — своё ограждение прочь перед повтором. Ограждение,
    поставленное другим (кворум, «вебхук не здесь»), не трогается; снятое другим — снова, тактом
    (`_gj_own_refence`). Отметка «своё нужно» пишется и тогда, когда база уже огорожена другим:
    иначе после снятия чужого ограждения гость писал бы при неперенесённом хвосте."""
    meta = self.db.jrn_meta()
    mine = bool(self.rsv_get("rsv_qlog").get("own_fence"))
    if on:
        why = _own_fence_why(variant)
        if meta["holder"] == "self" and (meta["role"] != "holder" or self.db.jrn_fence(why=why) is not None):
            self.rsv_update("rsv_qlog", own_fence={"at": timeutil.now_iso()})
            if not mine:
                log.warning("гость: %s — решений не пишу до повтора", why)
        return
    if not mine:
        return
    if meta["holder"] == "self" and meta["role"] != "holder" and not self._gj_yield_foreign_fence() and \
            not self._gj_yield_fenced_by_me(meta):
        self.db.jrn_unfence(why="перенос своего хвоста — повтор")
    self.rsv_update("rsv_qlog", own_fence=None)


def _gj_own_refence(self) -> None:
    """Такт: своё ограждение снял кто-то другой (кворум, вебхук снова здесь), а хвост всё ещё
    ждёт переноса — огородить снова."""
    if not self.rsv_get("rsv_qlog").get("own_fence"):
        return
    meta = self.db.jrn_meta()
    if meta["holder"] == "self" and meta["role"] == "holder" and self._gj_own_tail_unmoved():
        rearm = bool(self.rsv_get("rsv_qlog").get("rearm")) and self.reserve_tail_pending()
        self.db.jrn_fence(why=_own_fence_why("rearm" if rearm else "open"))


def _gj_own_fenced_by_me(self, meta: dict) -> bool:
    """База огорожена моим ограждением «свой хвост не перенесён» (отметка стоит, держатель здесь без
    права записи)."""
    return bool(self.rsv_get("rsv_qlog").get("own_fence")) and meta["holder"] == "self" and meta["role"] != "holder"


def _own_fence_why(variant: str) -> str:
    """Причина своего ограждения словами журнала: после чего свой хвост не перенесён."""
    return OWN_FENCE_WHY if variant != "open" else f"свой хвост {_WHEN['open']} не перенесён"


def _tail_mark_get(self) -> dict:
    """Отметка хвоста уступки (к отправке держателю): рядом с хвостом из открытия — под `y`."""
    cur = self.rsv_get("rsv_tail")
    if cur.get("open"):
        y = cur.get("y")
        return dict(y) if isinstance(y, dict) else {}
    return cur


def _tail_mark_put(self, e: int, fork: int) -> None:
    """Отметка хвоста, готового к отправке (tail: `reserve_tail_finalize`). Хвост из открытия
    лежит рядом под своей отметкой (точка хвоста, «из открытия»): её не трогать — переносит его
    сам гость; отметка хвоста уступки — рядом с ней (`y`), он уходит держателю по своей точке."""
    prev = self.rsv_get("rsv_tail")
    mark = {"e": e, "F": fork, "at": timeutil.now_iso()}
    self.rsv_put("rsv_tail", {**prev, "y": mark} if prev.get("open") else mark)
