"""Стенд порции «канал конфигурации со шлюзом» (`slots/channel/**`, `jobs.py`) поверх общего стенда области и все
догадки порции — в одном месте.

Главная догадка — транспорт: как тест подаёт соединение слушателю канала.

Что из договора:
- слушатель канала — долгая задача модуля `slots.channel` (`slots.md` II.9; `kernel.sched.Task`: `run(stop)` в
  своём потоке от старта до остановки, «задача — владелец своих сокетов»); она в `Built.tasks` сборки слотов;
- слушающий сокет на адресе линка процесс агента открывает САМ, не через службу хоста: порт выше
  `core.net.model.PORT_FLOOR`, пространство хоста (`core/net/api.py` шапка, `slots.md` II.8 последняя строка);
  перечень назначений `core.net.model.Purpose` слушателя канала не называет — подставного сокета службы хоста у
  этого слушателя по договору нет;
- слушатель — только на адресах линков, по серверу на адрес; слот — пара «локальный адрес + ключ, которым сошлась
  подпись» (II.11 п. 15); адрес — серверная сторона /30 линка слота (у стенда — строка слота и `peers.heads`/
  `peers.live_addrs`, обе из одной подсети); порт — настройка `app.routing.link_channel_port` (`model.CHANNEL_PORT`).

Догадки (правятся здесь на стыке):
1. **Транспорт — настоящие TCP-сокеты на петле.** Подсети линков стенд берёт из 127.0.0.0/8: слот `n` —
   `127.0.0.{4(n-1)}/30` (сервер — `.1`, `.5`, …; шлюз — `.2`, `.6`, …); так же их видят строка слота, настройка
   `app.routing.link_cidrs`, `peers.heads` и `link.slot_side` подставного шлюза. Порт канала — свободный порт ядра на
   момент сборки стенда (фиксированный номер ловил бы соседний прогон `-n 4`). Задачу `slots.channel` тест сам
   запускает в потоке (`w.listen()`), шлюз подключается к адресу сервера линка своего слота (`w.connect(n)`) — сеть
   обвязки (`tests5/conftest.py`) петлю пропускает. Слоты с номером ≥ 2 требуют адреса 127.0.0.5 и т. п.: на Linux
   (стенд ВМ) вся 127.0.0.0/8 — петля, на macOS — только 127.0.0.1, там такие тесты пропускаются (`need_loop`).
   Подменить подсеть одного слота адресом, которого на машине нет (192.0.2.0/30), — `cidrs={2: …}`.
2. **Готовность слушателя** — факт «на адресе:порте стоит слушающий сокет»: на Linux — по `/proc/net/tcp`
   (состояние LISTEN), иначе — пробой `bind` с `SO_REUSEADDR` (занято — слушает; на macOS привязанный и ещё не
   слушающий сокет тоже «занято» — это мгновение между `bind` и `listen` слушателя). Пробного соединения нет: пустое
   соединение до `hello` — сам по себе случай договора (отказ сессии), он не должен портить проверяемое.
3. **Живость линка** — один пир ядра на интерфейсе линка (`peers.show`), ключ — открытый ключ шлюзовой стороны;
   «свежее» рукопожатие — сейчас, «давнее» — час назад (порог договор не называет; крайние значения).
4. Код отказа сессии на `hello` формы 5.x без нонса или с нонсом не по форме — `FAULT_BAD_NONCE` (`"nonce"`
   перечня `ChannelFault`; договор называет код, но не случай).
5. Такты, действующие над хостом (`link.slot_put`, `route.lanmap_put`), — `acts = "host"` (`HOST_ACTS`): правило
   ядра (`kernel/sched.py` шапка), договор слотов значение `acts` не называет.
"""
from __future__ import annotations

import errno
import socket
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, TypeVar
from unittest import mock

import pytest

from awgbot.agent.kernel.sched import TASK_STOP_S
from awgbot.agent.peers.model import Live
from awgbot.agent.wire import envelope, keys
from awgbot.agent.wire.gwchan import kinds
from awgbot.proto.types import Bytes, Moment, Net4, WgKey
from tests5.slots import _make as area
from tests5.slots._make import Gw, Slots, moment, sides

