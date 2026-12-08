"""_relay.py — копия сервера, присланная в чат бота шлюза: части `rst_part` по каналу слота, сборка с
контрольной суммой и пределом размера (`wire/gwchan/relay.py`), затем тот же осмотр, что у файла,
присланного в чат бота сервера. Ответ шлюзу — `rst_done`: принят или отказ кодом. Принятая копия
отложена на час, и администратору сервера уходит вопрос «восстановить или убрать» — событие
`evt_backup_copy_relayed` (слот, отпечаток; нитью каталога: свежий вопрос замещает ждущий вместе со сроком —
отложенная копия одна, и повторная присылка тоже откладывает её на час); при отказе осмотра и при идущем
восстановлении вопроса нет, шлюзу — отказ. Обрыв сессии стирает собранное: в файле ключи — обрыв значит «пришли файл снова».

Осмотр — расшифровка ключевой фразой (argon2, сотни мегабайт памяти): один на весь сервер за раз, по
слоту — не чаще раза в `RATE_S`, после отказа — пауза `PAUSE_S`; файл короче настоящей копии отвергается
до осмотра. Новая передача вытесняет недособранную — её `id` сразу получает отказ, чтобы шлюз не ждал зря.
Код отказа осмотра — полем `k` причины (о чём код), число секунд паузы — полем `n`.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final, Mapping, Sequence

from awgbot.agent.backups import _inspect
from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.wire.gwchan import relay
from awgbot.agent.wire.gwchan.kinds import Json, Kind, Message
from awgbot.agent.wire.gwchan.reasons import Reason, pack_reason
from awgbot.proto.errors import ApiError
from awgbot.proto.events import evt_backup_copy_relayed

log = logging.getLogger("awgbot.agent.backups")

RATE_S: Final = 60                         # осмотр через шлюз одного слота — не чаще
PAUSE_S: Final = 300                       # после отказа осмотра — пауза слоту
PART: Final = "rst_part"
DONE: Final = "rst_done"
ID_MAX: Final = 16
Word = tuple[Kind, Mapping[str, Json]]


def _done(tid: str, why: str = "", *, k: str = "", n: int = 0) -> Word:
    body: dict[str, Json] = {"id": tid[:ID_MAX], "ok": not why}
    if why:
        body["why"] = pack_reason("rst", Reason(why, k=k, n=n))
    return DONE, body


class Relay:
    def __init__(self, ctx: Ctx, monotonic: Callable[[], float]) -> None:
        self._ctx: Final = ctx
        self._monotonic: Final = monotonic
        self._lock: Final = threading.Lock()                   # сборки и сроки слотов
        self._asm: dict[int, tuple[str, relay.Assembly]] = {}
        self._next: dict[int, float] = {}

    def closed(self, slot: int) -> None:
        with self._lock:
            self._asm.pop(int(slot), None)

    def word(self, slot: int, msg: Message) -> Sequence[Word]:
        if msg.kind != PART:
            return ()
        body = msg.body
        tid = str(body.get("id") or "")[:ID_MAX]
        out: list[Word] = []
        with self._lock:
            got = self._asm.get(slot)
            try:
                if got is None or not got[1].same(body):
                    if got is not None and not got[1].done:
                        out.append(_done(got[0], "superseded"))  # прежнюю вытеснили: отказ сразу
                    got = (tid, relay.Assembly(body))
                    self._asm[slot] = got
                asm = got[1]
                asm.add(body)
                if not asm.done:
                    return out
                blob, name = asm.blob(), asm.name
            except relay.RelayError as e:
                self._asm.pop(slot, None)
                out.append(_done(tid, e.why))
                return out
            self._asm.pop(slot, None)
        out.append(self._take(slot, tid, blob, name))
        return out

    def _gate(self, slot: int) -> int:
        """Сколько секунд слоту ждать осмотра; 0 — можно."""
        with self._lock:
            left = int(self._next.get(slot, 0.0) - self._monotonic())
        return max(left, 0)

    def _mark(self, slot: int, refused: bool) -> None:
        with self._lock:
            self._next[slot] = self._monotonic() + (PAUSE_S if refused else RATE_S)

    def _take(self, slot: int, tid: str, blob: bytes, name: str) -> Word:
        if len(blob) < relay.MIN_BYTES:
            return _done(tid, "small")
        if self._ctx.live.running:
            return _done(tid, "closed")                         # восстановление уже идёт — осматривать незачем
        left = self._gate(slot)
        if left:
            return _done(tid, "rate", n=left)
        with self._ctx.live.inspecting:                         # один осмотр на сервер (`Live`)
            why, fp = "", ""
            try:
                fp = _inspect.inspect_locked(self._ctx, blob, name).fp
            except ApiError as e:
                why = str(e.data.get("why") or e.name)
            except Exception as e:                              # noqa: BLE001 — копия не разобрана
                log.warning("копия через шлюз слота %s не осмотрена: %s", slot, e)
                why = "unknown"
            self._mark(slot, refused=bool(why))
        log.info("канал линка: слот %s прислал копию сервера (%s байт) — %s", slot, len(blob), why or "отложена")
        if why:
            return _done(tid, "unreadable", k=why)
        self._ask(slot, fp)
        return _done(tid)

    def _ask(self, slot: int, fp: str) -> None:
        """Копия отложена — вопрос администратору сервера: восстановить или убрать (тот же, что у файла,
        присланного в чат бота сервера; ждёт один — свежий замещает прежний). Шлюз своё «принято» получает и тогда,
        когда слот уже не узнать: подпись шлюза в вопросе — пустая."""
        try:
            name = str(self._ctx.slots.get(slot).name)
        except ApiError:
            name = ""
        self._ctx.events.emit(evt_backup_copy_relayed, "", {"slot": {"id": int(slot), "name": name}, "fp": fp})


__all__ = ["PAUSE_S", "RATE_S", "Relay"]
