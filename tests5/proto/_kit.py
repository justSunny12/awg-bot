"""Общее для тестов пакета proto: генератор образцов значений по типу,
образцовые Api и типы, сборка диспетчера и пара «клиент — исполнитель» на
обоих транспортах (вызов в процессе и локальный сокет).

`sample(tp, rng)` строит допустимое значение любого типа словаря провода —
детерминированно от `random.Random` с заданным зерном; им же пользуется
сторож сериализуемости сигнатур.
"""
import asyncio
import base64
import contextlib
import dataclasses
import enum
import ipaddress
import json
import os
import select
import shutil
import socket
import string
import tempfile
import threading
import time
import types
import typing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from awgbot.proto import hello
from awgbot.proto.dispatch import Dispatcher, current_call
from awgbot.proto.ops import act, read
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import MAX_LINE
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.transport.local import UnixServer, connect_unix
from awgbot.proto.types import (Actor, Addr4, Bytes, Fd, Fingerprint, IfAddr4, IfName, Max, Min, Moment, Net4, Page, Port, SHAPES,
                                Seconds, UiPrint, WgKey, WgPriv)

# ── генератор образцов ───────────────────────────────────────────────────────
# строки — с кириллицей, кавычками, обратной косой, переводом строки и символом
# вне BMP: всё, что JSON обязан пронести без потерь
_CHARS = string.ascii_letters + string.digits + " _-.:/\\\"'\n\tабвгдЖЁ№€😀"
_IFCHARS = string.ascii_letters + string.digits + "_.-"


def _size(rng, lo, hi, top=6):
    lo = 0 if lo is None else lo
    hi = lo + top if hi is None else min(hi, lo + top)
    return rng.randint(lo, hi)


def _alias(tp, rng, lo, hi):
    if tp is Moment:
        base = datetime(2020, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=rng.randint(0, 400_000_000))
        tz = timezone(timedelta(minutes=rng.choice([0, 180, -300, 330, 840])))
        return base.astimezone(tz).isoformat()
    if tp is Bytes:
        return rng.randint(max(0, lo or 0), hi if hi is not None else 1 << 42)
    if tp is Port:
        return rng.randint(max(1, lo or 1), min(65535, hi if hi is not None else 65535))
    if tp is Addr4:
        return str(ipaddress.IPv4Address(rng.getrandbits(32)))
    if tp is Net4:
        prefix = rng.randint(0, 32)
        return str(ipaddress.IPv4Network((rng.getrandbits(32), prefix), strict=False))
    if tp is IfAddr4:
        return f"{ipaddress.IPv4Address(rng.getrandbits(32))}/{rng.randint(0, 32)}"
    if tp in (WgKey, WgPriv):
        return base64.b64encode(bytes(rng.getrandbits(8) for _ in range(32))).decode()
    if tp is IfName:
        return rng.choice(string.ascii_letters + string.digits) + "".join(     # с буквы или цифры
            rng.choice(_IFCHARS) for _ in range(rng.randint(0, 14)))
    if tp is Actor:
        return rng.choice([
            f"telegram:{rng.randint(1, 10**12)}", "cli:root",
            "adapter:" + "".join(rng.choice(string.ascii_lowercase) for _ in range(rng.randint(1, 32))),
            "system:" + rng.choice(["reserve", "traffic.poll", "gw_cfg"]),
        ])
    if tp in (Fingerprint, UiPrint):
        return "".join(rng.choice("0123456789abcdef") for _ in range(12 if tp is Fingerprint else 32))
    if tp is Seconds:
        return rng.randint(lo or 0, hi if hi is not None else 1 << 40)
    raise TypeError(f"псевдоним {tp!r} генератору неизвестен")


