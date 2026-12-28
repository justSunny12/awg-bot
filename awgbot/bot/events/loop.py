"""loop.py — цикл очереди событий агента: ожидание, сигналы, доставка в Telegram, исходы, подтверждение, сверка
журнала отправленного.

Круг: `notify.eventq.wait` (ждёт повода до `WAIT_S`) → сигналы → адресаты пачки (`rcpt`) → доставка по чатам в
окне единого темпа (`pace.window`: чаты параллельно; внутри чата строки по `seq` и по одной, сводки — после строк)
→ исход каждой строки по исходам её адресов → `ack` по строке (у сводки — всем её `seqs` одним вызовом). Чей
вызов: служебное и адресное (`wait`, `waiting`, `ack`, `identity.*`) — от имени адаптера; чтения для показа
(`reads`, построители живых сообщений) — от имени человека чата, внутри них самих.

Исход строки (бот только называет факт; что дальше — правило агента) называется, когда исход есть у каждого её
адреса, — `ok`, сеть или пауза Telegram, прочее (отказ Telegram, `denied` чтения для показа, сбой построения):
дошло хоть по одному — `delivered`; ни по одному, а у какого-то адреса сеть или пауза Telegram — `failed_network`
(событие ждёт, срочное агент шлёт письмом); иначе — `failed_other`, в том числе когда адресовать некого. Адрес, до
которого очередь не дошла (пауза, сбой чтения, агент не ответил), исхода не имеет: строка ждёт следующего круга и
на нём уходит только туда, куда ещё не ушла (журнал отправленного); не дошла никуда, а сеть уже легла — исход
`failed_network` сразу, до паузы.

Ровно один раз. Строка, уже взятая в работу, второй раз не берётся, пока исход не назван. Удачная отправка в чат
записывается в журнал отправленного (`store/sent`) — по паре (строка, чат), сводка — по каждой своей строке
(момент и номер события её строк — из `waiting`): до принятого исхода повторная выдача той же строки в этот чат не
уходит, а у которой записи есть во всех её чатах — получает только `ack`. Так переживается отказ `ack` и гибель
процесса между отправкой и подтверждением; отправку и запись остановка процесса не разрывает (ждёт их до своего
предела). Ответ `ack` 0 — ни одна строка уже не ждала (подтверждена, снята, срок вышел): записи журнала снимаются,
повторять нечего. Сверка журнала — на старте и после каждого привета
агента: запись, чьей строки нет среди ждущих (`waiting`), снимается.

Сигналы — по номеру поколениями: номер агента живёт до разрыва соединения, поэтому на каждом привете номер
сбрасывается в 0, а ответ ожидания, начатого до сброса, номер не поднимает (его сигналы исполняются — сброс кэша
повторять безвредно); пропуск номеров в том же поколении (ответ потерялся) — как перемена всего: пояс заново и
сброс кэша всех. `sig_access_changed` — сброс кэша входа актора (без поля — всех); `sig_settings_changed` — пояс
показа заново и сброс кэша всех; пояс не получен — номер не поднимается, сигнал придёт снова.

Пауза. Сеть или пауза Telegram (`pace.Backoff`): дальше цикл спит — новых строк не берёт и `wait` не зовёт
(ждущие строки отдаются сразу, и цикл крутился бы вхолостую). Агент не ответил, `ack` отказал хоть у одной строки
или ни одного исхода не названо (адресат не прочитан) — отступ от `LOCAL_RETRY_FIRST` до `LOCAL_RETRY_LAST`
со сдвигом, строка журнала — раз на значение отказа.

Сбой доставки в чат делится: агент не ответил на чтение для показа или соединение оборвалось — исхода у адреса нет,
остальные строки чата ждут следующего круга (не обгоняют); прочее (ошибка кода, построения, ответа агента
`invalid`/`internal`) — исход адреса «прочее», строка журнала раз на строку и класс сбоя, очередь чата идёт дальше:
строка, падающая всякий раз, не держит чат.

Чего бот не решает: кому и будет ли событие (строки по виду не отбрасываются), беспокоить ли ночью (звук — признак
`quiet` строки), письмо о срочном — всё у агента.
"""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
from typing import Any, Awaitable, Callable, Final, Iterable

from aiogram import Bot

