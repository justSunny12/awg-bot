"""rekey.py — смена ключей линка на шлюзе: приглашение, отказ, переключение, отсчёт, фиксация по
ответу сервера, поиск рабочего конфига.

Тела — в `_rekey` и `_rksearch`; здесь — исполнитель с прежними именами. Все,
кто переписывает состояние перехода (такт цикла, такт монитора, link_go, ответ
сервера, ответ человека), берут один замок `RK_LOCK`; такт его не ждёт.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from awgbot.agent.gw._kit import Rec
from awgbot.agent.gw.cfg import _rekey, _rksearch
from awgbot.agent.gw.cfg._rekey import RK_LOCK

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg


class Rekey:
    def __init__(self, cfg: "Cfg") -> None:
        self._c = cfg

    def decline_mark(self, rid: str, msg: Any = None) -> None:
        _rekey.decline_mark(self._c, rid, msg)

    # ── приглашение и ответ человека ────────────────────────────────────────
    def next_in(self, msg: Rec) -> Rec:
        with RK_LOCK:
            return _rekey.next_in(self._c, msg)

    def question(self) -> Rec | None:
        return _rekey.question(self._c)

    def mark_msg(self, chat_id: int, message_id: int) -> None:
        with RK_LOCK:
            _rekey.mark_msg(self._c, chat_id, message_id)

    def answer(self, accept: bool) -> Rec | None:
        with RK_LOCK:
            return _rekey.answer(self._c, accept)

    def cancel(self, msg: Rec) -> Rec | None:
        with RK_LOCK:
            return _rekey.cancel(self._c, msg)

    # ── переключение и ответ сервера ────────────────────────────────────────
    def go(self, msg: Rec) -> Rec:
        with RK_LOCK:
            return _rekey.go(self._c, msg)

    def apply_file(self, name: str) -> bool:
        return _rksearch.apply_file(self._c, name)

    def link_apply(self, path: str) -> tuple[bool, str]:
        return _rksearch.link_apply(self._c, path)

    def server_answered(self) -> Rec:
        with RK_LOCK:
            return _rekey.server_answered(self._c)

    # ── отсчёт и поиск ──────────────────────────────────────────────────────
    def live_is_next(self) -> bool | None:
        return _rksearch.live_is_next(self._c)

    def link_alive(self) -> bool:
        return _rksearch.link_alive(self._c)

    def link_dead(self, st: Rec, now: float) -> bool | None:
        return _rksearch.link_dead(self._c, st, now)

    def tick(self) -> Rec:
        return _rksearch.tick(self._c)

    def tick_every(self) -> int:
        return _rksearch.tick_every(self._c)

    def pending_section(self) -> list[str]:
        return _rksearch.pending_section(self._c)
