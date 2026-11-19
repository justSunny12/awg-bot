"""Вторые концы модуля `gw.reserve` над настоящим проводом: подставной резерв на гостевом канале и подставной
ответчик зондов кворума.

Резерв (`Reserve`) держит второй конец потокового сокета, который получил клиент гостевого канала, и говорит
словами `wire/pair/guest.py` в конверте GL1 (`wire/envelope.py`) с ключом `wire/keys.guest_key` из PSK линка к
резерву. Порядок рукопожатия, которого договор не называет, — догадка `_make.HANDSHAKE` (правится там).

Ответчик зондов (`Dgram`) стоит на месте датаграммного сокета зонда: пишет ушедшие пробы (`wire.quorum.probe.Probe`)
и отдаёт читателю ответы теста (`Reply`). Ожидание — по факту (условие), а не по часам: читатель задачи, вставший
в `recvfrom` снова, значит, прежний ответ разобран. Срок `WAIT_S` — только предохранитель от зависания теста.
"""
from __future__ import annotations

import socket
import threading
from typing import Any, Callable, Mapping

from awgbot.agent.wire import envelope, keys
from awgbot.agent.wire.pair import guest
from awgbot.agent.wire.quorum.probe import Probe, ProbeInfo, Reply

WAIT_S = 10.0                       # предохранитель: дольше этого тест не висит, а падает
PING_N = "5eed5eed5eed5eed"


