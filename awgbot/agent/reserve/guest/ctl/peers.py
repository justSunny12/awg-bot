"""peers.py — прокси второй стороны локального канала: методы её протокола, каждый вызов — одно слово.

Слово несёт все аргументы подписи поимённо, умолчания — тоже: приёмник сверяет их с той же подписью. Ответа у слова
нет; нет связи — `ConnectionError` у зовущего.
"""
from __future__ import annotations

from typing import Final, Sequence

from awgbot.agent.reserve.guest.ctl.ends import Wire
from awgbot.agent.reserve.guest.ctl.model import GuestJrn, HostedState, WebhookState
from awgbot.agent.wire.pair.words import Word
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.proto.types import Addr4, Moment, SysText


class ToHost:
    """Исполняет `api.HostSide` у гостя: что гостевой экземпляр говорит боту резерва."""

    def __init__(self, wire: Wire) -> None:
        self._w: Final = wire

    def hello(self, online: int, jrn: GuestJrn | None, hook_foreign: bool) -> None:
        self._w.say("hello", {"online": online, "jrn": jrn, "hook_foreign": hook_foreign})

    def online(self, n: int, jrn: GuestJrn | None) -> None:
        self._w.say("online", {"n": n, "jrn": jrn})

    def tg_taken(self) -> None:
        self._w.say("tg_taken", {})

    def back_req(self) -> None:
        self._w.say("back_req", {})

    def replica(self, blob: bytes) -> None:
        self._w.say("replica", {"blob": blob})

    def blocks(self, addrs: Sequence[Addr4]) -> None:
        self._w.say("blocks", {"addrs": tuple(addrs)})

    def webhook(self, state: WebhookState, since: Moment | None, error: SysText) -> None:
        self._w.say("webhook", {"state": state, "since": since, "error": error})

    def jro(self, e: int, at: Moment | None, *, rearm: bool = False, superseded: int = 0) -> None:
        self._w.say("jro", {"e": e, "at": at, "rearm": rearm, "superseded": superseded})

    def qcount(self, y: int, v: int, t: int) -> None:
        self._w.say("qcount", {"y": y, "v": v, "t": t})

    def jrn(self, word: Word) -> None:
        self._w.say("jrn", {"word": word})

    def bye(self) -> None:
        self._w.say("bye", {})


class ToGuest:
    """Исполняет `api.GuestSide` у бота резерва: что он говорит гостевому экземпляру."""

    def __init__(self, wire: Wire) -> None:
        self._w: Final = wire

    def state(self, s: HostedState) -> None:
        self._w.say("state", {"s": s})

    def tg(self, go: bool, foreign: bool) -> None:
        self._w.say("tg", {"go": go, "foreign": foreign})

    def take_tg(self) -> None:
        self._w.say("take_tg", {})

    def tg_retake(self) -> None:
        self._w.say("tg_retake", {})

    def blocks(self, addrs: Sequence[Addr4]) -> None:
        self._w.say("blocks", {"addrs": tuple(addrs)})

    def quorum(self, l: str, members: Sequence[str], timing: TimingDigits, port: int,  # noqa: E741
               active: bool) -> None:
        self._w.say("quorum", {"l": l, "members": tuple(members), "timing": timing, "port": port, "active": active})

    def takeover(self, rearm: bool = False) -> None:
        self._w.say("takeover", {"rearm": rearm})

    def jrn(self, word: Word) -> None:
        self._w.say("jrn", {"word": word})

    def stop(self) -> None:
        self._w.say("stop", {})


__all__ = ["ToGuest", "ToHost"]
