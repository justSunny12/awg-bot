"""cfg — документ конфигурации шлюза на стороне сервера: желаемое по разделам, поколение, доставка по отпечаткам,
ответ шлюза, расхождение настроек обвязки, порт канала.

Часть модуля (`_ports.CfgPart` и `_ports.Words` слова `cfg_ack`) — `Part(ctx)`. Устройство:
- `desired.py` — желаемое слота: разделы, отпечатки, причины «не собрано»;
- `doc.py` — поколение и отпечаток (`settle`), что расходится и уедет (`due`), чтение `Cfg`, аплинк окна переезда;
- `ack.py` — ответ шлюза и события о нём;
- `drift.py` — расхождение по снимку; `chport.py` — порт канала.

Доставка: документ уходит живой обычной сессии пригодного слота по расхождению отпечатков снимка с желаемым — один
раз за сессию на отпечаток документа (память части: что ушло этой сессии); новая сессия, полный снимок или снимок
с новыми отпечатками стоящего и временный отказ шлюза («повтори») снимают отметку. Шлюз применил раздел `env` —
фиды, записи соседей и свои списки будятся заново (`GwPart.resend(slot)`), один раз на отпечаток
документа: VPN-транзит мог включиться этим документом. Слоту чужой линии документ не собирается и не уходит.
Пока идёт замена устройства, не уходит тоже: у линка ключи новой команды, а живая сессия — ещё прежнего шлюза, и он
отверг бы их как чужие; новому шлюзу документ уйдёт его первой обычной сессией, прежнему после отмены — тактом.
"""
from __future__ import annotations

import functools
import logging
import threading
from typing import Callable, Final, Mapping, Sequence

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out
from awgbot.agent.slots.cfg import ack, chport, desired, doc, drift
from awgbot.agent.slots.model import CHANNEL_PORT, TEMP_ALERT_C, Cfg, ChannelPorts, Drift, OldUplink, SlotId
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.slots")

KINDS: Final = frozenset({"cfg_ack"})