def _gen(tp, rng, binding, depth, lo=None, hi=None):
    if isinstance(tp, typing.TypeVar):
        return _gen(binding[tp], rng, binding, depth, lo, hi)
    if tp is bool:
        return rng.random() < 0.5
    if tp is int:
        a = lo if lo is not None else -(1 << 40)
        b = hi if hi is not None else (1 << 40)
        return rng.choice([a, b, rng.randint(a, b), max(a, min(b, 0))])
    if tp is str:
        return "".join(rng.choice(_CHARS) for _ in range(_size(rng, lo, hi, 12)))
    if tp is None or tp is type(None):
        return None
    if tp is Fd:
        raise TypeError("дескриптор образцом не строится")
    origin = get_origin(tp)
    if origin is Annotated:
        base, *meta = get_args(tp)
        for m in meta:
            if isinstance(m, Max):
                hi = m.n
            elif isinstance(m, Min):
                lo = m.n
        return _gen(base, rng, binding, depth, lo, hi)
    if tp in SHAPES:
        return _alias(tp, rng, lo, hi)
    if origin is Literal:
        return rng.choice(get_args(tp))
    if origin in (Union, types.UnionType):
        rest = [a for a in get_args(tp) if a is not type(None)]
        return None if rng.random() < 0.4 else _gen(rest[0], rng, binding, depth)
    if origin in (tuple, list):
        item = get_args(tp)[0]
        n = 0 if depth > 3 and (lo or 0) == 0 else _size(rng, lo, hi, 4)
        out = [_gen(item, rng, binding, depth + 1) for _ in range(n)]
        return tuple(out) if origin is tuple else out
    if origin is dict:
        item = get_args(tp)[1]
        n = 0 if depth > 3 and (lo or 0) == 0 else _size(rng, lo, hi, 4)
        out = {}
        while len(out) < n:
            out[_gen(str, rng, binding, depth + 1, 0, 8)] = _gen(item, rng, binding, depth + 1)
        return out
    if isinstance(tp, type) and issubclass(tp, enum.StrEnum):
        return rng.choice(list(tp))
    target = origin if origin is not None else tp
    if isinstance(target, type) and dataclasses.is_dataclass(target):
        inner = dict(binding)
        for var, arg in zip(getattr(target, "__parameters__", ()), get_args(tp)):
            inner[var] = binding.get(arg, arg) if isinstance(arg, typing.TypeVar) else arg
        hints = typing.get_type_hints(target, include_extras=True)
        kwargs = {}
        for f in dataclasses.fields(target):
            has_default = f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING
            if has_default and rng.random() < 0.3:
                continue                                   # умолчание — тоже допустимая форма
            kwargs[f.name] = _gen(hints[f.name], rng, inner, depth + 1)
        return target(**kwargs)
    raise TypeError(f"тип {tp!r} генератору неизвестен")


def sample(tp, rng):
    """Допустимое значение типа `tp` словаря провода; одно зерно — одно значение."""
    return _gen(tp, rng, {}, 0)


def assert_same(a, b, path="$"):
    """Равенство с точностью до типа на каждом уровне: `True == 1` и
    `Color.RED == "red"` в Python истинны, а для провода это разные значения."""
    assert type(a) is type(b), f"{path}: {type(a).__name__} вместо {type(b).__name__} ({a!r} / {b!r})"
    if isinstance(a, (list, tuple)):
        assert len(a) == len(b), f"{path}: длина {len(a)} вместо {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            assert_same(x, y, f"{path}[{i}]")
    elif isinstance(a, dict):
        assert list(a) == list(b), f"{path}: ключи {list(a)} вместо {list(b)}"
        for k in a:
            assert_same(a[k], b[k], f"{path}.{k}")
    elif dataclasses.is_dataclass(a):
        for f in dataclasses.fields(a):
            assert_same(getattr(a, f.name), getattr(b, f.name), f"{path}.{f.name}")
    else:
        assert a == b, f"{path}: {a!r} вместо {b!r}"


# ── образцовые типы и Api ────────────────────────────────────────────────────
class Color(enum.StrEnum):
    RED = "red"
    GREEN = "green"


@dataclass(frozen=True)
class Item:
    id: int
    name: Annotated[str, Min(1), Max(32)]
    color: Color = Color.RED
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Who:
    client: str
    part: str
    op: str
    actor: str | None
    rid: str
    idem: str | None


