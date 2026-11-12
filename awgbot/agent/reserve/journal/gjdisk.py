"""
gjdisk.py — часть пакета journal (см. __init__): журнал гостя на диске резерва —
со стороны основы.

Метка «журнал гостя перенесён» (`rsv_gj_moved`: эпоха гостя и последний
перенесённый номер). Её пишет каждый перенос правок гостя той же транзакцией,
что и свою отметку (накопитель «вернуть без резерва» `rsv_c9` — c9, отметка
перенесённого `jtail` `rsv_tail_done` — tail), а снимок берёт её в часть `jrn`
(util/rsvjrn/moved). Отметки переноса снимаются его завершением, а журнал гостя
на диске резерва может ещё лежать — без своей метки следующий снимок ушёл бы без
неё, и открытие снова положило бы уже перенесённое поверх решений основы.
Поэтому метка снимается только словом резерва: в его `st.jrn.keep` журнала
гостя этой эпохи на диске нет (нет полей `gj_e`/`gj_last`) или там журнал другой
эпохи; пока резерв несёт гостя, о диске он не говорит — метка стоит.

Основа дома держателем прежней эпохи (пролежала весь переезд), гость не поднят,
резерв моих не несёт, а на его диске — журнал гостя: резерв отвечает на мои
события «эпоха ушла» эпохой этого журнала (keep). Поднять свою эпоху до неё
значило бы две истории одной эпохи; поэтому — строго выше и перенос журнала
гостя с диска резерва тем же путём, что после «вернуть без резерва» (c9: приём
частями, общее правило «позднее решение главнее», сводка администратору):
эпоха переносимого — эпоха гостя, точка — моё подтверждённое (резерв мои события
после точки гостя не подтверждал). Свои неподтверждённые события остаются моей
историей под новой эпохой.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from awgbot.agent.kernel import state as _state

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
HOSTING: Any = None                                 # awgbot.domain.services.reserve.state.HOSTING
ReserveGuestDiskMixin: Any = None                   # прежний класс-примесь: собирает прежний путь

KEY = "rsv_gj_moved"


def _int(v: object) -> int | None:
    if type(v) is int:                                    # bool — тоже int: не номер
        return v
    return None


def moved_put(conn, e: int, upto: int) -> None:
    """В транзакции переноса: журнал гостя эпохи e перенесён по upto. Та же эпоха — номер не
    убывает; большая эпоха — новый эпизод вместо прежнего; меньшая — прежняя метка новее, на месте."""
    if int(upto) <= 0 or int(e) < 0:
        return
    raw = _state.get(conn, KEY)
    try:
        cur = json.loads(raw) if raw else {}
    except ValueError:
        cur = {}
    ce, cu = (_int(cur.get("e")), _int(cur.get("upto"))) if isinstance(cur, dict) else (None, None)
    if ce is not None and cu is not None:
        if ce > int(e) or (ce == int(e) and cu >= int(upto)):
            return
    _state.put(conn, KEY, json.dumps({"e": int(e), "upto": int(upto)}))


def tail_done_put(conn, done: dict) -> None:
    """Отметка перенесённого хвоста второй стороны (tail) и метка — одной транзакцией."""
    _state.put(conn, "rsv_tail_done", json.dumps(done, ensure_ascii=False))
    moved_put(conn, int(done["e"]), int(done.get("upto") or 0))


def reserve_gj_moved_sweep(self, keep: dict | None) -> None:
    """`st.jrn.keep` резерва о моей линии: журнала гостя эпохи метки на его диске нет (или там
    журнал другой эпохи) — метку прочь. Резерв несёт гостя — о диске он молчит: метка стоит."""
    mark = self.rsv_get(KEY)
    if not mark or not isinstance(keep, dict) or str(keep.get("line") or "") != self.db.jrn_line():
        return
    if str(self.reserve_peer_state().get("inn") or "idle") in HOSTING:
        return
    e = _int(mark.get("e"))
    try:
        gj_e = int(keep["gj_e"]) if keep.get("gj_e") is not None else None
    except (TypeError, ValueError):
        return                                            # не число — не слово о диске
    if e is not None and gj_e == e:
        return
    self.rsv_put(KEY, None)
    log.info("резерв: журнала гостя эпохи %s на диске «%s» больше нет%s — метка перенесённого (по %s) снята",
             mark.get("e"), self.reserve_peer_name(), f" (там эпоха {gj_e})" if gj_e is not None else "",
             mark.get("upto"))


def reserve_gj_moved_st_part(self, meta: dict) -> dict:
    """`st.jrn.mine.gj_moved` — перенос журнала гостя завершён: метка на месте, правок бота на
    резерве больше не жду (отметки С9 нет), и всё, что я записала, резерв подтвердил (перенесённое
    у него в хранилище моего журнала). По этому слову резерв снимает журнал гостя со своего диска
    (c9deliver `reserve_gj_disk_done`), а его следующий `st` без журнала гостя снимает метку здесь."""
    if getattr(self, "guest", False) or meta.get("role") != "holder" or meta.get("holder") != "self":
        return {}
    mark = self.rsv_get(KEY)
    e, upto = _int(mark.get("e")), _int(mark.get("upto"))
    if e is None or upto is None or self.rsv_get("rsv_c9") or int(meta.get("acked") or 0) < self.db.jrn_last_i():
        return {}
    return {"e": e, "upto": upto}


def reserve_jrn_stale_disk(self, e: int) -> bool:
    """`jstale` дома, держателем, когда следовать не за кем (гость не поднят, резерв моих не несёт),
    а резерв говорит о журнале гостя на своём диске (`st.jrn.keep.gj_e`) эпохи не ниже названной:
    эпоха — строго выше журнала гостя, его записи после моего подтверждённого — переносом
    «вернуть без резерва» с диска резерва (c9). True — так и сделано; False — не этот случай."""
    from awgbot.agent.reserve.journal.ship import epoch_sane
    peer = self.reserve_peer_state()
    if str(peer.get("inn") or "idle") in HOSTING:
        return False
    keep = peer.get("jrn_keep") if isinstance(peer.get("jrn_keep"), dict) else {}
    if str(keep.get("line") or "") != self.db.jrn_line() or keep.get("gj_e") is None:
        return False
    try:
        gj_e = int(keep["gj_e"])
    except (TypeError, ValueError):
        return False
    meta_now = self.db.jrn_meta()
    if meta_now["holder"] != "self" or meta_now["role"] != "holder" or int(e) > gj_e:
        return False                                      # эпоха резерва выше журнала гостя — не о нём
    if int(meta_now["epoch"]) > gj_e or not epoch_sane(gj_e + 1, int(meta_now["epoch"])):
        return False
    meta = self.db.jrn_raise(gj_e + 1, why="журнал гостя на диске резерва — эпоха выше его")
    if meta is None:
        return False
    point = int(meta["acked"])
    mark = self.rsv_get(KEY)
    if _int(mark.get("e")) == gj_e and (_int(mark.get("upto")) or 0) > point:
        point = int(mark["upto"])                         # по метку он уже перенесён сюда — не второй раз
    self.reserve_c9_arm(gj_e, point=point)
    log.warning("резерв: на диске «%s» журнал гостя эпохи %s (по %s) — здесь эпоха %s, его записи после %s — "
                "переносом с диска резерва", self.reserve_peer_name(), gj_e, keep.get("gj_last"), meta["epoch"], point)
    return True


__all__ = ["KEY", "ReserveGuestDiskMixin", "moved_put", "tail_done_put"]
