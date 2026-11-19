"""client.py — клиент гостевого канала: TCP внутри постоянного линка к резерву до стороны зоны резерва; долгая задача
`gw.reserve.guest`.

В простое ни байта: `hello` в начале сессии (слот, выпуск, линия), `pong` на `ping`, слова голосующего (`qview`,
`qshare`) и проба живости `ping` по подозрению; от резерва — `state`, `addr`, `ping`, `pong` и слова кандидата. Конверт
— `wire/envelope.py` с ключом из PSK линка (`wire/keys.guest_key`), словарь — `wire/pair/guest.py`. Нонс сессии — поле
конверта: своё `hello` несёт нонс шлюза, первое слово резерва — нонс резерва (без годного нонса сессия закрывается);
каждое следующее слово подписано нонсом получателя. Незнакомый вид — строка журнала раз за сессию и пропуск; слово не
по форме — сессия рвётся (подписанный собеседник шлёт мусор — поломка или чужой); `need_release` — другая линия
выпусков: строка журнала, сессия закрыта.

Отправка не ждёт сети: слово ложится в очередь сессии, её пишет поток сессии между чтениями (шаг `OUT_POLL_S`) — такт
голосующего проба не задерживает. Сессии нет — слово не уходит (повторит владелец), переподключение будится сразу.
Переподключение — с растущей паузой `RECONNECT_S` ± 40 % (источник разброса — сборки); раздел сменился или слово
ждёт — сразу.
"""
from __future__ import annotations

import threading
from collections import deque
from typing import Final, Mapping, cast

from awgbot.agent.gw.reserve._ctx import Ctx, Parts, log
from awgbot.agent.gw.reserve._net import POLL_S, Stream, TooLong
from awgbot.agent.gw.reserve.guest.words import word_in
from awgbot.agent.gw.reserve.model import GUEST_PORT
from awgbot.agent.wire import envelope, keys
from awgbot.agent.wire.gwchan import wgconf
from awgbot.agent.wire.pair import guest as gw
from awgbot.agent.wire.pair.words import NeedRelease, WireError
from awgbot.proto.release import LINE, VERSION

RECONNECT_S: Final = (5, 10, 20, 40, 80, 160, 300)
IDLE_S: Final = 5.0                              # раздела нет — ждать его (будит приём раздела)
OUT_POLL_S: Final = 0.5                          # между чтениями — очередь отправки
SEND_S: Final = 20.0                             # запись строки в свой туннель
OUTBOX_MAX: Final = 64
KIND_MAX: Final = 32
UNKNOWN_LOG_MAX: Final = 32                      # незнакомых видов в журнал за сессию — не больше

Body = Mapping[str, object]


class _Closed(Exception):
    """Сессию закрыть: другая линия выпусков, слово не по форме."""


