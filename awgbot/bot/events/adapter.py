"""adapter.py — интерфейс Telegram забирает события из очереди агента и доставляет их.

Такт: забрать ждущие события (`events.pull`), каждое — отправить адресату и
назвать очереди исход (`events.ack`). Адреса адресата — привязки Telegram
участника: у события роли без участника — держатели роли сейчас (администратор —
все его аккаунты; администратор второго сервера — аккаунты, открывшие этот бот).
Текст — шаблон тройки (`render`), ссылки-метки — адресами интерфейса; шаблона
нет или событие не сошлось с каталогом — запасная строка с именем события.
Звук — по срочности: срочное звучит и в тихие часы, обычное — по тихим часам,
«без звука» — без звука. Отправляет прежний уведомитель: темп пачки, пауза
флуд-контроля и отложенный повтор — его.

Исход события — по всем адресам: дошло хоть по одному — «доставлено»; не дошло
нигде и хоть раз молчала сеть — «канал не ответил» (событие ждёт, письмо о нём
решает очередь); иначе — «не доставить». Пока исход не известен (отложенный
повтор), событие повторно не берётся. Подтверждение, которое очередь не приняла
(отказало действие «после доставки»), повторяется следующим тактом без второй
отправки.

Работает в процессе агента: договор тот же, каким интерфейс будет ходить к
агенту по проводу.
"""
from __future__ import annotations

import asyncio
import logging
import re
import threading
from datetime import tzinfo
from typing import Callable

from awgbot.bot import notifier
from awgbot.bot.events import markup
from awgbot.common import config
from awgbot.proto.eventq import DELIVERED, FAILED_NETWORK, FAILED_OTHER, Event
from awgbot.render import events as render

log = logging.getLogger("awgbot.events.telegram")

CHANNEL = "telegram"
BATCH = 50                       # событий за такт
IDLE_S = 15.0                    # такт без повода: повтор не дошедшего и подтверждений

Href = Callable[[str, int], "str | None"]
_ACCOUNT = re.compile(r"[0-9]{1,19}")            # номер аккаунта Telegram в привязке


class _Tally:
    """Исходы отправки одного события по его адресам."""

    def __init__(self, left: int) -> None:
        self.left = left
        self.delivered = False
        self.network = False
        self.dup = False
        self.lock = threading.Lock()

    def note(self, why: str) -> bool:
        """Записать исход одного адреса; ответ — известны ли все."""
        with self.lock:
            self.left -= 1
            if why == "delivered":
                self.delivered = True
            elif why == "network":
                self.network = True
            elif why == "dup":
                self.dup = True
            return self.left <= 0

    def outcome(self) -> str | None:
        """Исход события; `None` — назвать нечего: тот же текст адресату ещё ждёт своего повтора."""
        if self.delivered:
            return DELIVERED
        if self.dup:
            return None
        return FAILED_NETWORK if self.network else FAILED_OTHER


class Adapter:
    def __init__(self, bot, services, *, tz: Callable[[], tzinfo], href: Href | None = None) -> None:
        self._bot = bot
        self._services = services
        self._tz = tz
        self._href: Href = href if href is not None else (lambda kind, ident: None)
        self._inflight: set[int] = set()              # отправлено, исход ещё не известен
        self._unacked: dict[int, str] = {}            # исход известен, очередь его ещё не приняла
        self._wake = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None

    # ── такт ─────────────────────────────────────────────────────────────────

    def wake(self) -> None:
        """Повод для такта (выпущено событие): можно звать из любой нити."""
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(self._wake.set)

    async def run(self) -> None:
        """Такты до отмены задачи: по поводу или раз в `IDLE_S`."""
        self._loop = asyncio.get_running_loop()
        while True:
            try:
                await self.tick()
            except Exception as e:                    # noqa: BLE001 — такт не роняет доставку следующих
                log.warning("доставка событий: %s", e)
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), IDLE_S)
            except asyncio.TimeoutError:
                pass

    async def tick(self) -> int:
        """Один проход: повторить непринятые подтверждения, забрать ждущие, отправить. Ответ —
        сколько событий взято в отправку."""
        events = self._services.agent.events
        for seq, outcome in list(self._unacked.items()):
            await asyncio.to_thread(self._ack, seq, outcome)
        batch = await asyncio.to_thread(events.pull, CHANNEL, 0, BATCH, digest=False)
        fresh = [ev for ev in batch.events if ev.seq not in self._inflight and ev.seq not in self._unacked]
        if fresh:
            await notifier.paced(fresh, self._one)
        return len(fresh)

    # ── одно событие ─────────────────────────────────────────────────────────

    async def _one(self, ev: Event) -> None:
        addrs = await asyncio.to_thread(self._addresses, ev)
        if not addrs:
            log.info("%s → %s: адреса в Telegram нет", ev.name, ev.role)
            await asyncio.to_thread(self._ack, ev.seq, FAILED_OTHER)
            return
        text = await asyncio.to_thread(self._text, ev)   # адреса ссылок читают базу
        keys = markup.of(ev.actions, ev.fields)
        silent = self._silent(ev)
        tally = _Tally(len(addrs))
        self._inflight.add(ev.seq)

        def note(why: str) -> None:                   # зовётся из нити уведомителя
            if tally.note(why):
                self._settle(ev.seq, tally.outcome())

        for tg_id in addrs:
            await notifier.send_event(self._bot, tg_id, text, keys, silent,
                                      on_sent=lambda: note("delivered"), on_fail=note)

    def _settle(self, seq: int, outcome: str | None) -> None:
        self._inflight.discard(seq)
        if outcome is not None:
            self._ack(seq, outcome)

    def _ack(self, seq: int, outcome: str) -> None:
        try:
            self._services.agent.events.ack(CHANNEL, seq, outcome)
        except Exception as e:                        # noqa: BLE001 — действие после доставки отказало
            self._unacked[seq] = outcome
            log.warning("событие %s: исход «%s» очередь не приняла — повторю подтверждение: %s", seq, outcome, e)
            return
        self._unacked.pop(seq, None)

    # ── адресат, текст, звук ─────────────────────────────────────────────────

    def _addresses(self, ev: Event) -> list[int]:
        """Адреса адресата в Telegram по порядку привязок; пусто — писать некуда."""
        ident = self._services.agent.identity
        if ev.pid:
            try:
                who = ident.get(ev.pid)
            except Exception:                         # noqa: BLE001 — участника больше нет
                return []
        elif ev.role == "admin":
            who = ident.admin()
            if who is None:                           # администратор ещё не назван участником: аккаунт установки
                return [int(config.ADMIN_ID)] if int(config.ADMIN_ID or 0) else []
        elif ev.role == "peer_admin":
            targets = getattr(self._services, "reserve_peer_admin_targets", None)   # у шлюза такой роли нет
            return [int(u) for u in targets()] if targets is not None else []
        else:
            return []
        return [int(b.subject) for b in who.bindings if b.provider == "telegram" and _ACCOUNT.fullmatch(str(b.subject))]

    def _text(self, ev: Event) -> str:
        tpl = None if ev.flaw else render.find(ev.kind, ev.variant, ev.role)
        if tpl is None:
            return render.fallback(ev.name)
        try:
            return render.resolve_refs(tpl.marked(ev.fields, self._tz()), self._href)
        except Exception as e:                        # noqa: BLE001 — слова не теряют событие
            log.error("шаблон события %s отказал: %s", ev.name, e)
            return render.fallback(ev.name)

    @staticmethod
    def _silent(ev: Event) -> bool:
        if ev.urgency == "critical":
            return False
        if ev.urgency == "silent":
            return True
        return notifier.quiet_now()