T = TypeVar("T")

TASK = "slots.channel"
FAULT_BAD_NONCE = "nonce"
HOST_ACTS = frozenset({"slots.links", "slots.lanmap"})
WAIT_S = 10.0                       # потолок ожидания факта; тест кончается на факте, а не на сроке
STALE = timedelta(hours=1)          # «давнее» рукопожатие линка


# ── адреса и порты петли ─────────────────────────────────────────────────────

def loop_cidr(n: int) -> str:
    """Подсеть линка слота `n` на петле: сервер — первый адрес хоста, шлюз — второй."""
    return f"127.0.0.{4 * (n - 1)}/30"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def loop_ok(addr: str) -> bool:
    """Можно ли на этой машине открыть сокет на адресе `addr`."""
    try:
        with socket.socket() as s:
            s.bind((addr, 0))
    except OSError:
        return False
    return True


def need_loop(*addrs: str) -> None:
    """Тест с несколькими адресами петли: на машине, где их нет (macOS), — пропуск с причиной."""
    missing = [a for a in addrs if not loop_ok(a)]
    if missing:
        pytest.skip(f"на этой машине нет адресов петли {missing} (нужна Linux-ВМ стенда)")


def _proc_listening(addr: str, port: int) -> bool | None:
    path = Path("/proc/net/tcp")
    if not path.exists():
        return None
    want = f"{socket.inet_aton(addr)[::-1].hex().upper()}:{port:04X}"
    for row in path.read_text().splitlines()[1:]:
        cols = row.split()
        if len(cols) > 3 and cols[1] == want and cols[3] == "0A":
            return True
    return False


def listening(addr: str, port: int) -> bool:
    """На `addr:port` стоит слушающий сокет (догадка 2)."""
    seen = _proc_listening(addr, port)
    if seen is not None:
        return seen
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((addr, port))
        except OSError as e:
            return e.errno == errno.EADDRINUSE
    return False


def listen_addrs(port: int) -> set[str] | None:
    """Адреса, на которых слушает порт (только Linux: `/proc/net/tcp`; иначе `None`)."""
    path = Path("/proc/net/tcp")
    if not path.exists():
        return None
    out: set[str] = set()
    for row in path.read_text().splitlines()[1:]:
        cols = row.split()
        if len(cols) <= 3 or cols[3] != "0A":
            continue
        hexaddr, hexport = cols[1].split(":")
        if int(hexport, 16) == port:
            out.add(socket.inet_ntoa(bytes.fromhex(hexaddr)[::-1]))
    return out


def until(cond: Callable[[], T], timeout: float = WAIT_S) -> T:
    """Значение `cond()`, как только оно истинно (сервер разбирает слово в своём потоке); не дождались — последнее."""
    end = time.monotonic() + timeout
    value = cond()
    while not value and time.monotonic() < end:
        time.sleep(0.01)
        value = cond()
    return value


# ── соединение подставного шлюза ─────────────────────────────────────────────

