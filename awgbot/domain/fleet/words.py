"""words.py — часть пакета fleet (см. __init__): слова причин и ожиданий хода.

Модуль набора агента хранит причины кодом с данными (ход, состояние шлюза),
память процесса — почему ход стоит, тоже кодом; слова — отсюда, те же, что писал
прежний код, в момент показа: живое сообщение, раздел, карточка, уведомления,
строки журнала набора. Строка в поле причины — значение прежнего вида: её писал
выпуск до кодов, а ход набора переживает обновление самого сервера. Она
показывается как есть, а договору отдаётся кодом по тем же словам (`legacy`).
"""
from __future__ import annotations

import re
from typing import Any, get_args

from awgbot.agent.updates.fleet._common import rec_reason
from awgbot.agent.updates.model import AWAY, FETCH_FAILED, GENERATION, GUEST, HOSTING, WAITING, ArchiveWhy, Reason
from awgbot.domain.notices import fleet as notes_

NEEDS_GW = "серверу AWG нужны агенты шлюзов новее, чем в выпуске"
REVERT_NO_ANSWER = "шлюз на связи, но не ответил на откат за 30 минут"
NO_PREV = "прежней версии сервера AWG нет — откатывать некуда"

WAIT_RELEASES = "выпуски ещё не перечитаны после перезапуска"
WAIT_RECONNECT = "шлюзы прежнего процесса ещё переподключаются"

_FIXED = {
    "gw_no_answer": notes_.GW_NO_ANSWER,
    "gw_revert_no_answer": REVERT_NO_ANSWER,
    "server_step_late": notes_.SERVER_STEP_LATE,
    "server_step_not_applied": notes_.SERVER_STEP_NOT_APPLIED,
    "needs_gw": NEEDS_GW,
    "server_not_back": notes_.SERVER_NOT_BACK,
    "server_no_prev": NO_PREV,
}
_HELD = {"server_held_away": notes_.SERVER_HELD_AWAY, "server_held_guest": notes_.SERVER_HELD_GUEST}
_GUARD_MINUTES = range(2, 61)          # окно сторожа обновления — как в договоре
_STORED_MAX = 300                      # прежний ход хранил слова причины не длиннее
_ARCHIVE = frozenset(get_args(ArchiveWhy))
_CODE = re.compile(r"[a-z][a-z0-9_]*")                  # код отказа; иное — слова


def _apply_words(code: str, data: dict) -> str:
    """Ступень сервера не запустилась — словами по коду отказа применения и его
    данным: те же слова, что давал отказ прежнего пути (резерв, переезд, проверка
    архива и отказ службы хоста); сеть и прочий сбой — словами самого отказа, когда
    они сохранены рядом с кодом, иначе общими словами кода."""
    from awgbot.agent.reserve.journal.tail import C9_WAIT_REFUSED, OWN_TAIL_REFUSED
    from awgbot.agent.reserve.move.away import AWAY_REFUSED, HOSTING_REFUSED
    from awgbot.infra.updates import install
    if not _CODE.fullmatch(code):
        return code                                       # слова прежнего вызывающего — как есть
    peer = str(data.get("peer") or "")
    if code == GUEST:
        return install.GUEST_REFUSED
    if code in (AWAY, HOSTING):
        return (AWAY_REFUSED if code == AWAY else HOSTING_REFUSED).format(name=peer)
    if code == WAITING:
        tpl = OWN_TAIL_REFUSED if data.get("wait") == "tail" else C9_WAIT_REFUSED
        return tpl.format(name=peer, what="обновление")
    if code == GENERATION:
        from awgbot.agent.updates.model import Blocked
        from awgbot.domain.selfupdate.core import blocked_words
        return blocked_words(Blocked(why="migration_generation", tag=str(data.get("tag") or ""),
                                     generation=int(data.get("generation") or 0),
                                     release_generation=int(data.get("release_generation") or 0)))
    # сеть и сбой вне договора: код один на все случаи — показываются слова самого отказа,
    # если шаг их сохранил рядом с кодом (`said`), иначе общие слова кода
    if code == FETCH_FAILED:
        return str(data.get("said") or "") or notes_.SERVER_APPLY_FETCH_FAILED
    if code == "internal":
        return str(data.get("said") or "") or notes_.SERVER_APPLY_INTERNAL
    if code == "invalid":                                 # аргумент не по договору — его словами
        return install.arg_words(str(data.get("detail") or ""))
    if code in _ARCHIVE:                                   # архив не принят службой хоста — её код проверки
        return install.remote_words("denied", {"why": code, **data})
    return install.remote_words(code, data)               # прочий отказ службы хоста — его именем и данными


class Words:
    def reason(self, reason: Reason) -> str:
        """Слова причины по коду; у отказа ступени сервера — по коду без данных."""
        if reason.why in _FIXED:
            return _FIXED[reason.why]
        if reason.why == "server_silent":
            return notes_.server_silent(reason.minutes)
        if reason.why in _HELD:
            return _HELD[reason.why].format(name=reason.peer)
        if reason.why == "server_apply_failed":
            return _apply_words(reason.detail, {})
        return reason.detail                              # слова шлюза — как есть

    def stored(self, value: Any) -> str:
        """Слова хранимой причины: код с данными — словами; строка прежнего вида —
        как есть; нет — пусто. В одну строку и не длиннее, как их хранил ход."""
        if not isinstance(value, dict):
            return str(value or "")
        reason = rec_reason(value)
        if reason is None:
            return ""
        if reason.why == "server_apply_failed":
            data = value.get("data")
            text = _apply_words(reason.detail, data if isinstance(data, dict) else {})
        else:
            text = self.reason(reason)
        return " ".join(text.split())[:_STORED_MAX]

    def legacy(self, text: str, main: bool) -> Reason | None:
        """Причина по строке прежнего вида в поле хода (`main` — не удался сервер
        AWG) — тем же переводом слов в код; пусто — `None`."""
        return self.reason_of(text, main)

    def reason_of(self, text: str, main: bool) -> Reason | None:
        """Код по словам, которыми причину писал прежний выпуск; пусто — `None`."""
        if not text:
            return None
        for why, words in _FIXED.items():
            if text == words:
                return Reason(why=why)
        for minutes in _GUARD_MINUTES:
            if text == notes_.server_silent(minutes):
                return Reason(why="server_silent", minutes=minutes)
        for why, tpl in _HELD.items():
            head, _, tail = tpl.partition("{name}")
            if text.startswith(head) and text.endswith(tail) and len(text) >= len(head) + len(tail):
                return Reason(why=why, peer=text[len(head):len(text) - len(tail)])
        return Reason(why="server_apply_failed" if main else "gateway", detail=text[:300])

    def wait(self, why: Any) -> str:
        """Почему ход стоит — словами по коду ожидания (`releases`, `reconnect`,
        `outside` с именем шлюза и целью его команды); пусто — не стоит."""
        rec = why if isinstance(why, dict) else {}
        kind = str(rec.get("why") or "")
        if kind == "releases":
            return WAIT_RELEASES
        if kind == "reconnect":
            return WAIT_RECONNECT
        if kind == "outside":
            name, target = rec.get("name") or "", rec.get("target") or "?"
            return f"«{name}» выполняет команду вне хода (до {target}) — ждём её итога"
        return ""
