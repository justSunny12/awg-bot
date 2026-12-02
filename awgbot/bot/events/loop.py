"""loop.py — цикл очереди событий агента: ожидание, сигналы, доставка в Telegram, исходы, подтверждение, сверка
журнала отправленного.

Круг: `notify.eventq.wait` (ждёт повода до `WAIT_S`) → сигналы → адресаты пачки (`rcpt`) → доставка по чатам в
окне единого темпа (`pace.window`: чаты параллельно; внутри чата строки по `seq` и по одной, сводки — после строк)
→ исход каждой строки по исходам её адресов → `ack` по строке (у сводки — всем её `seqs` одним вызовом). Чей
вызов: служебное и адресное (`wait`, `waiting`, `ack`, `identity.*`) — от имени адаптера; чтения для показа
(`reads`, построители живых сообщений) — от имени человека чата, внутри них самих.

Исход строки (бот только называет факт; что дальше — правило агента): дошло хоть по одному адресу — `delivered`;
ни по одному, а у какого-то адреса сеть или пауза Telegram — `failed_network` (событие ждёт, срочное агент шлёт
письмом); иначе — `failed_other`, в том числе когда адресов нет или чтение для показа отказало `denied` у всех.
Адрес, до которого очередь не дошла (пауза, сбой чтения), исхода не имеет: строка без исхода ждёт следующего круга.

Ровно один раз. Строка, уже взятая в работу, второй раз не берётся, пока исход не назван. После первой удачной
отправки строка записывается в журнал отправленного (`store/sent`), и до принятого исхода повторная выдача той же
строки — только `ack`, без отправки: так переживается отказ `ack`, его ответ 0 (действие «после доставки» отказало)
и гибель процесса между отправкой и подтверждением. Сверка журнала — на старте и после каждого привета агента:
запись, чьей строки нет среди ждущих (`waiting`), снимается; есть — `ack(delivered)` без отправки. Сводку журнал
не помнит: у её строк нет полей, по которым её узнать.

Сигналы — по номеру поколениями: номер агента живёт до разрыва соединения, поэтому на каждом привете номер
сбрасывается в 0, а ответ ожидания, начатого до сброса, номер не поднимает (его сигналы исполняются — сброс кэша
повторять безвредно). `sig_access_changed` — сброс кэша входа актора (без поля — всех); `sig_settings_changed` —
пояс показа заново и сброс кэша всех.

Пауза. Сеть или пауза Telegram (`pace.Backoff`): исход называется сразу, дальше цикл спит — новых строк не берёт
и `wait` не зовёт (ждущие строки отдаются сразу, и цикл крутился бы вхолостую). Агент не ответил или круг ничего не
сдвинул (адресат не прочитан, `ack` отказал) — отступ от `LOCAL_RETRY_FIRST` до `LOCAL_RETRY_LAST` со сдвигом,
строка журнала — раз на значение отказа.

Чего бот не решает: кому и будет ли событие (строки по виду не отбрасываются), беспокоить ли ночью (звук — признак
`quiet` строки), письмо о срочном — всё у агента.
"""
from __future__ import annotations

import asyncio
import contextlib
import html
import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
from typing import Any, Awaitable, Callable, Final, Iterable

from aiogram import Bot
from aiogram.types import BufferedInputFile

from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.notify.eventq.model import Batch, Digest, Event, Signal
from awgbot.bot import live
from awgbot.bot.agent import SELF, Link, acting
from awgbot.bot.events import compose, rcpt, reads, snaps
from awgbot.bot.store import Db, meta
from awgbot.bot.store import sent as journal
from awgbot.bot.tg import send as tg
from awgbot.bot.tg.pace import Backoff, Pace
from awgbot.bot.tg.send import Sent
from awgbot.common import backoff, timeouts
from awgbot.common.clock import show_zone
from awgbot.proto import events as ev
from awgbot.proto.errors import RemoteError
from awgbot.render import backup as backup_words
from awgbot.render import events as templates

log = logging.getLogger("awgbot.bot.events")

CHANNEL: Final = "telegram"
WAIT_S: Final = 25
MENU: Final = "open:menu"            # окно итогов со своей «⬅️ В меню»
UPDATE: Final = "do:update"          # объявление обновления: прежние окна итогов гаснут
_PAUSING: Final = frozenset({"network", "later"})
_TAGS: Final = re.compile(r"<[^>]*>")

Forget = Callable[[str | None], None]