class Conn:
    """TCP-соединение подставного шлюза со слушателем слотов: строки GL1 собирает и проверяет `Gw` (настоящий
    провод), здесь — только байты."""

    def __init__(self, gw: Gw, addr: str, port: int) -> None:
        self.gw = gw
        self.sock = socket.create_connection((addr, port), timeout=WAIT_S)
        self.buf = b""
        self.got: list[kinds.Message] = []        # все слова сервера, разобранные `Gw.take`, по порядку
        self.received = 0                         # байт от сервера
        self.sent = 0                             # байт серверу

    def send(self, line: bytes) -> bool:
        """`False` — сервер уже закрыл соединение."""
        try:
            self.sock.sendall(line)
        except OSError:
            return False
        self.sent += len(line)
        return True

    def line(self, timeout: float = WAIT_S) -> bytes:
        """Следующая строка сервера; `b""` — сервер закрыл соединение; не пришла за срок — `AssertionError`."""
        end = time.monotonic() + timeout
        while b"\n" not in self.buf:
            left = end - time.monotonic()
            if left <= 0:
                raise AssertionError("сервер не ответил за срок и не закрыл соединение")
            self.sock.settimeout(left)
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                chunk = b""
            if not chunk:
                rest, self.buf = self.buf, b""
                return rest
            self.received += len(chunk)
            self.buf += chunk
        head, _, self.buf = self.buf.partition(b"\n")
        return head + b"\n"

    def take(self, kind: str | None = None, timeout: float = WAIT_S) -> kinds.Message:
        """Следующее слово сервера (`kind` — первое слово этого вида; прочие — в `got`). Сервер закрыл — ошибка."""
        end = time.monotonic() + timeout
        while True:
            raw = self.line(max(0.0, end - time.monotonic()))
            if not raw:
                raise AssertionError(f"сервер закрыл соединение, не прислав {kind or 'слова'}; было: "
                                     f"{[m.kind for m in self.got]}")
            msg = self.gw.take(raw)
            self.got.append(msg)
            if kind is None or msg.kind == kind:
                return msg

    def hello(self, line: bytes | None = None) -> None:
        self.send(self.gw.hello() if line is None else line)

    def open(self, **fields: Any) -> kinds.Message:
        """Обычная сессия: `hello` своей линии и первое слово сервера (`role`)."""
        self.send(self.gw.hello(**fields))
        return self.take()

    def rest(self, timeout: float = WAIT_S) -> bytes:
        """Всё, что сервер прислал до закрытия соединения (не закрыл за срок — `AssertionError`)."""
        out = b""
        while True:
            raw = self.line(timeout)
            if not raw:
                return out
            out += raw

    def closed(self, timeout: float = WAIT_S) -> bool:
        """Сервер закрыл соединение (слова до закрытия разобраны в `got`)."""
        for raw in self.rest(timeout).splitlines(keepends=True):
            self.got.append(self.gw.take(raw))
        return True

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def again(gw: Gw, **kw: Any) -> Gw:
    """Тот же шлюз для новой сессии (тот же ключ, новый счёт `seq` и нонсы)."""
    fresh = Gw(gw.slot, gw.clock, priv=kw.pop("priv", gw.priv), agent=kw.pop("agent", gw.agent),
               line=kw.pop("line", gw.line), host=gw.host)
    return fresh


def raw_word(gw: Gw, kind: str, body: Mapping[str, Any] | None = None, *, seq: int | None = None,
             nonce: bytes | None = None, key: bytes | None = None) -> bytes:
    """Слово шлюза мимо словаря (порча формы, чужой вид, повтор `seq`, чужой нонс) — подписано как есть."""
    return envelope.pack(key or gw.key, kind, dict(body or {}), now=gw.clock.now().timestamp(),
                         seq=gw._seq() if seq is None else seq,
                         nonce=gw.server_nonce if nonce is None else nonce)


# ── слушатель ────────────────────────────────────────────────────────────────

class Listener:
    """Долгая задача `slots.channel`, запущенная тестом в своём потоке (как её запускает ядро)."""

    def __init__(self, task: Any) -> None:
        self.task = task
        self.stop = threading.Event()
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._body, name=task.name, daemon=True)
        self.thread.start()

    def _body(self) -> None:
        try:
            self.task.run(self.stop)
        except BaseException as e:            # noqa: BLE001 — сбой задачи — провал теста на остановке
            self.error = e

    def halt(self, timeout: float = TASK_STOP_S) -> bool:
        """Остановка процесса: `stop` и ожидание не дольше `TASK_STOP_S`; ответ — задача вышла."""
        self.stop.set()
        self.thread.join(timeout)
        return not self.thread.is_alive()


# ── стенд ────────────────────────────────────────────────────────────────────

