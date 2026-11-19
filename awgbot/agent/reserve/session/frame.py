"""frame.py — конверт одной сессии канала пары и гостевого канала: нонсы сторон, номера `seq`, подпись.

Правила (одни на оба канала):
- нонс стороны едет полем конверта `nonce` в её ПЕРВОМ слове, каким бы оно ни было; кладёт его эта часть, кто бы ни
  слал первое слово (сам сеанс или исполнитель действий движка из другого потока);
- без нонса подписано только первое слово начавшего; первое слово ответившего и каждое следующее слово любой стороны
  подписаны нонсом получателя — поэтому ответивший не говорит, пока не услышал начавшего, а начавший второй раз не
  говорит, пока не услышал ответ;
- принятое слово сверяется своим нонсом (первое слово начавшего у ответившего — без нонса), номер `seq` строго
  растёт; первое слово второй стороны без годного нонса, не та подпись, повтор или убывание `seq`, строка длиннее
  потолка — `Broken`: сессия рвётся.

Запись и чтение идут из разных потоков: отправка под своим замком (номер `seq` и первое слово не гоняются), чтение —
только из потока сессии.
"""
from __future__ import annotations

import threading
from typing import Callable, Mapping

from awgbot.agent.reserve.session.api import Conn
from awgbot.agent.wire import envelope


class Broken(Exception):
    """Слово без привязки к сессии или не по форме: сессия рвётся. `why` — код (`envelope.Broken`, `first`, `wire`)."""

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


class Frame:
    def __init__(self, conn: Conn, key: bytes, wall: Callable[[], float], *, starter: bool) -> None:
        self._conn = conn
        self._key = key
        self._wall = wall
        self.starter = starter
        self.own = envelope.new_nonce()
        self._peer = b""
        self._seq = 0
        self._last = 0
        self._told = False
        self._heard = False
        self._lock = threading.Lock()
        self.closed = False

    @property
    def heard(self) -> bool:
        return self._heard

    def send(self, kind: str, body: Mapping[str, object]) -> bool:
        """Одно слово; `False` — сессия кончилась, запись не прошла или говорить ещё нельзя (ответивший не услышал
        начавшего). Отказ записи закрывает сессию: недописанное могло бы дойти позже вперемешку со словами новой."""
        with self._lock:
            if self.closed or not (self._heard or (self.starter and not self._told)):
                return False
            out: dict[str, envelope.Json] = {str(k): _json(v) for k, v in body.items()}
            if not self._told:
                out["nonce"] = envelope.nonce_b64(self.own)
            self._seq += 1
            line = envelope.pack(self._key, kind, out, now=self._wall(), seq=self._seq, pad=envelope.PAD_DELTA,
                                 nonce=self._peer)
            try:
                self._conn.send(line)
            except (OSError, ValueError):
                self.closed = True
                _quiet_close(self._conn)
                return False
            self._told = True
            return True

    def recv(self, timeout: float) -> dict[str, envelope.Json] | None:
        """Следующее слово телом конверта (с `t`, `seq`, `ts`); `None` — вторая сторона закрыла соединение. Срок вышел
        — `TimeoutError`; слово без привязки — `Broken`."""
        try:
            line = self._conn.recv(timeout)
        except ValueError:
            raise Broken("too_long") from None
        if line is None:
            return None
        nonce = self.own if (self._heard or self.starter) else b""
        try:
            msg = envelope.unpack(self._key, line, last_seq=self._last, nonce=nonce)
            if not self._heard:
                peer = envelope.nonce_from(msg.get("nonce"))
                with self._lock:
                    self._peer, self._heard = peer, True
        except envelope.EnvelopeError as e:
            raise Broken(e.code) from None
        seq = msg.get("seq")
        self._last = seq if isinstance(seq, int) and not isinstance(seq, bool) else self._last
        return msg

    def close(self) -> None:
        with self._lock:
            self.closed = True
        _quiet_close(self._conn)


def _json(value: object) -> envelope.Json:
    """Тело слова уже сверено словарём при сборке (`encode`) — дерево JSON конверта как есть."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [_json(v) for v in value]
    if isinstance(value, Mapping):
        return {str(k): _json(v) for k, v in value.items()}
    raise ValueError("body")


def _quiet_close(conn: Conn) -> None:
    try:
        conn.close()
    except OSError:
        pass


__all__ = ["Broken", "Frame"]
