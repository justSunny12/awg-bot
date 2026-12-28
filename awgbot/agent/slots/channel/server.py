"""server.py — слушатель канала (долгая задача `slots.channel`): адреса линков, приём соединений, первое слово.

Слушатель живёт ТОЛЬКО на адресах линков — по слушателю на адрес линка слота и линка заявки сопряжения (у слота
чужой линии — тоже: шлюз должен прийти снова после обновления) и на каждом открытом порту канала (нынешний и
прежние, пока шлюзы не перешли — `CfgPart.channel_ports`). Публичный адрес сервера порт канала не показывает;
соединение всегда открывает шлюз. Состав сверяется на старте задачи и по слову части (`poke`: такт живости,
снятие слота, линк заявки появился или ушёл) — как в 4.2.0, где слушатели перевешивались стартом, тактом живости и
ходом сопряжения; адрес не поднят (линк не встал) — не ошибка, строка журнала раз на причину, следующая сверка
повторит.

Соединение: слот — пара «на какой адрес пришли» и «каким ключом сошлась подпись». Адреса сторон /30 называют слот
(строка) и заявку сопряжения; ключи — ключ канала заявки (`Pairing.key`) и ключ канала слота из шлюзовой стороны
его линка (`link.slot_side`, читается заново на каждое соединение: после замены устройства номер тот же, ключ
новый). Слот узнаётся по паре адресов соединения (адрес сервера и адрес шлюза в /30 линка, как в 4.2.0): шлюз
слота на адресе линка другого слота — не сессия, отказ `wrong_slot` слоту этого шлюза (чей адрес слушали — ни при
чём; живую сессию отказ не трогает); адрес шлюза ничей — отказа не пишется никому. До первого слова шлюза сервер молчит;
нет его за `FIRST_LINE_S` по монотонным часам сборки — соединение закрыто, отказ `hello_timeout` (если живой сессии
слота нет: живую сессию оно не трогает). Постоянная часть первого слова (`kinds.first`):
- сошлось ключом заявки — сессия сопряжения (`join.py`); другая линия — `need_release` и заявке
  `Pairing.refused`; не форма 5.x — приветствие не по форме (разрыв, как у прочего не по форме);
- сошлось ключом слота: не форма 5.x — приветствие не по форме (разрыв с отказом `damaged`, как у прочего не по
  форме); форма 5.x другой линии — состояние «чужая линия» (`line.py`) и одно слово `need_release`; линия сервера —
  обычная сессия (`inbound.py`), в том числе `hello` с полями сопряжения после переключения на постоянные ключи.
  Нонс шлюза сверяется раньше остального тела: `hello` формы 5.x без нонса или с нонсом не по форме — разрыв с
  отказом `nonce` (постоянная часть на месте); прочее поле не по форме — `damaged`.

Пределы: соединений одновременно — `CONN_MAX`, ещё не приславших первое слово — `PENDING_MAX` (из них на один
линк — `PENDING_PER_LINK`: молчащие соединения одного слота не закрывают вход прочим); новых соединений на
адрес — не больше `RATE_BURST` за `RATE_WINDOW_S` (шлюз стучится в цикле); строка — не длиннее
`envelope.MAX_LINE`. Лишнее закрывается сразу, без чтения. Остановка закрывает слушатели и сессии и ждёт потоки
соединений не дольше `STOP_WAIT_S`.

Ожидания без шага: задача ждёт слова «сверь состав» или побудки на остановку (`Task.wake` — `poke`), поток приёма —
соединения или закрытия слушателя, поток сессии — строки или закрытия соединения; в простое канал процесс не будит.
"""
from __future__ import annotations

import logging
import threading
from collections import deque
from typing import Callable, Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.channel import inbound, join, line, record, skew
from awgbot.agent.slots.channel.calls import Calls
from awgbot.agent.slots.channel.registry import Registry
from awgbot.agent.slots.channel.session import LINE_LIMIT, Sess
from awgbot.agent.slots.channel.transport import Conn, Listener, Transport
from awgbot.agent.slots.model import CHANNEL_PORT, SlotId
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire import envelope, keys
from awgbot.agent.wire.sockconn import TooLong
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.kinds import First, Json
from awgbot.agent.wire.gwchan.link import link_hosts
from awgbot.proto import release as own_release
from awgbot.proto.types import IfName

log = logging.getLogger("awgbot.agent.slots")

