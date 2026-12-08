"""queue.py — выпуск событий по каталогу и их доставка подписчикам: исполнение `events.Events`.

Выпуск. Модуль называет событие, вариант, адресатов и поля; всё остальное — срочность, срок жизни,
нить, «один раз», обновляемое сообщение — читается из каталога (`proto/events.toml`). Событие
сверяется с каталогом: имя, вариант, роли адресатов, кнопки, поля по схеме. Несоответствие в тестах
(`strict`) — отказ на месте выпуска; в работе — строка ошибки в журнале и событие с пометкой `flaw`
администратору: его покажут запасным шаблоном, молча ничто не пропадёт (без интерфейса — строкой журнала).
Запись ложится в транзакцию действия, которое событие выпустило.

Очередь. Строка на адресата ждёт подтверждения подписчика или срока жизни. Свежее событие нити вытесняет
ждущие несрочные события той же нити у того же адресата; отбой нити (`clears`) снимает её ждущие события
у всех адресатов, и срочные тоже. Событие с ключом «один раз» (`dedup`) не выпускается, пока такое же
(имя и ключ) ждёт у адресата или за ним долг действия, — остаётся прежнее, с его номером, моментом и
письмом: тревогу, которую такт владельца повторяет, пока она не доставлена, повтор не перевыпускает.

Доставка. Подписчик берёт ждущие строки по порядку (`waiting`) и называет исход (`settle`):
доставлено — строка подтверждена и тем же шагом исполняется действие «после доставки» события (одна
транзакция); канал не ответил — событие ждёт дальше, а событию с письмом «сразу» пишется письмо;
адресату не доставить — строка снята, исполняется действие «не доставить». Действие отказало — исход
принят, действие — долгом строки (`owed`), его повторяет такт писем до удачи. Строка не по каталогу
очереди отдаётся с пометкой `flaw`. После простоя несрочные события одному адресату сводятся в одно.

Письмо. Событие с эскалацией, не подтверждённое за её срок, отдаётся почтальону (`escalate`); событие
с письмом «всегда» — при выпуске; занятие письма и его отметка — `letters.py`. Письмо по сроку
несёт момент события, письмо «сразу» — нет (`LATE`). Установка без интерфейса (`absent`): события
людям не ждут подписчика — запись с письмом «сразу» уходит письмом при выпуске (не ушло — следующим
тактом писем), прочее — строкой журнала.
"""
from __future__ import annotations

import functools
import json
import logging
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Callable, Final, Mapping, Sequence

from awgbot.proto import events_load
from awgbot.proto.events_load import Catalog, Record, Resolved, Signal as SignalRecord

from ..clock import Clock
from ..db import Commit, Kernel
from ..errors import KernelError
from . import PAGE, Ack, EmitError, Mailer, Owned, Row, Signal
from .items import (ADMIN, CRITICAL, FAILED, FAILED_NETWORK, FAILED_OTHER, FLAW_ACTIONS, FLAW_FIELDS, FLAW_KIND,
                    FLAW_TO, FLAW_VARIANT, KEY_MAX, OUTCOMES, Channel, Outcome, To, Urgency, fold_key)
from .letters import LATE, Letters, event_name as _name
from .debts import ActionFailed, Debts, run
from .outbox import Outbox
from .signals import Ring

log = logging.getLogger("awgbot.kernel.events")

# сводка после простоя: ждущих несрочных у адресата больше и старший ждёт дольше, чем интерфейс молчит
# между тактами (просто много событий разом — не простой: они идут по одному), — или старшему больше часа
DIGEST_OVER: Final = 10
DIGEST_IDLE: Final = timedelta(minutes=2)
DIGEST_AFTER: Final = timedelta(hours=1)
KEEP_DAYS: Final = 14                                # сколько помнятся события, которые уже не ждут
KEEP_ROWS: Final = 5000
PURGE_BATCH: Final = 500

Digest = tuple[To, Mapping[str, int], tuple[int, ...], int, Urgency]
# порядок срочностей: сводка несёт старшую из свёрнутых строк — по ней подписчик решает о звуке тем же
# правилом, что у строки, и срочная строка, свёрнутая в сводку, не глохнет
_RANK: Final[Mapping[str, int]] = {"silent": 0, "normal": 1, "critical": 2}


