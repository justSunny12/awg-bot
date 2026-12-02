"""session.py — одна открытая сессия канала: нонсы, порядок `seq`, отправка через свой поток, очередь обработки.

Повтор отсекают нонсы сессии и `seq`, часы в проверку не входят (шлюз без часов реального времени поднимает канал и
до синхронизации времени): `hello` шлюза подписан без нонса и несёт нонс шлюза; первое слово сервера подписано им и
несёт нонс сервера; дальше шлюз подписывает нонсом сервера, а слова сервера проверяет своим.

Отправка. Слово уходит в очередь отправки сессии и пишется её потоком по порядку постановки: `send` не ждёт сокета
(операция мгновенная), номер `seq` и порядок строк на проводе совпадают, кто бы ни ставил (поток сессии, такт,
операция). Строка, не сданная за `SEND_S`, — сессия мёртва (сервер без питания, а TCP этого ещё не знает): закрыта
сразу, переподключение поднимет новую. Особые места очереди: «слова, которые обязаны дойти» (`flush` — берёт их из
базы по одному и снимает ушедшее) и части передачи копии (по одной, пока сервер не ответил раньше).

Очередь обработки. Цикл чтения не ждёт обработчиков: документ применяется минутами, а слово, которому ждать нельзя,
простояло бы за ним минуты. Слова частей разбирает
один обработчик по порядку прихода. Документ (`cfg`) — целиком: не начатый прежний в очереди заменяет пришедший
позже (на место прежнего: слова за ним ждут документа, как и прежде). Исключение обработчика — строка журнала, а не
разрыв: поломка одного обработчика иначе рвала бы сессию, и та же доставка повторялась бы на каждом подключении.
"""
from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass
from typing import Callable, Final, Mapping, Union

from awgbot.agent.gw.channel.needs import Handler
from awgbot.agent.gw.channel.transport import Conn
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.kinds import Body, Json, Kind

log = logging.getLogger("awgbot.agent.gw.channel")

SEND_S: Final = 30                                 # с — строка не ушла за срок: сессия мертва
LINE_LIMIT: Final = envelope.MAX_LINE + 2          # строка с переводом строки (и возвратом каретки)

Flush = Callable[["Sess"], None]


@dataclass(frozen=True)
class _Word:
    kind: Kind
    body: Mapping[str, Json]


@dataclass(frozen=True)
class _Flush:
    pass


@dataclass(frozen=True)
class _Parts:
    kind: Kind
    bodies: list[dict[str, Json]]
    answered: threading.Event
    sent: threading.Event                          # все части записаны в сокет


_Out = Union[_Word, _Flush, _Parts]


class Inbox:
    """Очередь обработки сессии: один поток-обработчик по порядку прихода, заводится первым словом."""

    def __init__(self) -> None:
        self._cv: Final = threading.Condition()
        self._box: deque[tuple[Kind, Handler, Body]] = deque()
        self._thread: threading.Thread | None = None
        self._ending = False
        self._done: Final = threading.Event()

    def put(self, kind: Kind, handler: Handler, body: Body) -> None:
        with self._cv:
            if self._ending:
                return
            at = len(self._box)
            if kind == "cfg":
                stale = [i for i, item in enumerate(self._box) if item[0] == "cfg"]
                if stale:
                    at = stale[0]
                    for i in reversed(stale):
                        del self._box[i]
                    log.info("канал линка: документ ещё не применялся — его заменил пришедший позже (gen %s)",
                             body.get("gen"))
            self._box.insert(at, (kind, handler, body))
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="gw-channel-inbox", daemon=True)
                self._thread.start()
            self._cv.notify_all()

    def _run(self) -> None:
        try:
            while True:
                with self._cv:
                    while not self._box and not self._ending:
                        self._cv.wait()
                    if not self._box:
                        return
                    kind, handler, body = self._box.popleft()
                handle(kind, handler, body)
        finally:
            self._done.set()

    def drain(self) -> None:
        """Прочитанное в сессии — обработать до того, как сессия снята: ответы уходят по этой сессии (если
        соединение закрыл сервер, сессия уже закрыта — слова очереди ждут следующей), а следующая не начнётся
        посреди обработки."""
        with self._cv:
            self._ending = True
            self._cv.notify_all()
            started = self._thread is not None
        if started:
            self._done.wait()

    def abandon(self) -> None:
        """Остановка процесса: очередь прочь, документ в работе не ждём (поток применения доработает сам; ответа не
        будет — сервер повторит доставку, как при любом обрыве)."""
        with self._cv:
            self._box.clear()
            self._ending = True
            self._cv.notify_all()
        self._done.set()


