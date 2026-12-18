"""calls.py — вызов агента шлюза через сервер, сторона сервера: слово `call` слоту, ожидание слова `ret`.

Строка провода агента (запрос или пачка) уходит живой обычной сессии слота одним словом `call` с номером вызова
(16 hex), ответ — словом `ret` с тем же номером (формы — `wire/gwchan/calls.py`; сторона шлюза — `agent/gw/calls`).
Отказы — `unavailable{via: gateway, why}`, сразу, без ожидания, где это можно знать заранее:
- `no_slot` — строки слота нет;
- `line` — шлюз слота на другой линии выпусков («голая карточка»): сессии нет и не будет до обновления;
- `offline` — живой сессии нет или слово не ушло;
- `closed` — сессия кончилась, пока ждали ответа на одни чтения (их ответ шлюз шлёт обычным словом — с сессией он
  пропал), либо канал остановлен;
- `timeout` — ответа нет за срок.

Ответ на вызов с действием шлюз кладёт в очередь слов, которые обязаны дойти: действие может само рвать связь
(«Восстановить» переподнимает линк), и ответ доезжает первыми словами новой сессии. Поэтому обрыв сессии вызов с
действием не кончает — он ждёт своего срока, и ответ новой сессии того же устройства принимается.

Ответ принимается только от того устройства слота, которому ушёл вызов: ключ канала сессии ответа — тот же, что у
сессии отправки (ключ канала — из шлюзовой стороны линка, у нового устройства он другой). Ответ другого устройства и
ответ на вызов, которого уже не ждут (срок прошёл), — строка журнала и мимо.
"""
from __future__ import annotations

import logging
import secrets
import threading
from dataclasses import dataclass, field
from typing import Final, Mapping

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.channel.registry import Registry
from awgbot.agent.slots.channel.session import Sess
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.calls import RPC_MAX
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.slots")

VIA: Final = "gateway"                  # звено в отказе `unavailable{via}`


def unavailable(why: str) -> ApiError:
    return ApiError("unavailable", {"via": VIA, "why": why})


@dataclass(eq=False)
class _Wait:
    slot: int
    key: bytes                           # ключ канала сессии отправки: ответ — только от того же устройства
    sess: Sess
    act: bool
    done: threading.Event = field(default_factory=threading.Event)
    resp: str | None = None
    error: ApiError | None = None


class Calls:
    """Ждущие ответа вызовы — по номеру вызова. Один на часть канала."""

    def __init__(self, ctx: Ctx, reg: Registry) -> None:
        self._ctx: Final = ctx
        self._reg: Final = reg
        self._lock: Final = threading.Lock()
        self._waits: dict[str, _Wait] = {}
        self._stopped = False

    def call(self, slot: int, line: str, act: bool, wait_s: float) -> str:
        """Строка ответа шлюза. `act` — в строке есть действие (обрыв сессии вызов не кончает)."""
        body: dict[str, Json] = {"id": secrets.token_hex(8), "req": line}
        try:
            kinds.build("call", body)
        except kinds.WordError:
            raise ApiError("limit", {"why": "line", "max": RPC_MAX}) from None
        if self._ctx.store.rows.get(int(slot)) is None:
            raise unavailable("no_slot")
        if not _slot.usable(self._ctx, slot):
            raise unavailable("line")
        sess = self._reg.live(slot)
        if sess is None:
            raise unavailable("offline")
        cid = str(body["id"])
        wait = _Wait(slot=int(slot), key=sess.key, sess=sess, act=act)
        with self._lock:
            if self._stopped:
                raise unavailable("closed")
            self._waits[cid] = wait
        try:
            if not sess.send("call", body, self._ctx.clock.now().timestamp()):
                raise unavailable("offline")
            if not sess.alive and not act:
                raise unavailable("closed")   # сессия кончилась сразу после записи: её закрытие уже прошло мимо
            if not wait.done.wait(max(0.0, wait_s)):
                raise unavailable("timeout")
        finally:
            with self._lock:
                self._waits.pop(cid, None)
        if wait.error is not None:
            raise wait.error
        return str(wait.resp)

    def ret(self, sess: Sess, body: Mapping[str, Json]) -> None:
        """Слово `ret` сессии слота."""
        cid = str(body["id"])
        with self._lock:
            wait = self._waits.get(cid)
            if wait is not None and (wait.slot != sess.slot or wait.key != sess.key):
                log.warning("slots: слот %s прислал ответ на вызов агента, ушедший другому устройству — отброшен",
                            sess.slot)
                return
            if wait is not None:
                del self._waits[cid]
        if wait is None:
            log.info("slots: слот %s прислал ответ на вызов агента, которого уже не ждут", sess.slot)
            return
        wait.resp = str(body["resp"])
        wait.done.set()

    def closed(self, sess: Sess) -> None:
        """Сессия кончилась: вызовы одних чтений, ушедшие ею, — отказ `closed` сразу (их ответ пропал с ней)."""
        with self._lock:
            gone = [(cid, w) for cid, w in self._waits.items() if w.sess is sess and not w.act]
            for cid, _ in gone:
                del self._waits[cid]
        for _, wait in gone:
            wait.error = unavailable("closed")
            wait.done.set()

    def start(self) -> None:
        """Задача канала пошла — вызовы принимаются. Планировщик поднимает упавшую задачу в том же процессе: без
        этого шлюзы были бы на связи, а каждый вызов — `closed` до перезапуска агента."""
        with self._lock:
            self._stopped = False

    def stop(self) -> None:
        """Канал остановлен: всем ждущим — `closed`, новых вызовов нет до следующего `start`."""
        with self._lock:
            self._stopped = True
            gone = list(self._waits.values())
            self._waits.clear()
        for wait in gone:
            wait.error = unavailable("closed")
            wait.done.set()


__all__ = ["Calls", "VIA", "unavailable"]
