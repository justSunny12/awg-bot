"""ops.py — копия настроек шлюза на сервере AWG: своих резервных копий у шлюза нет.

Тела — функциями по частям (`_send` — сбор, чистота установки, отправка;
`_apply` — блок с сервера, вопрос и ответ); здесь — исполнитель с прежними
именами для прежнего слоя (ответы — прежние словари).
"""
from __future__ import annotations

from typing import Any, Final

from awgbot.agent.gw._kit import Rec
from awgbot.agent.gw.keep import _apply, _send
from awgbot.agent.gw.keep._ports import Account, Host, Ports, Svc
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter, LogEmitter

__all__ = ["Account", "Host", "Keep", "Ports", "Svc"]


class Keep:
    def __init__(self, *, clock: Clock, ports: Ports, events: Emitter | None = None) -> None:
        """`events` — очередь событий установки: настройки из копии на сервере встали
        или нет; у объекта без агента очереди нет — выпуск строкой журнала."""
        self.clock: Final = clock
        self.events: Final[Emitter] = events if events is not None else LogEmitter()
        self.p: Final = ports

    # ── сбор и отправка ─────────────────────────────────────────────────────
    def collect(self) -> Rec:
        return _send.keep_collect(self)

    def print_(self) -> str:
        return _send.keep_print(self)

    def base_note(self) -> None:
        _send.keep_base_note(self)

    def new(self) -> bool:
        return _send.keep_new(self)

    def fresh(self) -> bool:
        return _send.keep_fresh(self)

    def hello(self) -> Rec:
        return _send.keep_hello(self)

    def traffic_now(self) -> Rec | None:
        return _send.traffic_now(self)

    def block(self) -> Rec:
        return _send.keep_block(self)

    def due(self) -> bool:
        return _send.keep_due(self)

    def sent(self, block: Rec) -> None:
        _send.keep_sent(self, block)

    def acked(self, digest: str) -> None:
        _send.keep_acked(self, digest)

    def ask_drop(self) -> bool:
        return _send.keep_ask_drop(self)

    def mark_msg(self, chat_id: int, message_id: int, text: str = "") -> None:
        _send.keep_mark_msg(self, chat_id, message_id, text)

    def msg_pop(self) -> list[Any] | None:
        return _send.keep_msg_pop(self)

    # ── блок с сервера, вопрос и ответ ──────────────────────────────────────
    def traffic_apply(self, traffic: Any) -> bool:
        return _apply.keep_traffic_apply(self, traffic)

    def apply(self, items: Any) -> Rec:
        return _apply.keep_apply(self, items)

    def undo(self, conf_was: list[tuple[str, object]], fw_was: dict[str, str] | None) -> None:
        _apply.keep_undo(self, conf_was, fw_was)

    def fw_finish(self, *, throttled: bool = True) -> bool:
        return _apply.keep_fw_finish(self, throttled=throttled)

    def back_in(self, body: Rec) -> Rec:
        return _apply.keep_back_in(self, body)

    def ask(self) -> Rec:
        return _send.keep_ask(self)

    def section(self) -> str:
        return _apply.keep_section(self)

    def question(self) -> Rec | None:
        return _apply.keep_question(self)

    def answer(self, accept: bool) -> Rec:
        return _apply.keep_answer(self, accept)