class ItemsApi:
    """Образцовый модуль: чтения, действия, отказы, сбой, дескрипторы, ожидание."""

    def __init__(self):
        self.items: dict[int, Item] = {}
        self.runs: dict[str, int] = {}               # сколько раз исполнилась операция
        self.lock = threading.Lock()
        self.started = threading.Event()             # hold/wait начались
        self.release = threading.Event()             # отпустить hold/wait
        self.poked = threading.Event()
        self.notes: list[str] = []

    def _ran(self, op):
        with self.lock:
            self.runs[op] = self.runs.get(op, 0) + 1

    @read
    def get(self, id: int) -> Item:
        self._ran("get")
        if id not in self.items:
            raise ApiError("failed", {"why": "нет", "id": id})
        return self.items[id]

    @read
    def page(self, after: int = 0, limit: Annotated[int, Min(1), Max(100)] = 50) -> Page[Item]:
        keys = sorted(k for k in self.items if k > after)
        chunk = keys[:limit]
        nxt = chunk[-1] if len(keys) > limit else None
        return Page(tuple(self.items[k] for k in chunk), nxt)

    @act
    def add(self, name: Annotated[str, Min(1), Max(32)], color: Color = Color.RED,
            tags: tuple[str, ...] = ()) -> Item:
        self._ran("add")
        with self.lock:
            item = Item(len(self.items) + 1, name, color, tags)
            self.items[item.id] = item
        return item

    @act
    def refuse(self, name: str, data: dict[str, int]) -> None:
        self._ran("refuse")
        raise ApiError(name, data)

    @act
    def crash(self) -> None:
        self._ran("crash")
        raise RuntimeError("секрет: пароль hunter2")

    @read
    def whoami(self) -> Who:
        c = current_call()
        return Who(c.session.client, c.session.part, c.op, c.actor, c.rid, c.idem)

    @act
    def poke(self, note: str) -> None:
        self.notes.append(note)
        self.poked.set()

    @act
    def hold(self, key: str) -> int:
        self._ran("hold")
        self.started.set()
        self.release.wait(10)
        return self.runs["hold"]

    @read
    def wait(self) -> int:
        self.started.set()
        self.release.wait(10)
        return 1

    @read
    def echo(self, n: int) -> int:
        return n

    @read
    def slow_echo(self, n: int, ms: int) -> int:
        time.sleep(ms / 1000)
        return n

    @read
    def big(self, n: int) -> Annotated[str, Max(2 * MAX_LINE)]:
        # предел объявлен: тесты гоняют строку на потолок строки провода и выше
        return "x" * n

    @read
    def bad_result(self) -> dict[str, list[int]]:
        return {"a": {1, 2}}                         # type: ignore[dict-item] — не по сигнатуре нарочно

    @read
    def surrogate(self) -> str:
        return "\ud800"                              # строка, которую не записать в UTF-8

    @read
    def write_fd(self, fd: Fd, text: str) -> int:
        try:
            return os.write(fd, text.encode())
        finally:
            os.close(fd)                             # метод владеет полученным

    @read
    def open_fd(self, text: str) -> Fd:
        r, w = os.pipe()
        os.write(w, text.encode())
        os.close(w)
        return Fd(r)

    @read
    def pair_fd(self, a: Fd, b: Fd) -> int:
        os.write(a, b"A")
        os.write(b, b"B")
        os.close(a)
        os.close(b)
        return 2


class UiApi:
    """Операции клиента, которые зовёт исполнитель по тому же соединению."""

    def __init__(self):
        self.seen: list[int] = []

    @read
    def ping(self, n: int) -> int:
        self.seen.append(n)
        return n * 2


CLASSES = frozenset({"bot", "cli", "guest"})
ACTOR_RULES = {"bot": ("telegram:",), "cli": ("cli:root",)}   # у guest правил нет
PARTS = {"bot": frozenset({"bot"}), "cli": frozenset({"cli"}), "guest": frozenset({"guest"})}
SHARES = {"bot": 8, "cli": 2, "guest": 2}
BOT_ACTOR = "telegram:123"
CAPS = ("reserve", "slots")