from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.notify.eventq.model import Batch, Digest, Event, Signal
from awgbot.bot import copies, live
from awgbot.bot.agent import SELF, Link, acting
from awgbot.bot.events import compose, rcpt, reads, snaps
from awgbot.bot.place import Place
from awgbot.bot.store import Db, meta
from awgbot.bot.store import sent as journal
from awgbot.bot.tg import send as tg
from awgbot.bot.tg.pace import Backoff, Pace
from awgbot.bot.tg.send import Sent
from awgbot.common import backoff, timeouts
from awgbot.common.clock import show_zone
from awgbot.proto import events as ev
from awgbot.proto.errors import RemoteError
from awgbot.render import events as templates

log = logging.getLogger("awgbot.bot.events")

CHANNEL: Final = "telegram"
WAIT_S: Final = 25
MENU: Final = "open:menu"            # окно итогов со своей «⬅️ В меню»
UPDATE: Final = "do:update"          # объявление обновления: прежние окна итогов гаснут
# после этих событий шлюз мог появиться или уйти, а доступ через шлюзы — развернуться без нажатия: от них зависит вкладка
# «🛰» в панели
TAB_MOVED: Final = frozenset({ev.evt_gateway_join_progress, ev.evt_gateway_join_failed, ev.evt_regionalRouting_provision})
_PAUSING: Final = frozenset({"network", "later"})
# агент не ответил или соединение с ним оборвалось: у адреса исхода нет, строка ждёт следующего круга. Виды
# отказа и слова причины — врозь: слова сверяет с перечнями сторож причин. `timeout` причиной — срок
# программы хоста, пересланный модулем агента: прежде он попадал сюда вместе с видом и остаётся временным
_TEMPORARY: Final = frozenset({"unavailable", "timeout", "busy"})
_TEMPORARY_WHY: Final = frozenset({"closing", "timeout"})
SETTLE_S: Final = 2.5                # с — столько остановка ждёт начатую отправку и её запись в журнал

Forget = Callable[[str | None], None]


@dataclass
class _Item:
    """Строка или сводка в работе круга: чаты-адреса, строки очереди (`keys` — что пишется в журнал), чаты, куда
    она уже ушла (`done`, из журнала), и исход каждого адреса этого круга (`ok`, `network`, `later`, `other`)."""
    seqs: tuple[int, ...]
    chats: tuple[int, ...]
    keys: tuple[journal.Key, ...]
    done: frozenset[int] = frozenset()
    event: Event | None = None
    digest: Digest | None = None
    got: dict[int, str] = field(default_factory=dict)

    def outcome(self, down: bool = False) -> str | None:
        """`down` — в этом круге сеть до Telegram легла: до строки очередь не дошла по той же причине."""
        found = [self.got.get(c) for c in self.chats if c not in self.done]
        reached = bool(self.done) or "ok" in found
        paused = any(x in _PAUSING for x in found)
        if None in found:
            # дошла до одного, а до другого очередь не дошла — ждать; не дошла никуда, а сеть легла — назвать сразу
            return "failed_network" if (paused or down) and not reached else None
        if reached:
            return "delivered"
        return "failed_network" if paused else "failed_other"


def _key(event: Event) -> journal.Key:
    return (int(event.seq), int(event.eid), str(event.kind), str(event.at))


def _why(e: BaseException) -> str:
    return e.name if isinstance(e, RemoteError) else type(e).__name__


def _temporary(e: BaseException) -> bool:
    if isinstance(e, RemoteError):
        return e.name in _TEMPORARY or str(e.data.get("why", "")) in _TEMPORARY_WHY
    return isinstance(e, (ConnectionError, TimeoutError))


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


def _sig_actor(s: Signal) -> str | None:
    try:
        fields = json.loads(s.fields or "{}")
    except ValueError:
        return None
    actor = fields.get("actor") if isinstance(fields, dict) else None
    return actor if isinstance(actor, str) and actor else None


