"""channel — канал конфигурации сервер ↔ шлюз на стороне сервера: слушатель на адресах линков, сессии слотов и
сопряжения, первое слово (линия выпусков), раздача слов частям и верхним, слова сервера, такты модуля.

Часть модуля (`_ports.ChannelPart`) — `Part(ctx, transport=None)`. Устройство:
- `transport.py` — шов транспорта: откуда слушатель берёт соединения (по умолчанию — TCP на адресах линков);
- `server.py` — долгая задача `slots.channel`: слушатели, приём, пределы, первое слово, ключи канала;
- `session.py` — сессия: нонсы, `seq`, запись и чтение строк конверта, счёт байт канала (`live.channel_add`);
- `registry.py` — живые сессии по слотам, вытеснение второй сессией;
- `inbound.py` — обычная сессия: открытие, порядок первых слов, раздача слов (`Words`, `Rider`), закрытие;
- `join.py` — сессия сопряжения (`Pairing`); `line.py` — «голая карточка»; `deliver.py` — слово `role`; `facts.py`
  — канал чтением; `record.py` — записи о сессии в базе; `silent.py` — «шлюз молчит» и отбой, шаг такта живости;
  `skew.py` — расхождение часов;
- `calls.py` — вызов агента шлюза через сервер: слово `call` живой сессии слота, ожидание `ret`.

**Как тест подаёт соединение слушателю.** Транспорт — аргумент сборки (`slots.build.build(…, transport=…)`, части —
`Part(ctx, transport=…)`): объект с `listen(addr, port) -> Listener`, у `Listener` — `accept(timeout_s) -> Conn |
None` и `close()`. Соединение — `transport.Conn`: `local` (адрес сервера в /30), `peer` (адрес шлюза), `readline`,
`write`, `close`; годится `wire.sockconn.SockConn` над одной стороной `socket.socketpair()` либо соединение в
памяти. Вторая сторона — у теста: он пишет строки GL1 шлюза и читает ответы сервера (провод — `agent/wire`). Задачу
слушателя тест запускает сам: `Built.tasks` — `Task("slots.channel", run, wake=…)`, `run(stop)` в своём потоке;
остановка — `stop.set()` и побудка задачи `wake()`, как у ядра. Срок первого слова считается монотонными часами
сборки (`monotonic`).

Слушатель сверяет состав адресов на старте задачи, каждым тактом живости, при `drop` и по `relisten` (как в 4.2.0:
старт, такт живости, ход сопряжения); адрес, на котором слушателя ещё нет, ждёт следующей сверки.

Правила сессии, взятые из 4.2.0: слово чужой стороны (шлюз прислал вид сервера) и незнакомый вид — пропуск со
строкой журнала раз на вид за сессию, сессия цела; предела частоты слов в сессии нет (сессию держит ключ канала,
повтор отсекает `seq`); вытеснение второй сессией отказа не пишет (новая сессия при открытии и так снимает
прежний отказ).
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final, Mapping

from awgbot.agent.kernel.sched import Job, Task
from awgbot.agent.kernel.scheddue import CLOCK_STEP_S, Past
from awgbot.agent.slots import _slot
from awgbot.agent.slots import jobs as slot_jobs
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.channel import deliver, facts, record, silent, skew, uplink
from awgbot.agent.slots.channel.calls import Calls
from awgbot.agent.slots.channel.inbound import emit
from awgbot.agent.slots.channel.registry import Registry
from awgbot.agent.slots.channel.server import Server
from awgbot.agent.slots.channel.session import Sess
from awgbot.agent.slots.channel.transport import Tcp, Transport
from awgbot.agent.slots.model import Channel, SlotId
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.kinds import Json, Kind
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.slots")

RIDER_FAMILIES: Final = frozenset({"upd"})
DEAD_S: Final = 600                     # с — рукопожатие линка старше (или не было): сессии не быть
DELIVER_EVERY: Final = 4                # тактов живости между сверками доставки
# тактов живости между суждениями «шлюз молчит»: пороги — минуты, а при закрытых сессиях суждение — единственное
# чтение рукопожатия за такт; раз в две минуты, а не каждые 30 с
SILENT_EVERY: Final = 4


class Part:
    """`_ports.ChannelPart`."""

    def __init__(self, ctx: Ctx, transport: Transport | None = None) -> None:
        self._ctx: Final = ctx
        self._reg: Final = Registry()
        self._role_lock: Final = threading.Lock()
        self._calls: Final = Calls(ctx, self._reg)
        self._server: Final = Server(ctx, transport if transport is not None else Tcp(), self._reg, self._role_to,
                                     self._calls)
        self._past: Final = Past(ctx.clock.monotonic, lambda: ctx.clock.now().timestamp())
        self._moved = 0.0                                 # переводы часов, о которых шлюзы уже спрошены
        self._silent: Final = silent.Watch(ctx, self._past)
        self._uplinks: Final = uplink.Watch(ctx)
        self._ticks = 0

    # ── чтения ───────────────────────────────────────────────────────────────
    # Реестр сессий — до снимка базы: сессия, которую он назвал живой, уже записана (запись о сессии коммитится
    # раньше, чем сессия встаёт живой), и снимок, начатый после, её запись видит. Прочитай реестр внутри снимка —
    # сессия, открывшаяся между началом снимка и чтением реестра, вышла бы «на связи» без момента открытия.
    def channels(self) -> list[Channel]:
        c = self._ctx
        live = self._reg.lives()
        with c.store.snapshot():
            return [facts.channel(c, live.get(row.id), row) for row in c.store.rows.all()]

    def channel(self, slot: SlotId) -> Channel:
        c = self._ctx
        sess = self._reg.live(slot)
        with c.store.snapshot():
            return facts.channel(c, sess, _slot.row_of(c, slot))

    def channel_alive(self, slot: SlotId) -> bool:
        _slot.row_of(self._ctx, slot)
        return self._reg.live(slot) is not None

    def seen_at(self, slot: SlotId) -> Moment | None:
        return record.seen_at(self._ctx, slot)

    def session_key(self, slot: SlotId) -> bytes | None:
        sess = self._reg.held(slot)                       # фиксация смены ключей сверяет ключ до первого слова
        return None if sess is None else sess.key

    # ── слова сервера ────────────────────────────────────────────────────────
    def say(self, slot: SlotId, kind: Kind, body: Mapping[str, Json]) -> bool:
        _slot.row_of(self._ctx, slot)
        word = kinds.WORDS.get(kind)
        if word is None or word.side != "server" or word.family not in RIDER_FAMILIES:
            raise ApiError("invalid", {"path": "kind", "why": "family"})
        try:
            kinds.build(kind, body)
        except kinds.WordError as e:
            raise ApiError("invalid", {"path": f"body.{e.field}" if e.field else "body", "why": e.why}) from None
        sess = self._reg.live(slot)
        return sess is not None and sess.send(kind, body, self._ctx.clock.now().timestamp())

    def send(self, slot: SlotId, kind: Kind, body: Mapping[str, Json]) -> bool:
        phase = kinds.WORDS[kind].phase
        joined = self._reg.join(slot) if "join" in phase else None
        # вид только фазы сопряжения (отказ, код, секреты заявки) обычной сессии не идёт — как в 4.2.0
        sess = joined if joined is not None or "live" not in phase else self._reg.live(slot)
        return sess is not None and emit(self._ctx, sess, ((kind, body),))

    def relay(self, slot: SlotId, line: str, act: bool, wait_ms: int) -> str:
        return self._calls.call(int(slot), line, act, wait_ms / 1000)

    def role(self, slot: SlotId | None) -> None:
        targets = [s for s in (self._reg.live(slot),) if s is not None] if slot is not None else \
            [s for s in self._reg.all() if s.kind == "slot" and s.opened and s.alive]
        for sess in targets:
            try:
                self._role_to(sess, again=True)
            except Exception as e:                        # noqa: BLE001 — роль прочим всё равно уходит
                log.warning("slots: слово role слоту %s: %s", sess.slot, e)

    def _role_to(self, sess: Sess, again: bool = False) -> bool:
        """`role` сессии — если тело сменилось (первое — всегда). `False` — сессия кончилась или слота нет. `again`
        — повтор при смене тела (такт, правки): сессии, чьё первое слово ещё не ушло из открытия, он не шлёт — первым
        словом стал бы `role` раньше шага смены ключей, и шлюз закрепил бы выбор не тех ключей."""
        with self._role_lock:                             # сверка и запись одним шагом: тела не обгоняют друг друга
            if again and sess.role_sent is None:
                return sess.alive
            body = deliver.body(self._ctx, sess.slot)
            if body is None:
                return False
            if body == sess.role_sent:
                return sess.alive
            sess.role_sent = body
            return sess.send("role", body, self._ctx.clock.now().timestamp())

    def uplinks(self) -> None:
        self._uplinks.tick(self._reg.lives())

    def drop(self, slot: SlotId, key: bytes | None = None) -> None:
        for sess in self._reg.of_slot(slot):
            if key is None or sess.key == key:
                sess.close()
        self._server.poke()

    def relisten(self) -> None:
        self._server.poke()

    # ── объявления ядру ──────────────────────────────────────────────────────
    def jobs(self) -> tuple[Job, ...]:
        return slot_jobs.jobs(self._ctx, self.liveness)

    def tasks(self) -> tuple[Task, ...]:
        return slot_jobs.tasks(self._server.run, self._server.poke)

    # ── такт живости ─────────────────────────────────────────────────────────
    def liveness(self) -> Moment | None:
        """Порядок такта: состав слушателей → сессии → роли → расхождение часов, если часы
        сервера перевели → каждый четвёртый такт, начиная с первого, молчание шлюзов (`silent`) → каждый четвёртый такт сверка доставки
        (документ, затем фиды, службы соседей, свои списки) и «последний раз на связи». Сроки смены ключей и заявок
        и I1 — шаги над хостом, свой такт (`jobs.TERMS`). Сбой шага — строка журнала, следующие шаги идут."""
        p = self._ctx.parts
        self._ticks += 1
        self._server.poke()
        shakes = facts.Shakes(self._ctx)                  # одно чтение рукопожатия линка на такт
        self._step("сессии", lambda: self._sweep(shakes))
        self._step("роли", lambda: self.role(None))
        self._step("расхождение часов", self._recheck)
        if (self._ticks - 1) % SILENT_EVERY == 0:         # первый такт процесса — уже суждение (отсчёт его)
            self._step("молчание шлюзов", lambda: self._silent.tick(self._reg.lives(), shakes))
        if self._ticks % DELIVER_EVERY == 0:
            self._step("сверка доставки документа", lambda: p.cfg.deliver(None))
            self._step("сверка доставок шлюзу", lambda: p.gw.deliver(None))
            self._step("время связи", lambda: self._seen(shakes))
        return None

    def _step(self, what: str, fn: Callable[[], object]) -> None:
        try:
            fn()
        except Exception as e:                            # noqa: BLE001 — шаг такта не роняет прочие
            log.warning("slots: такт живости — %s: %s", what, e)

    def _sweep(self, shakes: facts.Shakes) -> None:
        """Сессии снятых слотов (уход записи устройства, снятие) и сессии мёртвых линков — прочь; сессии сопряжения
        заявок, которых больше нет, — тоже."""
        c = self._ctx
        rows = {r.id: r for r in c.store.rows.all()}
        for sess in self._reg.all():
            if sess.kind == "join":
                continue
            row = rows.get(sess.slot)
            if row is None:
                log.info("slots: слот %s снят — сессия канала закрыта", sess.slot)
                sess.close()
                continue
            if sess.kind != "slot" or not sess.opened:
                continue
            known, at = shakes.of(row.link_if)
            hs_age = facts.age(c, at)
            if known and (hs_age is None or hs_age > DEAD_S):
                log.info("slots: линк слота %s мёртв (рукопожатие %s) — сессия канала закрыта", sess.slot,
                         "не было" if hs_age is None else f"{int(hs_age)} с назад")
                sess.close()
        joins = [s for s in self._reg.all() if s.kind == "join"]
        if joins:
            listen = {int(slot) for slot, _net in c.parts.join.pairing().listen()}
            for sess in joins:
                if sess.slot not in listen:
                    sess.close()

    def _recheck(self) -> None:
        """Часы сервера перевели — расхождение с каждым шлюзом другое, а шлюзы об этом не знают и молчат."""
        moved = self._past.moved()
        if abs(moved - self._moved) >= CLOCK_STEP_S:
            self._moved = moved
            for sess in self._reg.lives().values():
                emit(self._ctx, sess, skew.ask(self._ctx, sess))

    def _seen(self, shakes: facts.Shakes) -> None:
        c = self._ctx
        fresh: list[int] = []
        for sess in self._reg.all():
            if sess.kind != "slot" or not sess.opened or not sess.alive:
                continue
            row = c.store.rows.get(sess.slot)
            if row is None:
                continue
            known, at = shakes.of(row.link_if)
            hs_age = facts.age(c, at)
            if known and hs_age is not None and hs_age <= facts.FRESH_S:
                fresh.append(sess.slot)
        record.seen(c, fresh)

    # ── для тестов и диагностики ─────────────────────────────────────────────
    def listening(self) -> list[tuple[str, int]]:
        """Поднятые слушатели (адрес, порт)."""
        return self._server.listening()


__all__ = ["DEAD_S", "DELIVER_EVERY", "Part", "RIDER_FAMILIES", "SILENT_EVERY"]
