"""Подъём локального канала «бот резерва ↔ гостевой экземпляр» (`reserve/guest/ctl`) для тестов.

Договор (`guest/ctl/api.py`, `model.py`) называет только две стороны типами: `HostSide` (что гость говорит боту
резерва) и `GuestSide` (что бот резерва говорит гостю); канал — класс клиента `guest` у слушателя агента (локальный
сокет, подпись не нужна, перечень операций закрыт этими двумя протоколами). У соседей сказано: у бота резерва
`ctl: GuestSide` — «нет связи — `ConnectionError`» (`guest/host/api.py`), у гостя `ctl: HostSide` — то же
(`guest/inside/api.py`); исполнитель действия `GuestSay` движка — «исход `effect:guest_<op>` (тело — ответ метода);
гость не ответил — исхода нет» (`fsm/table.py`), у `tg` тело — `right.model.GuestTold`.

Сборки подпакета договор не называет. Всё, что тестам нужно сверх этого, — здесь, в одном месте (правится на
стыке):

1. `build.py` подпакета даёт два конца канала поверх шва транспорта:
   - `build.host_end(conn, side)` — конец бота резерва: слова гостя исполняет `side: HostSide`; ответ — объект с
     полем `peer: GuestSide` (что сказать гостю) и методом `pump() -> int` (исполнить всё, что пришло; ответ — сколько
     слов исполнено);
   - `build.guest_end(conn, side)` — конец гостя: слова бота резерва исполняет `side: GuestSide`; `peer: HostSide`,
     `pump()` — так же.
   `pump` стоит на месте долгой задачи слушателя (`reserve.guest_ctl_server`) и клиента (`GuestInside.run`): тест сам
   решает, когда принятые строки исполняются, — без потоков и без ожиданий.
2. Шов транспорта (на месте локального сокета `guest/_host`) — `MemConn`: пара очередей в памяти; одно сообщение —
   одна строка байтов, как её отдал кодек канала. `send(line)` — закрыт этот конец или вторая сторона —
   `BrokenPipeError`; «застрял» (срок записи истёк) — `TimeoutError`, как у сокета со сроком; `recv()` — следующая
   строка, `None` — пока нечего, `b""` — вторая сторона закрыла; `close()`.
3. Исполнитель действий `GuestSay` движка — `build.say_executor(guest)`, где `guest: GuestSide` (тот же объект, что
   `peer` конца бота резерва); ответ — вызываемое `(GuestSay, ключ) -> Event | None` по форме
   `Engine.executor(kind, run)`.
4. Форма строки канала открыта настолько, что имя операции в ней читается байтами (`forge` подменяет его в
   перехваченной строке, чтобы получить «незнакомую операцию» и «операцию другой стороны» без знания кодека).
"""
from __future__ import annotations

import collections
import dataclasses
from typing import Any, Callable

from awgbot.agent.reserve.guest.ctl.api import GuestSide, HostSide
from awgbot.agent.reserve.guest.ctl.model import GuestJrn, HostedState, PrimaryState
from awgbot.agent.wire.pair.jrn import JAck, JCAck, JCnt, JEv, JNeed, JStale, JTail, JTailOk
from awgbot.agent.wire.pair.words import Released
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.proto.types import Addr4, Moment
from tests5.kit.neighbour import bind_args, methods_of

# ── данные-заглушки ──────────────────────────────────────────────────────────
M1 = Moment("2026-01-15T12:00:00+03:00")
M2 = Moment("2026-01-15T12:07:00+03:00")
A1, A2 = Addr4("198.51.100.7"), Addr4("198.51.100.9")
BLOB = "ab" * 40                                          # шифротекст записи журнала — заглушка в hex
SECRET_MARK = "DUMMY-SECRET-TOKEN-7f3a"                   # то, чего не должно быть ни в журнале, ни в отказе

PRIMARY = PrimaryState(status="dead", since=M1, healthy=False, can_return=True)
HOSTED = HostedState(name="Alpha", self_host="203.0.113.10", since=M1, reason="code", primary=PRIMARY,
                     return_immediate=False, own_name="Beta", rf_via=True, rf_cidr="169.254.77.4/30", tg_hold="pult")
