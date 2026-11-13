"""
guestj_yield.py — часть пакета journal (см. __init__): уступка эпохи гостем, у
которого хвост из открытия ещё не перенесён.

Хвост из открытия (guestj_tail) лежит в `jrn_tail` под исходными номерами
записей гостя, а новые решения гостя после открытия получают номера с точки
открытия + 1 — они могут совпасть. Уступка эпохи (`jstale` основы, проба
кворума) откладывает неподтверждённые свои события в ту же таблицу по их
номерам (infra/db jrn: `_jrn_meta_set`) — совпавшие затёрли бы записи хвоста из
открытия. Поэтому, если уступка затронула бы номера хвоста из открытия, гость,
пока ещё держатель, сначала переносит этот хвост (тем же телом, что первый такт);
после переноса совпадать нечему, и уступка идёт обычным путём. Перенос не вышел
(отказ базы) — уступка ждёт: отметка `rsv_qlog.open_yield` (слово основы, которое
её вызвало) переживает перезапуск, такт журнала повторяет перенос раз в RESEND_S,
а решений гость тем временем не пишет — то же ограждение базы, что у лидера без
кворума (`jrn_fence`: держатель без права записи, эпоха та же). Снимает его сама
уступка или её отмена; ограждение, поставленное другим (кворум, «вебхук не
здесь»), не трогается. Строка журнала — одна на эпизод.
"""
from __future__ import annotations

import logging
import time
from typing import Any

from awgbot.agent.reserve.journal.ship import RESEND_S, epoch_sane

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
timeutil: Any = None                                # awgbot.util.timeutil
ReserveGuestYieldMixin: Any = None                  # прежний класс-примесь: собирает прежний путь

FENCE_WHY = "уступка эпохи ждёт переноса хвоста из открытия"


def _gj_open_tail_clash(self) -> bool:
    """Уступка сейчас затёрла бы записи хвоста из открытия: свои неподтверждённые события этой эпохи
    (их уступка откладывает в хвост) — под номерами его записей."""
    tail = {ev.i for ev in self.db.jrn_tail_rows(("open",))}
    if not tail:
        return False
    meta = self.db.jrn_meta()
    own = {ev.i for ev in self.db.jrn_events_after(int(meta["acked"]), 1 << 30, epoch=int(meta["epoch"]))}
    return bool(tail & own)


def _gj_yield_fenced_by_me(self, meta: dict) -> bool:
    mark = self.rsv_get("rsv_qlog").get("open_yield") or {}
    return bool(mark.get("fenced")) and meta["holder"] == "self" and meta["role"] != "holder"


def _gj_yield_foreign_fence(self) -> bool:
    """Ограждение поставил не я: кворум (лидер без большинства) или «вебхук не здесь»."""
    return bool(self.__dict__.get("_quo_fenced") or (self.rsv_get("rsv_qlog").get("fenced") or {}).get("on")
                or self.__dict__.get("_guest_hook_foreign"))


def _gj_would_yield(self, e: int) -> bool:
    """Эпоха e основы увела бы меня из держателей (jrn_adopt): держатель здесь — пишущий,
    огороженный ожиданием уступки или только своим ограждением «свой хвост не перенесён»
    (guestj_tail; под чужим — как под чужим), — а e не меньше моей и в разумных пределах."""
    meta = self.db.jrn_meta()
    own = self._gj_own_fenced_by_me(meta) and not self._gj_yield_foreign_fence()
    if meta["holder"] != "self" or not (meta["role"] == "holder" or self._gj_yield_fenced_by_me(meta) or own):
        return False
    return epoch_sane(int(e), int(meta["epoch"])) and int(e) >= int(meta["epoch"])


def _gj_yield_ready(self, word: dict) -> bool:
    """Гость уступает эпоху по слову `word` (`{"kind": "jstale", "e", "F"}` или `{"kind": "probe", "e",
    "who"}`): True — можно (хвоста из открытия, который затёрся бы, нет или он перенесён), False —
    уступка ждёт переноса (шапка)."""
    if not getattr(self, "guest", False) or not self._gj_would_yield(int(word["e"])):
        return True                                       # не уступка (отметку ожидания ведёт такт)
    if not self._gj_open_tail_clash():
        self._gj_yield_release()
        return True
    meta = self.db.jrn_meta()
    # огорожен ожиданием уступки или своим «хвост не перенесён» — перенос перед уступкой снимет оба
    fenced = self._gj_yield_fenced_by_me(meta) or self._gj_own_fenced_by_me(meta)
    if fenced and not self._gj_yield_foreign_fence():
        if self.db.jrn_unfence(why="перенос хвоста из открытия перед уступкой эпохи") is not None:
            fenced = False
    if not fenced and self.db.jrn_meta()["role"] == "holder" and self._gj_open_tail_do():
        self._gj_yield_release()
        return True
    prev = self.rsv_get("rsv_qlog").get("open_yield") or {}
    if not fenced:
        meta = self.db.jrn_meta()
        fenced = meta["holder"] == "self" and meta["role"] == "holder" and \
            self.db.jrn_fence(why=FENCE_WHY) is not None
    self.rsv_update("rsv_qlog", open_yield={**{k: v for k, v in word.items() if v is not None},
                                            "at": str(prev.get("at") or timeutil.now_iso()), "fenced": fenced})
    self.__dict__["_gj_yield_next"] = time.monotonic() + RESEND_S
    if not prev:
        log.warning("гость: эпоха %s у основы, а хвост из открытия не перенесён — уступка ждёт переноса, решений "
                    "не пишу", word["e"])
    return False


def _gj_yield_release(self) -> None:
    """Уступка пошла (или ждать больше нечего): своё ограждение — прочь, отметка — прочь."""
    mark = self.rsv_get("rsv_qlog").get("open_yield")
    if not mark:
        return
    if self._gj_yield_fenced_by_me(self.db.jrn_meta()) and not self._gj_yield_foreign_fence():
        self.db.jrn_unfence(why="хвост из открытия перенесён — уступка эпохи")
    self.rsv_update("rsv_qlog", open_yield=None)
    self.__dict__.pop("_gj_yield_next", None)


def _gj_yield_resume(self) -> list[tuple[str, dict]]:
    """Такт журнала: уступка ждёт переноса хвоста из открытия — раз в RESEND_S (и на первом такте
    процесса) повторить; вышло — та же уступка по сохранённому слову основы."""
    mark = self.rsv_get("rsv_qlog").get("open_yield")
    if not mark:
        return []
    now = time.monotonic()
    if now < float(self.__dict__.get("_gj_yield_next") or 0):
        return []
    self.__dict__["_gj_yield_next"] = now + RESEND_S
    word = dict(mark)
    if not self._gj_would_yield(int(word.get("e") or 0)):
        self._gj_yield_release()                          # уступать уже нечего (не держатель, эпоха не та)
        return []
    if not self._gj_yield_ready({k: word.get(k) for k in ("kind", "e", "F", "who")}):
        return []
    log.warning("гость: хвост из открытия перенесён — уступаю эпоху %s основе", word.get("e"))
    if word.get("kind") == "probe":
        self.reserve_quorum_adopt(int(word["e"]), str(word.get("who") or ""))
        return []
    body = {"line": self.db.jrn_line(), "e": int(word["e"])}
    if word.get("F") is not None:
        body["F"] = int(word["F"])
    return self.guest_jrn_in("jstale", body)


__all__ = ["FENCE_WHY", "ReserveGuestYieldMixin"]