class Guest:
    def __init__(self, ctx: Ctx, parts: Parts) -> None:
        self._c: Final = ctx
        self._p: Final = parts
        self._lock: Final = threading.Lock()
        self._kick: Final = threading.Event()
        self._out: deque[tuple[str, dict[str, envelope.Json]]] = deque()
        self._online = False
        self._session = 0
        self._conn: Stream | None = None
        self._seq = 0
        self._sn = b""
        self._unknown: set[str] = set()

    # ── что видят части ──────────────────────────────────────────────────────
    def online(self) -> bool:
        with self._lock:
            return self._online

    def session(self) -> int:
        """Номер сессии: быстрый обрыв и подъём между тактами флаг «на связи» не покажет, а взгляд о сервере новой
        сессии сказать надо."""
        with self._lock:
            return self._session

    def send(self, kind: str, body: Body) -> bool:
        """Слово резерву в очередь сессии; сессии нет — не уходит (`False`), переподключение будится."""
        with self._lock:
            if not self._online:
                self._kick.set()
                log.info("гостевой канал: «%s» не ушло — сессии нет", kind)
                return False
            if len(self._out) >= OUTBOX_MAX:
                log.warning("гостевой канал: очередь отправки полна — «%s» не ушло", kind)
                return False
            self._out.append((kind, _json(body)))
            return True

    def wake(self) -> None:
        """Переподключиться сразу (раздел принят или сменился)."""
        self._kick.set()

    def drop(self) -> None:
        """Раздел снят: сессия закрыта."""
        with self._lock:
            conn = self._conn
        if conn is not None:
            conn.close()

    # ── сессия ───────────────────────────────────────────────────────────────
    def target(self) -> tuple[str, int, bytes, int] | None:
        """(адрес стороны зоны, порт, ключ канала, слот); раздела, адреса или ключа нет — `None`."""
        sec = self._c.store.section()
        if sec is None or not sec.peer_addr:
            return None
        try:
            psk = wgconf.parse(sec.conf).get("Peer", "PresharedKey")
            key = keys.guest_key(psk) if psk else b""
        except (wgconf.WgConfError, ValueError):
            key = b""
        if not key:
            return None
        port = sec.chan or int(self._c.conf.get(GUEST_PORT))
        return sec.peer_addr, int(port), key, int(sec.slot)

    def run(self, stop: threading.Event) -> None:
        """Долгая задача: сессии с резервом, пока процесс не остановлен."""
        attempt = 0
        while not stop.is_set():
            if self.target() is None:
                self._sleep(IDLE_S, stop)
                attempt = 0
                continue
            confirmed = False
            try:
                confirmed = self._once(stop)
            except (OSError, envelope.EnvelopeError, TooLong, _Closed) as e:
                log.info("гостевой канал: нет связи (%s)", e)
            if stop.is_set():
                break
            if confirmed:
                attempt = 0
            step = RECONNECT_S[min(attempt, len(RECONNECT_S) - 1)]
            attempt += 1
            if self._sleep(self._c.jitter(step), stop):
                attempt = 0

    def _sleep(self, delay: float, stop: threading.Event) -> bool:
        """Пауза до срока, остановки или толчка; ответ — был ли толчок."""
        left = float(delay)
        while left > 0 and not stop.is_set():
            step = min(POLL_S, left)
            if self._kick.wait(step):
                self._kick.clear()
                return True
            left -= step
        return False

    def _once(self, stop: threading.Event) -> bool:
        """Одна сессия; ответ — была ли она открыта (резерв ответил)."""
        t = self.target()
        if t is None:
            return False
        host, port, key, slot = t
        conn = self._c.net.dial(host, port, envelope.CONNECT_S)
        with self._lock:
            self._conn, self._seq, self._sn, self._unknown = conn, 0, b"", set()
            self._out.clear()
        try:
            cn = envelope.new_nonce()
            kind, raw = gw.encode(gw.GwHello(slot=slot, version=VERSION, line=LINE))
            body = _json(raw)
            body["nonce"] = envelope.nonce_b64(cn)
            if not self._write(conn, key, kind, body, first=True):
                return False
            first = self._first_line(conn, stop)
            if not first:
                return False
            msg = envelope.unpack(key, first, last_seq=0, nonce=cn)
            sn = envelope.nonce_from(msg.get("nonce"))
            last = _seq_of(msg)
            with self._lock:
                self._sn, self._online = sn, True
                self._session += 1
            log.info("гостевой канал: сессия с резервом открыта (%s:%s)", host, port)
            self._handle(conn, key, msg)
            while not stop.is_set():
                if not self._flush(conn, key):
                    break
                line = conn.readline(envelope.MAX_LINE, OUT_POLL_S)
                if line is None:
                    continue
                if not line:
                    break
                msg = envelope.unpack(key, line, last_seq=last, nonce=cn)
                last = _seq_of(msg)
                self._handle(conn, key, msg)
            return True
        finally:
            with self._lock:
                self._online, self._conn = False, None
                self._out.clear()
            conn.close()

    @staticmethod
    def _first_line(conn: Stream, stop: threading.Event) -> bytes | None:
        """Первая строка резерва за `FIRST_LINE_S` — шагами `OUT_POLL_S`: остановка процесса не ждёт срока."""
        left = float(envelope.FIRST_LINE_S)
        while left > 0 and not stop.is_set():
            step = min(OUT_POLL_S, left)
            line = conn.readline(envelope.MAX_LINE, step)
            if line is not None:
                return line
            left -= step
        return None

    def _write(self, conn: Stream, key: bytes, kind: str, body: Mapping[str, envelope.Json], *,
               first: bool = False) -> bool:
        with self._lock:
            self._seq += 1
            seq, sn = self._seq, (b"" if first else self._sn)
        line = envelope.pack(key, kind, body, now=self._c.wall(), seq=seq, pad=envelope.PAD_DELTA, nonce=sn)
        if conn.write(line, SEND_S):
            return True
        log.info("гостевой канал: «%s» не ушло — сессия закрыта", kind)
        return False

    def _flush(self, conn: Stream, key: bytes) -> bool:
        while True:
            with self._lock:
                if not self._out:
                    return True
                kind, body = self._out.popleft()
            if not self._write(conn, key, kind, body):
                return False

    def _handle(self, conn: Stream, key: bytes, msg: Mapping[str, envelope.Json]) -> None:
        kind = str(msg.get("t") or "")[:KIND_MAX]
        try:
            word = gw.decode(kind, msg, "reserve")
        except WireError as e:
            if e.code == "unknown":
                # слово выпуска новее той же линии: пропуск — разрыв рвал бы сессию на каждом подъёме
                if kind not in self._unknown and len(self._unknown) < UNKNOWN_LOG_MAX:
                    self._unknown.add(kind)
                    log.info("гостевой канал: резерв прислал незнакомое «%s» — пропускаю", kind)
                return
            log.warning("гостевой канал: слово «%s» не по форме (%s %s) — сессия разорвана", kind[:16], e.code, e.field)
            raise _Closed(e.code) from None
        if isinstance(word, NeedRelease):
            log.warning("гостевой канал: у резерва другая линия выпусков (%s, нужен выпуск %s) — сессия закрыта",
                        word.line, word.need)
            raise _Closed("need_release")
        if isinstance(word, gw.GwPing):
            self._p.watch.word()
            self._write(conn, key, "pong", {"n": word.n})
            return
        word_in(self._p, word)


def _json(body: Body) -> dict[str, envelope.Json]:
    """Тело слова (форма словаря уже сверена `encode`) — деревом JSON конверта."""
    return cast("dict[str, envelope.Json]", {str(k): v for k, v in body.items()})


def _seq_of(msg: Mapping[str, envelope.Json]) -> int:
    seq = msg.get("seq")
    return seq if isinstance(seq, int) and not isinstance(seq, bool) else 0


__all__ = ["Guest", "IDLE_S", "OUT_POLL_S", "RECONNECT_S", "UNKNOWN_LOG_MAX"]
