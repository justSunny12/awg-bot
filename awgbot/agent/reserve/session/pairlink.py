"""pairlink.py — долгая задача `reserve.pair_link`: слушатель (пригласивший) или клиент (принявший) по роли в линке,
сессия сопряжения и обычная сессия.

Обычная сессия: слушатель принимает соединение только с адреса второй стороны /30 линка пары (`Conn.peer_addr`;
чужой или неузнанный адрес — закрытие до первого слова: чужой адрес внутри линка с перехваченным `hello` не говорит
как вторая сторона). Принявший начинает словом `hello{version, line}`; пригласивший сначала берёт из него только
выпуск и линию (`words.peek_line`): линия другая — `need_release` и закрытие, остальное не разбирается; своя — разбор
целиком и `st` первым словом. Сессия у слушателя открывается первым словом принявшего, подписанным нонсом слушателя
этой сессии: повтор чужого `hello` изнутри линка до того живую сессию не вытесняет. У клиента сессия открыта первым
`st` слушателя, клиент отвечает своим `st`. Открытая сессия вытесняет прежнюю; закрытие прежней — без события (событие
`word:session_closed` — только у нынешней).

Клиент переподключается шагом до `RECONNECT_S` со сдвигом ± 40 % (сессия открывалась — с первого шага); «снова на
связи» будит его сразу. Паузы и ожидания — `stop.wait(…)`: остановка их прерывает, настоящего сна нет. Роль, адрес и
ключ перечитываются, пока задача ждёт: смена роли, снятие пары или смена ключа закрывают слушатель и сессии.

Сессия сопряжения идёт тем же сеансом, когда строки пары ещё нет: где слушать или куда подключаться, ключ подписи и
`pair_hello` принявшего — `Pairing.pairing_link()` (нет — сопряжения нет, задача ждёт). Сессию сопряжения слушатель
принимает с любого адреса: линк приглашения поднят на его ключах. У принявшего три подключения сессии сопряжения
подряд без ответа пригласившего — событие `session:unreachable` автомату `pair`, один раз на серию; серию сбрасывает
подключение, на которое пригласивший ответил. Тело `pair_ok` пригласивший отдаёт в сессию сопряжения словом `say`
(мимо очереди действий: в его конверте ключи линка); приёмник отверг конверт `pair_ok` / `pair_admin`
(`pair.api.WordRefused`) — сессия сопряжения рвётся как на слове не по форме, приглашение живо, следующая принимается.

Каждая сессия получает свой номер (`Sess.sid`): с ним слово уходит приёмнику (`Route(word, sid)`), память сопряжения
ведётся на сессию.
"""
from __future__ import annotations

import secrets
import threading
from dataclasses import dataclass, field
from typing import Callable, Final

from awgbot.agent.reserve.pair.keys.model import KeysError
from awgbot.agent.reserve.session import st as stw
from awgbot.agent.reserve.session._ctx import Ctx, log
from awgbot.agent.reserve.session.api import Conn, Listener
from awgbot.agent.reserve.session.frame import Broken, Frame
from awgbot.agent.reserve.session.inbound import PAIRING_KINDS, Inbound, Sess, need_of
from awgbot.agent.reserve.session.model import RECONNECT_JITTER, RECONNECT_S, Closed, Opened
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.wire import envelope
from awgbot.agent.wire.pair import words
from awgbot.agent.wire.pair.st import St
from awgbot.agent.wire.pair.words import Hello, PairHello, PairOk, Word, WireError
from awgbot.common import backoff
from awgbot.proto.release import LINE, VERSION
from awgbot.proto.types import Addr4, Port

IDLE_S: Final = 5.0                      # роли или цели нет — перечитать через
POLL_S: Final = 1.0                      # шаг ожидания приёма и чтения: остановка не ждёт срока
STEPS: Final = tuple(min(s, RECONNECT_S) for s in backoff.RECONNECT_S)
NO_ANSWER: Final = 3                     # подключений сессии сопряжения подряд без ответа — `session:unreachable`
EV_UNREACHABLE: Final = "session:unreachable"


