"""Стенд модуля `gw.notes`: настоящая очередь событий шлюза (`notify.eventq` над `kernel.events`, стенд
`tests5/service/notify/_make.queue_stand` в роли шлюза), подставной канал и свои часы срока повтора.

Часть — по докстроке `gw/notes/part.py`: `Part(eventq=…, channel=…, clock=…, halt=…, monotonic=…, jitter=…)`
(так её строит сборка шлюза). Канал — запись `send` (тело собирается по словарю, как у настоящего канала; сессии нет —
`False`). Ответ сервера идёт в часть через разбор слова (`kinds.parse("server", …)`), как его отдаёт канал.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from awgbot.agent.gw.notes.part import Part
from awgbot.agent.kernel.events import Ack
from awgbot.agent.wire.gwchan import kinds
from awgbot.proto import events_load
from awgbot.proto.eventq import To
from tests5.service.notify import _make as q_make

SWITCHED = "evt_gateway_link_keys_switched"      # gw.rekey: несрочное, без полей, сутки
ROLLED = "evt_softwareUpdate_rolled_back"        # updates: действие владельца и по доставке, и по «не доставить»
TOLD = "updates.rolled_told"
WAIT_S = 10.0


@dataclass
class Channel:
    online: bool = True
    sent: list[dict[str, Any]] = field(default_factory=list)
    went: threading.Event = field(default_factory=threading.Event)     # ушло слово

    def send(self, kind: str, body: Any) -> bool:
        assert kind == "note"
        built = kinds.build(kind, body)
        if not self.online:
            return False
        self.sent.append(built)
        self.went.set()
        return True

    def ns(self) -> list[int]:
        return [b["n"] for b in self.sent]


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class Spy:
    """Договор `notify.eventq` стенда с записью исходов, которые назвал модуль."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.acks: list[tuple[str, tuple[int, ...], str]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def ack(self, channel: str, seqs: list[int], outcome: str = "delivered") -> int:
        self.acks.append((channel, tuple(seqs), outcome))
        return self._inner.ack(channel, seqs, outcome)


class Stand:
    def __init__(self, tmp_path: Path) -> None:
        self.q = q_make.queue_stand(tmp_path, role="gateway")
        self.q.act_as(None)
        self.ran: list[int] = []                               # строки, по которым исполнено действие владельца
        self.q.queue.on_ack(TOLD, Ack(lambda row: self.ran.append(row.seq)))
        self.eventq = Spy(self.q.api)
        self.channel = Channel()
        self.mono = Clock()
        self.halt = self.q.base.halt
        self.part = Part(eventq=self.eventq, channel=self.channel, clock=self.q.clock.clock,  # type: ignore[arg-type]
                         halt=self.halt, monotonic=self.mono, jitter=lambda a, b: a)
        self.pump = self.part._pump

    def emit(self, kind: str = SWITCHED, variant: str = "", fields: Any = None, **kw: Any) -> int:
        fields = events_load.catalog()[kind].sample(variant) if fields is None else fields
        (seq,) = self.q.emit(kind, variant, fields, **kw)
        return seq

    def open(self) -> None:
        self.part.opened(None)                                  # type: ignore[arg-type]

    def answer(self, n: int, at: str | None = None, *, ok: bool = True, why: str | None = None) -> None:
        if at is None:
            at = next(b["at"] for b in self.channel.sent if b["n"] == n)
        raw: dict[str, Any] = {"t": "note_ack", "n": n, "at": at, "ok": ok}
        if why is not None:
            raw["why"] = why
        self.part.words()["note_ack"](kinds.parse("server", raw).body)

    def state(self, seq: int) -> tuple[str, str]:
        row = self.q.queue._outbox.get(seq)
        return row.state, row.acked_by

    def close(self) -> None:
        self.halt.set()
        thread = self.part._thread
        if thread is not None:
            thread.join(timeout=WAIT_S)
        self.q.kernel.close()


__all__ = ["Channel", "ROLLED", "SWITCHED", "Stand", "TOLD", "To", "WAIT_S"]
