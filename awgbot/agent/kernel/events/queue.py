"""queue.py — выпуск событий по каталогу и их доставка подписчикам.

Выпуск. Модуль называет событие, вариант, адресатов и поля; всё остальное —
срочность, срок жизни, нить, «один раз» — читается из каталога
(`proto/events.toml`). Событие сверяется с каталогом: имя, вариант, роли
адресатов, поля по схеме. Несоответствие в тестах (`strict`) — отказ на месте
выпуска; в работе — строка ошибки в журнале и событие с пометкой `flaw`
администратору: его покажут запасным шаблоном, молча ничто не пропадёт.
Запись ложится в транзакцию действия, которое событие выпустило.

Очередь. Строка на адресата ждёт подтверждения подписчика или срока жизни.
Событие нити вытесняет более ранние ждущие события той же нити у того же
адресата; срочное вытесняется только отбоем своей нити — и тем же событием
(имя и вариант) посвежее: его отметка письма переходит новому. Событие с ключом
«один раз», которое этому адресату уже выпускалось, не выпускается.

Доставка. Подписчик (интерфейс) берёт ждущие события по порядку (`pull`) и
подтверждает каждое (`ack`) исходом: доставлено — строка подтверждена и тем
же шагом исполняется действие «после доставки» события (одна транзакция:
либо оба, либо ни одного); канал не ответил — событие ждёт дальше, а событию
с письмом «сразу» пишется письмо; адресату не доставить — строка снята.
После простоя интерфейса несрочные события одному адресату сводятся в одно
(`Digest`), срочные идут по одному.

Письмо. Событие с эскалацией, не подтверждённое за её срок, отдаётся
почтальону (`escalate`); отметка письма ставится до отправки и снимается,
если письмо не ушло.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, time, timedelta
from typing import Callable, Final, Iterable, Mapping, Sequence

from awgbot.proto import events_load
from awgbot.proto.events_load import Resolved

from ..clock import STORE_TZ, Clock
from ..db import Kernel
from .items import DELIVERED, FAILED_NETWORK, FAILED_OTHER, OUTCOMES, Batch, Digest, Event, To
from .outbox import CRITICAL, Outbox

log = logging.getLogger("awgbot.kernel.events")

ADMIN: Final = "admin"
ROLE_WIDE: Final = ("admin", "peer_admin")           # роли, которым можно сказать, не называя участника
# сводка после простоя: ждущих несрочных у адресата больше и старший ждёт дольше, чем интерфейс молчит
# между тактами (просто много событий разом — не простой: они идут по одному), — или старшему больше часа
DIGEST_OVER: Final = 10
DIGEST_IDLE: Final = timedelta(minutes=2)
DIGEST_AFTER: Final = timedelta(hours=1)
UNTIL_DEFAULT: Final = timedelta(hours=24)          # срок события «до момента», когда момент не назван
KEEP_DAYS: Final = 14                                # сколько помнятся события, которые уже не ждут
KEEP_ROWS: Final = 5000
PURGE_BATCH: Final = 500
FLAW_KIND: Final = "kind"
FLAW_VARIANT: Final = "variant"
FLAW_TO: Final = "to"
FLAW_STAGE: Final = "stage"
FLAW_ACTIONS: Final = "actions"

AfterAck = Callable[[Event], None]
Mailer = Callable[[Event], bool]

_strict_default = False


def strict_by_default(on: bool) -> None:
    """Строгий режим по умолчанию для очередей, собранных без явного `strict`: событие не по
    каталогу — отказ на месте выпуска. Включает прогон тестов; в работе — выключен."""
    global _strict_default
    _strict_default = bool(on)


class EmitError(ValueError):
    """Событие не сошлось с каталогом (только в режиме `strict`)."""


class Events:
    """Очередь событий агента: выпуск, подписка, подтверждение."""

    def __init__(self, kernel: Kernel, *, clock: Clock | None = None, strict: bool | None = None,
                 catalog: Mapping[str, events_load.Record] | None = None) -> None:
        """Сборка без своего интерфейса доставки (шлюз без бота) называет это потом — `own_channel_by`:
        у неё письмо — основной канал, а не запасной."""
        self._outbox: Final = Outbox(kernel)
        self._kernel: Final = kernel
        self._clock: Final = clock if clock is not None else Clock()
        self._strict: Final = _strict_default if strict is None else strict
        self._catalog: Final = catalog
        self._after: dict[str, AfterAck] = {}
        self._mailer: Mailer | None = None
        self._listeners: list[Callable[[], None]] = []
        self._own_channel: Callable[[], bool] = lambda: True
        self._eager: frozenset[str] = frozenset()
        self._dirty = False                           # выпущено, коммит ещё не объявлен подписчикам
        kernel.on_commit(self._committed)

    # ── сборка ───────────────────────────────────────────────────────────────

    def on_ack(self, name: str, fn: AfterAck) -> None:
        """Действие «после доставки» с именем из каталога (`after_ack`). Исполняется один раз,
        в транзакции подтверждения: его отказ — подтверждения нет, событие доставят снова. Тем же
        именем запись может назвать действие исхода «адресату не доставить» (`after_fail`): повтора
        события не будет, и то, что держалось «до доставки» (метка, отметка), снимает оно."""
        if name in self._after:
            raise ValueError(f"действие после доставки {name!r} уже названо")
        self._after[name] = fn

    def on_emitted(self, fn: Callable[[], None]) -> None:
        """Повод подписчику: событие выпущено и его транзакция закоммичена. Зовётся из нити
        коммита — подписчик только ставит себе отметку (будит свой такт)."""
        self._listeners.append(fn)

    def _committed(self, kind: str) -> None:
        if not self._dirty:
            return
        self._dirty = False
        for fn in tuple(self._listeners):
            try:
                fn()
            except Exception as e:                    # noqa: BLE001 — подписчик не роняет запись
                log.warning("подписчик очереди событий: %s", e)

    def mail_by(self, mailer: Mailer) -> None:
        """Почтальон: пишет письмо по событию, ответ — ушло ли."""
        self._mailer = mailer

    def own_channel_by(self, own: Callable[[], bool], *, eager: Iterable[str] = ()) -> None:
        """Есть ли у установки свой интерфейс доставки (бот). Нет — письмо становится основным
        каналом: событию с письмом (эскалация или «сразу») оно уходит без ожидания срока, первым же
        тактом писем. `eager` — действия «после доставки», которые без своего интерфейса исполняются
        при выпуске: подтверждать событие некому (его прочтут в терминале когда-нибудь), а от
        действия зависит, скажется ли следующее (взвод и снятие серии тревог). Такое действие обязано
        быть безвредным при повторе: показ в терминале исполнит его ещё раз."""
        self._own_channel = own
        self._eager = frozenset(eager)

    def withdraw(self, thread: str, to: To | None = None) -> int:
        """Снять ждущие события нити: условие, о котором они говорили, кончилось само (на вопрос
        ответили, пересылка закрыта) — человеку говорить не о чем. Ответ — сколько снято."""
        gone = self._outbox.withdraw(thread, to)
        if gone:
            log.info("события нити %s сняты — %d", thread, gone)
        return gone

    def _records(self) -> Mapping[str, events_load.Record]:
        return self._catalog if self._catalog is not None else events_load.catalog()

    # ── выпуск ───────────────────────────────────────────────────────────────

    def emit(self, kind: str, variant: str = "", fields: Mapping[str, object] | None = None, *,
             to: Sequence[To] | None = None, quiet: bool = False,
             actions: Sequence[str] | None = None) -> tuple[int, ...]:
        """Выпустить событие. `to` — адресаты (роль и участник); не названы — администратор.
        `quiet` — понизить срочность до «без звука» (повтор уже сказанного); повысить её место
        выпуска не может. `actions` — оставить из допустимых кнопок события только эти (не названы —
        все допустимые). Ответ — номера строк очереди (пусто — событие уже говорилось)."""
        data = dict(fields or {})
        resolved, flaw = self._resolve(kind, variant, data, to)
        if not flaw and resolved is not None and actions is not None and not set(actions) <= set(resolved.actions):
            resolved, flaw = None, FLAW_ACTIONS
        if flaw:
            if self._strict:
                raise EmitError(f"событие {kind}{'.' + variant if variant else ''} не по каталогу: {flaw}")
            # значения полей в журнал не идут: среди них бывают имена и адреса
            log.error("событие %s%s не по каталогу (%s) — уйдёт администратору запасным шаблоном",
                      kind, "." + variant if variant else "", flaw)
            self._dirty = True
            return self._outbox.put(at=self._clock.moment(), kind=kind, variant=variant, urgency="normal",
                                    fields="{}", thread="", dedup="", until="", flaw=flaw, to=(To(ADMIN),))
        assert resolved is not None
        rcpt = tuple(to) if to is not None else (To(ADMIN),)
        now = self._clock.now()
        thread = resolved.thread.key(data, variant) if resolved.thread is not None else ""
        dedup = resolved.dedup.key(data, variant) if resolved.dedup is not None else ""
        urgency = "silent" if quiet and resolved.urgency != "silent" else resolved.urgency
        with self._kernel.tx():
            if dedup:
                rcpt = tuple(one for one in rcpt if not self._outbox.said(kind, dedup, one))
                if not rcpt:
                    return ()
            self._dirty = True                        # до записи: коммит этой транзакции разбудит подписчиков
            mailed: dict[To, str] = {}
            if thread:
                for one in rcpt:
                    # то же событие в своей нити — свежим вместо ждущего (и срочного): тревога, которую
                    # такт повторяет, пока она не дошла, не копится десятками за время простоя канала
                    mark = self._outbox.supersede(thread, kind, variant, one)
                    if mark:
                        mailed[one] = mark
                    self._outbox.replace(thread, one, critical_too=resolved.clears)
            seqs = self._outbox.put(at=self._clock.moment(now), kind=kind, variant=variant, urgency=urgency,
                                    fields=json.dumps(data, ensure_ascii=False, sort_keys=True),
                                    thread=thread, dedup=dedup, until=self._until(resolved, data, now), flaw="",
                                    to=rcpt, actions=tuple(actions) if actions is not None else resolved.actions)
            for one, seq in zip(rcpt, seqs):
                if one in mailed:
                    self._outbox.mailed_put(seq, mailed[one])   # письмо о том же уже ушло — второго не будет
            fn = self._after.get(resolved.after_ack) if resolved.after_ack in self._eager else None
            if fn is not None and not self._own_channel():
                for seq in seqs:
                    row = self._outbox.get(seq)
                    if row is not None:
                        fn(row)                           # без своего интерфейса — при выпуске (см. `own_channel_by`)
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
        if resolved.stage:
            return None, FLAW_STAGE
        for one in (to if to is not None else (To(ADMIN),)):
            if one.role not in resolved.audience or (one.role not in ROLE_WIDE and one.pid <= 0) or one.pid < 0:
                return None, FLAW_TO
        if to is not None and not to:
            return None, FLAW_TO
        problem = events_load.check_fields(resolved, fields)
        return (None, problem) if problem else (resolved, "")

    def _until(self, resolved: Resolved, fields: Mapping[str, object], now: datetime) -> str:
        ttl = resolved.ttl
        if ttl.kind == "none":
            return ""
        if ttl.kind == "span":
            return str(self._clock.moment(now + ttl.span))
        if ttl.kind == "until":
            end = fields.get(ttl.field)
            if not end:                                   # срок назван необязательным полем, и его нет — сутки
                return str(self._clock.moment(now + UNTIL_DEFAULT))
            return str(self._clock.moment(self._clock.parse(str(end))))
        day = now.astimezone(STORE_TZ).date() + timedelta(days=1)       # до конца суток выпуска
        return str(self._clock.moment(datetime.combine(day, time.min, STORE_TZ)))

    # ── подписка ─────────────────────────────────────────────────────────────

    def pull(self, channel: str, since: int = 0, limit: int = 50, *, roles: Iterable[str] | None = None,
             digest: bool = True) -> Batch:
        """Ждущие события подписчику `channel` с номера больше `since`, по порядку; вышедшие по
        сроку перед этим снимаются. `roles` — подписчик умеет доставлять только этим ролям.
        `digest` — после простоя свести несрочное одному адресату в сводку."""
        now = self._clock.now()
        self._outbox.expire(str(self._clock.moment(now)))
        waiting = self._outbox.waiting(since, 0, roles)
        if not digest:
            return Batch(tuple(waiting[:limit] if limit > 0 else waiting))
        singles, digests = self._digest(waiting, now)
        return Batch(tuple(singles[:limit] if limit > 0 else singles), tuple(digests))

    def _digest(self, waiting: Sequence[Event], now: datetime) -> tuple[list[Event], list[Digest]]:
        calm: dict[To, list[Event]] = {}
        for ev in waiting:
            if ev.urgency != CRITICAL and not ev.flaw:
                calm.setdefault(ev.to, []).append(ev)
        folded: dict[int, To] = {}
        digests: list[Digest] = []
        for to, rows in calm.items():
            oldest = self._clock.parse(rows[0].at)
            waited = now - oldest
            if (len(rows) > DIGEST_OVER and waited >= DIGEST_IDLE) or (len(rows) > 1 and waited > DIGEST_AFTER):
                groups: dict[str, int] = {}
                for ev in rows:
                    group = self._group(ev)
                    groups[group] = groups.get(group, 0) + 1
                    folded[ev.seq] = to
                digests.append(Digest(to, groups, tuple(ev.seq for ev in rows),
                                      sum(1 for ev in rows if ev.mailed)))
        return [ev for ev in waiting if ev.seq not in folded], digests

    def _group(self, ev: Event) -> str:
        record = self._records().get(ev.kind)
        if record is None or (ev.variant and ev.variant not in record.variants):
            return ev.kind.split("_")[1] if ev.kind.count("_") > 1 else "service"
        return record.resolved(ev.variant).digest

    def pending(self, roles: Iterable[str] | None = None) -> list[Event]:
        """Ждущие события как есть (команде терминала): без сводки и без снятия по сроку."""
        return self._outbox.waiting(0, 0, roles)

    def waiting_count(self, role: str = ADMIN) -> int:
        """Сколько событий ждёт роль `role`, не дождавшись конца срока жизни: строка, чей срок вышел,
        не в счёт, хотя снять её некому. Очередь не меняется (ни снятия по сроку, ни сводки) — это
        чтение для счётчика непрочитанного, который снимок шлюза несёт серверу."""
        now = str(self._clock.moment())
        return sum(1 for ev in self._outbox.waiting(0, 0, (role,)) if not (ev.until and ev.until <= now))

    def recent(self, last: int = 20, area: str = "", before: int = 0) -> list[Event]:
        """Последние события с исходами; `area` — только этой области; `before` — только с номером
        меньше (страница вглубь)."""
        return self._outbox.recent(last, f"evt_{area}_" if area else "", before)

    # ── подтверждение ────────────────────────────────────────────────────────

    def ack(self, channel: str, seq: int, outcome: str = DELIVERED) -> bool:
        """Исход доставки строки `seq` подписчиком `channel`. Ответ — принят ли исход (строка
        ждала). Первый подтвердивший — тот, чьё подтверждение записано."""
        if outcome not in OUTCOMES:
            raise ValueError(f"исхода доставки {outcome!r} нет")
        now = str(self._clock.moment())
        if outcome == FAILED_OTHER:
            with self._kernel.tx(immediate=True):
                ev = self._outbox.get(seq)
                if ev is None or not self._outbox.fail(seq, channel, now):
                    return False
                resolved = self._known(ev)
                fn = self._after.get(resolved.after_fail) if resolved is not None and resolved.after_fail else None
                if fn is not None:
                    fn(ev)                                # отказ — исход не записан: событие возьмут снова
            log.warning("%s → %s: адресату не доставить (%s) — повтора не будет", ev.name, ev.role, channel)
            return True
        if outcome == FAILED_NETWORK:
            ev = self._outbox.get(seq)
            if ev is None or ev.state != "new":
                return False
            resolved = self._known(ev)
            if resolved is not None and resolved.mail_now and ev.role == ADMIN:
                self._mail(seq)
            return True
        with self._kernel.tx(immediate=True):
            ev = self._outbox.ack(seq, channel, now)
            if ev is None:
                return False
            resolved = self._known(ev)
            fn = self._after.get(resolved.after_ack) if resolved is not None and resolved.after_ack else None
            if fn is not None:
                fn(ev)                                    # отказ — откат подтверждения: доставят снова
        log.info("%s → %s: доставлено (%s)", ev.name, ev.role, channel)
        return True

    def ack_many(self, channel: str, seqs: Iterable[int], outcome: str = DELIVERED) -> int:
        """Исход сводки: тот же исход каждой её строке; ответ — сколько строк его приняли."""
        return sum(1 for seq in seqs if self.ack(channel, seq, outcome))

    def _known(self, ev: Event) -> Resolved | None:
        record = self._records().get(ev.kind)
        if record is None or ev.flaw or (ev.variant not in record.variants and (ev.variant or record.variants)):
            return None
        return record.resolved(ev.variant)

    # ── письмо ───────────────────────────────────────────────────────────────

    def escalate(self) -> int:
        """Ждущие события администратору с эскалацией, чей срок без подтверждения вышел, —
        почтальону; ответ — сколько писем ушло. Зовёт такт."""
        now = self._clock.now()
        # срок жизни ждущих снимает и этот такт: у установки без интерфейса забирать их некому
        self._outbox.expire(str(self._clock.moment(now)))
        sent = 0
        own = self._own_channel()
        for ev in self._outbox.waiting(0, 0, (ADMIN,)):
            resolved = self._known(ev)
            if ev.mailed or resolved is None:
                continue
            if own:
                due = resolved.escalate is not None and now - self._clock.parse(ev.at) >= resolved.escalate
            else:
                # своего интерфейса нет: письмо — основной канал, ждать срока некого
                due = resolved.escalate is not None or resolved.mail_now
            if due and self._mail(ev.seq):
                sent += 1
        return sent

    def _mail(self, seq: int) -> bool:
        if self._mailer is None:
            return False
        ev = self._outbox.mail_claim(seq, str(self._clock.moment()))
        if ev is None:
            return False
        try:
            ok = bool(self._mailer(ev))
        except Exception as e:                            # noqa: BLE001 — почта не роняет доставку
            log.warning("письмо по событию %s не ушло: %s", ev.name, e)
            ok = False
        if not ok:
            self._outbox.mail_release(seq)
            return False
        log.info("%s → %s: письмом", ev.name, ev.role)
        return True

    # ── уборка ───────────────────────────────────────────────────────────────

    def purge(self) -> int:
        """Суточная уборка: события, которые уже не ждут, — по сроку хранения и потолку."""
        before = str(self._clock.moment(self._clock.now() - timedelta(days=KEEP_DAYS)))
        return self._outbox.purge(before, KEEP_ROWS, PURGE_BATCH)
