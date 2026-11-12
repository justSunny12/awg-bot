"""words.py — часть пакета fleet (см. __init__): слова, которыми набор записывает
причины и ожидания хода.

Ход и состояние шлюза хранят причину текстом (её показывают живое сообщение и
карточка, пишет журнал), память процесса — причину ожидания хода тем же текстом,
что в журнале. Модуль набора агента слов не знает: он называет код, слова — отсюда,
те же, что писал прежний код; обратно — код по записанным словам (для ответов
договора). Слова отката шлюза и сервера без прежней версии пишут откат и шаг
сервера (rollback.py, server.py) — здесь их копия только для узнавания.
"""
from __future__ import annotations

from awgbot.agent.updates.model import Reason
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


class Words:
    def reason(self, reason: Reason) -> str:
        if reason.why in _FIXED:
            return _FIXED[reason.why]
        if reason.why == "server_silent":
            return notes_.server_silent(reason.minutes)
        if reason.why in _HELD:
            return _HELD[reason.why].format(name=reason.peer)
        return reason.detail                              # слова шлюза или отказ ступени сервера — как есть

    def reason_of(self, text: str, main: bool) -> Reason | None:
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

    def wait(self, why: str, name: str = "", target: str = "") -> str:
        if why == "releases":
            return WAIT_RELEASES
        if why == "reconnect":
            return WAIT_RECONNECT
        if why == "outside":
            return f"«{name}» выполняет команду вне хода (до {target or '?'}) — ждём её итога"
        return ""