@dataclass
class _Item:
    """Строка или сводка в работе круга: чаты-адреса и исход каждого (`ok`, `network`, `later`, `other`)."""
    seqs: tuple[int, ...]
    chats: tuple[int, ...]
    event: Event | None = None
    digest: Digest | None = None
    got: dict[int, str] = field(default_factory=dict)
    noted: bool = False

    def outcome(self) -> str | None:
        found = [self.got.get(c) for c in self.chats]
        if "ok" in found:
            return "delivered"
        if any(x in _PAUSING for x in found):
            return "failed_network"
        if None in found:
            return None
        return "failed_other"


def _name(event: Event) -> str:
    return f"{event.kind}.{event.variant}" if event.variant else str(event.kind)


def _marked(event: Event, fields: dict[str, Any] | None, tz: tzinfo) -> str:
    """Текст шаблона с метками — для чтений; не построить — пусто (запасную строку и журнал даёт `compose`)."""
    if event.flaw or fields is None:
        return ""
    found = templates.find(event.kind, event.variant, event.to.role)
    if found is None:
        return ""
    try:
        return found.marked(fields, tz)
    except Exception:                                    # noqa: BLE001 — запасная строка у `compose.note`
        return ""


def _caption(event: Event, text: str) -> str:
    """Подпись файлов копии; видимый текст длиннее предела Telegram — запасная строка: резать разметку нельзя."""
    if len(html.unescape(_TAGS.sub("", text))) <= backup_words.CAPTION_MAX:
        return text
    log.warning("events: подпись %s длиннее предела — запасная строка", _name(event))
    return templates.fallback(_name(event))


def _load(fd: int) -> bytes:
    with os.fdopen(os.dup(fd), "rb") as f:
        with contextlib.suppress(OSError):
            f.seek(0)
        return f.read()


def _close(fds: Iterable[int]) -> None:
    for fd in fds:
        with contextlib.suppress(OSError):
            os.close(fd)


def _sig_actor(s: Signal) -> str | None:
    try:
        fields = json.loads(s.fields or "{}")
    except ValueError:
        return None
    actor = fields.get("actor") if isinstance(fields, dict) else None
    return actor if isinstance(actor, str) and actor else None