TIMING = TimingDigits(probe_seconds=15, no_seconds=60, yes_window_seconds=90, down_seconds=60, up_seconds=240,
                      unfence_seconds=60, ask_repeat_seconds=30, grace_seconds=30, pause_seconds=600,
                      tie_clear_seconds=300, pledge_minutes=10, tie_minutes=30, rf_block_minutes=15)
JRN_CUT = GuestJrn(e=7, last=120, fork=100, cut=M1)
JRN_PLAIN = GuestJrn(e=7, last=121, fork=100)

# слова журнала обеих сторон (`jrn`): гость → бот резерва — `jev`, `jcnt`, `jneed`, `jtail`, `jtail_ok`, `released`;
# бот резерва → гость — ещё `jack`, `jstale`, `jcack`
W_JEV = JEv(line="L1", e=7, frm=120, n=121, blob=BLOB)
W_JCNT = JCnt(line="L1", side="b", s=4, blob=BLOB)
W_JNEED = JNeed(line="L1", frm=90)
W_JTAIL = JTail(line="L1", e=6, fork=100, part=1, parts=2, blob=BLOB)
W_JTAIL_OK = JTailOk(line="L1", e=6, fork=100, moved=3, disputed_n=1, more=0, part=1, parts=1, blob=BLOB)
W_RELEASED = Released(ep="0123456789abcdef", n=3, gen=12, i=0, parts=0, blob="", epoch=8, last=130, unmoved=2)
W_JACK = JAck(line="L1", i=121)
W_JSTALE = JStale(line="L1", e=9, fork=100, cut=M1)
W_JCACK = JCAck(line="L1", side="b", s=4)


# ── транспорт в памяти ───────────────────────────────────────────────────────
class MemConn:
    """Один конец пары очередей. Строки, ушедшие в канал с этого конца, копятся ещё и в общем `wire` (проверка
    секретов и перехват строк для подмены)."""

    def __init__(self, inbox: collections.deque[bytes], outbox: collections.deque[bytes], wire: list[bytes]) -> None:
        self.inbox, self.outbox, self.wire = inbox, outbox, wire
        self.closed = False
        self.stall = False
        self.peer: MemConn | None = None
        self.sent: list[bytes] = []

    def send(self, line: bytes) -> None:
        if self.closed or (self.peer is not None and self.peer.closed):
            raise BrokenPipeError("канал закрыт")
        if self.stall:
            raise TimeoutError("срок записи истёк")
        data = bytes(line)
        self.outbox.append(data)
        self.sent.append(data)
        self.wire.append(data)

    def recv(self) -> bytes | None:
        if self.inbox:
            return self.inbox.popleft()
        if self.closed or (self.peer is not None and self.peer.closed):
            return b""
        return None

    def close(self) -> None:
        self.closed = True

    def inject(self, line: bytes) -> None:
        """Строка «от второй стороны», минуя её конец (слово не по форме, подменённое слово)."""
        self.inbox.append(bytes(line))


def conn_pair() -> tuple[MemConn, MemConn, list[bytes]]:
    """(конец бота резерва, конец гостя, все строки канала по порядку)."""
    a2b: collections.deque[bytes] = collections.deque()
    b2a: collections.deque[bytes] = collections.deque()
    wire: list[bytes] = []
    host = MemConn(inbox=b2a, outbox=a2b, wire=wire)
    guest = MemConn(inbox=a2b, outbox=b2a, wire=wire)
    host.peer, guest.peer = guest, host
    return host, guest, wire