def make_greeter(**kw):
    """Привет исполнителя «agent» с таблицей частей образца."""
    kw.setdefault("parts", PARTS)
    kw.setdefault("caps", CAPS)
    return hello.Greeter("agent", **kw)


def make_dispatcher(api=None, *, greeter=True, actor_rules=ACTOR_RULES, classes=CLASSES, primary=None,
                    clients=None, **kw):
    """Диспетчер исполнителя «agent» с образцовым модулем `items`; основные
    классы по умолчанию — все классы образца."""
    api = api if api is not None else ItemsApi()
    g = make_greeter() if greeter is True else (greeter or None)
    d = Dispatcher(classes=classes, primary=classes if primary is None else primary, greeter=g,
                   actor_rules=actor_rules, **kw)
    d.add("items", api, clients=clients)
    return d, api


# ── дескрипторы ──────────────────────────────────────────────────────────────
def open_fds():
    """Число открытых дескрипторов процесса (/dev/fd есть и на Linux, и на macOS)."""
    return len(os.listdir("/dev/fd"))


async def settle_fds(baseline, timeout=1.0):
    """Ждать, пока открытых дескрипторов станет не больше `baseline`: исполнитель
    закрывает свой экземпляр ответа уже после отправки, клиент может успеть раньше."""
    end = time.monotonic() + timeout
    while open_fds() > baseline and time.monotonic() < end:
        await asyncio.sleep(0.01)
    return open_fds()


def read_all(fd):
    chunks = []
    while True:
        b = os.read(fd, 65536)
        if not b:
            return b"".join(chunks)
        chunks.append(b)


# ── каталог для сокета ───────────────────────────────────────────────────────
@contextlib.contextmanager
def sock_dir():
    """Короткий каталог под сокет: путь Unix-сокета на macOS — не длиннее 104 байт,
    а tmp_path под xdist заметно длиннее."""
    path = tempfile.mkdtemp(prefix="awp", dir="/tmp")
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


# ── клиентская сторона, одинаковая для обоих транспортов ─────────────────────
@dataclass
class Side:
    kind: str
    _call: Any
    _hello: Any
    server_session: Any = None
    extra: dict = field(default_factory=dict)

    async def call(self, method, params=None, **kw):
        return await self._call(method, params, **kw)

    async def hello(self):
        return await self._hello()


@contextlib.asynccontextmanager
async def open_side(kind, dispatcher, *, client="bot", part="bot"):
    """Клиент к исполнителю `dispatcher`: `inproc` — вызов в процессе, `socket` —
    локальный сокет (`UnixServer` + `connect_unix`)."""
    if kind == "inproc":
        ip = InProc(dispatcher, client=client, part=part, via="agent")

        async def h():
            return await asyncio.to_thread(ip.hello)
        yield Side(kind, ip.acall, h, ip.session, {"inproc": ip})
        return
    with sock_dir() as d:
        path = os.path.join(d, "a.sock")
        server = UnixServer(path, dispatcher, part="agent", classify=lambda cred: client, shares=SHARES)
        await server.start()
        peer, task = await connect_unix(path, part=part, via="agent")
        try:
            for _ in range(200):
                if server.peers:
                    break
                await asyncio.sleep(0.005)
            yield Side(kind, peer.call, peer.hello, server.peers[0].session,
                       {"server": server, "peer": peer, "task": task, "path": path})
        finally:
            await asyncio.wait_for(peer.aclose(), 5)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await asyncio.wait_for(server.close(), 10)


# ── сырой сосед: сокет без нашего транспорта ─────────────────────────────────
def raw_send(sock, wire, fds=()):
    """Одна строка провода (или сырые байты) с приложенными дескрипторами."""
    line = wire if isinstance(wire, bytes) else (json.dumps(wire, ensure_ascii=False) + "\n").encode()
    if fds:
        sent = socket.send_fds(sock, [line], list(fds))
        if sent < len(line):                             # пустая дозапись в уже закрытый сокет — EPIPE раньше чтения ответа
            sock.sendall(line[sent:])
    else:
        sock.sendall(line)


