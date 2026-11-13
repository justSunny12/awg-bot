"""adapter.py — интерфейс Telegram забирает события из очереди агента и доставляет их.

Такт: забрать ждущие события (`events.pull`), каждое — отправить адресату и
назвать очереди исход (`events.ack`). Адреса адресата — привязки Telegram
участника: у события роли без участника — держатели роли сейчас (администратор —
все его аккаунты; администратор второго сервера — аккаунты, открывшие этот бот,
а пока не открыл никто — его основная привязка).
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

После простоя (интерфейс молчал, несрочного одному адресату накопилось много)
очередь отдаёт вместо событий сводку: одно сообщение без звука «сколько и о
чём», исход — всем её событиям разом. Срочные в сводку не входят.

Сборка шлюза называет ещё четыре вещи: ворота (`gate`) — пока администратор не активирован в
боте шлюза, интерфейс событий не берёт (бот не может писать тому, кто его не запускал: событие
ушло бы в «не доставить» и пропало, а так оно ждёт, его видно в терминале и письмом); события,
которые берутся и при закрытых воротах (`ungated`), — слово нового бота о себе: открывал ли
администратор этот бот, показывает только попытка написать, и её доставка ставит отметку; колбэк
доставки на аккаунт администратора (`on_delivered`) — доставка доказывает диалог; таблицу событий
живого меню (`live`, модуль `live.py`) — их интерфейс не рисует шаблоном, а открывает экран с
кнопками, по одному за раз, чтобы два меню не погасили друг друга не в том порядке.

Работает в процессе агента: договор тот же, каким интерфейс будет ходить к
агенту по проводу.
"""
from __future__ import annotations

import asyncio
import logging
import re
import threading
from datetime import tzinfo
from typing import Callable, Iterable