# ── сторона-исполнитель, которая записывает вызовы ────────────────────────────
class Rec:
    """Исполнитель стороны канала (`HostSide` у бота резерва, `GuestSide` у гостя). Записывает вызовы методов
    протокола с аргументами по именам (с умолчаниями подписи); вызов не по подписи — в `bad`; любое обращение к
    имени вне протокола — в `stray` (канал не вправе искать у стороны имя, которого нет в перечне операций)."""

    def __init__(self, proto: type) -> None:
        self._proto = proto
        self._methods = methods_of(proto)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.bad: list[tuple[str, str]] = []
        self.stray: list[str] = []
        self.fail: dict[str, BaseException] = {}

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name.startswith("_"):
            raise AttributeError(name)
        fn = self._methods.get(name)
        if fn is None:
            self.stray.append(name)
            raise AttributeError(name)

        def call(*args: Any, **kwargs: Any) -> None:
            try:
                named = bind_args(self._proto.__qualname__, name, fn, args, kwargs)
            except AssertionError as e:
                self.bad.append((name, str(e)))
                raise
            self.calls.append((name, named))
            if name in self.fail:
                raise self.fail[name]
        return call

    def ops(self) -> list[str]:
        return [op for op, _ in self.calls]


# ── канал целиком ────────────────────────────────────────────────────────────
@dataclasses.dataclass
class Link:
    host_conn: MemConn
    guest_conn: MemConn
    wire: list[bytes]
    host: Rec                  # исполнитель `HostSide` у бота резерва
    guest: Rec                 # исполнитель `GuestSide` у гостя
    host_end: Any
    guest_end: Any

    @property
    def to_guest(self) -> Any:
        """Что бот резерва говорит гостю (`GuestSide` конца бота резерва)."""
        return self.host_end.peer

    @property
    def to_host(self) -> Any:
        """Что гость говорит боту резерва (`HostSide` конца гостя)."""
        return self.guest_end.peer

    def pump_host(self) -> int:
        """Бот резерва исполняет всё, что пришло от гостя."""
        return int(self.host_end.pump() or 0)

    def pump_guest(self) -> int:
        """Гость исполняет всё, что пришло от бота резерва."""
        return int(self.guest_end.pump() or 0)


def host_end(conn: MemConn, side: Any) -> Any:
    from awgbot.agent.reserve.guest.ctl import build
    return build.host_end(conn, side)


def guest_end(conn: MemConn, side: Any) -> Any:
    from awgbot.agent.reserve.guest.ctl import build
    return build.guest_end(conn, side)


def say_executor(guest: Any) -> Callable[[Any, str], Any]:
    from awgbot.agent.reserve.guest.ctl import build
    return build.say_executor(guest)


def link() -> Link:
    hc, gc, wire = conn_pair()
    host, guest = Rec(HostSide), Rec(GuestSide)
    return Link(host_conn=hc, guest_conn=gc, wire=wire, host=host, guest=guest,
                host_end=host_end(hc, host), guest_end=guest_end(gc, guest))


def pump_quiet(pump: Callable[[], int]) -> BaseException | None:
    """Исполнить принятое там, где пришло слово не по форме: допустимый исход — ничего не исполнено либо обрыв
    сессии (`ConnectionError`); любое другое исключение, вылетевшее из канала наружу, — провал теста."""
    try:
        pump()
    except ConnectionError as e:
        return e
    return None


def forge(line: bytes, old: str, new: str) -> bytes:
    """Подмена имени операции в перехваченной строке (догадка 4 шапки)."""
    raw = old.encode()
    assert raw in line, (f"имя операции {old!r} не читается в строке канала байтами — поправить forge в _make.py "
                         f"под форму строки: {line[:120]!r}")
    return line.replace(raw, new.encode(), 1)


def norm(args: dict[str, Any]) -> dict[str, Any]:
    """Аргументы для сверки: последовательности — списком (кортеж и список на проводе одно и то же)."""
    return {k: (list(v) if isinstance(v, (list, tuple)) else v) for k, v in args.items()}


__all__ = ["A1", "A2", "BLOB", "HOSTED", "JRN_CUT", "JRN_PLAIN", "Link", "M1", "M2", "MemConn", "PRIMARY", "Rec",
           "SECRET_MARK", "TIMING", "W_JACK", "W_JCACK", "W_JCNT", "W_JEV", "W_JNEED", "W_JSTALE", "W_JTAIL",
           "W_JTAIL_OK", "W_RELEASED", "conn_pair", "forge", "guest_end", "host_end", "link", "norm", "pump_quiet",
           "say_executor"]