class Chan(Slots):
    """Общий стенд слотов, у которого линки — на петле, а слушатель канала запускает тест.

    `cidrs` — подсеть линка слота сверх правила `loop_cidr` (`{2: "192.0.2.0/30"}` — адреса нет на машине)."""

    def __init__(self, tmp_path: str | Path, *, settings: dict[str, object] | None = None, foreign: bool = False,
                 cidrs: Mapping[int, str] | None = None) -> None:
        self.cidrs = dict(cidrs or {})
        self.port = free_port()
        self.listeners: list[Listener] = []
        self.conns: list[Conn] = []
        base = {"app.routing.link_cidrs": [self.cidr(n) for n in range(1, 16)],
                "app.routing.link_channel_port": self.port}
        Path(tmp_path).mkdir(parents=True, exist_ok=True)
        super().__init__(tmp_path, settings={**base, **(settings or {})}, foreign=foreign)

    # ── линки на петле ───────────────────────────────────────────────────────
    def cidr(self, n: int) -> str:
        return self.cidrs.get(n, loop_cidr(n))

    def _link_of(self, n: int) -> tuple[str, int, str]:
        name, port, _ = _area_link_of(n)
        return name, port, self.cidr(n)

    def _row(self, n: int, device: Any, **kw: Any) -> Gw:          # type: ignore[override]
        with mock.patch.object(area, "link_of", self._link_of):
            return super()._row(n, device, **kw)

    def server_addr(self, n: int) -> str:
        return sides(self.cidr(n))[0]

    def gw_addr(self, n: int) -> str:
        return sides(self.cidr(n))[1]

    def live(self, n: int, *, age: timedelta = timedelta(0), rx: int = 0, tx: int = 0) -> None:
        """Пир линка слота `n` со слов ядра (догадка 3): рукопожатие `age` назад, счётчики."""
        gw = self.gws[n]
        link = area.link_name(n)
        shake = Moment(moment(self.clock.now() - age))
        self.low.live[link] = [Live(pub=WgKey(keys.pubkey_of(gw.priv)), endpoint=None,
                                    allowed=(Net4(f"{self.gw_addr(n)}/32"),), handshake=shake,
                                    rx=Bytes(rx), tx=Bytes(tx))]

    # ── слушатель и соединения ───────────────────────────────────────────────
    @property
    def built(self) -> Any:
        return self.layers["slots"].built

    def task(self) -> Any:
        found = [t for t in self.built.tasks if t.name == TASK]
        assert len(found) == 1, f"долгой задачи {TASK} нет в Built.tasks: {[t.name for t in self.built.tasks]}"
        return found[0]

    def listen(self, *slots: int) -> Listener:
        """Запустить слушатель и дождаться сокетов на адресах линков `slots` (по умолчанию — всех слотов)."""
        lst = Listener(self.task())
        self.listeners.append(lst)
        for n in slots or tuple(self.gws):
            addr = self.server_addr(n)
            assert until(lambda: listening(addr, self.port) or lst.error is not None), \
                f"слушатель канала не встал на {addr}:{self.port}"
            assert lst.error is None, f"задача {TASK} упала: {lst.error!r}"
        return lst

    def connect(self, n: int, gw: Gw | None = None, *, addr: str | None = None) -> Conn:
        conn = Conn(gw or self.gws[n], addr or self.server_addr(n), self.port)
        self.conns.append(conn)
        return conn

    def session(self, n: int, gw: Gw | None = None) -> tuple[Conn, kinds.Message]:
        """Открытая сессия слота `n`: соединение и первое слово сервера; сервер успел пометить канал живым."""
        conn = self.connect(n, gw)
        first = conn.open()
        assert until(lambda: self.slots.channel_alive(n)), "сессия открыта, а канал слота не живой"
        return conn, first

    def close(self) -> None:
        for conn in self.conns:
            conn.close()
        for lst in self.listeners:
            lst.halt()


_area_link_of = area.link_of


def fault(w: Chan, n: int) -> str | None:
    """Код последнего отказа сессии слота (`Channel.fault`), `None` — отказа нет."""
    f = w.slots.channel(n).fault
    return None if f is None else f.code


def events(w: Chan, kind: str) -> list[Any]:
    return w.events("slots").of(kind)


__all__ = ["Chan", "Conn", "FAULT_BAD_NONCE", "HOST_ACTS", "Listener", "STALE", "TASK", "WAIT_S", "again",
           "events", "fault", "free_port", "listen_addrs", "listening", "loop_cidr", "loop_ok", "need_loop",
           "raw_word", "until"]