class Reserve:
    """Подставной резерв: второй конец сессии гостевого канала."""

    def __init__(self, sock: socket.socket, psk_b64: str, *, nonce_field: str, now: Callable[[], float]) -> None:
        self.sock = sock
        self.sock.settimeout(WAIT_S)
        self.key = keys.guest_key(psk_b64)
        self.nonce_field = nonce_field
        self.now = now
        self.my_nonce = envelope.new_nonce()
        self.gw_nonce = b""
        self.hello: guest.GwHello | None = None
        self.hello_raw: dict[str, Any] = {}
        self.seq = 0
        self.last_seq: int | None = None
        self.lines: list[bytes] = []           # всё, что пришло от шлюза, строками как есть
        self._buf = b""
        self._first = True
        self._n = 0

    # ── приём ────────────────────────────────────────────────────────────────
    def _line(self) -> bytes:
        while b"\n" not in self._buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("шлюз закрыл гостевой канал")
            self._buf += chunk
        line, _, self._buf = self._buf.partition(b"\n")
        self.lines.append(line + b"\n")
        return line + b"\n"

    def read(self) -> tuple[str, dict[str, Any]]:
        """Следующее слово шлюза: вид и тело без полей конверта; подпись проверена нонсом стороны."""
        line = self._line()
        nonce = self.my_nonce if self.hello is not None else b""
        data = envelope.unpack(self.key, line, last_seq=self.last_seq, nonce=nonce)
        self.last_seq = int(data.get("seq") or 0)
        kind = str(data.pop("t"))
        data.pop("seq", None)
        data.pop("ts", None)
        return kind, data

    def accept_hello(self) -> guest.GwHello:
        kind, body = self.read()
        assert kind == "hello", f"первое слово шлюза — {kind!r}, а не hello"
        self.hello_raw = dict(body)
        self.gw_nonce = envelope.nonce_from(body.get("nonce"))
        word = guest.decode("hello", body, "gateway")
        assert isinstance(word, guest.GwHello)
        self.hello = word
        return word

    def read_word(self) -> Any:
        """Следующее слово шлюза типом словаря гостевого канала (отказ формы — `WireError`)."""
        kind, body = self.read()
        return guest.decode(kind, body, "gateway")

    # ── отправка ─────────────────────────────────────────────────────────────
    def say_raw(self, kind: str, body: Mapping[str, Any]) -> None:
        payload = dict(body)
        if self._first and self.nonce_field:
            payload[self.nonce_field] = envelope.nonce_b64(self.my_nonce)
        self._first = False
        self.seq += 1
        self.sock.sendall(envelope.pack(self.key, kind, payload, now=self.now(), seq=self.seq, nonce=self.gw_nonce))

    def say(self, word: Any) -> None:
        kind, body = guest.encode(word)
        self.say_raw(kind, body)

    def say_signed(self, word: Any, nonce: bytes) -> None:
        """Слово, подписанное чужим нонсом (повтор из прошлой сессии): шлюз обязан его отвергнуть."""
        kind, body = guest.encode(word)
        self.seq += 1
        self.sock.sendall(envelope.pack(self.key, kind, dict(body), now=self.now(), seq=self.seq, nonce=nonce))

    def sync(self) -> list[Any]:
        """Барьер: `ping` и всё, что шлюз прислал до `pong` с тем же нонсом (поток упорядочен: всё, что шлюз
        сделал по словам до `ping`, уже сделано). Ответ — слова до `pong`."""
        self._n += 1
        n = f"{PING_N[:-4]}{self._n:04x}"
        self.say(guest.GwPing(n=n))
        before: list[Any] = []
        while True:
            word = self.read_word()
            if isinstance(word, guest.GwPong) and word.n == n:
                return before
            before.append(word)

    def closed_by_gateway(self) -> bool:
        """Шлюз закрыл сессию: чтение отдаёт конец потока (до `WAIT_S`)."""
        try:
            while True:
                chunk = self.sock.recv(65536)
                if not chunk:
                    return True
                self._buf += chunk
        except (socket.timeout, TimeoutError):
            return False
        except OSError:
            return True

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class Dgram:
    """Датаграммный сокет зонда кворума глазами модуля: `sendto`, `recvfrom` (блокирующий, со сроком
    `settimeout`), `fileno`, `close`. Тест видит ушедшие пробы и подаёт ответы."""

    def __init__(self, fd: int, addr: str) -> None:
        self.fd = fd
        self.addr = addr                       # свой адрес зонда, названный службе хоста
        self.sent: list[tuple[bytes, tuple[str, int]]] = []
        self._in: list[tuple[bytes, tuple[str, int]]] = []
        self._cv = threading.Condition()
        self._timeout: float | None = None
        self.reads = 0                         # сколько раз читатель вставал в recvfrom
        self.closed = False

    # ── поверхность сокета ───────────────────────────────────────────────────
    def settimeout(self, value: float | None) -> None:
        self._timeout = value

    def setblocking(self, flag: bool) -> None:
        self._timeout = None if flag else 0.0

    def fileno(self) -> int:
        return self.fd

    def sendto(self, data: bytes, addr: Any) -> int:
        with self._cv:
            self.sent.append((bytes(data), (str(addr[0]), int(addr[1]))))
            self._cv.notify_all()
        return len(data)

    def recvfrom(self, size: int) -> tuple[bytes, tuple[str, int]]:
        with self._cv:
            self.reads += 1
            self._cv.notify_all()
            ok = self._cv.wait_for(lambda: bool(self._in) or self.closed, timeout=self._timeout)
            if self.closed:
                raise OSError("сокет зонда закрыт")
            if not ok:
                raise socket.timeout("timed out")
            data, src = self._in.pop(0)
            return data[:size], src

    def recv(self, size: int) -> bytes:
        return self.recvfrom(size)[0]

    def close(self) -> None:
        with self._cv:
            self.closed = True
            self._cv.notify_all()

    # ── сторона теста ────────────────────────────────────────────────────────
    def probes(self, to: str | None = None) -> list[Probe]:
        """Ушедшие пробы (разобранные; мусор не в счёт), по желанию — только к адресу `to`."""
        with self._cv:
            sent = list(self.sent)
        out = []
        for data, dst in sent:
            p = Probe.parse(data)
            if p is not None and (to is None or dst[0] == to):
                out.append(p)
        return out

    def wait_sent(self, count: int) -> bool:
        with self._cv:
            return self._cv.wait_for(lambda: len(self.sent) >= count, timeout=WAIT_S)

    def reply(self, r: Reply, src: tuple[str, int]) -> None:
        """Подать ответ и дождаться, что читатель разобрал его (снова встал в `recvfrom`)."""
        with self._cv:
            reads = self.reads
            self._in.append((r.encode(), src))
            self._cv.notify_all()
            ok = self._cv.wait_for(lambda: self.reads > reads and not self._in, timeout=WAIT_S)
        assert ok, "ответ зонда не разобран: читатель задачи зондов не вернулся в recvfrom"

    def wait_reader(self) -> bool:
        with self._cv:
            return self._cv.wait_for(lambda: self.reads > 0, timeout=WAIT_S)


def reply_to(p: Probe, *, e: int, r: str = "lead", y: int = 2, v: int = 3,
             info: ProbeInfo | None = None) -> Reply:
    """Ответ ответчика на пробу `p` (тот же номер, линия, поколение)."""
    return Reply(p.l, p.g, e, r, p.s, y, v, info or ProbeInfo(hs=4, flow=True, at="2026-01-15T12:00:00+03:00"))  # type: ignore[arg-type]


__all__ = ["Dgram", "PING_N", "Reserve", "WAIT_S", "reply_to"]
