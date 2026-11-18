"""ops.py — исполнение договора модуля channels.telegram: механизмы канала Telegram установки.

Тела — по смыслу: передача канала руками интерфейса (`_handover`), адаптер установки
(`_adapter`), часть интерфейса, ждущая бота (`_ui`), сети Telegram (`_pool`, `_learn`). Здесь —
договор целиком и желаемое Telegram: последнее названное лежит в состоянии модуля; изменилось —
сигнал интерфейсам `sig_telegram_want_changed`, бот перечитывает `want()`. До первого `want_put` —
`off`: бот без названного желаемого не опрашивает (два опроса одним токеном — чередующиеся 409).
Слово интерфейса об опросе модуль не толкует и не хранит — передаёт паре.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.channels.telegram._adapter import Adapters
from awgbot.agent.channels.telegram._handover import Handover
from awgbot.agent.channels.telegram._pool import Pools
from awgbot.agent.channels.telegram._ui import Parts
from awgbot.agent.channels.telegram.api import Pair
from awgbot.agent.channels.telegram.model import (Adapter, BotIdentity, Epoch, Handed, Mode, Networks, PeerRef,
                                                  PollWhy, PollWord, Pool, Print, Ready, Taken, Token, UiLoaded,
                                                  UiPart, UiScope, Verdict, Want)
from awgbot.agent.channels.telegram.store import WANT, Store
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.sched import JobError, Timer
from awgbot.agent.kernel.wiring import Bind
from awgbot.proto.events import sig_telegram_want_changed
from awgbot.proto.types import Fd, Net4

log = logging.getLogger("awgbot.agent.telegram")

POOL_JOB: Final = "channels.telegram.pool"
_MODES: Final[dict[str, Mode]] = {"poll": "poll", "webhook": "webhook", "off": "off"}


class Telegram:
    def __init__(self, *, handover: Handover, adapters: Adapters, parts: Parts, pools: Pools, store: Store,
                 events: Emitter, pair: Bind[Pair], timer: Timer) -> None:
        self._handover: Final = handover
        self._adapters: Final = adapters
        self._parts: Final = parts
        self._pools: Final = pools
        self._store: Final = store
        self._events: Final = events
        self._pair: Final = pair
        self._timer: Final = timer

    # ── чей канал и его передача ─────────────────────────────────────────────

    def check(self) -> Verdict:
        return self._handover.check()

    def prepare(self, peer: PeerRef) -> Ready:
        return self._handover.prepare(peer)

    def hand(self, epoch: Epoch) -> Handed:
        return self._handover.hand(epoch)

    def take(self, epoch: Epoch, forced: bool, step: str = "", tell_at: int = 0) -> Taken:
        return self._handover.take(epoch, forced, step, tell_at)

    # ── желаемое Telegram ────────────────────────────────────────────────────

    def want(self) -> Want:
        got = self._store.get(WANT)
        mode = _MODES.get(str(got.get("mode") or ""), "off")
        pool = got.get("pool")
        return Want(mode=mode, url=str(got.get("url") or "")[:256],
                    pool=tuple(Net4(str(p)) for p in pool)[:320] if isinstance(pool, list) else ())

    def want_put(self, want: Want) -> None:
        if self._store.put(WANT, {"mode": want.mode, "url": want.url, "pool": list(want.pool)}):
            log.info("желаемое Telegram: %s", want.mode)
            self._events.signal(sig_telegram_want_changed)

    def poll_said(self, word: PollWord, why: PollWhy = "", url: str = "") -> None:
        self._pair.get().poll_said(word, why, url)

    # ── адаптер ──────────────────────────────────────────────────────────────

    def adapter_up(self) -> None:
        self._adapters.adapter_up()

    def adapter(self) -> Adapter:
        return self._adapters.adapter()

    def probe(self, token: Token) -> BotIdentity:
        return self._adapters.probe(token)

    def adapter_put(self, token: Token) -> Adapter:
        return self._adapters.adapter_put(token)

    def adapter_off(self) -> bool:
        return self._adapters.adapter_off()

    # ── часть интерфейса ─────────────────────────────────────────────────────

    def ui_pending(self) -> UiPart | None:
        return self._parts.pending()

    def ui_take(self, print: Print) -> Fd:
        return self._parts.take(print)

    def ui_taken(self, print: Print, loaded: UiLoaded) -> None:
        self._parts.taken(print, loaded)

    def ui_put(self, scope: UiScope, part: Fd) -> UiPart:
        return self._parts.put(scope, part)

    def ui_export(self, scope: UiScope) -> Fd:
        return self._parts.export(scope, self._adapters.adapter().on)

    # ── сети Telegram ────────────────────────────────────────────────────────

    def networks(self) -> Networks:
        return self._pools.networks()

    def pool(self) -> Pool:
        return self._pools.pool()

    def pool_refresh(self) -> None:
        self._pools.refresh()
        try:
            self._timer.wake(POOL_JOB)
        except JobError:
            pass                                          # такта в роли нет: обновится при паре


__all__ = ["POOL_JOB", "Telegram"]