STOP_STEP_S: Final = 0.1                # с — шаг ожидания потоков соединений на остановке
FIRST_LINE_S: Final = envelope.FIRST_LINE_S
CONN_MAX: Final = 64
PENDING_MAX: Final = 16
PENDING_PER_LINK: Final = 3             # из них на один линк (адрес сервера в /30): слот не занимает общий предел
RATE_BURST: Final = 20
RATE_WINDOW_S: Final = 10.0
STOP_WAIT_S: Final = 4.0
STRANGER_LOG_S: Final = 600.0           # чужое соединение с того же адреса — строка журнала не чаще

Key = tuple[str, int]


class Server:
    def __init__(self, ctx: Ctx, transport: Transport, reg: Registry, role: Callable[[Sess], bool],
                 calls: Calls) -> None:
        self._ctx: Final = ctx
        self._transport: Final = transport
        self._reg: Final = reg
        self._role: Final = role
        self._calls: Final = calls
        self._lock: Final = threading.Lock()
        self._listeners: dict[Key, Listener] = {}
        self._threads: set[threading.Thread] = set()
        self._pending: set[Conn] = set()
        self._conns = 0
        self._rate: dict[str, deque[float]] = {}
        self._stranger: dict[str, float] = {}
        self._said: dict[str, str] = {}
        self._joins: set[str] = set()                     # адреса линков заявок — последний удачный ответ
        self._stop = threading.Event()
        self._wake = threading.Event()

    # ── долгая задача ────────────────────────────────────────────────────────
    def run(self, stop: threading.Event) -> None:
        """Долгая задача; кончается по `stop` и побудке `poke` (её `Task.wake`: ядро зовёт её после `stop`)."""
        self._stop = stop
        record.reset(self._ctx)
        self._calls.start()
        try:
            while True:
                # слово «сверь состав» и остановка будят одно ожидание: задача не просыпается по часам; `stop`
                # проверяется после сброса побудки — побудка, пришедшая между проверкой и сбросом, не теряется
                self._wake.clear()
                if stop.is_set():
                    return
                self._reconcile()
                self._wake.wait()
        finally:
            self._shutdown()

    def poke(self) -> None:
        """Сверить состав слушателей (задача сделает это сразу; задача не идёт — ничего); после `stop` — побудка
        задачи на остановку."""
        self._wake.set()

    def listening(self) -> list[Key]:
        with self._lock:
            return sorted(self._listeners)

    def _say_once(self, mark: str, text: str, *args: object) -> None:
        msg = text % args
        if self._said.get(mark) != msg:
            self._said[mark] = msg
            log.warning("slots: %s", msg)

    def _ports(self) -> set[int]:
        """Открытые порты канала (`CfgPart.channel_ports`); не прочитаны — хотя бы нынешний порт из настройки:
        без прежних шлюз, ещё не перешедший, подождёт, без нынешнего канала нет ни у кого. Слоты не развёрнуты —
        пусто."""
        try:
            ports = self._ctx.parts.cfg.channel_ports()
        except Exception as e:                            # noqa: BLE001 — прежние порты не узнать: нынешний — всегда
            self._say_once("ports", "открытые порты канала не прочитаны, слушаю нынешний: %s", e)
            if _slot.base_link(self._ctx) is None:
                return set()
            return {int(self._ctx.conf.get(CHANNEL_PORT))}
        self._said.pop("ports", None)
        if ports.port is None:
            return set()
        return {int(ports.port), *(int(p) for p in ports.extra)}

    def _wanted(self) -> set[Key]:
        nums = self._ports()
        if not nums:
            return set()
        addrs = {link_hosts(r.link_cidr)[0] for r in self._ctx.store.rows.all()}
        try:
            self._joins = {link_hosts(str(net))[0] for _slot, net in self._ctx.parts.join.pairing().listen()}
            self._said.pop("joins", None)
        except Exception as e:                            # noqa: BLE001 — заявки не прочитаны: адреса прежние
            self._say_once("joins", "линки заявок сопряжения не прочитаны: %s", e)
        return {(a, p) for a in (addrs | self._joins) - {""} for p in nums}

    def _reconcile(self) -> None:
        # состав читается и снимаемые слушатели выбираются под замком переходов слотов: иначе заявка, выданная между
        # чтением и снятием на тот же номер, теряла бы слушатель своего линка и сессию, пришедшую через него
        with self._ctx.live.lock:
            want = self._wanted()
            with self._lock:
                gone = [k for k in self._listeners if k not in want]
                lost = [self._listeners.pop(k) for k in gone]
                fresh = sorted(want - set(self._listeners))
        for k, lis in zip(gone, lost):
            lis.close()
            for sess in self._reg.all():
                if sess.via == k:
                    sess.close()
            log.info("slots: канал — слушатель %s:%s снят", *k)
        for k in fresh:
            try:
                lis = self._transport.listen(k[0], k[1])
            except OSError as e:
                # адрес этого линка не поднят (перезагрузка, линк не встал) — чужие слоты от этого не страдают
                self._say_once(f"bind:{k}", "канал — слушатель %s:%s не поднят: %s", k[0], k[1], e)
                continue
            self._said.pop(f"bind:{k}", None)
            with self._lock:
                self._listeners[k] = lis
            self._spawn(self._accept, (k, lis), f"slots-listen-{k[0]}")
            log.info("slots: канал — слушаю %s:%s", *k)

    def _spawn(self, fn: Callable[..., None], args: tuple[object, ...], name: str) -> None:
        def body() -> None:
            try:
                fn(*args)
            finally:
                with self._lock:
                    self._threads.discard(threading.current_thread())
        t = threading.Thread(target=body, name=name, daemon=True)
        with self._lock:
            self._threads.add(t)
        t.start()

    def _accept(self, key: Key, lis: Listener) -> None:
        while not self._stop.is_set():
            with self._lock:
                if self._listeners.get(key) is not lis:
                    return
            try:
                conn = lis.accept(None)                   # будит соединение или закрытие слушателя
            except OSError as e:
                self._say_once(f"accept:{key}", "канал — слушатель %s:%s: %s", key[0], key[1], e)
                with self._lock:
                    if self._listeners.get(key) is lis:
                        del self._listeners[key]
                lis.close()
                return                                    # следующая сверка состава поднимет его заново
            if conn is None:
                continue
            with self._lock:
                ours = self._listeners.get(key) is lis
            if not ours:
                # принято в окне снятия слушателя: сессии через него сверка уже закрыла, эта жила бы мимо неё
                conn.close()
                return
            if not self._admit(conn):
                conn.close()
                continue
            self._spawn(self._serve, (conn, key), "slots-channel")

    def _admit(self, conn: Conn) -> bool:
        now = self._ctx.monotonic()
        with self._lock:
            if self._stop.is_set() or self._conns >= CONN_MAX or len(self._pending) >= PENDING_MAX:
                return False
            if sum(1 for c in self._pending if c.local == conn.local) >= PENDING_PER_LINK:
                return False                              # шлюз одного слота молчит в соединениях — прочим не мешает
            seen = self._rate.setdefault(conn.local, deque())
            while seen and now - seen[0] > RATE_WINDOW_S:
                seen.popleft()
            if len(seen) >= RATE_BURST:
                return False
            seen.append(now)
            self._conns += 1
            self._pending.add(conn)
        return True

    def _serve(self, conn: Conn, via: Key) -> None:
        try:
            self._first(conn, via)
        except Exception as e:                            # noqa: BLE001 — сбой одного соединения — не слушателя
            log.warning("slots: канал — соединение %s → %s закрыто сбоем: %s", conn.peer, conn.local, e)
            conn.close()
        finally:
            with self._lock:
                self._pending.discard(conn)
                self._conns -= 1

    def _shutdown(self) -> None:
        with self._lock:
            lis = list(self._listeners.values())
            self._listeners.clear()
            pending = list(self._pending)
        for one in lis:
            one.close()
        for conn in pending:
            conn.close()
        for sess in self._reg.all():
            sess.close()
        self._calls.stop()
        # потоки соединений — сроком ожидания самих потоков (шагами), а не часами модуля: подставные часы теста
        # на остановке не идут
        for _ in range(int(STOP_WAIT_S / STOP_STEP_S)):
            with self._lock:
                left = [t for t in self._threads if t is not threading.current_thread()]
            if not left:
                return
            left[0].join(STOP_STEP_S)
        with self._lock:
            stuck = [t for t in self._threads if t is not threading.current_thread()]
        if stuck:
            log.warning("slots: канал — %s потоков соединений не закончились к остановке", len(stuck))

    # ── соединение до первого слова ──────────────────────────────────────────
    def _where(self, local: str, peer: str) -> tuple[SlotRow | None, SlotRow | None, int | None]:
        """(строка слота, строка слота этого шлюза, пришедшего на чужой адрес сервера, номер заявки)."""
        row = wrong = None
        for r in self._ctx.store.rows.all():
            srv, gw = link_hosts(r.link_cidr)
            if gw == peer:
                if srv == local:
                    row = r
                else:
                    wrong = r
        joined: int | None = None
        try:
            for slot, net in self._ctx.parts.join.pairing().listen():
                if link_hosts(str(net)) == (local, peer):
                    joined = int(slot)
        except Exception as e:                            # noqa: BLE001 — заявки не прочитаны: только слоты
            self._say_once("joins_conn", "линки заявок сопряжения не прочитаны: %s", e)
        return row, wrong, joined

    def _stranger_log(self, conn: Conn) -> None:
        now = self._ctx.monotonic()
        if now - self._stranger.get(conn.peer, float("-inf")) > STRANGER_LOG_S:
            self._stranger[conn.peer] = now
            log.warning("slots: канал — соединение %s → %s не принадлежит ни одному слоту", conn.peer, conn.local)

    def _slot_key(self, row: SlotRow) -> bytes | None:
        try:
            return envelope.channel_key(keys.read_privkey(self._ctx.host.slot_side(row.link_if, "live")))
        except (HostRefused, ValueError) as e:
            log.warning("slots: ключ канала слота %s не прочитан: %s", row.id, e)
            return None

    def _join_key(self, slot: int) -> tuple[IfName, bytes] | None:
        try:
            return self._ctx.parts.join.pairing().key(SlotId(slot))
        except Exception as e:                            # noqa: BLE001 — заявки не узнать: только ключ слота
            log.warning("slots: ключ сессии сопряжения слота %s не прочитан: %s", slot, e)
            return None

    def _first_line(self, conn: Conn) -> bytes | None:
        """Первая строка соединения; `None` — за `FIRST_LINE_S` по монотонным часам сборки её нет (ожидание
        транспорта может вернуться раньше срока — срок сверяется заново)."""
        deadline = self._ctx.monotonic() + FIRST_LINE_S
        while True:
            if self._stop.is_set():
                return b""                                # остановка — не «шлюз промолчал»
            left = deadline - self._ctx.monotonic()
            if left <= 0:
                return None
            got = conn.readline(LINE_LIMIT, left)
            if got is not None:
                return got

    def _first(self, conn: Conn, via: Key) -> None:
        ctx = self._ctx
        row, wrong, joined = self._where(conn.local, conn.peer)
        if row is None and joined is None:
            if wrong is not None and self._reg.live(wrong.id) is None:
                record.fault(ctx, wrong.id, "wrong_slot")
            self._stranger_log(conn)
            conn.close()
            return
        slot = row.id if row is not None else int(joined or 0)
        try:
            raw_line = self._first_line(conn)
        except TooLong:
            # подпись ещё не проверена: при живой сессии слота чужая длинная строка её отказом не помечает
            if row is not None and self._reg.live(row.id) is None:
                record.fault(ctx, row.id, "too_long")
            log.warning("slots: канал — слот %s: первая строка длиннее предела", slot)
            conn.close()
            return
        if not raw_line:
            if raw_line is None and row is not None and self._reg.live(row.id) is None:
                record.fault(ctx, row.id, "hello_timeout")
            log.info("slots: канал — слот %s не прислал первое слово", slot)
            conn.close()
            return
        came = ctx.clock.now().timestamp()                # до чтения ключей: служба хоста может ответить не сразу
        ctx.live.channel_add(slot, rx=len(raw_line))
        tried: list[tuple[str, bytes]] = []
        jk = self._join_key(joined) if joined is not None else None
        if jk is not None:
            tried.append(("join", jk[1]))
        # заявка на линке того же слота (замена): ключ слота — та же шлюзовая сторона, уже прочитанная и испробованная
        if row is not None and (jk is None or jk[0] != row.link_if) and (k := self._slot_key(row)) is not None:
            tried.append(("slot", k))
        got: dict[str, Json] | None = None
        by, key = "", b""
        err: envelope.Broken | None = None
        for name, k in tried:
            try:
                got = envelope.unpack(k, raw_line, nonce=b"")
                by, key = name, k
                break
            except envelope.EnvelopeError as e:
                err = e.code
        if got is None:
            if row is not None and err is not None:
                log.warning("slots: канал — слот %s: первое слово не принято: %s", row.id, err)
                record.fault(ctx, row.id, err)
            conn.close()
            return
        with self._lock:
            self._pending.discard(conn)
        first = kinds.first("gateway", got)
        # номер первого слова — начало счёта: повтор его же и всё, что не дальше, отсекает конверт
        if by == "join" and joined is not None:
            self._join_first(Sess(slot=joined, conn=conn, key=key, via=via, kind="join", live=ctx.live,
                                  last_in=envelope.seq_of(got)), got, first)
        elif row is not None:
            if self._barred(row):
                # слот в сопряжении: ключ канала — из ключей токена, обычной сессии держателю токена нет
                log.warning("slots: канал — слот %s в сопряжении прислал первое слово обычной сессии — закрываю",
                            row.id)
                conn.close()
                return
            self._slot_first(Sess(slot=row.id, conn=conn, key=key, via=via, kind="slot", live=ctx.live,
                                  last_in=envelope.seq_of(got), ahead=skew.ahead(got, came)), row, got, first)

    def _barred(self, row: SlotRow) -> bool:
        try:
            return self._ctx.parts.join.pairing().barred(SlotId(row.id), IfName(row.link_if))
        except Exception as e:                            # noqa: BLE001 — не узнать: обычной сессии нет
            log.warning("slots: канал — слот %s: запрет обычной сессии не узнан (%s) — закрываю", row.id, e)
            return True

    def _nonce(self, sess: Sess, raw: dict[str, Json]) -> bool:
        try:
            sess.cn = envelope.nonce_from(raw.get("nonce"))
            return True
        except envelope.EnvelopeError:
            return False

    def _need_release(self, sess: Sess) -> None:
        sess.send("need_release", {"need": own_release.VERSION, "line": own_release.LINE},
                  self._ctx.clock.now().timestamp())
        sess.close()

    def _hello(self, sess: Sess, raw: dict[str, Json]) -> kinds.Message | None:
        """`hello` линии сервера: нонс шлюза (не по форме — разрыв `nonce`), затем тело целиком по словарю (не по
        форме — разрыв `damaged`)."""
        if not self._nonce(sess, raw):
            log.warning("slots: канал — слот %s: приветствие без годного нонса", sess.slot)
            if sess.kind == "slot":
                record.fault(self._ctx, sess.slot, "nonce")
            sess.close()
            return None
        try:
            return kinds.parse("gateway", raw)
        except kinds.WordError as e:
            self._damaged(sess, e.field or e.why)
            return None

    def _damaged(self, sess: Sess, what: str) -> None:
        log.warning("slots: канал — слот %s: приветствие не по форме (%s)", sess.slot, what)
        if sess.kind == "slot":
            record.fault(self._ctx, sess.slot, "damaged")
        sess.close()

    def _slot_first(self, sess: Sess, row: SlotRow, raw: dict[str, Json], first: First | None) -> None:
        ctx = self._ctx
        if first is None:
            # постоянной части нет — то же, что приветствие не по форме: ни поставщика, ни отдельной ветки
            self._damaged(sess, "first")
            return
        if first.line != own_release.LINE:
            if not self._nonce(sess, raw):
                record.fault(ctx, row.id, "nonce")
                sess.close()
                return
            line.other(ctx, row.id, first)
            self._need_release(sess)
            return
        hello = self._hello(sess, raw)
        if hello is None:
            return
        sess.agent, sess.line = first.version, first.line
        inbound.run(ctx, self._reg, sess, hello, self._role, self._calls)

    def _join_first(self, sess: Sess, raw: dict[str, Json], first: First | None) -> None:
        ctx = self._ctx
        pairing = ctx.parts.join.pairing()
        slot = SlotId(sess.slot)
        if first is None:
            # постоянной части нет — то же, что приветствие не по форме: отдельной ветки нет
            self._damaged(sess, "first")
            return
        if first.line != own_release.LINE:
            need, _gateway = line.need_of(first)
            if ctx.live.tell_once(f"{slot}:join_line:{first.version}:{first.line}"):
                log.info("slots: сопряжение слота %s — шлюз на другой линии (выпуск %s, линия %s), ответ «нужен "
                         "выпуск %s»", slot, first.version, first.line, own_release.VERSION)
            try:
                pairing.refused(slot, first.version, need)
                if self._nonce(sess, raw):
                    sess.send("need_release", {"need": own_release.VERSION, "line": own_release.LINE},
                              ctx.clock.now().timestamp())
            finally:
                sess.close()
            return
        hello = self._hello(sess, raw)
        if hello is None:
            return
        if "join" not in hello.body:
            log.warning("slots: слот %s в сопряжении прислал приветствие без заявки — закрываю", slot)
            sess.close()
            return
        sess.agent, sess.line = first.version, first.line
        join.run(ctx, self._reg, sess, hello, pairing)


__all__ = ["CONN_MAX", "FIRST_LINE_S", "PENDING_MAX", "PENDING_PER_LINK", "RATE_BURST", "RATE_WINDOW_S", "STOP_STEP_S",
           "STOP_WAIT_S", "Server"]