@dataclass(frozen=True)
class Target:
    """Где слушать или куда подключаться и каким ключом: адрес и порт канала, ключ подписи (секрет — не в журнал и не
    в `repr`), с какого адреса слушатель принимает обычную сессию (`peer4`; у сессии сопряжения — `None`: с любого),
    первое слово принявшего в сопряжении (`pair_hello`)."""
    addr: Addr4
    port: Port
    key: bytes = field(repr=False)
    peer4: Addr4 | None = None
    hello: PairHello | None = None


class Channel:
    def __init__(self, c: Ctx, inbound: Inbound, you: Callable[[], Addr4 | None]) -> None:
        self._c = c
        self._in = inbound
        self._you = you
        self._lock = threading.Lock()
        self._cur: Sess | None = None
        self._pairing: Sess | None = None
        self._said: str | None = None
        self._wake = threading.Event()

    # ── что видят соседи ─────────────────────────────────────────────────────
    def open(self) -> bool:
        with self._lock:
            return self._cur is not None and not self._cur.frame.closed

    def say(self, word: Word) -> bool:
        """Слово по живой обычной сессии; нет её (в том числе закрыта словом `need_release`) — `False`. Тело
        `pair_ok` — только в сессию сопряжения (нет её — `False`): в его конверте ключи линка, очередь действий
        движка его не несёт, а обычной сессии до конца сопряжения нет. Прочие слова в сессию сопряжения не идут."""
        with self._lock:
            sess = self._pairing if isinstance(word, PairOk) else self._cur
        return sess is not None and sess.frame.send(*words.encode(word))

    def send_any(self, word: Word) -> bool:
        """Отправка исполнителя действий: слова сопряжения — сессии сопряжения, прочие — обычной."""
        if str(getattr(word, "KIND")) in PAIRING_KINDS:
            with self._lock:
                sess = self._pairing
            return sess is not None and sess.frame.send(*words.encode(word))
        return self.say(word)

    def st_changed(self) -> None:
        with self._lock:
            self._said = None

    def wake(self) -> None:
        self._wake.set()

    def drop(self, why: str = "down") -> None:
        """Закрыть нынешнюю обычную сессию (живость сказала «нет связи»: сокет полуоткрыт)."""
        with self._lock:
            sess = self._cur
        if sess is not None:
            sess.why = "down" if why == "down" else "socket"
            sess.frame.close()

    def st_tick(self) -> None:
        """`st` по смене частей — нынешней открытой сессии (пока линии разные — сессии нет, `st` не ходит)."""
        with self._lock:
            sess, said = self._cur, self._said
        if sess is None or sess.frame.closed:
            return
        try:
            body = stw.build(self._c.parts, self._you())
        except Exception as e:                            # noqa: BLE001 — части не собрались: следующий такт
            log.info("канал пары: st не собрано: %s", e)
            return
        fp = stw.fingerprint(body)
        if fp != said and sess.frame.send(*words.encode(body)):
            with self._lock:
                if self._cur is sess:
                    self._said = fp

    # ── долгая задача ────────────────────────────────────────────────────────
    def run(self, stop: threading.Event) -> None:
        attempt = 0
        misses = 0                                        # подключений сессии сопряжения подряд без ответа
        while not stop.is_set():
            target = self._target()
            if target is None:
                misses = 0
                self._close_all()
                stop.wait(IDLE_S)
                continue
            role, pairing, tgt = target
            if role == "inviter":
                misses = 0
                self._listen(stop, tgt, pairing)
                continue
            opened = self._connect(stop, tgt, pairing)
            if stop.is_set():
                break
            if opened or not pairing:
                misses = 0
            else:
                misses += 1
                if misses == NO_ANSWER:                   # один раз на серию: дальше счёт идёт мимо планки
                    self._unreachable(tgt)
            if opened:
                attempt = 0
            delay = backoff.jitter(STEPS[min(attempt, len(STEPS) - 1)], RECONNECT_JITTER, self._c.rnd)
            attempt += 1
            self._wake.clear()
            if self._wait(stop, delay):
                attempt = 0
        self._close_all()

    def _wait(self, stop: threading.Event, delay: float) -> bool:
        """Пауза до срока по монотонным часам, остановки или «снова на связи»; ответ — разбудили ли. Срок считается
        от часов, а не числом шагов: шаг ожидания мог вернуться позже своего срока."""
        end = self._c.mono() + delay
        while not stop.is_set():
            if self._wake.is_set():
                self._wake.clear()
                return True
            left = end - self._c.mono()
            if left <= 0:
                return False
            stop.wait(min(POLL_S, left))
        return False

    def _target(self, key: bool = True) -> tuple[str, bool, Target] | None:
        """(роль, сопряжение ли, куда и каким ключом); роли, адреса или ключа нет — `None`. Без `key` — только место
        (ключ канала не читается: слушатель сверяет место часто, ключ — на каждое соединение)."""
        c = self._c
        try:
            role = c.pairing.role()
            if role is None:
                return None
            if c.store.peer() is None:
                link = c.pairing.pairing_link()
                if link is None or (role == "acceptor" and link.hello is None):
                    return None
                return role, True, Target(addr=link.addr, port=link.port, key=link.key, hello=link.hello)
            addrs = c.store.addrs()
            secret = c.keys.channel_key() if key else b""
        except KeysError as e:
            log.info("канал пары: ключ канала не прочитан (%s) — жду", e.fault)
            return None
        except Exception as e:                            # noqa: BLE001 — не узнать ≠ пары нет: перечитать позже
            log.info("канал пары: роль или линк не прочитаны: %s", e)
            return None
        if addrs is None or secret is None:
            return None
        addr = addrs.self4 if role == "inviter" else addrs.peer4
        return role, False, Target(addr=addr, port=c.channel_port(), key=secret, peer4=addrs.peer4)

    @staticmethod
    def _place(got: tuple[str, bool, Target] | None) -> tuple[str, bool, str, int] | None:
        return None if got is None else (got[0], got[1], str(got[2].addr), int(got[2].port))

    def _unreachable(self, tgt: Target) -> None:
        """Пригласивший не отвечает принявшему — автомату `pair` (сказать человеку — его дело)."""
        log.info("канал пары: пригласивший %s:%s не отвечает на сессию сопряжения (%s подключения подряд)",
                 tgt.addr, tgt.port, NO_ANSWER)
        try:
            if any(r.machine == "pair" for r in self._c.engine.rows()):
                self._c.engine.send("pair", Event(EV_UNREACHABLE))
        except Exception as e:                            # noqa: BLE001 — переход не лёг: следующая серия скажет
            log.warning("канал пары: «пригласивший не отвечает» не записано: %s", e)

    def _close_all(self) -> None:
        with self._lock:
            sessions = [s for s in (self._cur, self._pairing) if s is not None]
        for s in sessions:
            s.frame.close()

    # ── слушатель ────────────────────────────────────────────────────────────
    def _listen(self, stop: threading.Event, tgt: Target, pairing: bool) -> None:
        try:
            lst = self._c.net.listen(tgt.addr, tgt.port)
        except OSError as e:
            log.info("канал пары: слушатель %s:%s не поднят (%s)", tgt.addr, tgt.port, e)
            stop.wait(IDLE_S)
            return
        log.info("канал пары: слушаю %s:%s", tgt.addr, tgt.port)
        place = ("inviter", pairing, str(tgt.addr), int(tgt.port))
        try:
            recheck = self._c.mono() + IDLE_S
            while not stop.is_set():
                conn = _accept(lst, POLL_S)
                if conn is not None:
                    got = self._target()                  # ключ — на каждое соединение (смена ключей линка)
                    if self._place(got) != place or got is None:
                        _quiet(conn)
                        break
                    if not self._from_peer(conn, got[2]):
                        _quiet(conn)
                        continue
                    threading.Thread(target=self._serve, args=(conn, got[2].key, pairing, stop),
                                     name="reserve.pair_session", daemon=True).start()
                if self._c.mono() >= recheck:
                    recheck = self._c.mono() + IDLE_S
                    if self._place(self._target(key=False)) != place:
                        break
        finally:
            _quiet(lst)
            self._close_all()

    @staticmethod
    def _from_peer(conn: Conn, tgt: Target) -> bool:
        """Обычная сессия — только с адреса второй стороны /30 линка пары; сопряжения (`peer4` нет) — с любого."""
        if tgt.peer4 is None:
            return True
        try:
            seen = conn.peer_addr()
        except OSError:
            seen = None
        if seen == tgt.peer4:
            return True
        log.warning("канал пары: обычная сессия с %s, а вторая сторона линка — %s — отвергнута", seen or "?", tgt.peer4)
        return False

    def _serve(self, conn: Conn, key: bytes, pairing: bool, stop: threading.Event) -> None:
        frame = Frame(conn, key, self._c.wall, starter=False)
        sess = Sess(frame=frame, pairing=pairing, side="acceptor", sid=secrets.token_hex(4))
        try:
            first = frame.recv(envelope.FIRST_LINE_S)
            if first is None:
                return
            kind = str(first.get("t") or "")
            if kind != ("pair_hello" if pairing else "hello"):
                log.warning("канал пары: первое слово «%s» — сессия разорвана", kind[:16])
                return
            seen = words.peek_line(kind, first)
            if seen is None:
                log.warning("канал пары: первое слово без выпуска и линии — сессия разорвана")
                return
            sess.version, sess.line = seen
            if sess.line != LINE:
                self._in.apart(sess, version=sess.version, line=sess.line, need=need_of(self._c, sess.line), mine=True,
                               name=words.peek_name(first))
                self._apart_all()
                return
            word = words.decode(kind, first, "acceptor")
            if pairing:
                self._paired_open(sess)
                self._in.route(sess, kind, word)
                self._loop(sess, stop)
                return
            body = stw.build(self._c.parts, self._you())
            if not frame.send(*words.encode(body)):
                return
            nxt = frame.recv(envelope.FIRST_LINE_S)
            if nxt is None:
                return
            self._opened(sess, stw.fingerprint(body))
            if self._in.dispatch(sess, nxt):
                self._loop(sess, stop)
        except TimeoutError:
            log.info("канал пары: вторая сторона не ответила вовремя — сессия закрыта")
        except Broken as e:
            sess.why = "wire"
            if e.why != "wire":                           # порчу слова и отказ конверта назвал тот, кто рвал
                log.warning("канал пары: слово без привязки к сессии (%s) — сессия разорвана", e.why)
        except WireError as e:
            sess.why = "wire"
            log.warning("канал пары: первое слово не по форме (%s %s) — сессия разорвана", e.code, e.field)
        except Exception as e:                            # noqa: BLE001 — сборка st или сосед: сессия закрыта
            log.warning("канал пары: сессия закрыта: %s", e)
        finally:
            self._end(sess)

    # ── клиент ───────────────────────────────────────────────────────────────
    def _connect(self, stop: threading.Event, tgt: Target, pairing: bool) -> bool:
        """Одна сессия клиентом; ответ — ответила ли вторая сторона (шаг переподключения — заново)."""
        try:
            conn = self._c.net.connect(tgt.addr, tgt.port, envelope.CONNECT_S)
        except OSError as e:
            log.info("канал пары: нет связи с %s:%s (%s)", tgt.addr, tgt.port, e)
            return False
        frame = Frame(conn, tgt.key, self._c.wall, starter=True)
        sess = Sess(frame=frame, pairing=pairing, side="inviter", sid=secrets.token_hex(4))
        answered = False
        try:
            hello: Word | None = tgt.hello if pairing else Hello(version=VERSION, line=LINE)
            if hello is None or not frame.send(*words.encode(hello)):
                return False
            first = frame.recv(envelope.FIRST_LINE_S)
            if first is None:
                return False
            answered = True
            if pairing:
                self._paired_open(sess)
                if self._in.dispatch(sess, first):
                    self._loop(sess, stop)
                return True
            kind = str(first.get("t") or "")
            if kind == "need_release":
                self._in.dispatch(sess, first)                # событие и закрытие: пара ждёт выравнивания линий
                return True
            if kind != "st":
                sess.why = "wire"
                log.warning("канал пары: первое слово слушателя «%s» — сессия разорвана", kind[:16])
                return True
            st = words.decode("st", first, "inviter")
            assert isinstance(st, St)
            sess.version, sess.line = st.version, LINE
            mine = stw.build(self._c.parts, self._you())
            self._opened(sess, stw.fingerprint(mine))     # сказанное — сразу: такт не шлёт второе `st` вдогонку
            self._in.dispatch(sess, first)
            if frame.send(*words.encode(mine)):
                self._loop(sess, stop)
        except TimeoutError:
            log.info("канал пары: вторая сторона не ответила вовремя — сессия закрыта")
        except Broken as e:
            sess.why = "wire"
            if e.why != "wire":                           # порчу слова и отказ конверта назвал тот, кто рвал
                log.warning("канал пары: слово без привязки к сессии (%s) — сессия разорвана", e.why)
        except WireError as e:
            sess.why = "wire"
            log.warning("канал пары: слово не по форме (%s %s) — сессия разорвана", e.code, e.field)
        except Exception as e:                            # noqa: BLE001 — сборка st или сосед: сессия закрыта
            log.warning("канал пары: сессия закрыта: %s", e)
        finally:
            self._end(sess)
        return answered

    # ── общее ────────────────────────────────────────────────────────────────
    def _loop(self, sess: Sess, stop: threading.Event) -> None:
        while not stop.is_set() and not sess.frame.closed:
            try:
                msg = sess.frame.recv(POLL_S)
            except TimeoutError:
                continue
            if msg is None or not self._in.dispatch(sess, msg):
                return

    def _opened(self, sess: Sess, said: str | None) -> None:
        with self._lock:
            old, self._cur, self._said = self._cur, sess, said
            sess.opened = True
        if old is not None and old is not sess:
            old.frame.close()
        log.info("канал пары: сессия открыта (выпуск второй стороны %s)", sess.version or "?")
        self._own("word:session_opened", Opened(version=sess.version, line=sess.line))
        self._in.seen()

    def _apart_all(self) -> None:
        """Вторая сторона заговорила другой линией: прежняя открытая сессия закрывается без своего события (переход
        уже сделан словом `need_release`)."""
        with self._lock:
            cur = self._cur
        if cur is not None:
            cur.apart = True
            cur.frame.close()

    def _paired_open(self, sess: Sess) -> None:
        with self._lock:
            old, self._pairing = self._pairing, sess
            sess.opened = True
        if old is not None and old is not sess:
            old.frame.close()

    def _end(self, sess: Sess) -> None:
        sess.frame.close()
        with self._lock:
            mine = self._cur is sess
            if mine:
                self._cur, self._said = None, None
            if self._pairing is sess:
                self._pairing = None
        if mine and sess.opened and not sess.apart:
            log.info("канал пары: сессия закрыта (%s)", sess.why)
            self._own("word:session_closed", Closed(why=sess.why))

    def _own(self, kind: str, body: object) -> None:
        try:
            self._c.engine.send("session", Event(kind, body))
        except Exception as e:                            # noqa: BLE001 — переход не лёг: сессия идёт дальше
            log.warning("канал пары: переход «%s» не записан: %s", kind, e)


def _accept(lst: Listener, timeout: float) -> Conn | None:
    try:
        return lst.accept(timeout)
    except TimeoutError:
        return None
    except OSError as e:
        log.info("канал пары: приём соединения не прошёл: %s", e)
        return None


def _quiet(lst: Listener | Conn) -> None:
    try:
        lst.close()
    except OSError:
        pass


__all__ = ["Channel", "EV_UNREACHABLE", "IDLE_S", "NO_ANSWER", "POLL_S", "STEPS", "Target"]