class Queue:
    """Очередь событий процесса агента — исполнение `events.Events`; один объект на процесс, его
    создаёт вход процесса (`agent/main.py`) и отдаёт каждому модулю его выпускающего (`emitter_of`
    с именем модуля — сборка роли), ядру — выпускающего ядра, модулю `notify.eventq` — целиком.

    Что обещано создающему:
    - `clock` — часы ядра (не названы — настоящие); `strict` — режим прогона тестов (`Base.strict`):
      событие и сигнал не по каталогу — `EmitError` на месте выпуска;
    - `catalog` — разобранный каталог (`events_load.parse_all`): по нему сверяются события и сигналы;
      не назван — каталог поставки. Тесты подставляют свой;
    - `owner` — имя модуля, под которым очередь пишет свои строки (`Kernel.tx(owner=…)`): коммит
      строки очереди будит такты, назвавшие этот модуль в `wake` (такт шлюза, пересылающий события
      письмом, будится записью очереди). Вход процесса называет модуль подписчиков
      (`notify.eventq`); пусто — строки очереди пишутся без владельца транзакции."""

    def __init__(self, kernel: Kernel, *, clock: Clock | None = None, strict: bool = False,
                 catalog: Catalog | None = None, owner: str = "") -> None:
        self._kernel: Final = kernel
        self._outbox: Final = Outbox(kernel, owner)
        self._clock: Final = clock if clock is not None else Clock()
        self._strict: Final = strict
        self._catalog: Final = catalog
        self._ring: Final = Ring()
        self._acks: dict[str, Ack] = {}
        self._debts: Final = Debts()
        self._own: Callable[[], bool] = lambda: True
        self._absent: Callable[[], bool] = lambda: False
        self._wake_on: frozenset[str] = frozenset()
        self._letters: Final = Letters(self._outbox, self._clock)
        kernel.on_commit(self._committed)

    @property
    def emitter(self) -> "Queue":
        """Выпуск без сверки владельца — подписчикам (`notify.eventq` снимает нить) и тестам очереди;
        модулям сборка отдаёт `emitter_of`."""
        return self

    def emitter_of(self, owner: str) -> Owned:
        """Выпускающий модуля `owner` (имя на проводе; ядро — `KERNEL`): выпуск и сигнал записи, чей
        владелец в каталоге очереди — другой модуль, в строгом режиме — `EmitError` на месте, в работе —
        строка журнала и выпуск как есть."""
        return Owned(self, owner, owner_of=self._owner_of, strict=self._strict)

    def _owner_of(self, name: str) -> str | None:
        record = self._records().get(name) or self._signals().get(name)
        return None if record is None else record.owner

    # ── вход процесса ────────────────────────────────────────────────────────

    def on_ack(self, name: str, ack: Ack) -> None:
        """Подписать действие «после доставки»; имя не из каталога или чужого модуля —
        `AssemblyError` сборки."""
        from ..wiring import AssemblyError
        named = {getattr(r.resolved(v), a) for r in self._records().values() for v in ("", *r.variants)
                 for a in ("after_ack", "after_fail")}
        if name not in named - {""}:
            raise AssemblyError(f"действия после доставки {name!r} нет в каталоге")
        if name in self._acks:
            raise AssemblyError(f"действие после доставки {name!r} названо дважды")
        self._acks[name] = ack

    def records(self) -> Mapping[str, Record]:            # каталог создающего либо каталог поставки
        return self._records()

    def mail_by(self, mailer: Mailer, *, text: Callable[[Row], str] | None = None) -> None:
        """Почтальон очереди (`Mailer.alert`): зовёт вход процесса один раз, до старта тактов. Ему
        уходят письма по сроку эскалации, «сразу» и «всегда». `text(row)` — простая форма события
        для письма: слов у ядра нет, их даёт модуль подписчиков; не названа — имя события с
        вариантом. Без почтальона письма не уходят, отметка письма не ставится."""
        self._letters.mailer = mailer
        if text is not None:
            self._letters.text = text

    def own_channel_by(self, own: Callable[[], bool], *, absent: Callable[[], bool]) -> None:
        self._own = own
        self._absent = absent

    def wake_on(self, owners: Sequence[str]) -> None:
        """Коммит транзакции этих модулей — повод ожидания (`wait`): отметка «диалог открыт» могла
        открыть придержанную строку. Имена называет вход процесса (`identity`) до старта
        слушателя — ядро имён модулей не знает; повторный вызов заменяет перечень. Коммит без
        владельца (оператор всей базы) поводом не считается."""
        self._wake_on = frozenset(owners)

    def _committed(self, commit: Commit) -> None:
        if self._wake_on & commit.owners:
            self._ring.poke()

    def _records(self) -> Mapping[str, Record]:
        return self._catalog.events if self._catalog is not None else events_load.catalog()

    def _signals(self) -> Mapping[str, SignalRecord]:
        return self._catalog.signals if self._catalog is not None else events_load.signals()

    # ── выпуск ───────────────────────────────────────────────────────────────

    def withdraw(self, thread: str, to: To | None = None) -> int:
        gone = self._outbox.withdraw(fold_key(thread), to)
        if gone:
            log.info("события нити %s сняты — %d", thread, gone)
        return gone

    def signal(self, name: str, fields: Mapping[str, object] | None = None) -> None:
        data = dict(fields or {})
        record = self._signals().get(name)
        problem = "name" if record is None else events_load.field_problem(record.fields, data)
        if problem:
            if self._strict:
                raise EmitError(f"сигнал {name} не по каталогу: {problem}")
            log.error("сигнал %s не по каталогу (%s) — не назван", name, problem)
            return
        def named() -> None:
            self._ring.put(name, data)
        self._kernel.after_commit(named)

    def emit(self, kind: str, variant: str = "", fields: Mapping[str, object] | None = None, *,
             to: Sequence[To] | None = None, quiet: bool = False,
             actions: Sequence[str] | None = None) -> tuple[int, ...]:
        data = dict(fields or {})
        resolved, flaw = self._resolve(kind, variant, data, to)
        if not flaw and resolved is not None and actions is not None and not set(actions) <= set(resolved.actions):
            resolved, flaw = None, FLAW_ACTIONS
        if flaw or resolved is None:
            if self._strict:
                raise EmitError(f"событие {_name(kind, variant)} не по каталогу: {flaw}")
            # значения полей в журнал не идут: среди них бывают имена и адреса
            log.error("событие %s не по каталогу (%s) — уйдёт администратору запасным шаблоном",
                      _name(kind, variant), flaw)
            with self._kernel.tx(immediate=True):
                seqs = self._outbox.put(at=self._clock.moment(), kind=kind, variant=variant, urgency="normal",
                                        fields="{}", thread="", dedup="", until="", flaw=flaw, to=(To(ADMIN),))
                if self._absent():
                    # интерфейса нет — ждать некому, как любое событие без письма «сразу»: строка журнала выше
                    for seq in seqs:
                        self._outbox.fail(seq, "", str(self._clock.moment()))
            self._kernel.after_commit(self._ring.poke)
            return seqs
        rcpt = tuple(to) if to is not None else (To(ADMIN),)
        now = self._clock.now()
        thread = fold_key(resolved.thread.key(data, variant)) if resolved.thread is not None else ""
        dedup = resolved.dedup.key(data, variant) if resolved.dedup is not None else ""
        live = fold_key(resolved.live.key(data, variant)) if resolved.live is not None else ""
        urgency = "silent" if quiet and resolved.urgency != "silent" else resolved.urgency
        absent = self._absent()
        # своя транзакция — с замком записи с первой строки: «уже говорилось» и замещение нити двух потоков
        # не читают одно и то же до записи друг друга; в транзакции модуля замок — его решение
        with self._kernel.tx(immediate=True):
            if dedup:
                moment = str(self._clock.moment(now))
                rcpt = tuple(one for one in rcpt if not self._outbox.said(kind, dedup, one, moment))
                if not rcpt:
                    return ()
            if thread and resolved.clears:
                # отбой — факт о нити: условие кончилось для всех, слова отбоя получают названные
                self._outbox.withdraw(thread)
            elif thread:
                for one in rcpt:
                    self._outbox.replace(thread, one)
            seqs = self._outbox.put(at=self._clock.moment(now), kind=kind, variant=variant, urgency=urgency,
                                    fields=json.dumps(data, ensure_ascii=False, sort_keys=True),
                                    thread=thread, dedup=dedup, until=self._until(resolved, data, now), flaw="",
                                    to=rcpt, actions=tuple(actions) if actions is not None else resolved.actions,
                                    live=live, live_end=resolved.live_end)
            ack = self._acks.get(resolved.after_ack)
            if ack is not None and ack.eager and not self._own():
                for seq in seqs:
                    row = self._outbox.get(seq)
                    if row is not None:
                        ack.run(row)                      # подтверждать некому — действие при выпуске
            now_text = str(self._clock.moment(now))
            if absent and not resolved.mail_now:
                for seq in seqs:                          # интерфейса нет — строка не ждёт подписчика
                    self._outbox.fail(seq, "", now_text)
                log.info("событие %s: интерфейса нет — строкой журнала", resolved.name)
        mail_at_once = resolved.mail_always or (absent and resolved.mail_now)
        for one, seq in zip(rcpt, seqs):
            if mail_at_once and one.role == ADMIN:
                self._kernel.after_commit(functools.partial(self._mail_after, seq))
        self._kernel.after_commit(self._ring.poke)
        log.info("событие %s → %s (поля: %s)", resolved.name, ", ".join(sorted({o.role for o in rcpt})),
                 ", ".join(sorted(data)) or "нет")
        return seqs

    def _resolve(self, kind: str, variant: str, fields: Mapping[str, object],
                 to: Sequence[To] | None) -> tuple[Resolved | None, str]:
        record = self._records().get(kind)
        if record is None:
            return None, FLAW_KIND
        if variant not in record.variants and (variant or record.variants):
            return None, FLAW_VARIANT
        resolved = record.resolved(variant)
        if to is not None and not to:
            return None, FLAW_TO
        for one in (to if to is not None else (To(ADMIN),)):
            if one.role not in resolved.audience or (one.role != ADMIN and one.participant is None):
                return None, FLAW_TO
        problem = events_load.check_fields(resolved, fields)
        if problem:
            log.error("событие %s: %s", resolved.name, problem)
            return None, FLAW_FIELDS
        return resolved, ""

    def _until(self, resolved: Resolved, fields: Mapping[str, object], now: datetime) -> str:
        ttl = resolved.ttl
        if ttl.kind == "none":
            return ""
        if ttl.kind == "span":
            return str(self._clock.moment(now + ttl.span))
        # поле срока каталог требует обязательным, а поля сверены со схемой до записи
        return str(self._clock.moment(self._clock.parse(str(fields[ttl.field]))))

    # ── чтение подписчиком ───────────────────────────────────────────────────

    def mark(self) -> int:
        return self._ring.mark()

    def wait(self, seconds: float, *, since: int) -> bool:
        return self._ring.wait(seconds, since=since)

    def poke(self) -> None:
        self._ring.poke()

    def signals(self, after: int) -> tuple[Signal, ...]:
        return self._ring.after(after)

    def waiting(self, channel: Channel, *, limit: int = PAGE, kinds: Sequence[str] = (),
                digest: bool = True, held: Callable[[To], bool] | None = None,
                ) -> tuple[tuple[Row, ...], tuple[Digest, ...]]:
        if self._absent():
            # интерфейса нет — ждущей очереди нет: строка с письмом «сразу», чьё письмо ещё не ушло,
            # ждёт только такта писем, подписчику её не отдают
            return (), ()
        now = self._clock.now()
        rows = [self._mark(r) for r in self._outbox.waiting(str(self._clock.moment(now)), kinds=kinds)]
        if held is not None:
            rows = [r for r in rows if not held(r.to)]
        cut = limit if limit > 0 else len(rows)
        if not digest:
            return tuple(rows[:cut]), ()
        singles, digests = self._digest(rows, now)
        return tuple(singles[:cut]), tuple(digests)

    def _digest(self, waiting: Sequence[Row], now: datetime) -> tuple[list[Row], list[Digest]]:
        calm: dict[To, list[Row]] = {}
        for row in waiting:
            if row.urgency != CRITICAL and not row.flaw:
                calm.setdefault(row.to, []).append(row)
        folded: set[int] = set()
        digests: list[Digest] = []
        for to, rows in calm.items():
            waited = now - self._clock.parse(rows[0].at)
            if (len(rows) > DIGEST_OVER and waited >= DIGEST_IDLE) or (len(rows) > 1 and waited > DIGEST_AFTER):
                groups: dict[str, int] = {}
                for row in rows:
                    group = self._group(row)
                    groups[group] = groups.get(group, 0) + 1
                    folded.add(row.seq)
                top = max((r.urgency for r in rows), key=lambda u: _RANK.get(u, 1))
                digests.append((to, groups, tuple(r.seq for r in rows), sum(1 for r in rows if r.mailed), top))
        return [r for r in waiting if r.seq not in folded], digests

    def _group(self, row: Row) -> str:
        resolved = self._known(row)
        if resolved is None:
            return row.kind.split("_")[1] if row.kind.count("_") > 1 else "service"
        return resolved.digest

    def _mark(self, row: Row) -> Row:
        """Строка с признаком «вправе уйти письмом» по каталогу и адресату; строка, чьей записи или варианта в
        каталоге очереди уже нет, — с пометкой `flaw`: подписчик рисует её запасным шаблоном, как событие с
        изъяном."""
        flaw = row.flaw or self._missing(row)
        resolved = None if flaw else self._known(row)
        by_mail = resolved is not None and resolved.by_mail and row.to.role == ADMIN
        return row if (row.by_mail, row.flaw) == (by_mail, flaw) else replace(row, by_mail=by_mail, flaw=flaw)

    def _missing(self, row: Row) -> str:
        record = self._records().get(row.kind)
        if record is None:
            return FLAW_KIND
        if row.variant not in record.variants and (row.variant or record.variants):
            return FLAW_VARIANT
        return ""

    def recent(self, last: int, area: str = "", before: int = 0) -> tuple[Row, ...]:
        return tuple(self._mark(r) for r in self._outbox.recent(last, f"evt_{area}_" if area else "", before))

    def pending(self, roles: Sequence[str] = ("admin",)) -> tuple[Row, ...]:
        now = str(self._clock.moment())
        return tuple(self._mark(r) for r in self._outbox.waiting(now, roles))

    def waiting_count(self, role: str = ADMIN) -> int:
        if self._absent():
            return 0
        return len(self._outbox.waiting(str(self._clock.moment()), (role,)))

    # ── исход доставки ───────────────────────────────────────────────────────

    def settle(self, channel: Channel, seqs: Sequence[int], outcome: Outcome) -> int:
        if outcome not in OUTCOMES:
            raise ValueError(f"исхода доставки {outcome!r} нет")
        if self._kernel.in_tx():
            # каждая строка — своей транзакцией, чтобы отказ одной не откатывал принятые; внутри чужой транзакции
            # принятое ушло бы в её коммит или откат вместе с отказавшей строкой — ответ счётом солгал бы
            raise RuntimeError("исход доставки внутри открытой транзакции: строки принимаются каждая своей")
        return sum(1 for seq in seqs if self._settle_one(channel, seq, outcome))

    def _settle_one(self, channel: str, seq: int, outcome: str) -> bool:
        """Приём исхода от канала не смотрит на положение интерфейса (`absent` решает выдачу, а не приём): строку,
        выданную до выключения, канал уже отправил — отказ в приёме отдал бы её второй раз после включения.
        Строка, чей срок вышел, не ждёт, даже если такт ядра её ещё не снял: исход ей не назначается."""
        now = str(self._clock.moment())
        row = self._outbox.get(seq)
        if row is None or row.state != "new" or (row.until and row.until <= now):
            return False
        if outcome == FAILED_NETWORK:
            resolved = self._known(row)
            if resolved is not None and resolved.mail_now and row.to.role == ADMIN:
                self._mail(seq)
            return True
        failed = outcome == FAILED_OTHER
        try:
            with self._kernel.tx(immediate=True):
                row = self._take(seq, channel, now, failed=failed)
                if row is None:
                    return False
                run(self._ack_for(row, "fail" if failed else "ack"), row)
        except ActionFailed as e:
            # доставка — факт, и строка его принимает: ждущей её отказ действия не держит (непрочитанное, письмо
            # «не подтверждено» о прочитанном) — исход второй транзакцией, действие — долгом (`owed`)
            self._debts.tell(seq)
            log.error("строка %d: действие после исхода %s отказало — исход принят, действие повторит такт писем",
                      seq, outcome, exc_info=e.__cause__)
            row = self._take(seq, channel, now, failed=failed, owed=True)
            if row is None:
                return False
        if failed:
            log.warning("%s → %s: адресату не доставить (%s) — повтора не будет", _name(row.kind, row.variant),
                        row.to.role, channel)
        else:
            log.info("%s → %s: доставлено (%s)", _name(row.kind, row.variant), row.to.role, channel)
        return True

    def _take(self, seq: int, channel: str, now: str, *, failed: bool, owed: bool = False) -> Row | None:
        if not failed:
            return self._outbox.ack(seq, channel, now, owed=owed)
        row = self._outbox.get(seq)
        return row if row is not None and self._outbox.fail(seq, channel, now, owed=owed) else None

    def _ack_for(self, row: Row, which: str) -> Ack | None:
        resolved = self._known(row)
        if resolved is None:
            return None
        return self._acks.get(resolved.after_ack if which == "ack" else resolved.after_fail)

    def _known(self, row: Row) -> Resolved | None:
        if row.flaw or self._missing(row):
            return None
        return self._records()[row.kind].resolved(row.variant)

    # ── такты ядра: письмо и уборка ──────────────────────────────────────────

    def escalate(self) -> int:
        """Снять вышедшие по сроку строки; письма по ждущим событиям администратору, чей срок без подтверждения
        вышел (у установки без интерфейса — по записям с письмом «сразу», не ушедшим при выпуске); затем долги
        действий. Ответ — сколько писем ушло."""
        now = self._clock.now()
        self._letters.unclaim_once()
        self._letters.flush()
        self._outbox.expire(str(self._clock.moment(now)))
        absent = self._absent()
        sent = 0
        for row in self._outbox.waiting(str(self._clock.moment(now)), (ADMIN,)):
            resolved = self._known(row)
            if row.mailed or resolved is None:
                continue
            if absent:
                due = resolved.mail_now
            else:
                due = resolved.escalate is not None and now - self._clock.parse(row.at) >= resolved.escalate
            if due and self._mail(row.seq, escalated=not absent):
                sent += 1
        # долги — последними: действие долга ждёт службу хоста под замком записи, письма и снятие его не ждут
        self._pay(now)
        return sent

    def _mail_after(self, seq: int) -> None:
        self._mail(seq)

    def _pay(self, now: datetime) -> None:
        """Долги действий — по строке своей транзакцией «действие + долг закрыт», после отказа — с отступом
        (`debts.py`). Отказ действия или ядра (замок записи занят) — строка журнала раз на строку за жизнь процесса,
        такт идёт к следующей. Записи, варианта или действия больше нет — долг закрыт строкой журнала."""
        for row in self._outbox.owed():
            if not self._debts.due(row.seq, now):
                continue
            try:
                self._pay_one(row)
            except (ActionFailed, KernelError) as e:
                if self._debts.failed(row.seq, now):
                    log.error("строка %d: долг действия не закрыт — повтор с отступом", row.seq,
                              exc_info=e.__cause__ if isinstance(e, ActionFailed) else e)
                continue
            self._debts.closed(row.seq)

    def _pay_one(self, row: Row) -> None:
        ack = self._ack_for(row, "fail" if row.state == FAILED else "ack")
        if ack is None:
            log.warning("строка %d (%s): действия по исходу больше нет — долг закрыт без него", row.seq,
                        _name(row.kind, row.variant))
            self._outbox.paid(row.seq)
            return
        with self._kernel.tx(immediate=True):
            run(ack, row)
            self._outbox.paid(row.seq)
        log.info("строка %d: долг действия закрыт", row.seq)

    def _mail(self, seq: int, *, escalated: bool = False) -> bool:
        return self._letters.send(seq, escalated=escalated, nobot=self._absent)

    def purge(self) -> int:
        """Суточная уборка: события, которые уже не ждут, — по сроку хранения и потолку; строка с долгом
        действия остаётся, пока долг не закрыт."""
        before = str(self._clock.moment(self._clock.now() - timedelta(days=KEEP_DAYS)))
        return self._outbox.purge(before, KEEP_ROWS, PURGE_BATCH)


__all__ = ["DIGEST_AFTER", "DIGEST_IDLE", "DIGEST_OVER", "KEEP_DAYS", "KEY_MAX", "LATE", "Queue",
           "fold_key"]