from awgbot.bot import notifier
from awgbot.bot.events import live as live_
from awgbot.bot.events import markup
from awgbot.common import config
from awgbot.bot import keyboards as kb
from awgbot.proto.eventq import DELIVERED, FAILED_NETWORK, FAILED_OTHER, Batch, Digest, Event, To
from awgbot.render import digest as digest_words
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
    def __init__(self, bot, services, *, tz: Callable[[], tzinfo], href: Href | None = None,
                 gate: Callable[[], bool] | None = None, ungated: Iterable[str] = (),
                 on_delivered: Callable[[int], object] | None = None, live: live_.Live | None = None) -> None:
        self._bot = bot
        self._services = services
        self._tz = tz
        self._href: Href = href if href is not None else (lambda kind, ident: None)
        self._gate = gate
        self._ungated: frozenset[str] = frozenset(ungated)
        self._on_delivered = on_delivered
        self._live: live_.Live = dict(live or {})
        self._live_lock = asyncio.Lock()              # живое меню — одно за раз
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
        if self._gate is not None and not await asyncio.to_thread(self._gate):
            if not self._ungated:
                return 0                              # своего канала ещё нет: события ждут в очереди
            batch = await asyncio.to_thread(self._pull_ungated)
        else:
            batch = await asyncio.to_thread(events.pull, CHANNEL, 0, BATCH)
        singles, digests = list(batch.events), list(batch.digests)
        if self._live and digests:                    # живое меню из сводки — само по себе
            digests, opened = live_.unfold(digests, await asyncio.to_thread(events.pending), self._live)
            singles += opened
        busy = self._inflight | set(self._unacked)
        fresh: list[Event | Digest] = [ev for ev in singles if ev.seq not in busy]
        # сводка, чьи события уже в пути или ждут повтора подтверждения, второй раз не уходит
        fresh += [d for d in digests if not busy & set(d.seqs)]
        if fresh:
            await notifier.paced(fresh, self._send)
        return len(fresh)

    def _pull_ungated(self) -> Batch:
        """При закрытых воротах — только события, которые берутся и до активации; остальные ждут.
        Без сводки: в сводку попали бы и те, кому ворота закрыты."""
        waiting = self._services.agent.events.pull(CHANNEL, 0, 0, digest=False).events
        return Batch(tuple(ev for ev in waiting if ev.kind in self._ungated)[:BATCH])

    async def _send(self, item: Event | Digest) -> None:
        if isinstance(item, Digest):
            await self._digest(item)
        else:
            await self._one(item)

    # ── одно событие ─────────────────────────────────────────────────────────

    async def _one(self, ev: Event) -> None:
        shown = None if ev.flaw else self._live.get(ev.kind)
        if shown is not None:
            await self._show(shown, ev)
            return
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
                                      on_sent=self._sent(ev.role, tg_id, note), on_fail=note)

    async def _show(self, shown: live_.Show, ev: Event) -> None:
        """Событие живого меню: открыто — «доставлено»; показывать нечего — нить снята."""
        self._inflight.add(ev.seq)
        try:
            async with self._live_lock:
                outcome = await live_.show(shown, ev)
        finally:
            self._inflight.discard(ev.seq)
        if outcome != live_.NOTHING:
            await asyncio.to_thread(self._ack, ev.seq, outcome)
        elif ev.thread:
            await asyncio.to_thread(self._withdraw, ev)
        else:
            await asyncio.to_thread(self._ack, ev.seq, FAILED_OTHER)

    def _withdraw(self, ev: Event) -> None:
        try:
            self._services.agent.events.withdraw(ev.thread, To(ev.role, ev.pid))
        except Exception as e:                        # noqa: BLE001 — событие ждёт: следующий такт попробует снова
            log.warning("событие %s: нить %s не снята: %s", ev.seq, ev.thread, e)

    async def _digest(self, d: Digest) -> None:
        """Сводка после простоя одному адресату: одно сообщение без звука; исход — всем её событиям."""
        addrs = await asyncio.to_thread(self._addresses_of, d.to.role, d.to.pid)
        if not addrs:
            log.info("сводка → %s: адреса в Telegram нет", d.to.role)
            for seq in d.seqs:
                await asyncio.to_thread(self._ack, seq, FAILED_OTHER)
            return
        text = digest_words.marked(d.groups, d.mailed)
        tally = _Tally(len(addrs))
        self._inflight.update(d.seqs)

        def note(why: str) -> None:                   # зовётся из нити уведомителя
            if tally.note(why):
                outcome = tally.outcome()
                for seq in d.seqs:
                    self._settle(seq, outcome)

        for tg_id in addrs:
            await notifier.send_event(self._bot, tg_id, text, kb.hide_only(), True,
                                      on_sent=self._sent(d.to.role, tg_id, note), on_fail=note)

    def _sent(self, role: str, tg_id: int, note: Callable[[str], None]) -> Callable[[], None]:
        """Исход «доставлено» одного адреса (зовётся из нити уведомителя): доставка на аккаунт
        администратора — сначала колбэку сборки, затем в счёт исхода события."""
        def done() -> None:
            if self._on_delivered is not None and role == "admin":
                try:
                    self._on_delivered(int(tg_id))
                except Exception as e:                # noqa: BLE001 — отметка не отменяет доставку
                    log.warning("отметка доставки на аккаунт администратора не записана: %s", e)
            note("delivered")
        return done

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
        return self._addresses_of(ev.role, ev.pid)

    def _addresses_of(self, role: str, pid: int) -> list[int]:
        """Адреса адресата в Telegram по порядку привязок; пусто — писать некуда."""
        ident = self._services.agent.identity
        if pid:
            try:
                who = ident.get(pid)
            except Exception:                         # noqa: BLE001 — участника больше нет
                return []
        elif role == "admin":
            who = ident.admin()
            if who is None:                           # администратор ещё не назван участником: аккаунт установки
                return [int(config.ADMIN_ID)] if int(config.ADMIN_ID or 0) else []
        elif role == "peer_admin":
            targets = getattr(self._services, "reserve_peer_admin_targets", None)   # у шлюза такой роли нет
            if targets is None:
                return []
            opened = [int(u) for u in targets()]
            if opened:
                return opened
            # этот бот никто из его аккаунтов не открывал — основная привязка, как было до перечня открывших
            # (открывал раньше — дойдёт; нет — Telegram откажет, и событие снимется как «не доставить»)
            main = getattr(self._services, "reserve_peer_admin_id", None)
            first = int(main() or 0) if main is not None else 0
            return [first] if first else []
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