class Loop:
    """Цикл доставки одного бота. `forget` — сброс кэша входа (актор или все); `rezone` — пояс показа от агента в
    хранилище; `username` — имя своего бота для ссылок (пусто — ссылки текстом); `now` — часы журнала и снимков;
    `sleep` — сон пауз (по умолчанию — сон темпа); `pause` — отступ после отказа агента (первый, последний)."""

    def __init__(self, link: Link, bot: Bot, db: Db, *, pace: Pace, forget: Forget,
                 rezone: Callable[[], Awaitable[Any]], username: Callable[[], str],
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 sleep: Callable[[float], Awaitable[Any]] | None = None,
                 pause: tuple[float, float] = (timeouts.LOCAL_RETRY_FIRST, timeouts.LOCAL_RETRY_LAST),
                 net: Backoff | None = None) -> None:
        self._link, self._bot, self._db, self._pace = link, bot, db, pace
        self._queue = link.of(eventq_api.Api, "notify.eventq")
        self._forget, self._rezone, self._username, self._now = forget, rezone, username, now
        self._sleep = sleep or pace.sleep
        self._first, self._last = pause
        self._net = net or Backoff()
        self._n = 0                      # наибольший номер сигнала нынешнего поколения
        self._gen = 0                    # поколение: растёт на каждом привете
        self._recheck = True             # сверить журнал до следующего ожидания
        self._busy: set[int] = set()     # строки в работе: исход ещё не назван
        self._said: set[tuple[str, str]] = set()
        self._hold = 0.0                 # пауза круга после сети или 429
        self._tz: tzinfo = timezone.utc

    def connected(self) -> None:
        """Привет агента (крюк `on_connect`): номер сигнала — заново, новое поколение, журнал — сверить."""
        self._gen += 1
        self._n = 0
        self._recheck = True

    async def run(self) -> None:
        """Круги до отмены задачи."""
        delay = self._first
        while True:
            try:
                rest = await self._round()
            except asyncio.CancelledError:
                raise
            except Exception as e:                       # noqa: BLE001 — цикл не умирает, ждёт агента
                why = (e.name, str(e.data.get("why", ""))) if isinstance(e, RemoteError) else (type(e).__name__, "")
                if why not in self._said:
                    self._said.add(why)
                    log.warning("events: очередь событий недоступна (%s %s) — повтор с отступом", *why)
                rest = None
            if rest is None:
                await self._sleep(backoff.jitter(delay))
                delay = min(self._last, delay * 2)
                continue
            delay = self._first
            if rest > 0:
                await self._sleep(rest)

    async def _round(self) -> float | None:
        """Один круг; ответ — пауза перед следующим (0 — сразу, `None` — отступ: круг ничего не сдвинул)."""
        if self._recheck:
            await self._reconcile()
        gen = self._gen
        with acting(SELF):
            batch: Batch = await self._queue.wait(CHANNEL, timeout_s=WAIT_S, signal=self._n)
        self._said.clear()
        await self._signals(batch.signals, gen)
        return await self._deliver(batch)

    # ── сигналы ──────────────────────────────────────────────────────────────
    async def _signals(self, signals: Iterable[Signal], gen: int) -> None:
        rezone = False
        top = 0
        for s in signals:
            top = max(top, int(s.n))
            if s.name == ev.sig_access_changed:
                self._forget(_sig_actor(s))
            elif s.name == ev.sig_settings_changed:
                rezone = True
        if rezone:
            await self._rezone()
            self._forget(None)
        if gen == self._gen:
            self._n = max(self._n, top)

    # ── сверка журнала ───────────────────────────────────────────────────────
    async def _reconcile(self) -> None:
        before = self._now()
        with acting(SELF):
            rows: list[Event] = await self._queue.waiting(CHANNEL)
        keep = [(e.seq, e.eid, str(e.kind), str(e.at)) for e in rows]
        gone = await self._db.run(journal.stale, before, keep)
        await self._db.run(journal.drop, [r.seq for r in gone])
        for e in rows:
            if await self._db.run(journal.known, e.seq, e.eid, str(e.kind), str(e.at)):
                await self._ack(_Item((e.seq,), (), e), "delivered")
        self._recheck = False

    # ── доставка ─────────────────────────────────────────────────────────────
    async def _deliver(self, batch: Batch) -> float | None:
        events: list[Event] = []
        for e in sorted(batch.events, key=lambda x: x.seq):
            if e.seq not in self._busy and all(e.seq != x.seq for x in events):
                events.append(e)
        digests = [d for d in batch.digests if not self._busy.intersection(d.seqs)]
        if not events and not digests:
            return 0.0
        taken = {e.seq for e in events} | {s for d in digests for s in d.seqs}
        self._busy |= taken
        try:
            return await self._work(events, digests)
        finally:
            self._busy -= taken

    async def _work(self, events: list[Event], digests: list[Digest]) -> float | None:
        found = await rcpt.resolve(self._link, [*(e.to for e in events), *(d.to for d in digests)], self._bot.id)
        known: list[_Item] = []
        items: list[_Item] = []
        for e in events:
            if await self._db.run(journal.known, e.seq, e.eid, str(e.kind), str(e.at)):
                known.append(_Item((e.seq,), (), e))
                continue
            chats = rcpt.addresses(e, found)
            if chats is not None:
                items.append(_Item((e.seq,), chats, e))
        for d in digests:
            chats = rcpt.addresses(d, found)
            if chats is not None:
                items.append(_Item(tuple(d.seqs), chats, digest=d))
        queues: dict[int, list[_Item]] = {}
        for item in items:
            for chat in item.chats:
                queues.setdefault(chat, []).append(item)
        self._hold = 0.0
        zone = await self._db.run(meta.zone)
        self._tz = show_zone(zone, timezone.utc) if zone else timezone.utc
        for result in await self._pace.window(list(queues.items()), lambda q: self._chat(q[0], q[1])):
            if isinstance(result, BaseException):
                log.warning("events: доставка прервана: %s", type(result).__name__)
        moved = any(i.got.get(c) == "ok" for i in items for c in i.chats)
        for item, outcome in [*((k, "delivered") for k in known), *((i, i.outcome()) for i in items)]:
            if outcome is None:
                continue
            try:
                moved = await self._ack(item, outcome) or moved
            except Exception as e:                       # noqa: BLE001 — исход назовёт следующий круг
                log.warning("events: исход не принят агентом (%s) — повтор на следующем круге",
                            e.name if isinstance(e, RemoteError) else type(e).__name__)
                break
        if self._hold > 0:
            return self._hold
        return 0.0 if moved else None

    async def _ack(self, item: _Item, outcome: str) -> bool:
        """Исход строки агенту; принят — запись журнала снята. Ответ — принят ли."""
        with acting(SELF):
            took = int(await self._queue.ack(CHANNEL, list(item.seqs), outcome))
        if took and item.event is not None:
            await self._db.run(journal.drop, item.seqs)
        return took > 0

    async def _chat(self, chat: int, items: list[_Item]) -> None:
        """Строки одного чата по порядку; сбой — остальные строки чата ждут следующего круга (не обгоняют)."""
        for item in items:
            if self._hold > 0:
                return
            try:
                cls, sent = await self._one(item, chat)
            except Exception as e:                       # noqa: BLE001 — только имя класса: в тексте — данные
                log.warning("events: доставка в чат %d прервана: %s", chat, type(e).__name__)
                return
            item.got[chat] = cls
            if sent is not None:
                self._hold = max(self._hold, self._net.after(sent))
            if cls == "ok" and item.event is not None:
                await self._delivered(item, item.event, chat, sent)

    async def _delivered(self, item: _Item, event: Event, chat: int, sent: Sent | None) -> None:
        if not item.noted:
            item.noted = True
            await self._db.run(journal.put, journal.Row(event.seq, event.eid, str(event.kind), str(event.at),
                                                        self._now().isoformat()))
        if sent is None:
            return
        if MENU in event.actions and sent.message is not None:
            await live.reports(self._bot, self._db, chat, sent.message, at=str(event.at), pace=self._pace)
        if UPDATE in event.actions:
            await live.reports(self._bot, self._db, chat, None, at=str(event.at), pace=self._pace)

    async def _one(self, item: _Item, chat: int) -> tuple[str, Sent | None]:
        """Одна строка одному чату: класс исхода адреса и ответ Telegram (нет — до Telegram не дошло)."""
        if item.digest is not None:
            summary = compose.digest(item.digest)
            return self._cls(await tg.send(self._bot, chat, summary.text, summary.markup, silent=summary.silent,
                                           pace=self._pace))
        event = item.event
        assert event is not None
        fields = compose.fields_of(event)
        got = await reads.extras(self._link, event, _marked(event, fields, self._tz), chat, fields)
        if isinstance(got, reads.Denied):
            log.info("events: %s не показан чату %d — %s отказал", _name(event), chat, got.op)
            return "other", None
        try:
            username = self._username()
            href = compose.screen_href(username)
            more = ""
            if event.kind == ev.evt_backup_restore_done and fields is not None:
                more = await self._db.run(snaps.lost_rows, username, str(event.kind), fields, chat, href=href,
                                          now=self._now(), tz=self._tz)
            note = compose.note(event, tz=self._tz, href=href, extras=got, more=more)
            if isinstance(note, compose.Lost):
                log.info("events: файлы %s не открылись — чату %d показать нечего", note.name, chat)
                return "other", None
            if event.live:
                shown = await live.deliver(self._link, self._bot, self._db, chat, event, note, pace=self._pace)
                return ("other", None) if isinstance(shown, reads.Denied) else self._cls(shown)
            if note.kind == "documents":
                return self._cls(await self._documents(chat, event, note, fields or {}))
            sent = await tg.send(self._bot, chat, note.text, note.markup, silent=note.silent, pace=self._pace)
            if sent.outcome == "markup":
                log.warning("events: %s — Telegram не разобрал разметку, запасная строка", _name(event))
                spare = compose.fallback(event)
                sent = await tg.send(self._bot, chat, spare.text, spare.markup, silent=spare.silent, pace=self._pace)
            return self._cls(sent)
        finally:
            _close(got.files)

    async def _documents(self, chat: int, event: Event, note: compose.Note, fields: dict[str, Any]) -> Sent:
        names = reads.documents(event, fields)
        files = [BufferedInputFile(await asyncio.to_thread(_load, fd), filename=name)
                 for fd, name in zip(note.files, names)]
        sent = await tg.documents(self._bot, chat, files, _caption(event, note.text), silent=note.silent,
                                  pace=self._pace)
        if sent.outcome == "markup":
            log.warning("events: %s — Telegram не разобрал разметку подписи, запасная строка", _name(event))
            sent = await tg.documents(self._bot, chat, files, compose.fallback(event).text, silent=note.silent,
                                      pace=self._pace)
        return sent

    @staticmethod
    def _cls(sent: Sent) -> tuple[str, Sent]:
        if sent.done:
            return "ok", sent
        return (sent.outcome if sent.outcome in _PAUSING else "other"), sent


__all__ = ["CHANNEL", "Forget", "Loop", "MENU", "UPDATE", "WAIT_S"]