class Loop:
    """Цикл доставки одного бота. `forget` — сброс кэша входа (актор или все); `rezone` — пояс показа от агента в
    хранилище (агент не ответил — исключение: номер сигнала не поднимается); `relook` — быть ли
    вкладке «🛰», после событий, от которых она зависит, и до их показа (отказ — остаётся последнее известное); `username` — имя своего бота для
    ссылок (пусто — ссылки текстом); `now` — часы журнала и снимков; `sleep` — сон пауз (по умолчанию — сон темпа);
    `pause` — отступ после отказа агента (первый, последний); `settle_s` — сколько отмена ждёт начатую отправку и
    её запись в журнал."""

    def __init__(self, link: Link, bot: Bot, db: Db, *, pace: Pace, forget: Forget,
                 rezone: Callable[[], Awaitable[Any]], username: Callable[[], str],
                 relook: Callable[[], Awaitable[Any]] | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 sleep: Callable[[float], Awaitable[Any]] | None = None,
                 pause: tuple[float, float] = (timeouts.LOCAL_RETRY_FIRST, timeouts.LOCAL_RETRY_LAST),
                 net: Backoff | None = None, settle_s: float = SETTLE_S) -> None:
        self._link, self._bot, self._db, self._pace = link, bot, db, pace
        self._queue = link.of(eventq_api.Api, "notify.eventq")
        self._forget, self._rezone, self._username, self._now = forget, rezone, username, now
        self._relook = relook
        self._sleep = sleep or pace.sleep
        self._first, self._last = pause
        self._net = net or Backoff()
        self._settle_s = settle_s
        self._n = 0                      # наибольший номер сигнала нынешнего поколения
        self._gen = 0                    # поколение: растёт на каждом привете
        self._recheck = True             # сверить журнал до следующего ожидания
        self._busy: set[int] = set()     # строки в работе: исход ещё не назван
        # уже названное журналом — строка на значение, не на каждый круг
        self._said: set[tuple[str, str]] = set()
        self._unread: set[tuple[rcpt.Key, str]] = set()
        self._broken: set[tuple[int, str]] = set()
        self._faults: set[tuple[tuple[int, ...], str]] = set()
        self._hold = 0.0                 # пауза круга после сети или 429
        self._down = False               # в этом круге сеть до Telegram отказала
        self._unreached: set[tuple[int, ...]] = set()    # строки за отказавшей, чей отказ сети уже назван агенту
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
                rest = await self.once()
            except asyncio.CancelledError:
                raise
            except Exception as e:                       # noqa: BLE001 — цикл не умирает, ждёт агента
                why = (e.name, str(e.data.get("why", ""))) if isinstance(e, RemoteError) else (type(e).__name__, "")
                if why not in self._said:
                    self._said.add(why)
                    log.warning("events: круг очереди событий не прошёл (%s %s) — повтор с отступом", *why)
                rest = None
            if rest is None:
                await self._sleep(backoff.jitter(delay))
                delay = min(self._last, delay * 2)
                continue
            delay = self._first
            if rest > 0:
                await self._sleep(rest)

    async def once(self) -> float | None:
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
        got = list(signals)
        rezone = False
        for s in got:
            if s.name == ev.sig_access_changed:
                self._forget(_sig_actor(s))
            elif s.name == ev.sig_settings_changed:
                rezone = True
        numbers = [int(s.n) for s in got]
        if gen == self._gen and numbers and self._n > 0 and min(numbers) > self._n + 1:
            rezone = True                                # номера пропущены: что было в пропуске — не узнать
        if rezone:
            await self._rezone()
            self._forget(None)
        if gen == self._gen:
            self._n = max([self._n, *numbers])

    # ── сверка журнала ───────────────────────────────────────────────────────
    async def _reconcile(self) -> None:
        """Записи журнала, чьих строк очередь больше не отдаёт, снимаются; признать строку дошедшей сверка не
        может (адреса строки знает только круг), это делает круг, когда строка придёт. Строку, придержанную агентом,
        `waiting` не отдаёт — её запись снимается, и при отпуске строка может уйти второй раз (редкость, принято)."""
        self._recheck = False                            # привет посреди сверки поставит её снова
        try:
            before = self._now()
            with acting(SELF):
                rows: list[Event] = await self._queue.waiting(CHANNEL)
            gone = await self._db.run(journal.stale, before, [_key(e) for e in rows])
            await self._db.run(journal.drop, sorted({r.seq for r in gone}))
        except BaseException:
            self._recheck = True
            raise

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
            if self._relook is not None and any(e.kind in TAB_MOVED for e in events):
                await self._relook()
            return await self._work(events, digests)
        finally:
            self._busy -= taken

    async def _items(self, events: list[Event], digests: list[Digest]) -> list[_Item]:
        """Строки и сводки круга с адресами и отметками журнала; адресат не прочитан или не узнать — строки нет."""
        found = await rcpt.resolve(self._link, [*(e.to for e in events), *(d.to for d in digests)], self._bot.id,
                                   self._unread)
        keys = {e.seq: _key(e) for e in events}
        if digests:                                      # у сводки нет полей строк — их отдаёт `waiting`
            with acting(SELF):
                for e in await self._queue.waiting(CHANNEL):
                    keys.setdefault(e.seq, _key(e))
        sent = await self._db.run(journal.chats, list(keys.values()))
        items: list[_Item] = []
        for e in events:
            chats = rcpt.addresses(e, found)
            if chats is not None:
                k = keys[e.seq]
                items.append(_Item((e.seq,), chats, (k,), sent.get(k, frozenset()), event=e))
        for d in digests:
            chats = rcpt.addresses(d, found)
            if chats is None:
                continue
            ks = tuple(keys[s] for s in d.seqs if s in keys)
            # сводка в чате уже есть, только когда там записана каждая её строка
            done = frozenset.intersection(*(sent.get(k, frozenset()) for k in ks)) \
                if ks and len(ks) == len(d.seqs) else frozenset()
            items.append(_Item(tuple(d.seqs), chats, ks, done, digest=d))
        return items

    async def _work(self, events: list[Event], digests: list[Digest]) -> float | None:
        items = await self._items(events, digests)
        queues: dict[int, list[_Item]] = {}
        for item in items:
            for chat in item.chats:
                if chat not in item.done:
                    queues.setdefault(chat, []).append(item)
        self._hold, self._down = 0.0, False
        zone = await self._db.run(meta.zone)
        self._tz = show_zone(zone, timezone.utc) if zone else timezone.utc
        for result in await self._pace.window(list(queues.items()), lambda q: self._chat(q[0], q[1])):
            if isinstance(result, BaseException):
                log.warning("events: доставка прервана: %s", type(result).__name__)
        moved = await self._outcomes(items)
        if self._hold > 0:
            return self._hold
        return 0.0 if moved else None

    async def _outcomes(self, items: list[_Item]) -> bool:
        """Исходы круга агенту по порядку строк; отказал — остальные назовёт следующий круг. Записи журнала строк, на
        чей исход агент ответил, снимаются одной транзакцией после последнего ответа — и когда круг оборвали посреди;
        до неё гибель процесса оставляет их сверке на старте. Ответ — круг сдвинулся: хоть один исход принят, и
        никто не отказал."""
        told: list[int] = []
        failed = False
        try:
            for item in items:
                outcome = item.outcome(self._down)
                if outcome is None:
                    continue
                if outcome == "failed_network" and not item.got:
                    # строке, до которой очередь не дошла, отказ сети называется один раз: срочной агент пишет
                    # письмо сразу
                    if item.seqs in self._unreached:
                        continue
                    self._unreached.add(item.seqs)
                try:
                    await self._ack(item, outcome)
                except Exception as e:                   # noqa: BLE001 — исход назовёт следующий круг
                    log.warning("events: исход не принят агентом (%s) — повтор на следующем круге", _why(e))
                    failed = True
                    break
                told += item.seqs
        finally:
            dropped = not told or await self._drop(told)
        return bool(told) and dropped and not failed

    async def _drop(self, seqs: list[int]) -> bool:
        """Снять записи журнала; не снялись — строки уже подтверждены и не придут, записи снимет сверка."""
        try:
            await self._db.run(journal.drop, seqs)
        except Exception as e:                           # noqa: BLE001 — исходы уже приняты
            log.warning("events: журнал отправленного не очищен (%s) — до сверки", _why(e))
            return False
        return True

    async def _ack(self, item: _Item, outcome: str) -> None:
        """Исход строки агенту. На любой ответ повторять его нечего: непринятая строка уже не ждёт (отказ действия —
        долг агента), повторно её не отдадут."""
        with acting(SELF):
            await self._queue.ack(CHANNEL, list(item.seqs), outcome)
        self._faults.difference_update({f for f in self._faults if f[0] == item.seqs})
        if item.got:
            self._unreached.discard(item.seqs)

    async def _chat(self, chat: int, items: list[_Item]) -> None:
        """Строки одного чата по порядку; агент не ответил или запись в журнал отказала — остальные строки чата
        ждут следующего круга (не обгоняют)."""
        for item in items:
            if self._hold > 0:
                return
            got = await self._settled(item, chat)
            if got is None:
                return
            cls, sent, noted = got
            item.got[chat] = cls
            self._down = self._down or cls == "network"
            self._broken.difference_update({b for b in self._broken if b[0] == chat})
            if sent is not None:
                self._hold = max(self._hold, self._net.after(sent))
            if cls != "ok":
                continue
            if not noted:
                return
            if item.event is not None:
                await self._reports(item.event, chat, sent)

    async def _settled(self, item: _Item, chat: int) -> tuple[str, Sent | None, bool] | None:
        """Отправка с записью в журнал, которую отмена не разрывает: отменённый цикл ждёт её до `settle_s` —
        сообщение, ушедшее без записи, ушло бы после старта второй раз."""
        task = asyncio.ensure_future(self._send(item, chat))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if not task.done():
                await asyncio.wait({task}, timeout=self._settle_s)
            raise
        finally:
            if not task.done():
                task.cancel()

    async def _send(self, item: _Item, chat: int) -> tuple[str, Sent | None, bool] | None:
        """Ответ — класс исхода адреса, ответ Telegram и записан ли журнал; `None` — исхода у адреса нет."""
        try:
            cls, sent = await self._one(item, chat)
        except Exception as e:                           # noqa: BLE001 — только имя класса: в тексте — данные
            name = _why(e)
            if _temporary(e):
                if (chat, name) not in self._broken:
                    self._broken.add((chat, name))
                    log.warning("events: доставка в чат %d прервана: %s", chat, name)
                return None
            if (item.seqs, name) not in self._faults:
                self._faults.add((item.seqs, name))
                log.warning("events: строка %d не доставлена — сбой %s, исход «прочее»", item.seqs[0], name)
            return "other", None, False
        if cls != "ok":
            return cls, sent, False
        at = self._now().isoformat()
        try:
            await self._db.run(journal.put, *(journal.Row(*k, chat, at) for k in item.keys))
        except Exception as e:                           # noqa: BLE001 — отправлено; повтор возможен, если ack откажет
            log.warning("events: журнал отправленного не записан (%s) — чат %d ждёт следующего круга", _why(e), chat)
            return cls, sent, False
        return cls, sent, True

    async def _reports(self, event: Event, chat: int, sent: Sent | None) -> None:
        if sent is None:
            return
        if MENU in event.actions and sent.message is not None:
            await live.reports(self._bot, self._db, chat, sent.message, at=str(event.at), pace=self._pace)
        if UPDATE in event.actions:
            await live.reports(self._bot, self._db, chat, None, at=str(event.at), pace=self._pace)

    async def _one(self, item: _Item, chat: int) -> tuple[str, Sent | None]:
        """Одна строка одному чату: класс исхода адреса и ответ Telegram (нет — до Telegram не дошло)."""
        place = Place(chat)
        if item.digest is not None:
            summary = compose.digest(item.digest, await reads.source(self._link, chat, item.digest),
                                     compose.screen_href(self._username()))
            return self._cls(await tg.send(self._bot, place, summary.text, summary.markup, silent=summary.silent,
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
                shown = await live.deliver(self._link, self._bot, self._db, place, event, note, pace=self._pace)
                return ("other", None) if isinstance(shown, reads.Denied) else self._cls(shown)
            if note.kind == "documents":
                files = list(zip(note.files, reads.documents(event, fields or {})))
                return self._cls(await copies.send(self._bot, place, files, note.text, compose.fallback(event).text,
                                                   name=_name(event), silent=note.silent, pace=self._pace))
            sent = await tg.send(self._bot, place, note.text, note.markup, silent=note.silent, pace=self._pace)
            if sent.outcome == "markup":
                log.warning("events: %s — Telegram не разобрал разметку, запасная строка", _name(event))
                spare = compose.fallback(event)
                sent = await tg.send(self._bot, place, spare.text, spare.markup, silent=spare.silent, pace=self._pace)
            return self._cls(sent)
        finally:
            copies.close(got.files)

    @staticmethod
    def _cls(sent: Sent) -> tuple[str, Sent]:
        if sent.done:
            return "ok", sent
        return (sent.outcome if sent.outcome in _PAUSING else "other"), sent


__all__ = ["CHANNEL", "Forget", "Loop", "MENU", "SETTLE_S", "UPDATE", "WAIT_S"]