def raw_recv(sock, buf, fds_out=None):
    """Следующая строка от соседа; пришедшие дескрипторы — в `fds_out`."""
    while b"\n" not in buf:
        chunk, fds, _f, _a = socket.recv_fds(sock, 65536, 64)
        if fds_out is not None:
            fds_out.extend(fds)
        else:
            for fd in fds:
                os.close(fd)
        if not chunk:
            raise EOFError
        buf += chunk
    line, _, rest = bytes(buf).partition(b"\n")
    buf[:] = rest
    return json.loads(line)


def drain(fd, timeout=2.0):
    """Всё из читающего конца до EOF; EOF не пришёл за `timeout` — где-то остался
    открытый пишущий конец: прочитанное с пометкой `<open>`."""
    out = b""
    end = time.monotonic() + timeout
    while True:
        left = end - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            return out + b"<open>"
        chunk = os.read(fd, 65536)
        if not chunk:
            return out
        out += chunk


def welcome_wire(part="agent"):
    return {"v": hello.version(), "build": hello.fingerprint(), "part": part, "caps": []}


class RawServer:
    """Слушатель в своём потоке: принимает одно соединение и отдаёт его `handler(conn)`.
    Для сценариев, где сосед ведёт себя не как наш транспорт."""

    def __init__(self, path, handler):
        self.path = path
        self.handler = handler
        self.error = None
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(4)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            conn, _ = self.sock.accept()
        except OSError:
            return
        conn.settimeout(10)
        try:
            self.handler(conn)
        except Exception as e:  # noqa: BLE001 — сценарий сам решает, что считать ошибкой
            self.error = e
        finally:
            conn.close()

    def close(self):
        # соединения не было — поток стоит в `accept`: на Linux закрытие сокета из другого потока его не будит, и
        # ожидание потока шло бы до своего предела
        with contextlib.suppress(OSError):                 # macOS: у слушающего сокета — ENOTCONN, там будит закрытие
            self.sock.shutdown(socket.SHUT_RDWR)
        self.sock.close()
        self.thread.join(5)


async def bye(peer, task, timeout=5.0):
    """Закрыть клиентское соединение и дождаться его задачи чтения — со сроком:
    зависшее закрытие должно ронять тест, а не вешать весь набор."""
    await asyncio.wait_for(peer.aclose(), timeout)
    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout)


class FakeLink:
    """Подставной канал строк для `Peer`: строки и дескрипторы заданы заранее и
    могут лежать в очереди раньше «своей» строки — так ядро Linux отдаёт их
    одним recvmsg. Записанное копится в `out`."""

    def __init__(self, lines=(), fds=(), *, then_close=True):
        self.lines = [l if isinstance(l, bytes) else json.dumps(l, ensure_ascii=False).encode() for l in lines]
        self.fds = list(fds)
        self.out = []
        self.sent_fds = []
        self.closed = False
        self.then_close = then_close
        self.more = asyncio.Event()

    def feed(self, *lines):
        self.lines.extend(l if isinstance(l, bytes) else json.dumps(l, ensure_ascii=False).encode() for l in lines)
        self.more.set()

    async def read(self):
        while not self.closed:
            if self.lines:
                return self.lines.pop(0)
            if self.then_close:
                await asyncio.sleep(0.2)
                return None
            self.more.clear()
            await self.more.wait()
        return None

    def take_fds(self, n):
        from awgbot.proto.errors import ApiError
        if n > len(self.fds):
            raise ApiError("frame", {"why": "fds_short"})
        taken, self.fds = self.fds[:n], self.fds[n:]
        return taken

    def pending_fds(self):
        return len(self.fds)

    def drop_fds(self):
        for fd in self.fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self.fds = []

    def idle(self):
        return not self.lines

    async def write(self, line, fds=()):
        if self.closed:
            raise OSError("closed")
        self.out.append(json.loads(line))
        self.sent_fds.extend(fds)

    def close(self):
        self.closed = True
        self.more.set()


def greeted_session(client="bot"):
    from awgbot.proto.dispatch import Session
    s = Session(client)
    s.greeted, s.part = True, client
    return s