def handle(kind: Kind, handler: Handler, body: Body) -> None:
    try:
        handler(body)
    except Exception as e:                                # noqa: BLE001 — поломка обработчика сессию не рвёт
        log.warning("канал линка: слово «%s» не обработано: %s", kind, e)


class Sess:
    """Открытая сессия. `joining` — сессия сопряжения (сервер разбирает в ней только свои слова)."""

    def __init__(self, *, conn: Conn, key: bytes, cn: bytes, sn: bytes, last_in: int, joining: bool,
                 now: Callable[[], float], account: Callable[[int, int], None], flush: Flush) -> None:
        self.conn: Final = conn
        self.key: Final = key
        self.cn: Final = cn                        # свой нонс: им сервер подписывает нам
        self.sn: Final = sn                        # нонс сервера: им подписываем мы
        self.last_in = last_in                     # `seq` последнего принятого слова сервера
        self.joining: Final = joining
        self.inbox: Final = Inbox()
        self.unknown: set[str] = set()             # незнакомые виды, уже записанные в журнал этой сессии
        self.closed: Final = threading.Event()
        self._now: Final = now
        self._account: Final = account
        self._flush: Final = flush
        self._seq = 1                              # `hello` ушёл первым словом сессии
        self._cv: Final = threading.Condition()
        self._out: deque[_Out] = deque()
        self._ending = False
        self._thread: threading.Thread | None = None
        self._done: Final = threading.Event()

    @property
    def alive(self) -> bool:
        return not self.closed.is_set()

    def close(self) -> None:
        self.closed.set()
        self.conn.close()
        with self._cv:
            self._cv.notify_all()

    # ── очередь отправки ─────────────────────────────────────────────────────
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="gw-channel-out", daemon=True)
        self._thread.start()

    def _put(self, item: _Out) -> bool:
        with self._cv:
            if not self.alive or self._ending:
                return False
            self._out.append(item)
            self._cv.notify_all()
            return True

    def put(self, kind: Kind, body: Mapping[str, Json]) -> bool:
        """Слово (тело уже по словарю) — в очередь отправки; `False` — сессия кончилась."""
        return self._put(_Word(kind, dict(body)))

    def put_flush(self) -> bool:
        """Отправить слова, которые обязаны дойти (из базы, по порядку)."""
        return self._put(_Flush())

    def put_parts(self, kind: Kind, bodies: list[dict[str, Json]], answered: threading.Event,
                  sent: threading.Event) -> bool:
        """Части одной передачи по порядку; сервер ответил раньше (`answered`) — дальше незачем; все части
        записаны — `sent`."""
        return self._put(_Parts(kind, bodies, answered, sent))

    def finish(self) -> None:
        """Больше ничего не ставится: дождаться, пока поставленное уйдёт (или сессия кончится)."""
        with self._cv:
            self._ending = True
            self._cv.notify_all()
            started = self._thread is not None
        if started:
            self._done.wait()

    def abandon(self) -> None:
        with self._cv:
            self._out.clear()
            self._ending = True
            self._cv.notify_all()
        self._done.set()

    def _run(self) -> None:
        try:
            while True:
                with self._cv:
                    while not self._out and not self._ending and self.alive:
                        self._cv.wait()
                    if not self._out or not self.alive:
                        return
                    item = self._out.popleft()
                self._do(item)
        except Exception as e:                            # noqa: BLE001 — сбой отправки — конец сессии, не процесса
            log.warning("канал линка: отправка сорвалась: %s", e)
            self.close()
        finally:
            self._done.set()

    def _do(self, item: _Out) -> None:
        if isinstance(item, _Word):
            self.write(item.kind, item.body)
        elif isinstance(item, _Flush):
            self._flush(self)
        else:
            for body in item.bodies:
                if item.answered.is_set() or not self.write(item.kind, kinds.build(item.kind, body)):
                    return
            item.sent.set()

    def write(self, kind: Kind, body: Mapping[str, Json]) -> bool:
        """Записать одно слово сейчас (только поток отправки). Не сдано за срок — сессия закрыта, `False`."""
        if not self.alive:
            return False
        self._seq += 1
        line = envelope.pack(self.key, kind, body, now=self._now(), seq=self._seq, pad=kinds.WORDS[kind].pad,
                             nonce=self.sn)
        if self.conn.write(line, SEND_S):
            self._account(0, len(line))
            return True
        log.info("канал линка: отправка «%s» не прошла за %s с — сессия закрыта", kind, SEND_S)
        self.close()
        return False


__all__ = ["Flush", "Inbox", "LINE_LIMIT", "SEND_S", "Sess", "handle"]