class Part:
    """`_ports.CfgPart`, `_ports.Words`."""

    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._lock: Final = threading.Lock()
        self._live: set[int] = set()                     # слоты с живой обычной сессией
        self._sent: dict[int, str] = {}                  # слот → отпечаток документа, ушедшего этой сессии
        self._env: dict[int, str] = {}                   # слот → документ, чей `env` уже будил доставки

    # ── чтения ───────────────────────────────────────────────────────────────
    def cfg(self, slot: SlotId) -> Cfg:
        c = self._ctx
        with c.store.snapshot():
            return doc.read(c, _slot.row_of(c, slot))

    def drift(self, slot: SlotId) -> Drift:
        c = self._ctx
        with c.store.snapshot():
            return drift.read(c, _slot.row_of(c, slot))

    def channel_ports(self) -> ChannelPorts:
        return chport.ports(self._ctx)

    def old_uplink(self) -> list[OldUplink]:
        return doc.old_uplink(self._ctx)

    # ── пересчёт и доставка ──────────────────────────────────────────────────
    def _rows(self, slot: SlotId | None) -> list[SlotRow]:
        c = self._ctx
        rows = c.store.rows.all() if slot is None else [_slot.row_of(c, slot)]
        return [r for r in rows if _slot.usable(c, r.id)]

    def settle(self, slot: SlotId | None) -> None:
        if slot is None:
            self._step("порт канала", lambda: chport.tick(self._ctx))
        for row in self._rows(slot):
            self._step(f"документ слота {row.id}", functools.partial(doc.settle, self._ctx, row))

    def deliver(self, slot: SlotId | None) -> None:
        with self._lock:
            live = set(self._live)
        for row in self._rows(slot):
            if row.id in live:
                self._step(f"доставка документа слоту {row.id}", functools.partial(self._deliver, row))

    def _deliver(self, row: SlotRow, settled: tuple[desired.Want, int] | None = None) -> None:
        if _slot.replacing(self._ctx, row.id):
            return
        body = doc.due(self._ctx, row, settled)
        if body is None:
            return
        digest = str(body.get("hash") or "")
        with self._lock:
            if row.id not in self._live or self._sent.get(row.id) == digest:
                return
            self._sent[row.id] = digest                   # отметка ДО отправки: такт и снимок не шлют дважды
        log.info("slots: слоту %s уходит документ конфигурации №%s", row.id, body.get("gen"))
        if not self._ctx.parts.channel.send(SlotId(row.id), "cfg", body):
            with self._lock:
                if self._sent.get(row.id) == digest:
                    self._sent.pop(row.id, None)

    def settle_deliver(self, slot: SlotId | None) -> None:
        if slot is None:
            self._step("порт канала", lambda: chport.tick(self._ctx))
        self._settle_deliver(slot)

    def deliver_tick(self) -> Moment | None:
        c = self._ctx
        self._step("порт канала", lambda: chport.tick(c))
        self._step("подстановки адреса сервера", lambda: c.parts.gw.srv_ep_reset())
        self._settle_deliver(None)
        return None

    def _settle_deliver(self, slot: SlotId | None) -> None:
        """Пересчёт пригодных слотов (`None` — всех) и доставка живым одним ходом: желаемое слота собирается раз
        (шлюзовая сторона линка — секрет у службы хоста — читается раз на слот за ход), доставка берёт уже
        пересчитанное."""
        with self._lock:
            live = set(self._live)
        for row in self._rows(slot):
            self._step(f"документ слота {row.id}", functools.partial(self._settle_one, row, row.id in live))

    def _settle_one(self, row: SlotRow, live: bool) -> None:
        settled = doc.settle(self._ctx, row)
        if live:
            self._step(f"доставка документа слоту {row.id}", functools.partial(self._deliver, row, settled))

    def drift_tick(self) -> None:
        with self._lock:
            live = set(self._live)
        drift.tick(self._ctx, live)

    def snapped(self, slot: SlotId, moved: bool) -> None:
        if moved:
            with self._lock:
                self._sent.pop(int(slot), None)
        self.deliver(slot)

    def reacts(self) -> Mapping[str, Callable[[], None]]:
        # порог температуры шлюзов едет в разделе наблюдения: смена — пересчёт и доставка сразу (прочие ключи раздела
        # — чужие: их запись будит такт доставки, `jobs.DELIVER_WAKE`)
        return {CHANNEL_PORT.key: self._port_moved, TEMP_ALERT_C.key: lambda: self._settle_deliver(None)}

    def _port_moved(self) -> None:
        """Порт канала сменили: прежний остаётся в слушателях, новый уходит шлюзам в разделе `env`."""
        chport.tick(self._ctx)
        self._settle_deliver(None)

    def _step(self, what: str, fn: Callable[[], object]) -> None:
        try:
            fn()
        except Exception as e:                            # noqa: BLE001 — один слот не роняет прочие
            log.warning("slots: %s: %s", what, e)

    # ── слова канала ─────────────────────────────────────────────────────────
    def words(self) -> "Part":
        return self

    def kinds(self) -> frozenset[str]:
        return KINDS

    def opened(self, slot: SlotId, hello: Message) -> Sequence[Out]:
        with self._lock:
            self._live.add(int(slot))
            self._sent.pop(int(slot), None)
            self._env.pop(int(slot), None)
        return ()

    def word(self, slot: SlotId, msg: Message) -> Sequence[Out]:
        if msg.kind != "cfg_ack":
            return ()
        row = self._ctx.store.rows.get(int(slot))
        if row is None:
            return ()
        got = ack.take(self._ctx, row, msg.body)
        again = False
        with self._lock:
            if got.retry:
                self._sent.pop(int(slot), None)           # тот же документ уйдёт снова по следующей сверке
            if got.env and self._env.get(int(slot)) != got.hash:
                self._env[int(slot)] = got.hash
                again = True
        if again:
            # VPN-транзит мог включиться этим документом: фиды, отправленные раньше, шлюз отверг
            self._step(f"доставки слоту {slot} после env", lambda: self._ctx.parts.gw.resend(slot))
        return ()

    def closed(self, slot: SlotId) -> None:
        with self._lock:
            self._live.discard(int(slot))
            self._sent.pop(int(slot), None)
            self._env.pop(int(slot), None)


__all__ = ["KINDS", "Part"]
