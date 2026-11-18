"""api.py — внутренний договор локального канала бот резерва ↔ гостевой экземпляр: две стороны типами.

Канал — класс клиента `guest` у слушателя агента хоста (подпись не нужна: локальный сокет, права файла); перечень
операций гостю закрыт этими двумя протоколами — у сборки гостя модулей, чьи действия ему запрещены, просто нет.
Не договор диспетчера: операций `Api` у канала нет.
"""
from __future__ import annotations

from typing import Protocol, Sequence

from awgbot.agent.reserve.guest.ctl.model import GuestJrn, HostedState, WebhookState
from awgbot.agent.wire.pair.words import Word
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.proto.types import Addr4, Moment, SysText


class HostSide(Protocol):
    """Что гостевой экземпляр говорит боту резерва."""

    def hello(self, online: int, jrn: GuestJrn | None, hook_foreign: bool) -> None: ...

    def online(self, n: int, jrn: GuestJrn | None) -> None: ...

    def tg_taken(self) -> None:
        """Вебхук поставлен; повторяется до подтверждения."""

    def back_req(self) -> None: ...

    def replica(self, blob: bytes) -> None: ...

    def blocks(self, addrs: Sequence[Addr4]) -> None: ...

    def webhook(self, state: WebhookState, since: Moment | None, error: SysText) -> None: ...

    def jro(self, e: int, at: Moment | None, *, rearm: bool = False, superseded: int = 0) -> None:
        """Гость уступил эпоху основе и не пишет (`e` — под какой эпохой) или снова пишет (`e = 0`); ответ на
        `takeover` (`rearm` — после «✍️ Вернуть запись гостю», `superseded` — правок хвоста заменено)."""

    def qcount(self, y: int, v: int, t: int) -> None: ...

    def jrn(self, word: Word) -> None:
        """Слова журнала: `jev`, `jcnt`, `jneed`, `jtail`, `jtail_ok`, `released`."""

    def bye(self) -> None: ...


class GuestSide(Protocol):
    """Что бот резерва говорит гостевому экземпляру."""

    def state(self, s: HostedState) -> None: ...

    def tg(self, go: bool, foreign: bool) -> None: ...

    def take_tg(self) -> None: ...

    def tg_retake(self) -> None: ...

    def blocks(self, addrs: Sequence[Addr4]) -> None: ...

    def quorum(self, l: str, members: Sequence[str], timing: TimingDigits, port: int) -> None: ...

    def takeover(self, rearm: bool = False) -> None: ...

    def jrn(self, word: Word) -> None:
        """Слова журнала: `jev`, `jcnt`, `jack`, `jneed`, `jstale`, `jcack`, `jtail`, `jtail_ok`, `released`."""

    def stop(self) -> None: ...


__all__ = ["GuestSide", "HostSide"]
