"""part.py — часть канала `gw.calls`: слово `call` → исполнение в своей доле потоков → слово `ret`.

Обработчик слова только ставит вызов в свою долю потоков и сразу возвращается: слова сессии разбирает один
обработчик по порядку (`gw/channel/session.py`), и длинное действие, исполняемое в нём, держало бы документ, ключи
и все прочие слова сервера, пока не кончится.

Ответ на действие — в очередь слов, которые обязаны дойти (`gw.channel.queue`): действие может само рвать связь
(«Восстановить» переподнимает линк), и ответ доезжает первыми словами новой сессии; сервер по своему сроку ответит
«ответа нет», а повтор тем же ключом получит прежний исход. Ответ на чтение — обычным словом: пропала сессия —
пропал и ответ, сервер спросит снова.

Вызовы принимаются только в обычной сессии: её открытие часть видит по `opened`, сессия сопряжения его не зовёт.
В сессии сопряжения вызов отброшен строкой журнала (ответа нет: слово `ret` в такой сессии не уходит).
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Final, Mapping

from awgbot.agent.gw.calls import run
from awgbot.agent.gw.calls.model import CLASS, NAME, QUEUE, SHARE
from awgbot.agent.gw.channel import api as channel_api, needs as channel_needs
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.wiring import Halt, Plug
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.gw.calls")

# диспетчера ещё или уже нет (провод агента не поднят или снят): тот же отказ, что у остановки процесса
_CLOSING: Final = ApiError("unavailable", {"why": "closing"})
_BUSY: Final = ApiError("busy", {"retry": True, "why": "executor"})


class Part:
    """Исполнение порта `gw.channel.Part`. `seat` — место диспетчера провода агента (ставит `agent/serve.py`);
    `halt` — остановка процесса: пул закрывается, исполняемое доходит до конца, ждущее снимается;
    `share` — потоков исполнения, `queue` — во сколько раз ждущих может быть больше."""

    def __init__(self, *, channel: channel_api.Api, identity: identity_api.Api, seat: Plug[Dispatcher | None],
                 halt: Halt, share: int = SHARE, queue: int = QUEUE) -> None:
        self._channel: Final = channel
        self._identity: Final = identity
        self._seat: Final = seat
        self._limit: Final = share * (1 + queue)       # исполняемые и ждущие
        self._pool: Final = ThreadPoolExecutor(max_workers=share, thread_name_prefix="gw-calls")
        # потоки пула — не демоны и простаивают до закрытия: незакрытый пул держал бы остановку процесса до её предела
        halt.on(lambda: self._pool.shutdown(wait=False, cancel_futures=True))
        self._lock: Final = threading.Lock()
        self._pending = 0
        self._live = False
        # одно «соединение» на все вызовы: класс задаёт часть, привета по каналу нет
        self._session: Final = Session(CLASS)
        self._session.part = CLASS
        self._session.greeted = True

    def name(self) -> str:
        return NAME

    def hello(self) -> Mapping[HelloPart, Json]:
        return {}

    def words(self) -> Mapping[Kind, channel_needs.Handler]:
        return {"call": self._call}

    def opened(self, server: Server) -> None:
        with self._lock:
            self._live = True

    def closed(self) -> None:
        with self._lock:
            self._live = False

    def port(self) -> Port | None:
        return None

    def _call(self, body: Body) -> None:
        cid, line = str(body["id"]), str(body["req"])
        with self._lock:
            live, room = self._live, self._pending < self._limit
            if live and room:
                self._pending += 1
        if not live:
            log.info("канал линка: вызов агента вне обычной сессии — не исполняю")
            return
        if not room:
            log.warning("канал линка: вызовов агента ждёт больше %d — отказ", self._limit)
            self._reply(cid, run.refuse_all(line, _BUSY), act=False)
            return
        try:
            self._pool.submit(self._run, cid, line)
        except RuntimeError:                             # пул закрыт: процесс останавливается
            self._done()
            self._reply(cid, run.refuse_all(line, _CLOSING), act=False)

    def _run(self, cid: str, line: str) -> None:
        try:
            disp = self._seat.get()
            if disp is None:
                done = run.Done(run.refuse_all(line, _CLOSING), False)
            else:
                done = run.execute(disp, self._session, self._identity, line)
        except Exception:                                # noqa: BLE001 — сбой одного вызова не роняет долю потоков
            log.exception("канал линка: вызов агента не исполнен")
            done = run.Done(run.refuse_all(line, ApiError("internal", {})), False)
        finally:
            self._done()
        try:
            self._reply(cid, done.text, done.act)
        except Exception as e:                           # noqa: BLE001 — ответ не ушёл: сервер ответит «ответа нет»
            log.warning("канал линка: ответ на вызов агента не отправлен: %s", e)

    def _done(self) -> None:
        with self._lock:
            self._pending -= 1

    def _reply(self, cid: str, text: str | None, act: bool) -> None:
        if text is None:
            return
        body: dict[str, Json] = {"id": cid, "resp": text}
        if act:
            self._channel.queue("ret", body)
        else:
            self._channel.send("ret", body)


def seat() -> Plug[Dispatcher | None]:
    """Пустое место диспетчера провода агента: собранный диспетчер ставит туда `agent/serve.py::dispatcher` уже после
    сборки роли; вызов, пришедший раньше, получает отказ `unavailable{why: closing}`."""
    return Plug(None)


__all__ = ["Part", "seat"]
